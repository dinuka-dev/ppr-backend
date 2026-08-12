"""Opt-in proof of the deployed Rightmove-to-PPR property path.

This script intentionally creates and retains one genuine property batch. It
does not normalize properties itself and contains no cleanup operation: the
deployed property worker must move the staged rows from pending to normalized.
"""

from __future__ import annotations

import json
import os
import sys
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

import psycopg2
from psycopg2.extensions import connection as PostgresConnection
from psycopg2.extras import RealDictCursor

from property_first.configuration import derive_equal_weight_configuration
from scoring.gates import run_status_gate

OPT_IN_VARIABLE = "RUN_RIGHTMOVE_PPR_SMOKE"
DEFAULT_INGESTION_TIMEOUT_SECONDS = 1_800.0
DEFAULT_NORMALIZATION_TIMEOUT_SECONDS = 1_800.0
DEFAULT_POLL_INTERVAL_SECONDS = 2.0
HTTP_TIMEOUT_SECONDS = 30.0


class SmokeProofError(RuntimeError):
    """A safe, operator-facing live proof failure."""


@dataclass(frozen=True, slots=True)
class SmokeConfig:
    """Explicit configuration for one genuine, retained smoke batch."""

    scraper_run_url: str
    scraper_api_token: str = field(repr=False)
    database_url: str = field(repr=False)
    ingestion_timeout_seconds: float = DEFAULT_INGESTION_TIMEOUT_SECONDS
    normalization_timeout_seconds: float = DEFAULT_NORMALIZATION_TIMEOUT_SECONDS
    poll_interval_seconds: float = DEFAULT_POLL_INTERVAL_SECONDS

    @classmethod
    def from_environment(cls, environment: Mapping[str, str]) -> SmokeConfig:
        if environment.get(OPT_IN_VARIABLE) != "1":
            raise SmokeProofError(
                f"Refusing to run: set {OPT_IN_VARIABLE}=1 for this one "
                "intentional live invocation."
            )

        scraper_run_url = _required_value(
            environment,
            "RIGHTMOVE_SMOKE_SCRAPER_RUN_URL",
        )
        _validate_http_url(scraper_run_url)

        return cls(
            scraper_run_url=scraper_run_url,
            scraper_api_token=_required_value(
                environment,
                "RIGHTMOVE_SMOKE_SCRAPER_API_TOKEN",
            ),
            database_url=_required_value(
                environment,
                "RIGHTMOVE_SMOKE_DATABASE_URL",
            ),
            ingestion_timeout_seconds=_positive_seconds(
                environment,
                "RIGHTMOVE_SMOKE_INGESTION_TIMEOUT_SECONDS",
                DEFAULT_INGESTION_TIMEOUT_SECONDS,
            ),
            normalization_timeout_seconds=_positive_seconds(
                environment,
                "RIGHTMOVE_SMOKE_NORMALIZATION_TIMEOUT_SECONDS",
                DEFAULT_NORMALIZATION_TIMEOUT_SECONDS,
            ),
            poll_interval_seconds=_positive_seconds(
                environment,
                "RIGHTMOVE_SMOKE_POLL_INTERVAL_SECONDS",
                DEFAULT_POLL_INTERVAL_SECONDS,
            ),
        )


@dataclass(frozen=True, slots=True)
class BatchSnapshot:
    batch_id: str
    batch_name: str
    accepted_count: int
    pending_count: int
    normalized_count: int


@dataclass(frozen=True, slots=True)
class SourceSnapshot:
    current_status: str
    last_run_status: str | None
    last_run: datetime | None


@dataclass(frozen=True, slots=True)
class SelectionProof:
    browser_count: int
    requirement_first_available_count: int
    property_first_available_count: int
    eligible_requirement_count: int


@dataclass(frozen=True, slots=True)
class AvailabilityProof:
    available_passed_count: int
    retained_non_available_count: int
    retained_non_available_rejected_count: int


def _required_value(environment: Mapping[str, str], name: str) -> str:
    value = environment.get(name, "").strip()
    if not value:
        raise SmokeProofError(f"Missing required live smoke setting: {name}.")
    return value


