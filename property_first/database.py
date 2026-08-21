"""Database boundary for property-first runs and their frozen results."""

from __future__ import annotations

from collections.abc import Collection
from typing import Any

from psycopg2.extras import Json, RealDictCursor, execute_values

from property_first.configuration import derive_equal_weight_configuration
from utils.db import db_connection
from utils.property_groups import (
    TENURE_CONFLICT_SQL,
    apply_effective_group_values,
)


class PropertyFirstRunCreationError(ValueError):
    """Raised when a property-first workload cannot be created."""


class PropertyFirstRunProcessingError(RuntimeError):
    """Raised when a property-first run cannot be processed safely."""


TERMINAL_RESULT_STATUSES = {
    "qualified",
    "hard_gate_rejected",
    "mandatory_criteria_rejected",
    "ai_scoring_failed",
}


def _unique_requirement_ids(requirement_ids: Collection[str]) -> list[str]:
    """Return the requested IDs once each while preserving caller order."""

    return list(
        dict.fromkeys(str(requirement_id) for requirement_id in requirement_ids)
    )


def create_property_first_run(
    property_id: str,
    requirement_ids: Collection[str],
    *,
    name: str | None = None,
) -> int:
    """Atomically freeze one property's eligible requirement workload.

    Requirements which are missing, unnormalized, lack a suggestion, or have
    an invalid suggestion are excluded. A run is committed only when the
    property exists and at least one eligible result can be created. Optional
    names are trimmed and blank names are stored as null metadata on the run.
    """

    if not property_id:
        raise PropertyFirstRunCreationError("property_id is required")
    if requirement_ids is None:
        raise PropertyFirstRunCreationError("requirement_ids is required")

    normalized_name = None if name is None else name.strip() or None
    requested_requirement_ids = _unique_requirement_ids(requirement_ids)
    connection = db_connection()

    try:
        with connection.cursor(cursor_factory=RealDictCursor) as cursor:
            cursor.execute(
                """
                SELECT id
                FROM properties
                WHERE id = %s
                FOR SHARE;
                """,
                (property_id,),
            )
            if cursor.fetchone() is None:
                raise PropertyFirstRunCreationError(
                    f"Property {property_id} does not exist"
                )

            requirement_rows: dict[str, dict[str, Any]] = {}
            if requested_requirement_ids:
                cursor.execute(
                    """
                    SELECT id, suggested_matching_configuration
                    FROM requirements
                    WHERE id = ANY(%s::uuid[])
                      AND normalized = true
                      AND suggested_matching_configuration IS NOT NULL;
                    """,
                    (requested_requirement_ids,),
                )
                requirement_rows = {
                    str(row["id"]): row for row in cursor.fetchall()
                }

            frozen_results: list[tuple[str, dict[str, Any]]] = []
            for requirement_id in requested_requirement_ids:
                requirement_row = requirement_rows.get(requirement_id)
                if requirement_row is None:
                    continue

                try:
                    snapshot = derive_equal_weight_configuration(
                        requirement_row["suggested_matching_configuration"]
                    )
                except ValueError:
                    continue

                frozen_results.append(
                    (
                        requirement_id,
                        snapshot.model_dump(mode="json"),
                    )
                )

            if not frozen_results:
                raise PropertyFirstRunCreationError(
                    "No eligible requirements remain for this property-first run"
                )

            cursor.execute(
                """
                INSERT INTO property_first_runs (
                    property_id,
                    name,
                    status,
                    progress_done,
                    progress_total
                )
                VALUES (%s, %s, 'pending', 0, %s)
                RETURNING id;
                """,
                (property_id, normalized_name, len(frozen_results)),
            )
            run_id = int(cursor.fetchone()["id"])

            inserted_results = execute_values(
                cursor,
                """
                INSERT INTO property_first_results (
                    run_id,
                    property_id,
                    requirement_id,
                    matching_configuration_snapshot,
                    result_status
                )
                VALUES %s
                RETURNING id;
                """,
                [
                    (
                        run_id,
                        property_id,
                        requirement_id,
                        Json(snapshot),
                        "pending",
                    )
                    for requirement_id, snapshot in frozen_results
                ],
                fetch=True,
            )
            if len(inserted_results) != len(frozen_results):
                raise RuntimeError(
                    "Not every eligible property-first result was created"
                )

        connection.commit()
        return run_id
    except Exception:
        connection.rollback()
        raise
    finally:
        try:
            connection.close()
        except Exception:
            pass


