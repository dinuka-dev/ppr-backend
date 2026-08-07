import copy
import unittest
from datetime import UTC, datetime
from unittest.mock import MagicMock, patch

from normalization.matching_configuration import (
    OPERATOR_SPECIFIC_CRITERIA,
    merge_matching_configuration,
)
from property_first.database import (
    PropertyFirstRunCreationError,
    claim_next_property_first_run,
    create_property_first_run,
    get_qualified_property_first_results,
)


def suggested_matching_configuration() -> dict:
    suggestions = []
    for criterion in OPERATOR_SPECIFIC_CRITERIA:
        mandatory = criterion == "parking"
        suggestions.append(
            {
                "criterion": criterion,
                "weight": 100 if mandatory else 50,
                "weight_reason": "Requirement-specific suggested weighting.",
                "mandatory": mandatory,
                "mandatory_reason": (
                    "Dedicated parking is required." if mandatory else None
                ),
            }
        )

    return merge_matching_configuration(
        {"criteria": suggestions}
    ).model_dump(mode="json")


class PropertyFirstRunCreationTests(unittest.TestCase):
    def setUp(self):
        self.connection = MagicMock()
        self.cursor = self.connection.cursor.return_value.__enter__.return_value

    def test_creates_one_atomic_frozen_result_per_eligible_requirement(self):
        first_suggestion = suggested_matching_configuration()
        second_suggestion = suggested_matching_configuration()
        second_suggestion["criteria"][-1]["mandatory"] = True
        second_suggestion["criteria"][-1]["mandatory_threshold"] = 7.0
        second_suggestion["criteria"][-1]["mandatory_reason"] = (
            "Conversion complexity is critical."
        )
        source_suggestions = copy.deepcopy(
            [first_suggestion, second_suggestion]
        )
        self.cursor.fetchone.side_effect = [
            {"id": "property-1"},
            {"id": 71},
        ]
        self.cursor.fetchall.return_value = [
            {
                "id": "requirement-1",
                "suggested_matching_configuration": first_suggestion,
            },
            {
                "id": "requirement-2",
                "suggested_matching_configuration": second_suggestion,
            },
        ]

        with patch(
            "property_first.database.db_connection",
            return_value=self.connection,
        ), patch(
            "property_first.database.execute_values",
            return_value=[(801,), (802,)],
        ) as execute_values:
            run_id = create_property_first_run(
                "property-1",
                ["requirement-1", "requirement-2"],
                name="  Bristol August sweep  ",
            )

        self.assertEqual(run_id, 71)
        self.connection.commit.assert_called_once_with()
        self.connection.rollback.assert_not_called()
        self.connection.close.assert_called_once_with()

        run_sql, run_values = self.cursor.execute.call_args_list[2].args
        self.assertIn("INSERT INTO property_first_runs", run_sql)
        self.assertIn("name", run_sql)
        self.assertEqual(
            run_values,
            ("property-1", "Bristol August sweep", 2),
        )

        result_values = execute_values.call_args.args[2]
        self.assertEqual(len(result_values), 2)
        self.assertEqual(
            [row[2] for row in result_values],
            ["requirement-1", "requirement-2"],
        )
        for row in result_values:
            self.assertEqual(row[0], 71)
            self.assertEqual(row[1], "property-1")
            self.assertEqual(row[4], "pending")
            snapshot = row[3].adapted
            self.assertNotIn("name", snapshot)
            self.assertEqual(snapshot["version"], 1)
            self.assertEqual(len(snapshot["criteria"]), 14)
            self.assertTrue(
                all(criterion["weight"] == 100 for criterion in snapshot["criteria"])
            )

        self.assertEqual(
            [first_suggestion, second_suggestion],
            source_suggestions,
        )
        execute_values.assert_called_once()
        self.assertTrue(execute_values.call_args.kwargs["fetch"])

    def test_filters_missing_unnormalized_and_malformed_requirements(self):
        valid_suggestion = suggested_matching_configuration()
        malformed_suggestion = copy.deepcopy(valid_suggestion)
        malformed_suggestion["criteria"].pop()
        self.cursor.fetchone.side_effect = [
            {"id": "property-1"},
            {"id": 72},
        ]
        self.cursor.fetchall.return_value = [
            {
                "id": "valid",
                "suggested_matching_configuration": valid_suggestion,
            },
            {
                "id": "malformed",
                "suggested_matching_configuration": malformed_suggestion,
            },
        ]

        with patch(
            "property_first.database.db_connection",
            return_value=self.connection,
        ), patch(
            "property_first.database.execute_values",
            return_value=[(901,)],
        ) as execute_values:
            create_property_first_run(
                "property-1",
                ["missing", "unnormalized", "malformed", "valid"],
            )

        eligibility_sql, eligibility_values = self.cursor.execute.call_args_list[1].args
        self.assertIn("normalized = true", eligibility_sql)
        self.assertIn("suggested_matching_configuration IS NOT NULL", eligibility_sql)
        self.assertEqual(
            eligibility_values,
            (["missing", "unnormalized", "malformed", "valid"],),
        )
        result_values = execute_values.call_args.args[2]
        self.assertEqual(len(result_values), 1)
        self.assertEqual(result_values[0][2], "valid")
        self.assertEqual(
            self.cursor.execute.call_args_list[2].args[1],
            ("property-1", None, 1),
        )

    def test_blank_name_is_persisted_as_null(self):
        self.cursor.fetchone.side_effect = [
            {"id": "property-1"},
            {"id": 75},
        ]
        self.cursor.fetchall.return_value = [
            {
                "id": "requirement-1",
                "suggested_matching_configuration": (
                    suggested_matching_configuration()
                ),
            }
        ]

        with patch(
            "property_first.database.db_connection",
            return_value=self.connection,
        ), patch(
            "property_first.database.execute_values",
            return_value=[(903,)],
        ):
            run_id = create_property_first_run(
                "property-1",
                ["requirement-1"],
                name="   ",
            )

        self.assertEqual(run_id, 75)
        run_values = self.cursor.execute.call_args_list[2].args[1]
        self.assertEqual(run_values, ("property-1", None, 1))

    def test_duplicate_requested_ids_create_one_result(self):
        self.cursor.fetchone.side_effect = [
            {"id": "property-1"},
            {"id": 73},
        ]
        self.cursor.fetchall.return_value = [
            {
                "id": "requirement-1",
                "suggested_matching_configuration": (
                    suggested_matching_configuration()
                ),
            }
        ]

        with patch(
            "property_first.database.db_connection",
            return_value=self.connection,
        ), patch(
            "property_first.database.execute_values",
            return_value=[(902,)],
        ) as execute_values:
            create_property_first_run(
                "property-1",
                ["requirement-1", "requirement-1"],
            )

        requested_ids = self.cursor.execute.call_args_list[1].args[1][0]
        self.assertEqual(requested_ids, ["requirement-1"])
        self.assertEqual(len(execute_values.call_args.args[2]), 1)

    def test_invalid_property_rolls_back_without_creating_a_run(self):
        self.cursor.fetchone.return_value = None

        with patch(
            "property_first.database.db_connection",
            return_value=self.connection,
        ), patch("property_first.database.execute_values") as execute_values:
            with self.assertRaisesRegex(
                PropertyFirstRunCreationError,
                "does not exist",
            ):
                create_property_first_run("missing-property", ["requirement-1"])

        self.assertEqual(self.cursor.execute.call_count, 1)
        execute_values.assert_not_called()
        self.connection.commit.assert_not_called()
        self.connection.rollback.assert_called_once_with()
        self.connection.close.assert_called_once_with()

    def test_no_eligible_requirements_rolls_back_without_an_empty_run(self):
        self.cursor.fetchone.return_value = {"id": "property-1"}
        self.cursor.fetchall.return_value = []

        with patch(
            "property_first.database.db_connection",
            return_value=self.connection,
        ), patch("property_first.database.execute_values") as execute_values:
            with self.assertRaisesRegex(
                PropertyFirstRunCreationError,
                "No eligible requirements",
            ):
                create_property_first_run("property-1", ["missing"])

        self.assertEqual(self.cursor.execute.call_count, 2)
        execute_values.assert_not_called()
        self.connection.commit.assert_not_called()
        self.connection.rollback.assert_called_once_with()

    def test_result_write_failure_rolls_back_the_run(self):
        self.cursor.fetchone.side_effect = [
            {"id": "property-1"},
            {"id": 74},
        ]
        self.cursor.fetchall.return_value = [
            {
                "id": "requirement-1",
                "suggested_matching_configuration": (
                    suggested_matching_configuration()
                ),
            }
        ]

        with patch(
            "property_first.database.db_connection",
            return_value=self.connection,
        ), patch(
            "property_first.database.execute_values",
            side_effect=RuntimeError("result insert failed"),
        ):
            with self.assertRaisesRegex(RuntimeError, "result insert failed"):
                create_property_first_run("property-1", ["requirement-1"])

        self.connection.commit.assert_not_called()
        self.connection.rollback.assert_called_once_with()
        self.connection.close.assert_called_once_with()


