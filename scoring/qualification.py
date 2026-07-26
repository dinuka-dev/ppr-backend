from dataclasses import dataclass
from enum import StrEnum
from typing import Any


MANDATORY_MATCH_THRESHOLD = 8.0

MANDATORY_MATCH_SCORE_FIELDS = {
    "locality": "locality_fit_score",
    "micro_location": "micro_location_fit_score",
    "transport_links": "transport_proximity_fit_score",
    "demand": "demand_signal_fit_score",
    "size": "property_size_fit_score",
}


class MatchResultStatus(StrEnum):
    QUALIFIED = "qualified"
    HARD_GATE_REJECTED = "hard_gate_rejected"
    MANDATORY_CRITERIA_REJECTED = "mandatory_criteria_rejected"
    AI_SCORING_FAILED = "ai_scoring_failed"


@dataclass(frozen=True)
class MatchQualification:
    result_status: MatchResultStatus
    failed_mandatory_criteria: list[str]

    @property
    def qualified(self) -> bool:
        return self.result_status is MatchResultStatus.QUALIFIED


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
    if not score_row.get("hard_gate_passed"):
        return MatchQualification(MatchResultStatus.HARD_GATE_REJECTED, [])

    if not score_row.get("success"):
        return MatchQualification(MatchResultStatus.AI_SCORING_FAILED, [])

    failed_mandatory_criteria = get_failed_mandatory_criteria(score_row, threshold)
    return MatchQualification(
        result_status=(
            MatchResultStatus.MANDATORY_CRITERIA_REJECTED
            if failed_mandatory_criteria
            else MatchResultStatus.QUALIFIED
        ),
        failed_mandatory_criteria=failed_mandatory_criteria,
    )
