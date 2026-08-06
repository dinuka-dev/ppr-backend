"""Validation and deterministic merging for requirement matching configuration."""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping
from typing import Any, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from matching_criteria import ALL_CRITERIA, UNIVERSAL_CRITERIA, CriterionName


OperatorSpecificCriterionName = Literal[
    "outside_space",
    "site_footprint",
    "parking",
    "building_type",
    "use_class",
    "planning_restrictions",
    "current_use",
    "occupational_status",
    "conversion_complexity",
]

CriterionWeight = Literal[25, 50, 75, 100]
CriterionSource = Literal["universal_mandatory", "ai_suggestion"]

# Universal criteria differ in how far the available evidence can settle them,
# so they do not share one bar. Locality, transport, and property size are
# verifiable: a tool result or a number decides them. Micro-location and demand
# are judgement calls that no tool fully answers, so a lower bar keeps
# "could not be verified" from being scored as "unsuitable".
UNIVERSAL_MANDATORY_THRESHOLDS: dict[CriterionName, float] = {
    "locality": 8.0,
    "micro_location": 7.0,
    "transport": 8.0,
    "demand": 7.0,
    "property_size": 8.0,
}
AI_SUGGESTED_MANDATORY_THRESHOLD = 7.0

# A stored configuration is a historical record of what was agreed for one
# requirement, so it is validated for structural soundness rather than against
# the current defaults. Pinning an exact value here would mean that changing a
# default silently invalidates every configuration saved before the change.
MIN_MANDATORY_THRESHOLD = 1.0
MAX_MANDATORY_THRESHOLD = 10.0

MAX_REASON_LENGTH = 160
UNIVERSAL_WEIGHT_REASON = (
    "Universal mandatory criteria always have maximum ranking influence."
)

OPERATOR_SPECIFIC_CRITERIA: tuple[OperatorSpecificCriterionName, ...] = (
    "outside_space",
    "site_footprint",
    "parking",
    "building_type",
    "use_class",
    "planning_restrictions",
    "current_use",
    "occupational_status",
    "conversion_complexity",
)

UNIVERSAL_MANDATORY_REASONS: dict[CriterionName, str] = {
    "locality": "Every property must suit the requirement's target locality.",
    "micro_location": (
        "Every property must suit the requirement's immediate local setting."
    ),
    "transport": "Every property must meet the requirement's transport needs.",
    "demand": "Every property must show suitable operator demand.",
    "property_size": "Every property must meet the requirement's size needs.",
}


def clean_reason(reason: str, field_name: str) -> str:
    """Return a trimmed reason or raise a clear error for blank text."""

    cleaned_reason = reason.strip()
    if not cleaned_reason:
        raise ValueError(f"{field_name} must contain non-whitespace text")
    return cleaned_reason


def require_integer_weight(weight: Any) -> Any:
    """Reject booleans, floats, and strings before allowed weights are checked."""

    if type(weight) is not int:
        raise ValueError("weight must be an integer: 25, 50, 75, or 100")
    return weight


class OperatorCriterionSuggestion(BaseModel):
    """One AI-managed suggestion for an operator-specific criterion."""

    model_config = ConfigDict(extra="forbid", strict=True)

    criterion: OperatorSpecificCriterionName = Field(
        description="Canonical name of the operator-specific matching criterion.",
    )
    weight: CriterionWeight = Field(
        description="Ranking influence: 25, 50, 75, or 100.",
    )
    weight_reason: str = Field(
        min_length=1,
        max_length=MAX_REASON_LENGTH,
        description="Short reason for the selected ranking weight.",
    )
    mandatory: bool = Field(
        description="Whether the criterion is required for suitability.",
    )
    mandatory_reason: str | None = Field(
        default=None,
        min_length=1,
        max_length=MAX_REASON_LENGTH,
        description=(
            "Short reason when mandatory is true; otherwise this must be omitted."
        ),
    )

    @field_validator("weight", mode="before")
    @classmethod
    def validate_weight_type(cls, weight: Any) -> Any:
        """Require an integer before Pydantic checks the four allowed values."""

        return require_integer_weight(weight)

    @field_validator("weight_reason")
    @classmethod
    def validate_weight_reason(cls, reason: str) -> str:
        """Trim the required weight reason and reject blank text."""

        return clean_reason(reason, "weight_reason")

    @field_validator("mandatory_reason")
    @classmethod
    def validate_mandatory_reason(cls, reason: str | None) -> str | None:
        """Trim a supplied mandatory reason and reject blank text."""

        if reason is None:
            return None
        return clean_reason(reason, "mandatory_reason")

    @model_validator(mode="after")
    def validate_mandatory_reason_consistency(self) -> Self:
        """Require a reason exactly when the criterion is mandatory."""

        if self.mandatory and self.mandatory_reason is None:
            raise ValueError(
                "mandatory_reason is required when mandatory is true"
            )

        if not self.mandatory and self.mandatory_reason is not None:
            raise ValueError(
                "mandatory_reason must be omitted when mandatory is false"
            )

        return self


