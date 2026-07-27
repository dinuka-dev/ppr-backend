import unittest
from unittest.mock import MagicMock, patch

from normalization.matching_configuration import (
    OPERATOR_SPECIFIC_CRITERIA,
    merge_matching_configuration,
)
import utils.db


def suggested_matching_configuration() -> dict:
    suggestions = []

    for criterion in OPERATOR_SPECIFIC_CRITERIA:
        mandatory = criterion == "parking"
        suggestions.append(
            {
                "criterion": criterion,
                "weight": 100 if mandatory else 50,
                "weight_reason": (
                    "The requirement makes parking essential."
                    if mandatory
                    else "The requirement gives no clear priority."
                ),
                "mandatory": mandatory,
                "mandatory_reason": (
                    "The requirement needs dedicated parking."
                    if mandatory
                    else None
                ),
            }
        )

    configuration = merge_matching_configuration({"criteria": suggestions})
    return configuration.model_dump(mode="json")


def existing_requirement_row() -> dict:
    return {
        "normalized": False,
        "raw_data": {
            "operator": "Example Operator",
            "building_type": "Retail unit",
        },
        "normalized_location": {
            "raw_text": "Colombo",
            "target_locations": [{"name": "Colombo"}],
        },
        "normalized_size_and_use": {
            "size": {
                "min_sq_ft": 1000,
                "max_sq_ft": 2000,
                "target_sq_ft": 1500,
            },
            "use_class": {"accepted_use_classes": ["E"]},
        },
        "suggested_matching_configuration": None,
    }


class RequirementConfigurationPersistenceTests(unittest.TestCase):
    def test_insert_stores_suggested_configuration(self):
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        cursor.fetchone.return_value = ("requirement-1",)
        configuration = suggested_matching_configuration()

        with patch("utils.db.db_connection", return_value=connection):
            requirement_id = utils.db.insert_requirement(
                {
                    "normalized": True,
                    "raw_data": {"operator": "Example Operator"},
                    "normalized_location": {"raw_text": "Colombo"},
                    "normalized_size_and_use": {
                        "size": {"target_sq_ft": 1500}
                    },
                    "suggested_matching_configuration": configuration,
                }
            )

        self.assertEqual(requirement_id, "requirement-1")
        connection.commit.assert_called_once_with()
        connection.rollback.assert_not_called()
        connection.close.assert_called_once_with()

        sql, values = cursor.execute.call_args.args
        self.assertIn("suggested_matching_configuration", sql)
        self.assertEqual(
            values["suggested_matching_configuration"].adapted,
            configuration,
        )
        self.assertEqual(len(configuration["criteria"]), 14)
        self.assertEqual(
            values["normalized_location"].adapted,
            {"raw_text": "Colombo"},
        )
        self.assertEqual(
            values["normalized_size_and_use"].adapted,
            {"size": {"target_sq_ft": 1500}},
        )

    def test_insert_allows_null_configuration_for_unnormalized_requirement(self):
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        cursor.fetchone.return_value = ("requirement-2",)

        with patch("utils.db.db_connection", return_value=connection):
            utils.db.insert_requirement(
                {
                    "normalized": False,
                    "raw_data": {"operator": "Example Operator"},
                }
            )

        _, values = cursor.execute.call_args.args
        self.assertIsNone(values["suggested_matching_configuration"])
        connection.commit.assert_called_once_with()
        connection.rollback.assert_not_called()

    def test_update_stores_configuration_without_losing_normalized_data(self):
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        existing_row = existing_requirement_row()
        cursor.fetchone.side_effect = [existing_row, ("requirement-1",)]
        configuration = suggested_matching_configuration()

        with patch("utils.db.db_connection", return_value=connection):
            updated = utils.db.update_requirement(
                "requirement-1",
                {"suggested_matching_configuration": configuration},
            )

        self.assertTrue(updated)
        connection.commit.assert_called_once_with()
        connection.rollback.assert_not_called()
        connection.close.assert_called_once_with()

        select_sql = cursor.execute.call_args_list[0].args[0]
        self.assertIn("suggested_matching_configuration", select_sql)

        update_sql, values = cursor.execute.call_args_list[1].args
        self.assertIn(
            "suggested_matching_configuration = %(suggested_matching_configuration)s",
            update_sql,
        )
        self.assertEqual(
            values["suggested_matching_configuration"].adapted,
            configuration,
        )
        self.assertEqual(
            values["normalized_location"].adapted,
            existing_row["normalized_location"],
        )
        self.assertEqual(
            values["normalized_size_and_use"].adapted,
            existing_row["normalized_size_and_use"],
        )

    def test_update_can_clear_configuration_to_sql_null(self):
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        existing_row = existing_requirement_row()
        existing_row["suggested_matching_configuration"] = (
            suggested_matching_configuration()
        )
        cursor.fetchone.side_effect = [existing_row, ("requirement-1",)]

        with patch("utils.db.db_connection", return_value=connection):
            updated = utils.db.update_requirement(
                "requirement-1",
                {"suggested_matching_configuration": None},
            )

        self.assertTrue(updated)
        _, values = cursor.execute.call_args_list[1].args
        self.assertIsNone(values["suggested_matching_configuration"])

    def test_requirement_read_returns_the_single_stored_json_shape(self):
        connection = MagicMock()
        cursor = connection.cursor.return_value
        configuration = suggested_matching_configuration()
        cursor.fetchone.return_value = {
            "id": "requirement-1",
            "suggested_matching_configuration": configuration,
        }

        with patch("utils.db.db_connection", return_value=connection):
            requirement = utils.db.get_requirement_by_id("requirement-1")

        self.assertEqual(
            requirement["suggested_matching_configuration"],
            configuration,
        )
        cursor.execute.assert_called_once_with(
            "SELECT * FROM requirements WHERE id = %s",
            ("requirement-1",),
        )
        cursor.close.assert_called_once_with()
        connection.close.assert_called_once_with()

    def test_update_rolls_back_when_database_write_fails(self):
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        cursor.fetchone.return_value = existing_requirement_row()
        cursor.execute.side_effect = [
            None,
            RuntimeError("database unavailable"),
        ]

        with patch("utils.db.db_connection", return_value=connection):
            with self.assertRaisesRegex(RuntimeError, "database unavailable"):
                utils.db.update_requirement(
                    "requirement-1",
                    {
                        "suggested_matching_configuration": (
                            suggested_matching_configuration()
                        )
                    },
                )

        connection.commit.assert_not_called()
        connection.rollback.assert_called_once_with()
        connection.close.assert_called_once_with()


if __name__ == "__main__":
    unittest.main()
