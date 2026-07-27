"""Canonical vocabulary for the fourteen property-matching criteria."""

from typing import Literal


CriterionName = Literal[
    "locality",
    "micro_location",
    "transport",
    "demand",
    "property_size",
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

ALL_CRITERIA: tuple[CriterionName, ...] = (
    "locality",
    "micro_location",
    "transport",
    "demand",
    "property_size",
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

UNIVERSAL_CRITERIA: tuple[CriterionName, ...] = ALL_CRITERIA[:5]

# The one backend boundary between configuration names and persisted scores.
CRITERION_SCORE_FIELDS: dict[CriterionName, str] = {
    "locality": "locality_fit_score",
    "micro_location": "micro_location_fit_score",
    "transport": "transport_proximity_fit_score",
    "demand": "demand_signal_fit_score",
    "property_size": "property_size_fit_score",
    "outside_space": "outside_space_fit_score",
    "site_footprint": "site_footprint_fit_score",
    "parking": "parking_space_fit_score",
    "building_type": "building_type_fit_score",
    "use_class": "use_class_fit_score",
    "planning_restrictions": "planning_restriction_fit_score",
    "current_use": "current_use_fit_score",
    "occupational_status": "occupational_status_fit_score",
    "conversion_complexity": "conversion_complexity_fit_score",
}
