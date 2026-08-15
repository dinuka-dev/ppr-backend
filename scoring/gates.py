# =====================================================================
# SYSTEM NAME: Property Matching Backend
# FILE NAME: gates.py
# DESCRIPTION: Hard gate evaluations for filtering candidate properties
#              against requirement constraints. Features status, size,
#              tenure, and location gate filters.
# =====================================================================

from __future__ import annotations

import json
import math
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass, field
from typing import Any, Literal

from utils.db import get_all_requirements, get_properties_by_ingestion_run_id


# =====================================================================
# SECTION 1: CONSTANTS & TYPE DEFINITIONS
# =====================================================================

# Custom Type for Gate evaluation outcomes
GateStatus = Literal["pass", "fail", "skip"]

# Tenure and availability constant values
STATUS_AVAILABLE = "available"
TENURE_BOTH = "both"
TENURE_NOT_SPECIFIED = "not specified"
TENURE_FREEHOLD = "freehold"
TENURE_LEASEHOLD = "leasehold"
TRANSACTION_LEASE = "lease"
UNKNOWN_TENURE_VALUES = {"", "unknown", None}

# Property size matching buffers and tolerances
MIN_SIZE_BUFFER = 0.80          # Allow properties up to 20% smaller than the requirement's minimum size
MAX_SIZE_BUFFER = 1.20          # Allow properties up to 20% larger than the requirement's maximum size
TARGET_SIZE_TOLERANCE = 0.35    # Tolerable deviation ratio from the exact target size if min/max not specified

# Location confidence and buffer limits
MIN_LOCATION_CONFIDENCE = 0.80  # Minimum confidence score needed to utilize a geographic target location
RADIUS_BUFFER_MULTIPLIER = 1.25 # Radial buffer multiplier for location matches (adds 25% distance tolerance)
BBOX_BUFFER_RATIO = 0.12        # Bounding box buffer ratio for boundary tolerance (adds 12% to bbox spans)


# =====================================================================
# SECTION 2: DATA CLASSES / MODELS
# =====================================================================

@dataclass
class GateResult:
    """
    Represents the outcome details of an individual gate filter evaluation.
    """
    gate: str
    status: GateStatus
    reason: str
    details: dict[str, Any] = field(default_factory=dict)


@dataclass
class HardGateEvaluation:
    """
    Represents the collective hard gate evaluations for a property-requirement pair.
    Keeps track of whether the property should be kept or rejected, and by which gates.
    """
    property_id: str | None
    listing_id: str | None
    requirement_id: str | None
    operator: str | None
    keep: bool
    rejected_by: list[str]
    gates: list[GateResult]

    def to_dict(self) -> dict[str, Any]:
        """
        Converts the evaluation result into a serializable dictionary format.
        """
        return {
            "property_id": self.property_id,
            "listing_id": self.listing_id,
            "requirement_id": self.requirement_id,
            "operator": self.operator,
            "keep": self.keep,
            "rejected_by": self.rejected_by,
            "gates": [asdict(gate) for gate in self.gates],
        }


# =====================================================================
# SECTION 3: BASIC UTILITIES & DATA EXTRACTORS
# =====================================================================

def to_float(value: Any) -> float | None:
    """
    Safely converts a value to float.

    Args:
        value: Any input value (string, float, int, None).

    Returns:
        float | None: The parsed float value, or None if the value is empty
                      or conversion raises ValueError/TypeError.
    """
    if value in (None, ""):
        return None

    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def normalize_text(value: Any) -> str | None:
    """
    Strips and lowercases a string value safely.

    Args:
        value: Any input value to stringify and normalize.

    Returns:
        str | None: Normalized lowercase string, or None if the value is empty.
    """
    if value is None:
        return None

    text = str(value).strip()
    if not text:
        return None

    return text.lower()