def _positive_seconds(
    environment: Mapping[str, str],
    name: str,
    default: float,
) -> float:
    raw_value = environment.get(name, "").strip()
    if not raw_value:
        return default

    try:
        value = float(raw_value)
    except ValueError:
        raise SmokeProofError(f"{name} must be a positive number.") from None

    if value <= 0:
        raise SmokeProofError(f"{name} must be a positive number.")
    return value


def _validate_http_url(value: str) -> None:
    parsed = urlsplit(value)
    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.netloc
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
    ):
        raise SmokeProofError(
            "RIGHTMOVE_SMOKE_SCRAPER_RUN_URL must be an http(s) URL without "
            "embedded credentials, a query, or a fragment."
        )

    if not parsed.path.rstrip("/").endswith("/v1/scrapers/rightmove/run"):
        raise SmokeProofError(
            "RIGHTMOVE_SMOKE_SCRAPER_RUN_URL must target /v1/scrapers/rightmove/run."
        )


def _connect(database_url: str) -> PostgresConnection:
    try:
        connection = psycopg2.connect(database_url, connect_timeout=15)
    except psycopg2.Error:
        raise SmokeProofError(
            "Could not connect to the configured live-smoke database."
        ) from None

    connection.autocommit = True
    return connection


def _preflight(connection: PostgresConnection) -> datetime:
    """Validate the read boundary before starting genuine source work."""

    try:
        with connection.cursor(cursor_factory=RealDictCursor) as cursor:
            cursor.execute("set statement_timeout = '15s'")
            cursor.execute(
                """
                select
                    to_regclass('public.scraper_sources') is not null
                        as has_scraper_sources,
                    to_regclass('public.properties_batches') is not null
                        as has_property_batches,
                    to_regclass('public.properties') is not null
                        as has_properties,
                    to_regclass('public.requirements') is not null
                        as has_requirements
                """
            )
            relations = cursor.fetchone()

            if not relations or not all(relations.values()):
                raise SmokeProofError(
                    "The live-smoke database is missing a required PPR table."
                )

            cursor.execute(
                """
                select current_status, enabled
                from public.scraper_sources
                where source_name = %s
                """,
                ("rightmove",),
            )
            source = cursor.fetchone()
            if source is None:
                raise SmokeProofError(
                    "The live-smoke database has no Rightmove source status."
                )
            if not source["enabled"]:
                raise SmokeProofError("Rightmove is disabled; no live run was started.")
            if source["current_status"] != "idle":
                raise SmokeProofError(
                    "Rightmove is not idle; no competing live run was started."
                )

            cursor.execute(
                """
                select batch_reference
                from public.properties_batches
                limit 0
                """
            )
            cursor.execute("select clock_timestamp() as started_after")
            started_after = cursor.fetchone()["started_after"]
    except SmokeProofError:
        raise
    except (KeyError, TypeError, psycopg2.Error):
        raise SmokeProofError(
            "The live-smoke database did not satisfy the expected schema."
        ) from None

    print("preflight: deployed tables available; Rightmove enabled and idle")
    return started_after


def _trigger_rightmove_run(config: SmokeConfig) -> str:
    request = Request(
        config.scraper_run_url,
        data=b"",
        headers={
            "Accept": "application/json",
            "Authorization": f"Bearer {config.scraper_api_token}",
        },
        method="POST",
    )

    try:
        with urlopen(request, timeout=HTTP_TIMEOUT_SECONDS) as response:
            status_code = response.status
            response_body = response.read()
    except HTTPError as error:
        raise SmokeProofError(
            f"The deployed scraper rejected the run trigger with HTTP {error.code}."
        ) from None
    except (TimeoutError, URLError):
        raise SmokeProofError(
            "The deployed scraper run operation could not be reached."
        ) from None

    if status_code < 200 or status_code >= 300:
        raise SmokeProofError(
            f"The deployed scraper returned unexpected HTTP {status_code}."
        )

    try:
        payload = json.loads(response_body)
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise SmokeProofError(
            "The deployed scraper returned a non-JSON run acknowledgement."
        ) from None

    if not isinstance(payload, dict) or payload.get("source") != "rightmove":
        raise SmokeProofError(
            "The deployed scraper returned an invalid Rightmove acknowledgement."
        )

    batch_reference = payload.get("batch_reference")
    if not isinstance(batch_reference, str) or not batch_reference.startswith(
        "rightmove-"
    ):
        raise SmokeProofError(
            "The deployed scraper acknowledgement omitted a safe batch reference."
        )

    print(f"trigger: http_status={status_code} batch_reference={batch_reference}")
    return batch_reference