class MatchingConfigurationSuggestions(BaseModel):
    """The complete set of nine AI-managed criterion suggestions."""

    model_config = ConfigDict(extra="forbid", strict=True)

    criteria: list[OperatorCriterionSuggestion] = Field(
        description=(
            "Exactly one suggestion for each operator-specific matching criterion."
        ),
    )

    @field_validator("criteria", mode="before")
    @classmethod
    def validate_criterion_coverage(cls, suggestions: Any) -> Any:
        """Reject missing, duplicate, unknown, or malformed criterion entries."""

        if not isinstance(suggestions, list):
            raise ValueError("criteria must be a list of nine suggestions")

        criterion_names: list[str] = []
        entries_without_criteria: list[int] = []

        for position, suggestion in enumerate(suggestions, start=1):
            if isinstance(suggestion, OperatorCriterionSuggestion):
                criterion_names.append(suggestion.criterion)
                continue

            if not isinstance(suggestion, Mapping):
                raise ValueError(
                    f"criterion entry {position} must be an object"
                )

            criterion = suggestion.get("criterion")
            if not isinstance(criterion, str):
                entries_without_criteria.append(position)
                continue

            criterion_names.append(criterion)

        expected_criteria = set(OPERATOR_SPECIFIC_CRITERIA)
        criterion_counts = Counter(criterion_names)
        duplicate_criteria = sorted(
            criterion
            for criterion, count in criterion_counts.items()
            if count > 1
        )
        unknown_criteria = sorted(set(criterion_names) - expected_criteria)
        missing_criteria = sorted(expected_criteria - set(criterion_names))

        validation_problems: list[str] = []
        if len(suggestions) != len(OPERATOR_SPECIFIC_CRITERIA):
            validation_problems.append(
                f"received {len(suggestions)} entries; expected 9"
            )
        if entries_without_criteria:
            validation_problems.append(
                "entries without a criterion: "
                + ", ".join(str(position) for position in entries_without_criteria)
            )
        if duplicate_criteria:
            validation_problems.append(
                "duplicate criteria: " + ", ".join(duplicate_criteria)
            )
        if unknown_criteria:
            validation_problems.append(
                "unknown criteria: " + ", ".join(unknown_criteria)
            )
        if missing_criteria:
            validation_problems.append(
                "missing criteria: " + ", ".join(missing_criteria)
            )

        if validation_problems:
            raise ValueError(
                "invalid AI-managed criterion coverage; "
                + "; ".join(validation_problems)
            )

        return suggestions


class MatchingCriterionConfiguration(BaseModel):
    """One complete criterion entry used by the matching workflow."""

    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)

    criterion: CriterionName
    weight: CriterionWeight
    weight_reason: str = Field(min_length=1, max_length=MAX_REASON_LENGTH)
    mandatory: bool
    mandatory_reason: str | None = Field(
        default=None,
        min_length=1,
        max_length=MAX_REASON_LENGTH,
    )
    mandatory_threshold: float | None
    source: CriterionSource

    @field_validator("weight", mode="before")
    @classmethod
    def validate_weight_type(cls, weight: Any) -> Any:
        """Require an integer before Pydantic checks the four allowed values."""

        return require_integer_weight(weight)

    @field_validator("weight_reason")
    @classmethod
    def validate_weight_reason(cls, reason: str) -> str:
        """Trim the complete entry's weight reason and reject blank text."""

        return clean_reason(reason, "weight_reason")

    @field_validator("mandatory_reason")
    @classmethod
    def validate_mandatory_reason(cls, reason: str | None) -> str | None:
        """Trim the complete entry's optional mandatory reason."""

        if reason is None:
            return None
        return clean_reason(reason, "mandatory_reason")

    @model_validator(mode="after")
    def validate_complete_entry(self) -> Self:
        """Keep source, criterion, and mandatory fields mutually consistent.

        This checks that an entry is structurally sound and safe to use, not
        that it repeats the current defaults. Defaults belong to the moment a
        configuration is built, so a configuration saved under an earlier
        default stays valid.
        """

        if self.source == "universal_mandatory":
            if self.criterion not in UNIVERSAL_CRITERIA:
                raise ValueError(
                    "universal_mandatory source is only valid for universal criteria"
                )
            if not self.mandatory:
                raise ValueError("universal criteria must be mandatory")
            if self.mandatory_reason is None:
                raise ValueError("universal criteria must carry a mandatory reason")
        else:
            if self.criterion not in OPERATOR_SPECIFIC_CRITERIA:
                raise ValueError(
                    "ai_suggestion source is only valid for operator-specific criteria"
                )
            if self.mandatory and self.mandatory_reason is None:
                raise ValueError(
                    "mandatory_reason is required when mandatory is true"
                )
            if not self.mandatory and self.mandatory_reason is not None:
                raise ValueError(
                    "mandatory_reason must be omitted when mandatory is false"
                )

        if not self.mandatory:
            if self.mandatory_threshold is not None:
                raise ValueError(
                    "mandatory_threshold must be omitted when mandatory is false"
                )
            return self

        if self.mandatory_threshold is None:
            raise ValueError(
                "mandatory_threshold is required when mandatory is true"
            )
        if not (
            MIN_MANDATORY_THRESHOLD
            <= self.mandatory_threshold
            <= MAX_MANDATORY_THRESHOLD
        ):
            raise ValueError(
                "mandatory_threshold must be from "
                f"{MIN_MANDATORY_THRESHOLD} through {MAX_MANDATORY_THRESHOLD}"
            )

        return self