def get_property_size_sqft(property_row: dict[str, Any]) -> float | None:
    """
    Extracts the property size in square feet from a property record.
    Checks top-level fields first, then falls back to 'normalized_data'.

    Args:
        property_row: Dictionary representing the property data.

    Returns:
        float | None: Property size in sqft, or None if missing/invalid.
    """
    return to_float(
        property_row.get("property_size_sqft")
        or (property_row.get("normalized_data") or {}).get("property_size_sqft")
    )


def get_property_coordinates(property_row: dict[str, Any]) -> tuple[float, float] | None:
    """
    Extracts the geographic coordinates (latitude, longitude) of a property.
    Checks top-level latitude/longitude first, then falls back to 'coordinates' inside 'normalized_data'.

    Args:
        property_row: Dictionary representing the property data.

    Returns:
        tuple[float, float] | None: A tuple of (latitude, longitude), or None if missing.
    """
    latitude = to_float(property_row.get("latitude"))
    longitude = to_float(property_row.get("longitude"))

    if latitude is not None and longitude is not None:
        return latitude, longitude

    coordinates = (property_row.get("normalized_data") or {}).get("coordinates") or []
    if len(coordinates) >= 2:
        latitude = to_float(coordinates[0])
        longitude = to_float(coordinates[1])
        if latitude is not None and longitude is not None:
            return latitude, longitude

    return None


def get_requirement_location_targets(requirement_row: dict[str, Any]) -> list[dict[str, Any]]:
    """
    Retrieves the list of target location dictionaries from a requirement record.

    Args:
        requirement_row: Dictionary representing the requirement data.

    Returns:
        list[dict[str, Any]]: List of valid geographic target location dictionaries.
    """
    normalized_location = requirement_row.get("normalized_location") or {}
    targets = normalized_location.get("target_locations") or []
    return [target for target in targets if isinstance(target, dict)]


# =====================================================================
# SECTION 4: GATE RESULT FACTORIES
# =====================================================================

def pass_result(gate: str, reason: str, **details: Any) -> GateResult:
    """
    Constructs a GateResult with status 'pass'.
    """
    return GateResult(gate=gate, status="pass", reason=reason, details=details)


def fail_result(gate: str, reason: str, **details: Any) -> GateResult:
    """
    Constructs a GateResult with status 'fail'.
    """
    return GateResult(gate=gate, status="fail", reason=reason, details=details)


def skip_result(gate: str, reason: str, **details: Any) -> GateResult:
    """
    Constructs a GateResult with status 'skip'.
    """
    return GateResult(gate=gate, status="skip", reason=reason, details=details)


# =====================================================================
# SECTION 5: MATHEMATICAL & GEOGRAPHIC HELPERS
# =====================================================================

def haversine_distance_meters(
    lat1: float, lng1: float, lat2: float, lng2: float
) -> float:
    """
    Computes the great-circle distance between two points on the Earth's surface
    using the Haversine formula. Returns distance in meters.

    Args:
        lat1: Latitude of the first point.
        lng1: Longitude of the first point.
        lat2: Latitude of the second point.
        lng2: Longitude of the second point.

    Returns:
        float: Distance between the two coordinates in meters.
    """
    earth_radius_meters = 6_371_000

    lat1_rad = math.radians(lat1)
    lng1_rad = math.radians(lng1)
    lat2_rad = math.radians(lat2)
    lng2_rad = math.radians(lng2)

    delta_lat = lat2_rad - lat1_rad
    delta_lng = lng2_rad - lng1_rad

    a = (
        math.sin(delta_lat / 2) ** 2
        + math.cos(lat1_rad) * math.cos(lat2_rad) * math.sin(delta_lng / 2) ** 2
    )
    c = 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))

    return earth_radius_meters * c


def is_valid_bounding_box(bounding_box: dict[str, Any]) -> bool:
    """
    Checks if a bounding box dictionary has all the required coordinate boundary keys.

    Args:
        bounding_box: Dictionary representing a bounding box.

    Returns:
        bool: True if min_lat, max_lat, min_lng, max_lng are present, False otherwise.
    """
    required_keys = {"min_lat", "max_lat", "min_lng", "max_lng"}
    return isinstance(bounding_box, dict) and required_keys.issubset(bounding_box)