def get_property_first_run(run_id: int) -> dict[str, Any] | None:
    """Return one property-first run, if it exists."""

    connection = db_connection()
    try:
        with connection.cursor(cursor_factory=RealDictCursor) as cursor:
            cursor.execute(
                "SELECT * FROM property_first_runs WHERE id = %s;",
                (run_id,),
            )
            row = cursor.fetchone()
            return dict(row) if row is not None else None
    finally:
        connection.close()


def get_property_first_results(run_id: int) -> list[dict[str, Any]]:
    """Return every outcome in a run, including pending and rejected rows."""

    connection = db_connection()
    try:
        with connection.cursor(cursor_factory=RealDictCursor) as cursor:
            cursor.execute(
                """
                SELECT *
                FROM property_first_results
                WHERE run_id = %s
                ORDER BY id;
                """,
                (run_id,),
            )
            return [dict(row) for row in cursor.fetchall()]
    finally:
        connection.close()


def get_qualified_property_first_results(
    run_id: int,
) -> list[dict[str, Any]]:
    """Return the run's normal review rows through the qualified-only view."""

    connection = db_connection()
    try:
        with connection.cursor(cursor_factory=RealDictCursor) as cursor:
            cursor.execute(
                """
                SELECT *
                FROM qualified_property_first_results
                WHERE run_id = %s
                ORDER BY id;
                """,
                (run_id,),
            )
            return [dict(row) for row in cursor.fetchall()]
    finally:
        connection.close()


def claim_next_property_first_run() -> dict[str, Any] | None:
    """Select at most one run for the next property-first polling cycle.

    Resumable running work has priority over new pending work. Within either
    status, runs are selected oldest-created first with the identity as a
    deterministic tie-breaker. The select and pending-to-running transition
    share one transaction.

    The feature deliberately relies on the documented single-worker-replica
    deployment. It does not introduce leases or distributed claim handling.
    """

    connection = db_connection()
    try:
        with connection.cursor(cursor_factory=RealDictCursor) as cursor:
            cursor.execute(
                """
                SELECT property_first_run.*
                FROM property_first_runs AS property_first_run
                WHERE (
                        property_first_run.status = 'running'
                        AND EXISTS (
                            SELECT 1
                            FROM property_first_results AS property_first_result
                            WHERE property_first_result.run_id = property_first_run.id
                              AND property_first_result.result_status = 'pending'
                        )
                    )
                   OR property_first_run.status = 'pending'
                ORDER BY
                    CASE property_first_run.status
                        WHEN 'running' THEN 0
                        ELSE 1
                    END,
                    property_first_run.created_at,
                    property_first_run.id
                LIMIT 1
                FOR UPDATE OF property_first_run;
                """
            )
            selected_row = cursor.fetchone()

            if selected_row is None:
                # A process can stop after persisting the last pair but before
                # completing its run. Once no resumable or pending run exists,
                # select that run so the worker can finalize it without AI.
                cursor.execute(
                    """
                    SELECT property_first_run.*
                    FROM property_first_runs AS property_first_run
                    WHERE property_first_run.status = 'running'
                      AND NOT EXISTS (
                          SELECT 1
                          FROM property_first_results AS property_first_result
                          WHERE property_first_result.run_id = property_first_run.id
                            AND property_first_result.result_status = 'pending'
                      )
                    ORDER BY
                        property_first_run.created_at,
                        property_first_run.id
                    LIMIT 1
                    FOR UPDATE OF property_first_run;
                    """
                )
                selected_row = cursor.fetchone()

            if selected_row is None:
                connection.commit()
                return None

            selected_run = dict(selected_row)
            if selected_run["status"] == "pending":
                cursor.execute(
                    """
                    UPDATE property_first_runs
                    SET status = 'running', error = NULL
                    WHERE id = %s
                      AND status = 'pending'
                    RETURNING *;
                    """,
                    (selected_run["id"],),
                )
                claimed_row = cursor.fetchone()
                if claimed_row is None:
                    raise PropertyFirstRunProcessingError(
                        "Could not claim pending property-first run "
                        f"{selected_run['id']}"
                    )
                selected_run = dict(claimed_row)

        connection.commit()
        return selected_run
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


def mark_property_first_run_running(run_id: int) -> None:
    """Move one pending or resumable run into the running state."""

    connection = db_connection()
    try:
        with connection.cursor(cursor_factory=RealDictCursor) as cursor:
            cursor.execute(
                """
                UPDATE property_first_runs
                SET status = 'running', error = NULL
                WHERE id = %s
                  AND status IN ('pending', 'running')
                RETURNING id;
                """,
                (run_id,),
            )
            if cursor.fetchone() is None:
                raise PropertyFirstRunProcessingError(
                    f"Property-first run {run_id} is not pending or running"
                )
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


