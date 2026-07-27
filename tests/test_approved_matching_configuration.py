import unittest
from copy import deepcopy

from pydantic import ValidationError

from approved_matching_configuration import (
    ApprovedMatchingConfiguration,
    get_score_field_weights,
)
from matching_criteria import ALL_CRITERIA, CRITERION_SCORE_FIELDS


def valid_approved_configuration() -> dict:
    criteria = []

    for position, criterion in enumerate(ALL_CRITERIA):
        mandatory = position < 5
        criteria.append(
            {
                "criterion": criterion,
                "weight": 100 if position == 0 else 50,
                "mandatory": mandatory,
                "mandatory_threshold": 8.0 if mandatory else None,
            }
        )

    return {"version": 1, "criteria": criteria}


def criterion_entry(configuration: dict, criterion_name: str) -> dict:
    return next(
        entry
        for entry in configuration["criteria"]
        if entry["criterion"] == criterion_name
    )


class ApprovedMatchingConfigurationTests(unittest.TestCase):
    def test_valid_version_one_configuration_is_accepted(self):
        configuration = ApprovedMatchingConfiguration.model_validate(
            valid_approved_configuration()
        )

        self.assertEqual(configuration.version, 1)
        self.assertEqual(len(configuration.criteria), 14)
        self.assertEqual(configuration.criteria[0].criterion, "locality")

    def test_version_must_be_exact_integer_one(self):
        for invalid_version in (2, 1.0, True, "1", None):
            with self.subTest(version=invalid_version):
                data = valid_approved_configuration()
                data["version"] = invalid_version

                with self.assertRaises(ValidationError) as error:
                    ApprovedMatchingConfiguration.model_validate(data)

                self.assertIn("version must be the integer 1", str(error.exception))

    def test_missing_duplicate_and_unknown_criteria_are_rejected(self):
        missing = valid_approved_configuration()
        missing["criteria"].pop()
        self.assert_invalid(
            missing,
            "received 13 entries; expected 14",
            "missing criteria: conversion_complexity",
        )

        duplicate = valid_approved_configuration()
        duplicate["criteria"][-1]["criterion"] = "locality"
        self.assert_invalid(
            duplicate,
            "duplicate criteria: locality",
            "missing criteria: conversion_complexity",
        )

        unknown = valid_approved_configuration()
        unknown["criteria"][-1]["criterion"] = "loading_bays"
        self.assert_invalid(
            unknown,
            "unknown criteria: loading_bays",
            "missing criteria: conversion_complexity",
        )

    def test_integer_weights_from_zero_through_one_hundred_are_accepted(self):
        for weight in (0, 1, 50, 100):
            with self.subTest(weight=weight):
                data = valid_approved_configuration()
                criterion_entry(data, "locality")["weight"] = weight

                configuration = ApprovedMatchingConfiguration.model_validate(data)

                self.assertEqual(configuration.criteria[0].weight, weight)

    def test_invalid_and_all_zero_weights_are_rejected(self):
        for invalid_weight in (-1, 0.5, 101, "50", True):
            with self.subTest(weight=invalid_weight):
                data = valid_approved_configuration()
                criterion_entry(data, "locality")["weight"] = invalid_weight

                with self.assertRaises(ValidationError) as error:
                    ApprovedMatchingConfiguration.model_validate(data)

                self.assertIn("weight", str(error.exception))

        all_zero = valid_approved_configuration()
        for entry in all_zero["criteria"]:
            entry["weight"] = 0
        self.assert_invalid(
            all_zero,
            "at least one criterion weight must be greater than zero",
        )

    def test_mandatory_threshold_must_be_numeric_and_in_range(self):
        for threshold in (1, 1.1, 8.0, 9.9, 10):
            with self.subTest(threshold=threshold):
                data = valid_approved_configuration()
                criterion_entry(data, "locality")[
                    "mandatory_threshold"
                ] = threshold

                configuration = ApprovedMatchingConfiguration.model_validate(data)

                self.assertEqual(
                    configuration.criteria[0].mandatory_threshold,
                    float(threshold),
                )

        for invalid_threshold in (None, 0.9, 10.1, "8", True):
            with self.subTest(threshold=invalid_threshold):
                data = valid_approved_configuration()
                criterion_entry(data, "locality")[
                    "mandatory_threshold"
                ] = invalid_threshold

                with self.assertRaises(ValidationError) as error:
                    ApprovedMatchingConfiguration.model_validate(data)

                self.assertIn("mandatory_threshold", str(error.exception))

    def test_optional_criterion_requires_null_threshold(self):
        data = valid_approved_configuration()
        criterion_entry(data, "outside_space")["mandatory_threshold"] = 8.0

        self.assert_invalid(
            data,
            "mandatory_threshold must be null when mandatory is false",
        )

    def test_mandatory_and_ranking_decisions_are_independent(self):
        data = valid_approved_configuration()
        locality = criterion_entry(data, "locality")
        locality["weight"] = 0
        outside_space = criterion_entry(data, "outside_space")
        outside_space["weight"] = 75

        configuration = ApprovedMatchingConfiguration.model_validate(data)

        self.assertTrue(configuration.criteria[0].mandatory)
        self.assertEqual(configuration.criteria[0].weight, 0)
        self.assertFalse(configuration.criteria[5].mandatory)
        self.assertEqual(configuration.criteria[5].weight, 75)

    def test_contract_does_not_accept_suggestion_reason_or_source_fields(self):
        data = deepcopy(valid_approved_configuration())
        criterion_entry(data, "locality")["weight_reason"] = "AI reason"

        self.assert_invalid(data, "Extra inputs are not permitted")

    def test_ranking_weights_are_derived_at_the_score_field_boundary(self):
        data = valid_approved_configuration()
        criterion_entry(data, "locality")["weight"] = 73
        criterion_entry(data, "property_size")["weight"] = 21
        configuration = ApprovedMatchingConfiguration.model_validate(data)

        weights = get_score_field_weights(configuration)

        self.assertEqual(set(weights), set(CRITERION_SCORE_FIELDS.values()))
        self.assertEqual(weights["locality_fit_score"], 73)
        self.assertEqual(weights["property_size_fit_score"], 21)

    def assert_invalid(self, data: dict, *messages: str) -> None:
        with self.assertRaises(ValidationError) as error:
            ApprovedMatchingConfiguration.model_validate(data)

        validation_message = str(error.exception)
        for message in messages:
            self.assertIn(message, validation_message)


if __name__ == "__main__":
    unittest.main()
