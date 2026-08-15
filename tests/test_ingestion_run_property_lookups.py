import unittest
from unittest.mock import MagicMock, patch

from scoring.gates import evaluate_all_pairs
from utils.db import (
    get_properties_by_ingestion_run_id,
    get_property_ids_by_ingestion_run_id,
)


class IngestionRunPropertyLookupTests(unittest.TestCase):
    def test_loads_each_property_through_run_membership(self):
        properties = [
            {"id": "property-1"},
            {"id": "property-2"},
        ]
        connection, cursor = create_database_result(properties)

        with patch("utils.db.db_connection", return_value=connection):
            result = get_properties_by_ingestion_run_id(17)

        self.assertEqual(result, properties)
        sql, values = cursor.execute.call_args.args
        self.assertIn("property_ingestion_run_properties", sql)
        self.assertIn("WHERE EXISTS", sql)
        self.assertIn("membership.property_id = property.id", sql)
        self.assertNotIn("batch_id", sql)
        self.assertEqual(values, (17,))
        cursor.close.assert_called_once_with()
        connection.close.assert_called_once_with()

    def test_loads_property_ids_through_run_membership(self):
        connection, cursor = create_database_result(
            [{"id": "property-1"}, {"id": "property-2"}]
        )

        with patch("utils.db.db_connection", return_value=connection):
            result = get_property_ids_by_ingestion_run_id(23)

        self.assertEqual(result, ["property-1", "property-2"])
        sql, values = cursor.execute.call_args.args
        self.assertIn("property_ingestion_run_properties", sql)
        self.assertIn("WHERE EXISTS", sql)
        self.assertNotIn("batch_id", sql)
        self.assertEqual(values, (23,))

    def test_pair_evaluation_passes_the_ingestion_run_to_the_lookup(self):
        evaluation = object()

        with (
            patch(
                "scoring.gates.get_all_requirements",
                return_value=[{"id": "requirement-1"}],
            ),
            patch(
                "scoring.gates.get_properties_by_ingestion_run_id",
                return_value=[{"id": "property-1"}],
            ) as get_properties,
            patch(
                "scoring.gates.evaluate_hard_gates",
                return_value=evaluation,
            ),
        ):
            result = evaluate_all_pairs(ingestion_run_id=31)

        self.assertEqual(result, [evaluation])
        get_properties.assert_called_once_with(31)


def create_database_result(rows):
    connection = MagicMock()
    cursor = connection.cursor.return_value
    cursor.fetchall.return_value = rows
    return connection, cursor


if __name__ == "__main__":
    unittest.main()