def load_property_first_run_work(run_id: int) -> dict[str, Any]:
    """Load a run's property and its still-pending frozen requirement pairs."""

    connection = db_connection()
    try:
        with connection.cursor(cursor_factory=RealDictCursor) as cursor:
            cursor.execute(
                """
                SELECT *
                FROM property_first_runs
                WHERE id = %s;
                """,
                (run_id,),
            )
            run_row = cursor.fetchone()
            if run_row is None:
                raise PropertyFirstRunProcessingError(
                    f"Property-first run {run_id} does not exist"
                )

            run = dict(run_row)
            if run["status"] != "running":
                raise PropertyFirstRunProcessingError(
                    f"Property-first run {run_id} is not running"
                )

            cursor.execute(
                f"""
                SELECT p.*, {TENURE_CONFLICT_SQL} AS tenure_conflict
                FROM properties AS p
                WHERE p.id = %s;
                """,
                (run["property_id"],),
            )
            property_row = cursor.fetchone()
            if property_row is None:
                raise PropertyFirstRunProcessingError(
                    f"Property for property-first run {run_id} does not exist"
                )

            cursor.execute(
                """
                SELECT
                    property_first_result.id AS property_first_result_id,
                    property_first_result.matching_configuration_snapshot,
                    requirement.*
                FROM property_first_results AS property_first_result
                JOIN requirements AS requirement
                  ON requirement.id = property_first_result.requirement_id
                WHERE property_first_result.run_id = %s
                  AND property_first_result.result_status = 'pending'
                ORDER BY property_first_result.id;
                """,
                (run_id,),
            )

            pending_results = []
            for database_row in cursor.fetchall():
                row = dict(database_row)
                result_id = row.pop("property_first_result_id")
                snapshot = row.pop("matching_configuration_snapshot")
                pending_results.append(
                    {
                        "id": result_id,
                        "matching_configuration_snapshot": snapshot,
                        "requirement": row,
                    }
                )

            return {
                "run": run,
                "property": apply_effective_group_values(property_row),
                "pending_results": pending_results,
            }
    finally:
        connection.close()


def persist_terminal_property_first_result(
    run_id: int,
    result_id: int,
    result_data: dict[str, Any],
) -> int:
    """Persist one terminal pair and recompute progress in one transaction."""

    result_status = result_data.get("result_status")
    if result_status not in TERMINAL_RESULT_STATUSES:
        raise PropertyFirstRunProcessingError(
            f"Cannot persist non-terminal result status: {result_status}"
        )

    connection = db_connection()
    try:
        with connection.cursor(cursor_factory=RealDictCursor) as cursor:
            # Serializing progress changes on the run row keeps the recount
            # correct when slice 06 later evaluates pairs concurrently.
            cursor.execute(
                """
                SELECT status, progress_total
                FROM property_first_runs
                WHERE id = %s
                FOR UPDATE;
                """,
                (run_id,),
            )
            run_row = cursor.fetchone()
            if run_row is None or run_row["status"] != "running":
                raise PropertyFirstRunProcessingError(
                    f"Property-first run {run_id} is not running"
                )

            cursor.execute(
                """
                UPDATE property_first_results
                SET
                    result_status = %(result_status)s,
                    hard_gate_passed = %(hard_gate_passed)s,
                    hard_gate_rejected_by = %(hard_gate_rejected_by)s,
                    hard_gates = %(hard_gates)s,
                    overall_score = %(overall_score)s,
                    locality_fit_score = %(locality_fit_score)s,
                    locality_fit_score_confidence = %(locality_fit_score_confidence)s,
                    micro_location_fit_score = %(micro_location_fit_score)s,
                    micro_location_fit_score_confidence = %(micro_location_fit_score_confidence)s,
                    transport_proximity_fit_score = %(transport_proximity_fit_score)s,
                    transport_proximity_fit_score_confidence = %(transport_proximity_fit_score_confidence)s,
                    demand_signal_fit_score = %(demand_signal_fit_score)s,
                    demand_signal_fit_score_confidence = %(demand_signal_fit_score_confidence)s,
                    property_size_fit_score = %(property_size_fit_score)s,
                    property_size_fit_score_confidence = %(property_size_fit_score_confidence)s,
                    outside_space_fit_score = %(outside_space_fit_score)s,
                    outside_space_fit_score_confidence = %(outside_space_fit_score_confidence)s,
                    site_footprint_fit_score = %(site_footprint_fit_score)s,
                    site_footprint_fit_score_confidence = %(site_footprint_fit_score_confidence)s,
                    parking_space_fit_score = %(parking_space_fit_score)s,
                    parking_space_fit_score_confidence = %(parking_space_fit_score_confidence)s,
                    building_type_fit_score = %(building_type_fit_score)s,
                    building_type_fit_score_confidence = %(building_type_fit_score_confidence)s,
                    use_class_fit_score = %(use_class_fit_score)s,
                    use_class_fit_score_confidence = %(use_class_fit_score_confidence)s,
                    planning_restriction_fit_score = %(planning_restriction_fit_score)s,
                    planning_restriction_fit_score_confidence = %(planning_restriction_fit_score_confidence)s,
                    current_use_fit_score = %(current_use_fit_score)s,
                    current_use_fit_score_confidence = %(current_use_fit_score_confidence)s,
                    occupational_status_fit_score = %(occupational_status_fit_score)s,
                    occupational_status_fit_score_confidence = %(occupational_status_fit_score_confidence)s,
                    conversion_complexity_fit_score = %(conversion_complexity_fit_score)s,
                    conversion_complexity_fit_score_confidence = %(conversion_complexity_fit_score_confidence)s,
                    detailed_scores = %(detailed_scores)s,
                    failed_mandatory_criteria = %(failed_mandatory_criteria)s,
                    error = %(error)s,
                    evaluated_property_updated_at = %(evaluated_property_updated_at)s,
                    evaluated_requirement_updated_at = %(evaluated_requirement_updated_at)s
                WHERE id = %(result_id)s
                  AND run_id = %(run_id)s
                  AND result_status = 'pending'
                RETURNING id;
                """,
                {
                    **result_data,
                    "hard_gates": Json(result_data["hard_gates"]),
                    "detailed_scores": Json(result_data["detailed_scores"]),
                    "result_id": result_id,
                    "run_id": run_id,
                },
            )
            if cursor.fetchone() is None:
                raise PropertyFirstRunProcessingError(
                    f"Property-first result {result_id} is not pending in run {run_id}"
                )

            cursor.execute(
                """
                SELECT count(*) AS terminal_count
                FROM property_first_results
                WHERE run_id = %s
                  AND result_status <> 'pending';
                """,
                (run_id,),
            )
            progress_done = int(cursor.fetchone()["terminal_count"])

            cursor.execute(
                """
                UPDATE property_first_runs
                SET progress_done = %s
                WHERE id = %s
                  AND status = 'running'
                RETURNING progress_done, progress_total;
                """,
                (progress_done, run_id),
            )
            progress_row = cursor.fetchone()
            if progress_row is None:
                raise PropertyFirstRunProcessingError(
                    f"Could not advance property-first run {run_id} progress"
                )

        connection.commit()
        return int(progress_row["progress_done"])
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


