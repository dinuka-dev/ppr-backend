"""Deterministic matching-configuration derivation for property-first runs."""

from __future__ import annotations

from typing import Any

from approved_matching_configuration import (
    APPROVED_MATCHING_CONFIGURATION_VERSION,
    ApprovedMatchingConfiguration,
    parse_approved_matching_configuration,
)
from matching_criteria import ALL_CRITERIA
from normalization.matching_configuration import MatchingConfiguration


PROPERTY_FIRST_CRITERION_WEIGHT = 100


def derive_equal_weight_configuration(
    suggestion: Any,
) -> ApprovedMatchingConfiguration:
    """Build a validated property-first snapshot from one stored suggestion.

    The stored suggestion is validated before any values are copied. The result
    uses canonical criterion order, preserves the requirement-specific
    qualification decisions, and replaces only the ranking weights.
    """

    validated_suggestion = MatchingConfiguration.model_validate(suggestion)
    suggestion_by_criterion = {
        entry.criterion: entry for entry in validated_suggestion.criteria
    }

    derived_criteria = []
    for criterion in ALL_CRITERIA:
        suggested_criterion = suggestion_by_criterion[criterion]
        derived_criteria.append(
            {
                "criterion": criterion,
                "weight": PROPERTY_FIRST_CRITERION_WEIGHT,
                "mandatory": suggested_criterion.mandatory,
                "mandatory_threshold": (
                    suggested_criterion.mandatory_threshold
                ),
            }
        )

    return parse_approved_matching_configuration(
        {
            "version": APPROVED_MATCHING_CONFIGURATION_VERSION,
            "criteria": derived_criteria,
        }
    )
