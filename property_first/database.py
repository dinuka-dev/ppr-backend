"""Database boundary for property-first runs and their frozen results."""

from __future__ import annotations

from collections.abc import Collection
from typing import Any

from psycopg2.extras import Json, RealDictCursor, execute_values

from property_first.configuration import derive_equal_weight_configuration
from utils.db import db_connection


class PropertyFirstRunCreationError(ValueError):
    """Raised when a property-first workload cannot be created."""


def _unique_requirement_ids(requirement_ids: Collection[str]) -> list[str]:
    """Return the requested IDs once each while preserving caller order."""

    return list(
        dict.fromkeys(str(requirement_id) for requirement_id in requirement_ids)
    )


def create_property_first_run(
    property_id: str,
    requirement_ids: Collection[str],
) -> int:
    """Atomically freeze one property's eligible requirement workload.

    Requirements which are missing, unnormalized, lack a suggestion, or have
    an invalid suggestion are excluded. A run is committed only when the
    property exists and at least one eligible result can be created.
    """

    if not property_id:
        raise PropertyFirstRunCreationError("property_id is required")
    if requirement_ids is None:
        raise PropertyFirstRunCreationError("requirement_ids is required")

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
                    status,
                    progress_done,
                    progress_total
                )
                VALUES (%s, 'pending', 0, %s)
                RETURNING id;
                """,
                (property_id, len(frozen_results)),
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