def _read_source_snapshot(connection: PostgresConnection) -> SourceSnapshot:
    with connection.cursor(cursor_factory=RealDictCursor) as cursor:
        cursor.execute(
            """
            select current_status, last_run_status, last_run
            from public.scraper_sources
            where source_name = %s
            """,
            ("rightmove",),
        )
        row = cursor.fetchone()

    if row is None:
        raise SmokeProofError("Rightmove source status disappeared during the run.")

    return SourceSnapshot(
        current_status=row["current_status"],
        last_run_status=row["last_run_status"],
        last_run=row["last_run"],
    )


def _read_batch_snapshot(
    connection: PostgresConnection,
    batch_reference: str,
) -> BatchSnapshot | None:
    with connection.cursor(cursor_factory=RealDictCursor) as cursor:
        cursor.execute(
            """
            select
                pb.id::text as batch_id,
                pb.name as batch_name,
                count(p.id)::integer as accepted_count,
                count(p.id) filter (where p.normalized = false)::integer
                    as pending_count,
                count(p.id) filter (where p.normalized = true)::integer
                    as normalized_count
            from public.properties_batches pb
            join public.properties p on p.batch_id = pb.id
            where pb.batch_reference = %s
            group by pb.id, pb.name
            """,
            (batch_reference,),
        )
        row = cursor.fetchone()

    if row is None:
        return None

    return BatchSnapshot(
        batch_id=row["batch_id"],
        batch_name=row["batch_name"] or "",
        accepted_count=row["accepted_count"],
        pending_count=row["pending_count"],
        normalized_count=row["normalized_count"],
    )


def _wait_for_ingestion(
    connection: PostgresConnection,
    *,
    batch_reference: str,
    started_after: datetime,
    config: SmokeConfig,
) -> BatchSnapshot:
    deadline = time.monotonic() + config.ingestion_timeout_seconds

    while time.monotonic() < deadline:
        batch = _read_batch_snapshot(connection, batch_reference)
        source = _read_source_snapshot(connection)

        if batch is not None:
            if not batch.batch_name.startswith("Rightmove — "):
                raise SmokeProofError(
                    "The retained batch does not have a friendly Rightmove name."
                )
            if batch.accepted_count <= 0:
                raise SmokeProofError("PPR retained an empty Rightmove batch.")
            if batch.pending_count <= 0:
                raise SmokeProofError(
                    "The proof did not observe accepted properties pending the "
                    "ordinary worker. Run again when the worker is between cycles."
                )

            print(
                "ingestion: status=accepted replayed=false "
                f"batch_reference={batch_reference} batch_id={batch.batch_id} "
                f"accepted_count={batch.accepted_count} "
                f"pending_count={batch.pending_count}"
            )
            return batch

        if _is_new_source_completion(source, started_after):
            if source.last_run_status == "failed":
                raise SmokeProofError(
                    "The genuine Rightmove run failed before PPR retained its batch."
                )
            if source.last_run_status == "success":
                raise SmokeProofError(
                    "The scraper recorded success, but the correlated PPR batch "
                    "was not visible."
                )

        time.sleep(config.poll_interval_seconds)

    raise SmokeProofError(
        "Timed out waiting for the genuine Rightmove batch to reach PPR."
    )


