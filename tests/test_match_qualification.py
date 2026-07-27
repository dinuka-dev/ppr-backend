import unittest

from approved_matching_configuration import ApprovedMatchingConfiguration
from matching_criteria import ALL_CRITERIA, CRITERION_SCORE_FIELDS
from scoring.qualification import (
    MatchResultStatus,
    evaluate_match_qualification,
    get_failed_mandatory_criteria,
)


def approved_configuration(
    mandatory_thresholds: dict[str, float] | None = None,
) -> ApprovedMatchingConfiguration:
    if mandatory_thresholds is None:
        mandatory_thresholds = {
            "locality": 8.0,
            "micro_location": 8.0,
            "transport": 8.0,
            "demand": 8.0,
            "property_size": 8.0,
        }
    return ApprovedMatchingConfiguration.model_validate(
        {
            "version": 1,
            "criteria": [
                {
                    "criterion": criterion,
                    "weight": 1 if criterion == "locality" else 0,
                    "mandatory": criterion in mandatory_thresholds,
                    "mandatory_threshold": mandatory_thresholds.get(criterion),
                }
                for criterion in ALL_CRITERIA
            ],
        }
    )


def qualified_score_row(configuration: ApprovedMatchingConfiguration) -> dict:
    row = {
        "success": True,
        "hard_gate_passed": True,
    }
    for criterion in configuration.criteria:
        if criterion.mandatory:
            row[CRITERION_SCORE_FIELDS[criterion.criterion]] = (
                criterion.mandatory_threshold
            )
    return row


class MatchQualificationTests(unittest.TestCase):
    def test_result_status_contract_contains_exactly_four_values(self):
        self.assertEqual(
            {status.value for status in MatchResultStatus},
            {
                "qualified",
                "hard_gate_rejected",
                "mandatory_criteria_rejected",
                "ai_scoring_failed",
            },
        )

    def test_scores_at_threshold_qualify(self):
        configuration = approved_configuration()
        result = evaluate_match_qualification(
            qualified_score_row(configuration),
            configuration,
        )

        self.assertIs(result.result_status, MatchResultStatus.QUALIFIED)
        self.assertTrue(result.qualified)
        self.assertEqual(result.failed_mandatory_criteria, [])

    def test_each_approved_mandatory_criterion_uses_its_decimal_threshold(self):
        thresholds = {
            "outside_space": 7.3,
            "parking": 8.7,
            "conversion_complexity": 9.1,
        }
        configuration = approved_configuration(thresholds)

        for criterion, threshold in thresholds.items():
            with self.subTest(criterion=criterion):
                row = qualified_score_row(configuration)
                row[CRITERION_SCORE_FIELDS[criterion]] = threshold - 0.01

                result = evaluate_match_qualification(row, configuration)

                self.assertIs(
                    result.result_status,
                    MatchResultStatus.MANDATORY_CRITERIA_REJECTED,
                )
                self.assertFalse(result.qualified)
                self.assertEqual(result.failed_mandatory_criteria, [criterion])

    def test_multiple_scores_below_threshold_are_all_reported(self):
        configuration = approved_configuration(
            {
                "outside_space": 7.3,
                "parking": 8.7,
                "conversion_complexity": 9.1,
            }
        )
        row = qualified_score_row(configuration)
        row["outside_space_fit_score"] = 7.2
        row["conversion_complexity_fit_score"] = None

        failed_criteria = get_failed_mandatory_criteria(row, configuration)
        result = evaluate_match_qualification(row, configuration)

        self.assertIs(
            result.result_status,
            MatchResultStatus.MANDATORY_CRITERIA_REJECTED,
        )
        self.assertFalse(result.qualified)
        self.assertEqual(
            failed_criteria,
            ["outside_space", "conversion_complexity"],
        )
        self.assertEqual(result.failed_mandatory_criteria, failed_criteria)

    def test_optional_criterion_never_disqualifies(self):
        configuration = approved_configuration({"parking": 8.7})
        row = qualified_score_row(configuration)
        row["locality_fit_score"] = 0.0
        row["outside_space_fit_score"] = None

        result = evaluate_match_qualification(row, configuration)

        self.assertIs(result.result_status, MatchResultStatus.QUALIFIED)
        self.assertEqual(result.failed_mandatory_criteria, [])

    def test_scores_above_threshold_qualify(self):
        configuration = approved_configuration(
            {"outside_space": 7.3, "parking": 8.7}
        )
        row = qualified_score_row(configuration)
        row["outside_space_fit_score"] = 9.25
        row["parking_space_fit_score"] = 9.25

        result = evaluate_match_qualification(row, configuration)

        self.assertIs(result.result_status, MatchResultStatus.QUALIFIED)
        self.assertTrue(result.qualified)
        self.assertEqual(result.failed_mandatory_criteria, [])

    def test_hard_gate_failed_row_is_not_qualified(self):
        configuration = approved_configuration()
        row = qualified_score_row(configuration)
        row["hard_gate_passed"] = False

        result = evaluate_match_qualification(row, configuration)

        self.assertIs(
            result.result_status,
            MatchResultStatus.HARD_GATE_REJECTED,
        )
        self.assertFalse(result.qualified)
        self.assertEqual(result.failed_mandatory_criteria, [])

    def test_hard_gate_rejection_takes_precedence_over_ai_scoring_failure(self):
        configuration = approved_configuration()
        row = qualified_score_row(configuration)
        row["hard_gate_passed"] = False
        row["success"] = False
        row["micro_location_fit_score"] = 7.0

        result = evaluate_match_qualification(row, configuration)

        self.assertIs(
            result.result_status,
            MatchResultStatus.HARD_GATE_REJECTED,
        )
        self.assertFalse(result.qualified)
        self.assertEqual(result.failed_mandatory_criteria, [])

    def test_unsuccessful_scoring_row_is_not_qualified(self):
        configuration = approved_configuration()
        row = qualified_score_row(configuration)
        row["success"] = False

        result = evaluate_match_qualification(row, configuration)

        self.assertIs(
            result.result_status,
            MatchResultStatus.AI_SCORING_FAILED,
        )
        self.assertFalse(result.qualified)
        self.assertEqual(result.failed_mandatory_criteria, [])

    def test_ai_scoring_failure_takes_precedence_over_mandatory_criteria(self):
        configuration = approved_configuration()
        row = qualified_score_row(configuration)
        row["success"] = False
        row["micro_location_fit_score"] = 7.0
        row["demand_signal_fit_score"] = None

        result = evaluate_match_qualification(row, configuration)

        self.assertIs(
            result.result_status,
            MatchResultStatus.AI_SCORING_FAILED,
        )
        self.assertFalse(result.qualified)
        self.assertEqual(result.failed_mandatory_criteria, [])


if __name__ == "__main__":
    unittest.main()