def point_within_buffered_bounding_box(
    latitude: float,
    longitude: float,
    bounding_box: dict[str, Any],
    buffer_ratio: float,
) -> bool:
    """
    Determines if a given (latitude, longitude) coordinate falls within a bounding box,
    buffered by a specified buffer ratio (added as a percentage of the box's span).

    Args:
        latitude: Latitude coordinate to check.
        longitude: Longitude coordinate to check.
        bounding_box: Bounding box dictionary.
        buffer_ratio: Ratio by which to expand the boundaries.

    Returns:
        bool: True if coordinate is within buffered bounding box bounds, False otherwise.
    """
    min_lat = to_float(bounding_box.get("min_lat"))
    max_lat = to_float(bounding_box.get("max_lat"))
    min_lng = to_float(bounding_box.get("min_lng"))
    max_lng = to_float(bounding_box.get("max_lng"))

    if None in (min_lat, max_lat, min_lng, max_lng):
        return False

    lat_span = max_lat - min_lat
    lng_span = max_lng - min_lng

    lat_buffer = lat_span * buffer_ratio
    lng_buffer = lng_span * buffer_ratio

    return (
        min_lat - lat_buffer <= latitude <= max_lat + lat_buffer
        and min_lng - lng_buffer <= longitude <= max_lng + lng_buffer
    )


# =====================================================================
# SECTION 6: CORE HARD GATE FILTER IMPLEMENTATIONS
# =====================================================================

def run_status_gate(property_row: dict[str, Any]) -> GateResult:
    """
    Evaluates whether a property's availability status is valid.

    Args:
        property_row: Dictionary representing the property data.

    Returns:
        GateResult: Pass status if property status matches STATUS_AVAILABLE,
                    Fail status if property is not available,
                    Skip status if status value is missing.
    """
    status = normalize_text(property_row.get("status"))

    if status is None:
        return skip_result("status", "property status is missing")

    if status != STATUS_AVAILABLE:
        return fail_result("status", "property is not available", property_status=status)

    return pass_result("status", "property is available", property_status=status)


def run_size_gate(property_row: dict[str, Any], requirement_row: dict[str, Any]) -> GateResult:
    """
    Evaluates whether a property's size satisfies requirement size constraints.
    Checks min/max size with buffers, and checks targets with standard tolerance.

    Args:
        property_row: Dictionary representing the property data.
        requirement_row: Dictionary representing the requirement data.

    Returns:
        GateResult: Evaluation outcome containing details on sizes compared.
    """
    property_size = get_property_size_sqft(property_row)
    min_size = to_float(requirement_row.get("min_size_sqft"))
    max_size = to_float(requirement_row.get("max_size_sqft"))
    target_size = to_float(requirement_row.get("target_size_sqft"))

    if property_size is None:
        return skip_result("size", "property size is missing")

    if min_size is None and max_size is None and target_size is None:
        return skip_result("size", "requirement has no normalized size values")

    # Minimum size check with MIN_SIZE_BUFFER
    if min_size is not None and property_size < min_size * MIN_SIZE_BUFFER:
        return fail_result(
            "size",
            "property is materially smaller than the minimum size",
            property_size_sqft=property_size,
            requirement_min_sqft=min_size,
            minimum_pass_sqft=min_size * MIN_SIZE_BUFFER,
        )

    # Maximum size check with MAX_SIZE_BUFFER
    if max_size is not None and property_size > max_size * MAX_SIZE_BUFFER:
        return fail_result(
            "size",
            "property is materially larger than the maximum size",
            property_size_sqft=property_size,
            requirement_max_sqft=max_size,
            maximum_pass_sqft=max_size * MAX_SIZE_BUFFER,
        )

    # Target size check if min/max boundaries are not set
    if min_size is None and max_size is None and target_size is not None:
        distance_ratio = abs(property_size - target_size) / target_size
        if distance_ratio > TARGET_SIZE_TOLERANCE:
            return fail_result(
                "size",
                "property is too far from the target size",
                property_size_sqft=property_size,
                requirement_target_sqft=target_size,
                distance_ratio=round(distance_ratio, 4),
                max_distance_ratio=TARGET_SIZE_TOLERANCE,
            )

    return pass_result(
        "size",
        "property passed the size gate",
        property_size_sqft=property_size,
        requirement_min_sqft=min_size,
        requirement_max_sqft=max_size,
        requirement_target_sqft=target_size,
    )