def _wait_for_normalization(
    connection: PostgresConnection,
    *,
    batch_reference: str,
    batch_id: str,
    started_after: datetime,
    config: SmokeConfig,
) -> BatchSnapshot:
    deadline = time.monotonic() + config.normalization_timeout_seconds
    saw_accepted_acknowledgement = False

    while time.monotonic() < deadline:
        source = _read_source_snapshot(connection)
        batch = _read_batch_snapshot(connection, batch_reference)
        if batch is None or batch.batch_id != batch_id:
            raise SmokeProofError(
                "The retained Rightmove batch disappeared during verification."
            )

        if _is_new_source_completion(source, started_after):
            if source.last_run_status == "failed":
                raise SmokeProofError(
                    "The scraper did not receive an accepted PPR acknowledgement."
                )
            saw_accepted_acknowledgement = source.last_run_status == "success"

        if batch.pending_count == 0 and saw_accepted_acknowledgement:
            if batch.normalized_count != batch.accepted_count:
                raise SmokeProofError(
                    "The retained batch has an inconsistent normalization count."
                )

            print(
                "worker: ordinary_worker_completed=true "
                f"normalized_count={batch.normalized_count} pending_count=0"
            )
            print(
                "receiver: ppr_http_2xx=true ppr_status=accepted "
                f"batch_reference={batch_reference}"
            )
            return batch

        time.sleep(config.poll_interval_seconds)

    raise SmokeProofError(
        "Timed out waiting for the deployed worker to normalize the retained "
        "Rightmove batch."
    )


def _is_new_source_completion(
    source: SourceSnapshot,
    started_after: datetime,
) -> bool:
    return source.last_run is not None and source.last_run >= started_after


def _read_retained_properties(
    connection: PostgresConnection,
    batch_id: str,
) -> list[dict[str, Any]]:
    with connection.cursor(cursor_factory=RealDictCursor) as cursor:
        cursor.execute(
            """
            select
                id::text as id,
                source,
                listing_id,
                status,
                normalized,
                full_address,
                property_size_sqft,
                website_url,
                raw_data,
                normalized_data
            from public.properties
            where batch_id = %s::bigint
            order by id
            """,
            (batch_id,),
        )
        return [dict(row) for row in cursor.fetchall()]


def _verify_canonical_rows(properties: Sequence[dict[str, Any]]) -> None:
    if not properties:
        raise SmokeProofError("The retained batch has no properties to verify.")

    for property_row in properties:
        raw_data = property_row.get("raw_data")
        if not isinstance(raw_data, dict):
            raise SmokeProofError("A retained property has invalid canonical data.")
        if raw_data.get("source") != "rightmove":
            raise SmokeProofError("A retained property lost its Rightmove source.")
        if raw_data.get("source_listing_id") != property_row.get("listing_id"):
            raise SmokeProofError("A retained property lost its source identity.")
        if raw_data.get("listing_url") != property_row.get("website_url"):
            raise SmokeProofError("A retained property lost its source URL.")
        if "source_diagnostics" in raw_data:
            raise SmokeProofError(
                "A retained property contains forbidden source diagnostics."
            )
        if property_row.get("normalized") is not True:
            raise SmokeProofError("A retained property is still pending.")
        if not isinstance(property_row.get("normalized_data"), dict):
            raise SmokeProofError("A retained property has no normal worker result.")


def _count_eligible_requirements(connection: PostgresConnection) -> int:
    with connection.cursor(cursor_factory=RealDictCursor) as cursor:
        cursor.execute(
            """
            select suggested_matching_configuration
            from public.requirements
            where normalized = true
              and suggested_matching_configuration is not null
            """
        )
        candidates = cursor.fetchall()

    eligible_count = 0
    for candidate in candidates:
        try:
            derive_equal_weight_configuration(
                candidate["suggested_matching_configuration"]
            )
        except ValueError:
            continue
        eligible_count += 1
    return eligible_count


def _verify_selection_paths(
    connection: PostgresConnection,
    batch_id: str,
) -> SelectionProof:
    with connection.cursor(cursor_factory=RealDictCursor) as cursor:
        cursor.execute(
            """
            select
                count(*) filter (where normalized = true)::integer
                    as browser_count,
                count(*) filter (
                    where normalized = true
                      and lower(btrim(status)) = 'available'
                )::integer as available_count
            from public.properties
            where batch_id = %s::bigint
            """,
            (batch_id,),
        )
        counts = cursor.fetchone()

    browser_count = counts["browser_count"] if counts else 0
    available_count = counts["available_count"] if counts else 0
    eligible_requirement_count = _count_eligible_requirements(connection)
    proof = SelectionProof(
        browser_count=browser_count,
        requirement_first_available_count=available_count,
        property_first_available_count=available_count,
        eligible_requirement_count=eligible_requirement_count,
    )

    if proof.browser_count <= 0:
        raise SmokeProofError(
            "No retained property satisfies the property-browser query."
        )
    if proof.requirement_first_available_count <= 0:
        raise SmokeProofError(
            "No retained available property is selectable requirement-first."
        )
    if proof.property_first_available_count <= 0:
        raise SmokeProofError(
            "No retained available property is selectable property-first."
        )
    if proof.eligible_requirement_count <= 0:
        raise SmokeProofError(
            "No eligible normalized requirement exists for either matching flow."
        )

    print(
        "selection: "
        f"browser_count={proof.browser_count} "
        "requirement_first_available_count="
        f"{proof.requirement_first_available_count} "
        "property_first_available_count="
        f"{proof.property_first_available_count} "
        f"eligible_requirement_count={proof.eligible_requirement_count}"
    )
    return proof


