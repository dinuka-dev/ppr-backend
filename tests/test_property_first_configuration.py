import unittest
from copy import deepcopy

from pydantic import ValidationError

from approved_matching_configuration import (
    APPROVED_MATCHING_CONFIGURATION_VERSION,
    ApprovedMatchingConfiguration,
)
from matching_criteria import ALL_CRITERIA
from normalization.matching_configuration import (
    OPERATOR_SPECIFIC_CRITERIA,
    merge_matching_configuration,
)
from property_first.configuration import (
    PROPERTY_FIRST_CRITERION_WEIGHT,
    derive_equal_weight_configuration,
)


def valid_suggested_configuration() -> dict:
    suggestions = []

    for position, criterion in enumerate(OPERATOR_SPECIFIC_CRITERIA):
        mandatory = criterion in {"outside_space", "parking"}
        suggestions.append(
            {
                "criterion": criterion,
                "weight": (25, 50, 75, 100)[position % 4],
                "weight_reason": f"{criterion} has requirement-specific influence.",
                "mandatory": mandatory,
                "mandatory_reason": (
                    f"{criterion} is required." if mandatory else None
                ),
            }
        )

    return merge_matching_configuration(
        {"criteria": suggestions}
    ).model_dump(mode="json")


class PropertyFirstConfigurationTests(unittest.TestCase):
    def test_derives_a_valid_versioned_snapshot_in_canonical_order(self):
        derived = derive_equal_weight_configuration(
            valid_suggested_configuration()
        )

        self.assertIsInstance(derived, ApprovedMatchingConfiguration)
        self.assertEqual(
            derived.version,
            APPROVED_MATCHING_CONFIGURATION_VERSION,
        )
        self.assertEqual(
            tuple(entry.criterion for entry in derived.criteria),
            ALL_CRITERIA,
        )
        self.assertEqual(len(derived.criteria), len(set(ALL_CRITERIA)))
        self.assertTrue(
            all(
                entry.weight == PROPERTY_FIRST_CRITERION_WEIGHT
                for entry in derived.criteria
            )
        )

    def test_preserves_every_mandatory_decision_and_threshold(self):
        suggestion = valid_suggested_configuration()

        derived = derive_equal_weight_configuration(suggestion)

        source_by_criterion = {
            entry["criterion"]: entry for entry in suggestion["criteria"]
        }
        for derived_entry in derived.criteria:
            source_entry = source_by_criterion[derived_entry.criterion]
            self.assertEqual(
                derived_entry.mandatory,
                source_entry["mandatory"],
            )
            self.assertEqual(
                derived_entry.mandatory_threshold,
                source_entry["mandatory_threshold"],
            )

    def test_is_deterministic_and_does_not_mutate_the_source(self):
        suggestion = valid_suggested_configuration()
        suggestion["criteria"].reverse()
        original_suggestion = deepcopy(suggestion)

        first = derive_equal_weight_configuration(suggestion)
        second = derive_equal_weight_configuration(suggestion)

        self.assertEqual(first, second)
        self.assertEqual(suggestion, original_suggestion)
        self.assertEqual(
            tuple(entry.criterion for entry in first.criteria),
            ALL_CRITERIA,
        )

    def test_rejects_missing_malformed_duplicate_and_incomplete_suggestions(self):
        missing = None

        malformed = valid_suggested_configuration()
        malformed["criteria"][0]["mandatory"] = "yes"

        duplicate = valid_suggested_configuration()
        duplicate["criteria"][-1]["criterion"] = "current_use"

        incomplete = valid_suggested_configuration()
        incomplete["criteria"].pop()

        invalid_suggestions = (
            ("missing", missing, "valid dictionary"),
            ("malformed", malformed, "mandatory"),
            ("duplicate", duplicate, "duplicate criteria: current_use"),
            (
                "incomplete",
                incomplete,
                "missing criteria: conversion_complexity",
            ),
        )

        for name, suggestion, expected_message in invalid_suggestions:
            with self.subTest(name=name):
                with self.assertRaises(ValidationError) as error:
                    derive_equal_weight_configuration(suggestion)

                self.assertIn(expected_message, str(error.exception))


if __name__ == "__main__":
    unittest.main()
