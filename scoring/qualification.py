from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from approved_matching_configuration import ApprovedMatchingConfiguration
from matching_criteria import CRITERION_SCORE_FIELDS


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
    approved_configuration: ApprovedMatchingConfiguration,
) -> list[str]:
    """Return every approved mandatory criterion that the score row fails."""

    failed_criteria = []
    for criterion_configuration in approved_configuration.criteria:
        if not criterion_configuration.mandatory:
            continue

        criterion = criterion_configuration.criterion
        field_name = CRITERION_SCORE_FIELDS[criterion]
        threshold = criterion_configuration.mandatory_threshold
        if threshold is None:
            raise ValueError(
                f"Mandatory criterion {criterion} is missing its threshold."
            )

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
    approved_configuration: ApprovedMatchingConfiguration,
) -> MatchQualification:
    """Apply qualification precedence and the approved mandatory decisions."""

    if not score_row.get("hard_gate_passed"):
        return MatchQualification(MatchResultStatus.HARD_GATE_REJECTED, [])

    if not score_row.get("success"):
        return MatchQualification(MatchResultStatus.AI_SCORING_FAILED, [])

    failed_mandatory_criteria = get_failed_mandatory_criteria(
        score_row,
        approved_configuration,
    )
    return MatchQualification(
        result_status=(
            MatchResultStatus.MANDATORY_CRITERIA_REJECTED
            if failed_mandatory_criteria
            else MatchResultStatus.QUALIFIED
        ),
        failed_mandatory_criteria=failed_mandatory_criteria,
    )
