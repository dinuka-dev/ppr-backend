import unittest

from scoring.qualification import evaluate_match_qualification


MANDATORY_SCORE_FIELDS = {
    "locality": "locality_fit_score",
    "micro_location": "micro_location_fit_score",
    "transport_links": "transport_proximity_fit_score",
    "demand": "demand_signal_fit_score",
    "size": "property_size_fit_score",
}


def qualified_score_row() -> dict:
    row = {
        "success": True,
        "hard_gate_passed": True,
    }
    for field_name in MANDATORY_SCORE_FIELDS.values():
        row[field_name] = 8.0
    return row


class MatchQualificationTests(unittest.TestCase):
    def test_scores_at_threshold_qualify(self):
        result = evaluate_match_qualification(qualified_score_row())

        self.assertTrue(result.qualified)
        self.assertEqual(result.failed_mandatory_criteria, [])

    def test_any_mandatory_score_below_threshold_disqualifies(self):
        for criterion, field_name in MANDATORY_SCORE_FIELDS.items():
            with self.subTest(criterion=criterion):
                row = qualified_score_row()
                row[field_name] = 7.99

                result = evaluate_match_qualification(row)

                self.assertFalse(result.qualified)
                self.assertEqual(result.failed_mandatory_criteria, [criterion])

    def test_multiple_scores_below_threshold_are_all_reported(self):
        row = qualified_score_row()
        row["micro_location_fit_score"] = 7.5
        row["demand_signal_fit_score"] = 6.0

        result = evaluate_match_qualification(row)

        self.assertFalse(result.qualified)
        self.assertEqual(result.failed_mandatory_criteria, ["micro_location", "demand"])

    def test_scores_above_threshold_qualify(self):
        row = qualified_score_row()
        for field_name in MANDATORY_SCORE_FIELDS.values():
            row[field_name] = 9.25

        result = evaluate_match_qualification(row)

        self.assertTrue(result.qualified)
        self.assertEqual(result.failed_mandatory_criteria, [])

    def test_hard_gate_failed_row_is_not_qualified(self):
        row = qualified_score_row()
        row["hard_gate_passed"] = False

        result = evaluate_match_qualification(row)

        self.assertFalse(result.qualified)
        self.assertEqual(result.failed_mandatory_criteria, [])

    def test_unsuccessful_scoring_row_is_not_qualified(self):
        row = qualified_score_row()
        row["success"] = False

        result = evaluate_match_qualification(row)

        self.assertFalse(result.qualified)
        self.assertEqual(result.failed_mandatory_criteria, [])


if __name__ == "__main__":
    unittest.main()