def run_tenure_gate(property_row: dict[str, Any], requirement_row: dict[str, Any]) -> GateResult:
    """
    Evaluates whether a property's tenure (freehold/leasehold) matches requirement tenure constraints.

    Args:
        property_row: Dictionary representing the property data.
        requirement_row: Dictionary representing the requirement data.

    Returns:
        GateResult: Pass if matches tenure constraints, Fail if mismatched, Skip if undefined.
    """
    requirement_tenure = normalize_text(requirement_row.get("freehold_leasehold"))
    property_tenure = normalize_text(property_row.get("tenure"))
    transaction_type = normalize_text(property_row.get("transaction_type"))

    if requirement_tenure in (None, TENURE_BOTH, TENURE_NOT_SPECIFIED):
        return skip_result(
            "tenure",
            "requirement tenure is broad or not specified",
            requirement_tenure=requirement_tenure,
        )

    if property_tenure in UNKNOWN_TENURE_VALUES:
        return skip_result("tenure", "property tenure is unknown")

    # Freehold requirement matching
    if requirement_tenure == TENURE_FREEHOLD:
        if property_tenure == TENURE_LEASEHOLD or transaction_type == TRANSACTION_LEASE:
            return fail_result(
                "tenure",
                "requirement needs freehold but property is lease-based",
                property_tenure=property_tenure,
                property_transaction_type=transaction_type,
            )
        return pass_result("tenure", "property satisfies the freehold requirement")

    # Leasehold requirement matching
    if requirement_tenure == TENURE_LEASEHOLD:
        if property_tenure == TENURE_FREEHOLD:
            return fail_result(
                "tenure",
                "requirement needs leasehold but property is freehold",
                property_tenure=property_tenure,
            )
        return pass_result("tenure", "property satisfies the leasehold requirement")

    return skip_result(
        "tenure",
        "requirement tenure value is not recognized",
        requirement_tenure=requirement_tenure,
    )