class MatchingConfiguration(BaseModel):
    """A complete configuration containing each of the fourteen criteria once."""

    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)

    criteria: list[MatchingCriterionConfiguration]

    @model_validator(mode="after")
    def validate_complete_criterion_coverage(self) -> Self:
        """Reject incomplete, duplicate, or unknown complete configurations."""

        criterion_names = [entry.criterion for entry in self.criteria]
        criterion_counts = Counter(criterion_names)
        duplicate_criteria = sorted(
            criterion
            for criterion, count in criterion_counts.items()
            if count > 1
        )
        missing_criteria = sorted(set(ALL_CRITERIA) - set(criterion_names))

        if (
            len(self.criteria) != len(ALL_CRITERIA)
            or duplicate_criteria
            or missing_criteria
        ):
            validation_problems = [
                f"received {len(self.criteria)} entries; expected 14"
            ]
            if duplicate_criteria:
                validation_problems.append(
                    "duplicate criteria: " + ", ".join(duplicate_criteria)
                )
            if missing_criteria:
                validation_problems.append(
                    "missing criteria: " + ", ".join(missing_criteria)
                )
            raise ValueError(
                "invalid complete criterion coverage; "
                + "; ".join(validation_problems)
            )

        return self


def build_universal_criterion_configurations(
) -> list[MatchingCriterionConfiguration]:
    """Build the five deterministic Python-owned universal entries."""

    universal_entries: list[MatchingCriterionConfiguration] = []

    for criterion in UNIVERSAL_CRITERIA:
        universal_entries.append(
            MatchingCriterionConfiguration(
                criterion=criterion,
                weight=100,
                weight_reason=UNIVERSAL_WEIGHT_REASON,
                mandatory=True,
                mandatory_reason=UNIVERSAL_MANDATORY_REASONS[criterion],
                mandatory_threshold=UNIVERSAL_MANDATORY_THRESHOLDS[criterion],
                source="universal_mandatory",
            )
        )

    return universal_entries


def build_operator_criterion_configuration(
    suggestion: OperatorCriterionSuggestion,
) -> MatchingCriterionConfiguration:
    """Turn one validated AI suggestion into one complete criterion entry."""

    mandatory_threshold = (
        AI_SUGGESTED_MANDATORY_THRESHOLD if suggestion.mandatory else None
    )

    return MatchingCriterionConfiguration(
        criterion=suggestion.criterion,
        weight=suggestion.weight,
        weight_reason=suggestion.weight_reason,
        mandatory=suggestion.mandatory,
        mandatory_reason=suggestion.mandatory_reason,
        mandatory_threshold=mandatory_threshold,
        source="ai_suggestion",
    )


def merge_matching_configuration(
    suggestions: MatchingConfigurationSuggestions | dict[str, Any],
) -> MatchingConfiguration:
    """Validate nine AI suggestions and merge them with five universal entries."""

    validated_suggestions = MatchingConfigurationSuggestions.model_validate(
        suggestions
    )
    suggestions_by_criterion = {
        suggestion.criterion: suggestion
        for suggestion in validated_suggestions.criteria
    }
    complete_criteria = build_universal_criterion_configurations()

    for criterion in OPERATOR_SPECIFIC_CRITERIA:
        suggestion = suggestions_by_criterion[criterion]
        complete_entry = build_operator_criterion_configuration(suggestion)
        complete_criteria.append(complete_entry)

    return MatchingConfiguration(criteria=complete_criteria)