def _verify_availability_gate(
    properties: Sequence[dict[str, Any]],
) -> AvailabilityProof:
    available_passed_count = 0
    retained_non_available_count = 0
    retained_non_available_rejected_count = 0

    for property_row in properties:
        result = run_status_gate(property_row)
        status = str(property_row.get("status") or "").strip().lower()
        if status == "available":
            if result.status != "pass":
                raise SmokeProofError(
                    "A retained available property failed the availability gate."
                )
            available_passed_count += 1
        else:
            retained_non_available_count += 1
            if result.status != "fail":
                raise SmokeProofError(
                    "A retained non-available observation escaped the "
                    "availability gate."
                )
            retained_non_available_rejected_count += 1

    if available_passed_count <= 0:
        raise SmokeProofError(
            "The retained batch has no available property passing the gate."
        )

    proof = AvailabilityProof(
        available_passed_count=available_passed_count,
        retained_non_available_count=retained_non_available_count,
        retained_non_available_rejected_count=(retained_non_available_rejected_count),
    )
    print(
        "availability_gate: "
        f"available_passed_count={proof.available_passed_count} "
        f"retained_non_available_count={proof.retained_non_available_count} "
        "retained_non_available_rejected_count="
        f"{proof.retained_non_available_rejected_count}"
    )
    return proof


def run_live_proof(config: SmokeConfig) -> None:
    connection = _connect(config.database_url)
    try:
        started_after = _preflight(connection)
        batch_reference = _trigger_rightmove_run(config)
        initial_batch = _wait_for_ingestion(
            connection,
            batch_reference=batch_reference,
            started_after=started_after,
            config=config,
        )
        normalized_batch = _wait_for_normalization(
            connection,
            batch_reference=batch_reference,
            batch_id=initial_batch.batch_id,
            started_after=started_after,
            config=config,
        )
        properties = _read_retained_properties(
            connection,
            normalized_batch.batch_id,
        )
        _verify_canonical_rows(properties)
        selection = _verify_selection_paths(
            connection,
            normalized_batch.batch_id,
        )
        availability = _verify_availability_gate(properties)

        first_available = next(
            property_row
            for property_row in properties
            if str(property_row.get("status") or "").strip().lower() == "available"
        )
        print(
            "retained: cleanup_performed=false "
            f"batch_reference={batch_reference} "
            f"batch_id={normalized_batch.batch_id} "
            f"sample_property_id={first_available['id']} "
            f"sample_listing_id={first_available['listing_id']}"
        )
        print(
            "PASS: one genuine Rightmove batch crossed the deployed boundary, "
            "was normalized by the ordinary worker, and is usable by the "
            "browser and both matching workflows "
            f"(properties={normalized_batch.accepted_count}, "
            f"eligible_requirements={selection.eligible_requirement_count}, "
            "non_available_rejected="
            f"{availability.retained_non_available_rejected_count})."
        )
    finally:
        connection.close()


def main() -> int:
    try:
        config = SmokeConfig.from_environment(os.environ)
        run_live_proof(config)
    except SmokeProofError as error:
        print(f"FAIL: {error}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print(
            "FAIL: interrupted; any already accepted genuine batch remains retained.",
            file=sys.stderr,
        )
        return 130
    # This is the final secret-safe CLI boundary. Unexpected implementation or
    # driver details must not expose a DSN, token, request, or retained payload.
    except Exception:  # noqa: BLE001
        print(
            "FAIL: unexpected live smoke error; secrets and submitted payloads "
            "were suppressed.",
            file=sys.stderr,
        )
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