def run_location_gate(property_row: dict[str, Any], requirement_row: dict[str, Any]) -> GateResult:
    """
    Evaluates whether the property's location satisfies requirement geographic targets.
    Supports radius distance checks and bounding-box containment checks.

    Args:
        property_row: Dictionary representing the property data.
        requirement_row: Dictionary representing the requirement data.

    Returns:
        GateResult: Pass if matches any geo target, Fail if missed all targets, Skip if no data.
    """
    property_coordinates = get_property_coordinates(property_row)
    if property_coordinates is None:
        return skip_result("location", "property coordinates are missing")

    usable_targets: list[dict[str, Any]] = []
    skipped_targets: list[str] = []

    # Filter location targets by location confidence threshold
    for target in get_requirement_location_targets(requirement_row):
        confidence = to_float(target.get("confidence")) or 0.0
        if confidence < MIN_LOCATION_CONFIDENCE:
            skipped_targets.append(target.get("query") or "unknown target")
            continue
        usable_targets.append(target)

    if not usable_targets:
        return skip_result(
            "location",
            "requirement has no usable geographic targets",
            skipped_targets=skipped_targets,
        )

    missed_targets: list[dict[str, Any]] = []

    # Check each geographic target
    for target in usable_targets:
        query = target.get("query") or target.get("display_name") or "unknown target"
        radius_meters = to_float(target.get("approx_radius_meters"))
        target_lat = to_float(target.get("latitude"))
        target_lng = to_float(target.get("longitude"))
        bounding_box = target.get("bounding_box") or {}

        # 1. Radius-based matching path
        if radius_meters is not None and target_lat is not None and target_lng is not None:
            distance_meters = haversine_distance_meters(
                property_coordinates[0],
                property_coordinates[1],
                target_lat,
                target_lng,
            )
            allowed_distance = radius_meters * RADIUS_BUFFER_MULTIPLIER

            if distance_meters <= allowed_distance:
                return pass_result(
                    "location",
                    "property matched a radius-based location target",
                    matched_target=query,
                    distance_meters=round(distance_meters, 2),
                    allowed_distance_meters=round(allowed_distance, 2),
                )

            missed_targets.append(
                {
                    "query": query,
                    "type": "radius",
                    "distance_meters": round(distance_meters, 2),
                    "allowed_distance_meters": round(allowed_distance, 2),
                }
            )
            continue

        # 2. Bounding-box matching path
        if is_valid_bounding_box(bounding_box):
            if point_within_buffered_bounding_box(
                latitude=property_coordinates[0],
                longitude=property_coordinates[1],
                bounding_box=bounding_box,
                buffer_ratio=BBOX_BUFFER_RATIO,
            ):
                return pass_result(
                    "location",
                    "property matched a bounding-box location target",
                    matched_target=query,
                    buffer_ratio=BBOX_BUFFER_RATIO,
                )

            missed_targets.append(
                {
                    "query": query,
                    "type": "bounding_box",
                    "buffer_ratio": BBOX_BUFFER_RATIO,
                }
            )
            continue

        skipped_targets.append(query)

    if missed_targets:
        return fail_result(
            "location",
            "property missed all usable geographic targets",
            missed_targets=missed_targets,
            skipped_targets=skipped_targets,
        )

    return skip_result(
        "location",
        "usable targets did not contain enough geometry for matching",
        skipped_targets=skipped_targets,
    )


# =====================================================================
# SECTION 7: HIGH-LEVEL EVALUATION PIPELINES & MATCHING APIS
# =====================================================================

def evaluate_hard_gates(
    property_row: dict[str, Any], requirement_row: dict[str, Any]
) -> HardGateEvaluation:
    """
    Evaluates all hard gates (status, size, tenure, location) for a given property and requirement.

    Args:
        property_row: Dictionary representing the property data.
        requirement_row: Dictionary representing the requirement data.

    Returns:
        HardGateEvaluation: A complete breakdown of evaluations for this pair.
    """
    gate_results = [
        run_status_gate(property_row),
        run_size_gate(property_row, requirement_row),
        run_tenure_gate(property_row, requirement_row),
        run_location_gate(property_row, requirement_row),
    ]

    rejected_by = [result.gate for result in gate_results if result.status == "fail"]

    return HardGateEvaluation(
        property_id=property_row.get("id"),
        listing_id=property_row.get("listing_id"),
        requirement_id=requirement_row.get("id"),
        operator=requirement_row.get("operator"),
        keep=not rejected_by,
        rejected_by=rejected_by,
        gates=gate_results,
    )


def find_candidate_properties_for_requirement(
    requirement_row: dict[str, Any], properties: list[dict[str, Any]]
) -> list[HardGateEvaluation]:
    """
    Filters and returns evaluations for properties that passed all hard gates for a given requirement.

    Args:
        requirement_row: Dictionary representing the requirement data.
        properties: List of properties to evaluate.

    Returns:
        list[HardGateEvaluation]: Evaluations that passed all gates.
    """
    evaluations: list[HardGateEvaluation] = []

    for property_row in properties:
        evaluation = evaluate_hard_gates(property_row, requirement_row)
        if evaluation.keep:
            evaluations.append(evaluation)

    return evaluations


