from dataclasses import dataclass
from typing import Any


MANDATORY_MATCH_THRESHOLD = 8.0

MANDATORY_MATCH_SCORE_FIELDS = {
    "locality": "locality_fit_score",
    "micro_location": "micro_location_fit_score",
    "transport_links": "transport_proximity_fit_score",
    "demand": "demand_signal_fit_score",
    "size": "property_size_fit_score",
}


@dataclass(frozen=True)
class MatchQualification:
    qualified: bool
    failed_mandatory_criteria: list[str]


def get_failed_mandatory_criteria(
    score_row: dict[str, Any],
    threshold: float = MANDATORY_MATCH_THRESHOLD,
) -> list[str]:
    failed_criteria = []

    for criterion, field_name in MANDATORY_MATCH_SCORE_FIELDS.items():
        score = score_row.get(field_name)
        try:
            fails_threshold = score is None or float(score) < threshold
        except (TypeError, ValueError):
            fails_threshold = True

        if fails_threshold:
            failed_criteria.append(criterion)

    return failed_criteria


def evaluate_match_qualification(
    score_row: dict[str, Any],
    threshold: float = MANDATORY_MATCH_THRESHOLD,
) -> MatchQualification:
    if not score_row.get("success"):
        return MatchQualification(False, [])

    if not score_row.get("hard_gate_passed"):
        return MatchQualification(False, [])

    failed_mandatory_criteria = get_failed_mandatory_criteria(score_row, threshold)
    return MatchQualification(
        qualified=len(failed_mandatory_criteria) == 0,
        failed_mandatory_criteria=failed_mandatory_criteria,
    )
