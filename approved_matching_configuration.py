"""Versioned task-owned matching configuration validation."""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping
from typing import Any, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from matching_criteria import ALL_CRITERIA, CRITERION_SCORE_FIELDS, CriterionName


APPROVED_MATCHING_CONFIGURATION_VERSION = 1


class ApprovedMatchingCriterion(BaseModel):
    """One criterion decision in an approved task snapshot."""

    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)

    criterion: CriterionName
    weight: int = Field(ge=0, le=100)
    mandatory: bool
    mandatory_threshold: float | None

    @field_validator("weight", mode="before")
    @classmethod
    def require_integer_weight(cls, weight: Any) -> Any:
        """Reject booleans, floats, and strings before range validation."""

        if type(weight) is not int:
            raise ValueError("weight must be an integer from 0 through 100")
        return weight

    @field_validator("mandatory_threshold", mode="before")
    @classmethod
    def require_numeric_threshold(cls, threshold: Any) -> Any:
        """Accept real numeric thresholds while rejecting booleans and strings."""

        if threshold is None:
            return None
        if type(threshold) not in (int, float):
            raise ValueError("mandatory_threshold must be a number or null")
        return float(threshold)

    @model_validator(mode="after")
    def validate_mandatory_threshold(self) -> Self:
        """Require a bounded threshold exactly when the criterion is mandatory."""

        if not self.mandatory:
            if self.mandatory_threshold is not None:
                raise ValueError(
                    "mandatory_threshold must be null when mandatory is false"
                )
            return self

        if self.mandatory_threshold is None:
            raise ValueError(
                "mandatory_threshold is required when mandatory is true"
            )
        if not 1.0 <= self.mandatory_threshold <= 10.0:
            raise ValueError(
                "mandatory_threshold must be from 1.0 through 10.0"
            )
        return self


class ApprovedMatchingConfiguration(BaseModel):
    """Version 1 task snapshot containing every canonical criterion once."""

    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)

    version: Literal[1]
    criteria: list[ApprovedMatchingCriterion]

    @field_validator("version", mode="before")
    @classmethod
    def require_version_one_integer(cls, version: Any) -> Any:
        """Reject values such as True or 1.0 that compare equal to integer 1."""

        if (
            type(version) is not int
            or version != APPROVED_MATCHING_CONFIGURATION_VERSION
        ):
            raise ValueError("version must be the integer 1")
        return version

    @field_validator("criteria", mode="before")
    @classmethod
    def validate_criterion_coverage(cls, criteria: Any) -> Any:
        """Reject missing, duplicate, unknown, and malformed entries clearly."""

        if not isinstance(criteria, list):
            raise ValueError("criteria must be a list of fourteen entries")

        criterion_names: list[str] = []
        entries_without_criteria: list[int] = []

        for position, entry in enumerate(criteria, start=1):
            if isinstance(entry, ApprovedMatchingCriterion):
                criterion_names.append(entry.criterion)
                continue
            if not isinstance(entry, Mapping):
                raise ValueError(f"criterion entry {position} must be an object")

            criterion = entry.get("criterion")
            if not isinstance(criterion, str):
                entries_without_criteria.append(position)
                continue
            criterion_names.append(criterion)

        expected_criteria = set(ALL_CRITERIA)
        criterion_counts = Counter(criterion_names)
        duplicate_criteria = sorted(
            criterion
            for criterion, count in criterion_counts.items()
            if count > 1
        )
        unknown_criteria = sorted(set(criterion_names) - expected_criteria)
        missing_criteria = sorted(expected_criteria - set(criterion_names))
        problems: list[str] = []

        if len(criteria) != len(ALL_CRITERIA):
            problems.append(
                f"received {len(criteria)} entries; expected {len(ALL_CRITERIA)}"
            )
        if entries_without_criteria:
            problems.append(
                "entries without a criterion: "
                + ", ".join(str(position) for position in entries_without_criteria)
            )
        if duplicate_criteria:
            problems.append(
                "duplicate criteria: " + ", ".join(duplicate_criteria)
            )
        if unknown_criteria:
            problems.append("unknown criteria: " + ", ".join(unknown_criteria))
        if missing_criteria:
            problems.append("missing criteria: " + ", ".join(missing_criteria))

        if problems:
            raise ValueError(
                "invalid approved criterion coverage; " + "; ".join(problems)
            )

        return criteria

    @model_validator(mode="after")
    def require_at_least_one_weight(self) -> Self:
        """Reject the undefined all-zero ranking configuration."""

        if not any(criterion.weight > 0 for criterion in self.criteria):
            raise ValueError(
                "at least one criterion weight must be greater than zero"
            )
        return self


def parse_approved_matching_configuration(
    value: Any,
) -> ApprovedMatchingConfiguration:
    """Validate one untrusted persisted or API configuration value."""

    return ApprovedMatchingConfiguration.model_validate(value)


def get_score_field_weights(
    configuration: ApprovedMatchingConfiguration,
) -> dict[str, int]:
    """Map one validated snapshot to the score columns used for ranking."""

    weights: dict[str, int] = {}
    for criterion in configuration.criteria:
        score_field = CRITERION_SCORE_FIELDS[criterion.criterion]
        weights[score_field] = criterion.weight
    return weights