def find_all_candidate_pairs(
    requirements: list[dict[str, Any]] | None = None,
    properties: list[dict[str, Any]] | None = None,
    ingestion_run_id: int = 1,
) -> list[HardGateEvaluation]:
    """
    Finds and returns evaluations for all requirement-property pairs that passed all hard gates.

    Args:
        requirements: List of requirements to evaluate. Defaults to all requirements in DB.
        properties: Properties to evaluate. Defaults to the properties
            observed in one ingestion run.
        ingestion_run_id: Ingestion run identifier used when fetching
            properties.

    Returns:
        list[HardGateEvaluation]: Evaluations for passing pairs.
    """
    if requirements is None:
        requirements = get_all_requirements()

    if properties is None:
        properties = get_properties_by_ingestion_run_id(ingestion_run_id)

    evaluations: list[HardGateEvaluation] = []

    for requirement_row in requirements:
        for property_row in properties:
            evaluation = evaluate_hard_gates(property_row, requirement_row)
            if evaluation.keep:
                evaluations.append(evaluation)

    return evaluations


def evaluate_all_pairs(
    requirements: list[dict[str, Any]] | None = None,
    properties: list[dict[str, Any]] | None = None,
    ingestion_run_id: int = 1,
) -> list[HardGateEvaluation]:
    """
    Evaluates all requirement-property pairs, returning evaluations regardless of whether they passed.

    Args:
        requirements: List of requirements to evaluate. Defaults to all requirements in DB.
        properties: Properties to evaluate. Defaults to the properties
            observed in one ingestion run.
        ingestion_run_id: Ingestion run identifier used when fetching
            properties.

    Returns:
        list[HardGateEvaluation]: Evaluations for all pairs.
    """
    if requirements is None:
        requirements = get_all_requirements()

    if properties is None:
        properties = get_properties_by_ingestion_run_id(ingestion_run_id)

    evaluations: list[HardGateEvaluation] = []

    for requirement_row in requirements:
        for property_row in properties:
            evaluations.append(evaluate_hard_gates(property_row, requirement_row))

    return evaluations


def get_hard_gate_eval_for_property_id(
    property_id: str, all_evals: list[HardGateEvaluation]
) -> HardGateEvaluation | None:
    """
    Get the hard gate evaluation for a specific property ID from a list of all evaluations.

    Args:
        property_id: Property ID UUID to search for.
        all_evals: List of HardGateEvaluations.

    Returns:
        HardGateEvaluation | None: The matching evaluation or None if not found.
    """
    for evaluation in all_evals:
        if evaluation.property_id == property_id:
            return evaluation
    return None


# =====================================================================
# SECTION 8: EVALUATION REPORTING & STATISTICS
# =====================================================================

def summarize_evaluations(evaluations: list[HardGateEvaluation]) -> dict[str, Any]:
    """
    Aggregates a list of evaluations into a summary report.
    Returns totals of kept/rejected pairs, gate statuses, and counts of failure reasons.

    Args:
        evaluations: A list of HardGateEvaluations to summarize.

    Returns:
        dict[str, Any]: Consolidated summary containing statistical counts.
    """
    gate_status_counts: dict[str, Counter] = defaultdict(Counter)
    rejected_by_counts = Counter()
    kept_count = 0
    rejected_count = 0

    for evaluation in evaluations:
        if evaluation.keep:
            kept_count += 1
        else:
            rejected_count += 1

        for gate in evaluation.gates:
            gate_status_counts[gate.gate][gate.status] += 1

        for gate_name in evaluation.rejected_by:
            rejected_by_counts[gate_name] += 1

    return {
        "total_pairs": len(evaluations),
        "kept_pairs": kept_count,
        "rejected_pairs": rejected_count,
        "gate_status_counts": {
            gate_name: dict(counts) for gate_name, counts in gate_status_counts.items()
        },
        "rejected_by_counts": dict(rejected_by_counts),
    }


# =====================================================================
# SECTION 9: COMMAND LINE EXECUTION BLOCK
# =====================================================================

if __name__ == "__main__":
    # Evaluate all requirement-property pairs from the database
    evaluations = evaluate_all_pairs()
    summary = summarize_evaluations(evaluations)

    # Save detailed evaluations to output file
    with open("output.json", "w", encoding="utf-8") as file:
        json.dump([e.to_dict() for e in evaluations], file, indent=4, ensure_ascii=False)

    # Print summary report
    print(json.dumps(summary, indent=4, ensure_ascii=False))
