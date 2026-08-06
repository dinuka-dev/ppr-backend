import unittest
from copy import deepcopy

from pydantic import ValidationError

from normalization.matching_configuration import (
    AI_SUGGESTED_MANDATORY_THRESHOLD,
    ALL_CRITERIA,
    MAX_REASON_LENGTH,
    OPERATOR_SPECIFIC_CRITERIA,
    UNIVERSAL_CRITERIA,
    UNIVERSAL_MANDATORY_THRESHOLDS,
    UNIVERSAL_MANDATORY_REASONS,
    UNIVERSAL_WEIGHT_REASON,
    MatchingConfigurationSuggestions,
    MatchingCriterionConfiguration,
    merge_matching_configuration,
)


def valid_suggestion_data() -> dict:
    criteria = []

    for criterion in OPERATOR_SPECIFIC_CRITERIA:
        criteria.append(
            {
                "criterion": criterion,
                "weight": 50,
                "weight_reason": f"{criterion} has normal ranking influence.",
                "mandatory": False,
                "mandatory_reason": None,
            }
        )

    return {"criteria": criteria}


def criterion_entry(suggestions: dict, criterion: str) -> dict:
    return next(
        entry
        for entry in suggestions["criteria"]
        if entry["criterion"] == criterion
    )


class MatchingConfigurationTests(unittest.TestCase):
    def test_canonical_criterion_names_are_complete_and_stable(self):
        self.assertEqual(
            ALL_CRITERIA,
            (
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
            ),
        )
        self.assertEqual(len(UNIVERSAL_CRITERIA), 5)
        self.assertEqual(len(OPERATOR_SPECIFIC_CRITERIA), 9)

    def test_merge_returns_fourteen_complete_entries_in_canonical_order(self):
        configuration = merge_matching_configuration(valid_suggestion_data())

        self.assertEqual(len(configuration.criteria), 14)
        self.assertEqual(
            tuple(entry.criterion for entry in configuration.criteria),
            ALL_CRITERIA,
        )

        expected_fields = {
            "criterion",
            "weight",
            "weight_reason",
            "mandatory",
            "mandatory_reason",
            "mandatory_threshold",
            "source",
        }
        for entry in configuration.model_dump()["criteria"]:
            self.assertEqual(set(entry), expected_fields)

    def test_universal_entries_have_fixed_python_owned_values(self):
        self.assertEqual(
            UNIVERSAL_MANDATORY_THRESHOLDS,
            {
                "locality": 8.0,
                "micro_location": 7.0,
                "transport": 8.0,
                "demand": 7.0,
                "property_size": 8.0,
            },
        )

        first_configuration = merge_matching_configuration(valid_suggestion_data())
        second_configuration = merge_matching_configuration(valid_suggestion_data())

        first_universal_entries = first_configuration.criteria[:5]
        second_universal_entries = second_configuration.criteria[:5]

        self.assertEqual(first_universal_entries, second_universal_entries)
        for entry in first_universal_entries:
            self.assertTrue(entry.mandatory)
            self.assertEqual(entry.source, "universal_mandatory")
            self.assertEqual(
                entry.mandatory_threshold,
                UNIVERSAL_MANDATORY_THRESHOLDS[entry.criterion],
            )
            self.assertEqual(entry.weight, 100)
            self.assertEqual(entry.weight_reason, UNIVERSAL_WEIGHT_REASON)
            self.assertEqual(
                entry.mandatory_reason,
                UNIVERSAL_MANDATORY_REASONS[entry.criterion],
            )

    def test_operator_suggestion_values_are_preserved_in_complete_entry(self):
        suggestions = valid_suggestion_data()
        outside_space = criterion_entry(suggestions, "outside_space")
        outside_space.update(
            {
                "weight": 25,
                "weight_reason": "Outdoor space is a low priority.",
                "mandatory": True,
                "mandatory_reason": "Some outdoor space is required.",
            }
        )

        configuration = merge_matching_configuration(suggestions)
        complete_entry = next(
            entry
            for entry in configuration.criteria
            if entry.criterion == "outside_space"
        )

        self.assertEqual(complete_entry.weight, 25)
        self.assertEqual(
            complete_entry.weight_reason,
            "Outdoor space is a low priority.",
        )
        self.assertTrue(complete_entry.mandatory)
        self.assertEqual(
            complete_entry.mandatory_reason,
            "Some outdoor space is required.",
        )
        self.assertEqual(
            complete_entry.mandatory_threshold,
            AI_SUGGESTED_MANDATORY_THRESHOLD,
        )
        self.assertEqual(complete_entry.source, "ai_suggestion")

    def test_missing_criterion_is_rejected_clearly(self):
        suggestions = valid_suggestion_data()
        suggestions["criteria"].pop()

        with self.assertRaises(ValidationError) as error:
            merge_matching_configuration(suggestions)

        message = str(error.exception)
        self.assertIn("received 8 entries; expected 9", message)
        self.assertIn("missing criteria: conversion_complexity", message)

    def test_duplicate_criterion_is_rejected_clearly(self):
        suggestions = valid_suggestion_data()
        suggestions["criteria"][-1]["criterion"] = "outside_space"

        with self.assertRaises(ValidationError) as error:
            merge_matching_configuration(suggestions)

        message = str(error.exception)
        self.assertIn("duplicate criteria: outside_space", message)
        self.assertIn("missing criteria: conversion_complexity", message)

    def test_unknown_criterion_is_rejected_clearly(self):
        suggestions = valid_suggestion_data()
        suggestions["criteria"][-1]["criterion"] = "loading_bays"

        with self.assertRaises(ValidationError) as error:
            merge_matching_configuration(suggestions)

        message = str(error.exception)
        self.assertIn("unknown criteria: loading_bays", message)
        self.assertIn("missing criteria: conversion_complexity", message)

    def test_entry_without_criterion_is_rejected_clearly(self):
        suggestions = valid_suggestion_data()
        del suggestions["criteria"][-1]["criterion"]

        with self.assertRaises(ValidationError) as error:
            merge_matching_configuration(suggestions)

        message = str(error.exception)
        self.assertIn("entries without a criterion: 9", message)
        self.assertIn("missing criteria: conversion_complexity", message)

    def test_only_four_discrete_weights_are_accepted(self):
        for weight in (25, 50, 75, 100):
            with self.subTest(weight=weight):
                suggestions = valid_suggestion_data()
                criterion_entry(suggestions, "outside_space")["weight"] = weight
                configuration = merge_matching_configuration(suggestions)
                outside_space = next(
                    entry
                    for entry in configuration.criteria
                    if entry.criterion == "outside_space"
                )
                self.assertEqual(outside_space.weight, weight)

        for invalid_weight in (0, 24, 50.0, "50", True, 125):
            with self.subTest(invalid_weight=invalid_weight):
                suggestions = valid_suggestion_data()
                criterion_entry(suggestions, "outside_space")[
                    "weight"
                ] = invalid_weight

                with self.assertRaises(ValidationError) as error:
                    merge_matching_configuration(suggestions)

                self.assertIn("weight", str(error.exception))

    def test_missing_and_blank_weight_reasons_are_rejected(self):
        missing_reason = valid_suggestion_data()
        del criterion_entry(missing_reason, "outside_space")["weight_reason"]

        with self.assertRaises(ValidationError) as missing_error:
            merge_matching_configuration(missing_reason)
        self.assertIn("weight_reason", str(missing_error.exception))

        blank_reason = valid_suggestion_data()
        criterion_entry(blank_reason, "outside_space")["weight_reason"] = "   "

        with self.assertRaises(ValidationError) as blank_error:
            merge_matching_configuration(blank_reason)
        self.assertIn(
            "weight_reason must contain non-whitespace text",
            str(blank_error.exception),
        )

    def test_reasons_longer_than_the_short_reason_limit_are_rejected(self):
        suggestions = valid_suggestion_data()
        criterion_entry(suggestions, "outside_space")[
            "weight_reason"
        ] = "x" * (MAX_REASON_LENGTH + 1)

        with self.assertRaises(ValidationError) as weight_error:
            merge_matching_configuration(suggestions)
        self.assertIn("weight_reason", str(weight_error.exception))

        mandatory_suggestions = valid_suggestion_data()
        outside_space = criterion_entry(mandatory_suggestions, "outside_space")
        outside_space["mandatory"] = True
        outside_space["mandatory_reason"] = "x" * (MAX_REASON_LENGTH + 1)

        with self.assertRaises(ValidationError) as mandatory_error:
            merge_matching_configuration(mandatory_suggestions)
        self.assertIn("mandatory_reason", str(mandatory_error.exception))

    def test_mandatory_true_requires_a_reason(self):
        suggestions = valid_suggestion_data()
        outside_space = criterion_entry(suggestions, "outside_space")
        outside_space["mandatory"] = True

        with self.assertRaises(ValidationError) as error:
            merge_matching_configuration(suggestions)

        self.assertIn(
            "mandatory_reason is required when mandatory is true",
            str(error.exception),
        )

    def test_mandatory_false_rejects_a_reason(self):
        suggestions = valid_suggestion_data()
        criterion_entry(suggestions, "outside_space")[
            "mandatory_reason"
        ] = "This reason conflicts with the false decision."

        with self.assertRaises(ValidationError) as error:
            merge_matching_configuration(suggestions)

        self.assertIn(
            "mandatory_reason must be omitted when mandatory is false",
            str(error.exception),
        )

    def test_mandatory_criterion_with_weight_75_is_valid(self):
        suggestions = valid_suggestion_data()
        parking = criterion_entry(suggestions, "parking")
        parking.update(
            {
                "weight": 75,
                "weight_reason": "Parking strongly influences ranking.",
                "mandatory": True,
                "mandatory_reason": "Some parking is required.",
            }
        )

        configuration = merge_matching_configuration(suggestions)
        parking_configuration = next(
            entry
            for entry in configuration.criteria
            if entry.criterion == "parking"
        )

        self.assertTrue(parking_configuration.mandatory)
        self.assertEqual(parking_configuration.weight, 75)

    def test_a_configuration_saved_under_an_earlier_default_stays_valid(self):
        """Tuning a default must not invalidate already-stored configurations."""

        superseded_universal_entry = {
            "criterion": "demand",
            "weight": 100,
            "weight_reason": "An earlier wording for the ranking influence.",
            "mandatory": True,
            "mandatory_reason": "An earlier wording for the mandatory reason.",
            # The default in force when this entry was saved.
            "mandatory_threshold": 8.0,
            "source": "universal_mandatory",
        }

        entry = MatchingCriterionConfiguration.model_validate(
            superseded_universal_entry
        )

        self.assertEqual(entry.mandatory_threshold, 8.0)
        self.assertNotEqual(
            entry.mandatory_threshold,
            UNIVERSAL_MANDATORY_THRESHOLDS["demand"],
        )

    def test_thresholds_outside_the_usable_range_are_still_rejected(self):
        for threshold in (0.0, 10.5, -1.0):
            with self.subTest(threshold=threshold):
                with self.assertRaises(ValidationError):
                    MatchingCriterionConfiguration.model_validate(
                        {
                            "criterion": "demand",
                            "weight": 100,
                            "weight_reason": UNIVERSAL_WEIGHT_REASON,
                            "mandatory": True,
                            "mandatory_reason": UNIVERSAL_MANDATORY_REASONS["demand"],
                            "mandatory_threshold": threshold,
                            "source": "universal_mandatory",
                        }
                    )

    def test_a_mandatory_criterion_without_a_threshold_is_rejected(self):
        with self.assertRaises(ValidationError):
            MatchingCriterionConfiguration.model_validate(
                {
                    "criterion": "demand",
                    "weight": 100,
                    "weight_reason": UNIVERSAL_WEIGHT_REASON,
                    "mandatory": True,
                    "mandatory_reason": UNIVERSAL_MANDATORY_REASONS["demand"],
                    "mandatory_threshold": None,
                    "source": "universal_mandatory",
                }
            )

    def test_each_required_suggestion_field_is_enforced(self):
        for field_name in ("weight", "weight_reason", "mandatory"):
            with self.subTest(field_name=field_name):
                suggestions = valid_suggestion_data()
                del criterion_entry(suggestions, "outside_space")[field_name]

                with self.assertRaises(ValidationError) as error:
                    MatchingConfigurationSuggestions.model_validate(suggestions)

                self.assertIn(field_name, str(error.exception))

    def test_extra_suggestion_fields_are_rejected(self):
        suggestions = deepcopy(valid_suggestion_data())
        criterion_entry(suggestions, "outside_space")[
            "confidence"
        ] = 0.95

        with self.assertRaises(ValidationError) as error:
            merge_matching_configuration(suggestions)

        self.assertIn("confidence", str(error.exception))
        self.assertIn("Extra inputs are not permitted", str(error.exception))


if __name__ == "__main__":
    unittest.main()
