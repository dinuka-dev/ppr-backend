"""Structured output schemas for grouped property-matching assessments.

These schemas are designed for PydanticAI `output_type=...` usage where one
agent run returns all criterion scores for a scoring group instead of running
one agent per criterion.

Example:

```python
from pydantic_ai import Agent

from output_schemas import BuildingAndSpaceScores

agent = Agent(
    "openrouter:anthropic/claude-sonnet-4-5",
    output_type=BuildingAndSpaceScores,
)
```
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


class CriterionAssessment(BaseModel):
    """Shared score structure for a single criterion."""

    model_config = ConfigDict(extra="forbid")

    criterion: str = Field(
        description="Exact criterion name for this assessment.",
    )
    score: float = Field(
        ge=0,
        le=10,
        description="Criterion score from 0 to 10.",
    )
    confidence: float = Field(
        ge=0,
        le=1,
        description="Confidence in the score from 0 to 1.",
    )
    reason: list[str] = Field(
        min_length=1,
        max_length=5,
        description=(
            "Concise reasons for the score. Use short factual statements, not "
            "paragraphs."
        ),
    )
    evidence: list[str] = Field(
        min_length=1,
        max_length=6,
        description=(
            "Concise supporting evidence used for scoring. Use only concrete "
            "facts or observations."
        ),
    )
    unknowns: list[str] = Field(
        default_factory=list,
        max_length=6,
        description=(
            "Concise missing facts, ambiguities, or unresolved questions. Use "
            "an empty list when nothing important is unknown."
        ),
    )

    @field_validator("reason", "evidence", "unknowns")
    @classmethod
    def dedupe_and_drop_empty(cls, value: list[str]) -> list[str]:
        """Remove duplicates while preserving order."""

        cleaned: list[str] = []
        seen: set[str] = set()
        for item in value:
            normalized = item.strip()
            if not normalized or normalized in seen:
                continue
            seen.add(normalized)
            cleaned.append(normalized)
        return cleaned


class PropertySizeFitAssessment(CriterionAssessment):
    """Assessment for `property_size_fit`."""

    criterion: Literal["property_size_fit"] = "property_size_fit"


class OutsideSpaceFitAssessment(CriterionAssessment):
    """Assessment for `outside_space_fit`."""

    criterion: Literal["outside_space_fit"] = "outside_space_fit"


class SiteFootprintFitAssessment(CriterionAssessment):
    """Assessment for `site_footprint_fit`."""

    criterion: Literal["site_footprint_fit"] = "site_footprint_fit"


class ParkingSpaceFitAssessment(CriterionAssessment):
    """Assessment for `parking_space_fit`."""

    criterion: Literal["parking_space_fit"] = "parking_space_fit"


class BuildingTypeFitAssessment(CriterionAssessment):
    """Assessment for `building_type_fit`."""

    criterion: Literal["building_type_fit"] = "building_type_fit"


class LocalityFitAssessment(CriterionAssessment):
    """Assessment for `locality_fit`."""

    criterion: Literal["locality_fit"] = "locality_fit"


class MicroLocationFitAssessment(CriterionAssessment):
    """Assessment for `micro_location_fit`."""

    criterion: Literal["micro_location_fit"] = "micro_location_fit"


class TransportProximityFitAssessment(CriterionAssessment):
    """Assessment for `transport_proximity_fit`."""

    criterion: Literal["transport_proximity_fit"] = "transport_proximity_fit"


class UseClassFitAssessment(CriterionAssessment):
    """Assessment for `use_class_fit`."""

    criterion: Literal["use_class_fit"] = "use_class_fit"


class PlanningRestrictionFitAssessment(CriterionAssessment):
    """Assessment for `planning_restriction_fit`."""

    criterion: Literal["planning_restriction_fit"] = "planning_restriction_fit"


class CurrentUseFitAssessment(CriterionAssessment):
    """Assessment for `current_use_fit`."""

    criterion: Literal["current_use_fit"] = "current_use_fit"


class OccupationalStatusFitAssessment(CriterionAssessment):
    """Assessment for `occupational_status_fit`."""

    criterion: Literal["occupational_status_fit"] = "occupational_status_fit"


class DemandSignalFitAssessment(CriterionAssessment):
    """Assessment for `demand_signal_fit`."""

    criterion: Literal["demand_signal_fit"] = "demand_signal_fit"


class ConversionComplexityFitAssessment(CriterionAssessment):
    """Assessment for `conversion_complexity_fit`."""

    criterion: Literal["conversion_complexity_fit"] = "conversion_complexity_fit"


class BuildingAndSpaceScores(BaseModel):
    """Output schema for the Building & Space criteria group."""

    model_config = ConfigDict(extra="forbid")

    property_size_fit: PropertySizeFitAssessment = Field(
        description="Assessment for how well the property size fits the requirement.",
    )
    outside_space_fit: OutsideSpaceFitAssessment = Field(
        description="Assessment for how well the outside-space offer fits the requirement.",
    )
    site_footprint_fit: SiteFootprintFitAssessment = Field(
        description="Assessment for how well the site footprint fits the requirement.",
    )
    parking_space_fit: ParkingSpaceFitAssessment = Field(
        description="Assessment for how well the parking provision fits the requirement.",
    )
    building_type_fit: BuildingTypeFitAssessment = Field(
        description="Assessment for how well the building form/type fits the requirement.",
    )


class LocationScores(BaseModel):
    """Output schema for the Location criteria group."""

    model_config = ConfigDict(extra="forbid")

    locality_fit: LocalityFitAssessment = Field(
        description="Assessment for town/city/locality fit beyond the hard location gate.",
    )
    micro_location_fit: MicroLocationFitAssessment = Field(
        description="Assessment for local contextual attractiveness and commercial setting.",
    )
    transport_proximity_fit: TransportProximityFitAssessment = Field(
        description="Assessment for how well transport accessibility matches the requirement.",
    )
    demand_signal_fit: DemandSignalFitAssessment = Field(
        description="Assessment for whether the area/context suggests operator demand.",
    )


class PlanningAndLegalScores(BaseModel):
    """Output schema for the Planning & Legal criteria group."""

    model_config = ConfigDict(extra="forbid")

    use_class_fit: UseClassFitAssessment = Field(
        description="Assessment for fit against the target or acceptable use classes.",
    )
    planning_restriction_fit: PlanningRestrictionFitAssessment = Field(
        description="Assessment for fit against planning restrictions or constraints.",
    )
    current_use_fit: CurrentUseFitAssessment = Field(
        description="Assessment for fit between the current use and the intended operator use.",
    )


class OtherScores(BaseModel):
    """Output schema for the remaining operational/context criteria group."""

    model_config = ConfigDict(extra="forbid")

    occupational_status_fit: OccupationalStatusFitAssessment = Field(
        description="Assessment for occupancy/vacancy and lease-status suitability.",
    )
    conversion_complexity_fit: ConversionComplexityFitAssessment = Field(
        description="Assessment for likely complexity of conversion or repositioning.",
    )


OUTPUT_SCHEMAS = {
    "building_and_space": BuildingAndSpaceScores,
    "location": LocationScores,
    "planning_and_legal": PlanningAndLegalScores,
    "others": OtherScores,
}