def complete_property_first_run(run_id: int) -> None:
    """Complete a running run only after its frozen workload is terminal."""

    connection = db_connection()
    try:
        with connection.cursor(cursor_factory=RealDictCursor) as cursor:
            cursor.execute(
                """
                SELECT progress_total
                FROM property_first_runs
                WHERE id = %s
                  AND status = 'running'
                FOR UPDATE;
                """,
                (run_id,),
            )
            run_row = cursor.fetchone()
            if run_row is None:
                raise PropertyFirstRunProcessingError(
                    f"Property-first run {run_id} is not running"
                )

            cursor.execute(
                """
                SELECT
                    count(*) FILTER (
                        WHERE result_status <> 'pending'
                    ) AS terminal_count,
                    count(*) FILTER (
                        WHERE result_status = 'pending'
                    ) AS pending_count
                FROM property_first_results
                WHERE run_id = %s;
                """,
                (run_id,),
            )
            counts = cursor.fetchone()
            terminal_count = int(counts["terminal_count"])
            pending_count = int(counts["pending_count"])
            if (
                pending_count != 0
                or terminal_count != int(run_row["progress_total"])
            ):
                raise PropertyFirstRunProcessingError(
                    f"Property-first run {run_id} still has unfinished results"
                )

            cursor.execute(
                """
                UPDATE property_first_runs
                SET status = 'completed', progress_done = %s, error = NULL
                WHERE id = %s
                  AND status = 'running'
                RETURNING id;
                """,
                (terminal_count, run_id),
            )
            if cursor.fetchone() is None:
                raise PropertyFirstRunProcessingError(
                    f"Could not complete property-first run {run_id}"
                )

        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


def fail_property_first_run(run_id: int, error: str) -> bool:
    """Record a run-level failure without changing any pending pair outcomes."""

    connection = db_connection()
    try:
        with connection.cursor(cursor_factory=RealDictCursor) as cursor:
            cursor.execute(
                """
                UPDATE property_first_runs
                SET status = 'failed', error = %s
                WHERE id = %s
                  AND status = 'running'
                RETURNING id;
                """,
                (error, run_id),
            )
            changed = cursor.fetchone() is not None
        connection.commit()
        return changed
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()
