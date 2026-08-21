import unittest
from unittest.mock import MagicMock, patch

from scoring.gates import evaluate_all_pairs, find_all_candidate_pairs
from utils.db import (
    get_matching_tasks_by_status,
    get_properties_by_ids,
    get_property_by_id,
)


class PropertyLookupTests(unittest.TestCase):
    """Covers the ordinary property lookups that stay after run membership is dropped."""

    def test_loads_a_single_property_by_id(self):
        connection, cursor = create_database_result(one_row={"id": "property-1"})

        with patch("utils.db.db_connection", return_value=connection):
            result = get_property_by_id("property-1")

        self.assertEqual(result, {"id": "property-1"})
        sql, values = cursor.execute.call_args.args
        self.assertIn("FROM properties", sql)
        self.assertNotIn("property_ingestion_run", sql)
        self.assertEqual(values, ("property-1",))
        cursor.close.assert_called_once_with()
        connection.close.assert_called_once_with()

    def test_loads_properties_from_a_matching_task_id_snapshot(self):
        properties = [{"id": "property-1"}, {"id": "property-2"}]
        connection, cursor = create_database_result(many_rows=properties)

        with patch("utils.db.db_connection", return_value=connection):
            result = get_properties_by_ids(["property-1", "property-2"])

        self.assertEqual(result, properties)
        sql, values = cursor.execute.call_args.args
        self.assertIn("FROM properties", sql)
        self.assertIn("WHERE p.id IN (%s, %s)", sql)
        self.assertNotIn("property_ingestion_run", sql)
        self.assertEqual(values, ["property-1", "property-2"])

    def test_exposes_conflicting_known_tenures_as_unknown(self):
        connection, _ = create_database_result(
            one_row={
                "id": "property-1",
                "tenure": "freehold",
                "normalized_data": {"tenure": "freehold", "price": 250000},
                "quality_flags": ["missing_postcode"],
                "tenure_conflict": True,
            }
        )

        with patch("utils.db.db_connection", return_value=connection):
            result = get_property_by_id("property-1")

        self.assertEqual(result["tenure"], "unknown")
        self.assertEqual(result["normalized_data"]["tenure"], "unknown")
        self.assertEqual(result["normalized_data"]["price"], 250000)
        self.assertEqual(
            result["quality_flags"],
            ["missing_postcode", "tenure_conflict"],
        )

    def test_keeps_representative_values_when_unknown_is_the_only_other_tenure(self):
        connection, _ = create_database_result(
            one_row={
                "id": "property-1",
                "tenure": "freehold",
                "normalized_data": {"tenure": "freehold"},
                "quality_flags": [],
                "tenure_conflict": False,
            }
        )

        with patch("utils.db.db_connection", return_value=connection):
            result = get_property_by_id("property-1")

        self.assertEqual(result["tenure"], "freehold")
        self.assertEqual(result["normalized_data"]["tenure"], "freehold")
        self.assertEqual(result["quality_flags"], [])


class MatchingTaskLookupTests(unittest.TestCase):
    """Covers the matching-task lookups that stay after run membership is dropped."""

    def test_loads_matching_tasks_by_status(self):
        tasks = [{"id": 1, "status": "pending", "property_ids": ["property-1"]}]
        connection, cursor = create_database_result(many_rows=tasks)

        with patch("utils.db.db_connection", return_value=connection):
            result = get_matching_tasks_by_status("pending")

        self.assertEqual(result, tasks)
        sql, values = cursor.execute.call_args.args
        self.assertIn("FROM matching_tasks", sql)
        self.assertNotIn("property_ingestion_run", sql)
        self.assertEqual(values, ("pending", "normal"))


class CandidatePairEvaluationTests(unittest.TestCase):
    """Confirms gate evaluation no longer sources properties through an ingestion run."""

    def test_find_all_candidate_pairs_has_no_ingestion_run_parameter(self):
        with self.assertRaises(TypeError):
            find_all_candidate_pairs(ingestion_run_id=1)

    def test_evaluate_all_pairs_has_no_ingestion_run_parameter(self):
        with self.assertRaises(TypeError):
            evaluate_all_pairs(ingestion_run_id=1)

    def test_evaluate_all_pairs_uses_given_properties_without_a_run_lookup(self):
        requirements = [{"id": "requirement-1"}]
        properties = [{"id": "property-1", "status": "available"}]

        with patch(
            "scoring.gates.get_properties_for_normalization"
        ) as get_properties_for_normalization:
            result = evaluate_all_pairs(requirements, properties)

        get_properties_for_normalization.assert_not_called()
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0].property_id, "property-1")


def create_database_result(one_row=None, many_rows=None):
    connection = MagicMock()
    cursor = connection.cursor.return_value
    cursor.fetchone.return_value = one_row
    cursor.fetchall.return_value = many_rows
    return connection, cursor


if __name__ == "__main__":
    unittest.main()