class PropertyFirstReadBoundaryTests(unittest.TestCase):
    def test_normal_review_reads_only_from_the_qualified_view(self):
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        cursor.fetchall.return_value = [
            {"id": 91, "result_status": "qualified"}
        ]

        with patch(
            "property_first.database.db_connection",
            return_value=connection,
        ):
            rows = get_qualified_property_first_results(12)

        self.assertEqual(rows, [{"id": 91, "result_status": "qualified"}])
        sql, values = cursor.execute.call_args.args
        self.assertIn("FROM qualified_property_first_results", sql)
        self.assertNotIn("FROM property_first_results\n", sql)
        self.assertEqual(values, (12,))
        connection.close.assert_called_once_with()


class PropertyFirstRunSchedulingTests(unittest.TestCase):
    def setUp(self):
        self.connection = MagicMock()
        self.cursor = (
            self.connection.cursor.return_value.__enter__.return_value
        )
        self.created_at = datetime(2026, 7, 30, tzinfo=UTC)

    def test_resumes_a_running_run_before_looking_for_pending_work(self):
        self.cursor.fetchone.return_value = {
            "id": 12,
            "property_id": "property-1",
            "status": "running",
            "created_at": self.created_at,
        }

        with patch(
            "property_first.database.db_connection",
            return_value=self.connection,
        ):
            selected_run = claim_next_property_first_run()

        self.assertEqual(selected_run["id"], 12)
        self.assertEqual(selected_run["status"], "running")
        self.assertEqual(self.cursor.execute.call_count, 1)
        selection_sql = self.cursor.execute.call_args.args[0]
        self.assertIn("result_status = 'pending'", selection_sql)
        self.assertIn("property_first_run.created_at", selection_sql)
        self.assertIn("property_first_run.id", selection_sql)
        self.connection.commit.assert_called_once_with()
        self.connection.rollback.assert_not_called()

    def test_claims_the_oldest_pending_run_when_none_can_resume(self):
        pending_run = {
            "id": 18,
            "property_id": "property-1",
            "status": "pending",
            "created_at": self.created_at,
        }
        claimed_run = {**pending_run, "status": "running"}
        self.cursor.fetchone.side_effect = [pending_run, claimed_run]

        with patch(
            "property_first.database.db_connection",
            return_value=self.connection,
        ):
            selected_run = claim_next_property_first_run()

        self.assertEqual(selected_run, claimed_run)
        self.assertEqual(self.cursor.execute.call_count, 2)
        claim_sql, claim_values = self.cursor.execute.call_args_list[1].args
        self.assertIn("SET status = 'running'", claim_sql)
        self.assertEqual(claim_values, (18,))
        self.connection.commit.assert_called_once_with()

    def test_selects_a_terminal_running_run_for_finalization_when_queue_is_empty(self):
        terminal_running_run = {
            "id": 21,
            "property_id": "property-2",
            "status": "running",
            "created_at": self.created_at,
        }
        self.cursor.fetchone.side_effect = [None, terminal_running_run]

        with patch(
            "property_first.database.db_connection",
            return_value=self.connection,
        ):
            selected_run = claim_next_property_first_run()

        self.assertEqual(selected_run, terminal_running_run)
        finalization_sql = self.cursor.execute.call_args_list[1].args[0]
        self.assertIn("NOT EXISTS", finalization_sql)
        self.assertIn("result_status = 'pending'", finalization_sql)
        self.connection.commit.assert_called_once_with()

    def test_returns_none_when_there_is_no_property_first_work(self):
        self.cursor.fetchone.side_effect = [None, None]

        with patch(
            "property_first.database.db_connection",
            return_value=self.connection,
        ):
            selected_run = claim_next_property_first_run()

        self.assertIsNone(selected_run)
        self.assertEqual(self.cursor.execute.call_count, 2)
        self.connection.commit.assert_called_once_with()
        self.connection.close.assert_called_once_with()


if __name__ == "__main__":
    unittest.main()
