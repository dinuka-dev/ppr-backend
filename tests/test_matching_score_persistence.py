import unittest
from unittest.mock import MagicMock, patch

import utils.db


def matching_score_row(property_id: str, result_status: str) -> dict:
    return {
        "task_id": 42,
        "property_id": property_id,
        "requirement_id": "req-1",
        "success": result_status != "ai_scoring_failed",
        "hard_gate_passed": result_status != "hard_gate_rejected",
        "hard_gate_rejected_by": "status, size",
        "hard_gates": [
            {
                "gate": "status",
                "status": "fail",
                "reason": "property is unavailable",
                "details": {"property_status": "withdrawn"},
            }
        ],
        "result_status": result_status,
        "detailed_scores": {
            "locality_fit": {
                "score": 7.5,
                "confidence": 0.6,
                "reason": ["Location evidence is mixed"],
                "evidence": ["Town is within the target region"],
                "unknowns": ["Exact catchment is unknown"],
            }
        },
    }


class MatchingScorePersistenceTests(unittest.TestCase):
    def test_bulk_upsert_is_chunked_and_returns_every_affected_id(self):
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        rows = [
            matching_score_row("prop-1", "hard_gate_rejected"),
            matching_score_row("prop-2", "mandatory_criteria_rejected"),
        ]

        with patch("utils.db.db_connection", return_value=connection), \
             patch(
                 "utils.db.execute_values",
                 return_value=[(501,), (502,)],
             ) as execute_values:
            result = utils.db.upsert_matching_score_rows(rows, page_size=50)

        self.assertEqual(result, [501, 502])
        connection.commit.assert_called_once_with()
        connection.rollback.assert_not_called()
        connection.close.assert_called_once_with()

        execute_values.assert_called_once()
        called_cursor, sql, values = execute_values.call_args.args
        self.assertIs(called_cursor, cursor)
        self.assertIn("ON CONFLICT (task_id, property_id)", sql)
        self.assertIn("result_status = EXCLUDED.result_status", sql)
        self.assertEqual(execute_values.call_args.kwargs, {
            "page_size": 50,
            "fetch": True,
        })
        self.assertEqual(len(values), 2)

        status_index = utils.db.MATCHING_SCORE_WRITE_COLUMNS.index("result_status")
        rejected_by_index = utils.db.MATCHING_SCORE_WRITE_COLUMNS.index(
            "hard_gate_rejected_by"
        )
        hard_gates_index = utils.db.MATCHING_SCORE_WRITE_COLUMNS.index("hard_gates")
        detailed_scores_index = utils.db.MATCHING_SCORE_WRITE_COLUMNS.index(
            "detailed_scores"
        )
        locality_score_index = utils.db.MATCHING_SCORE_WRITE_COLUMNS.index(
            "locality_fit_score"
        )

        self.assertEqual(values[0][status_index], "hard_gate_rejected")
        self.assertEqual(values[1][status_index], "mandatory_criteria_rejected")
        self.assertEqual(values[0][rejected_by_index], ["status", "size"])
        self.assertEqual(values[0][hard_gates_index].adapted, rows[0]["hard_gates"])
        self.assertEqual(
            values[0][detailed_scores_index].adapted,
            rows[0]["detailed_scores"],
        )
        self.assertEqual(values[0][locality_score_index], 0)

    def test_empty_bulk_upsert_does_not_open_a_connection(self):
        with patch("utils.db.db_connection") as db_connection, \
             patch("utils.db.execute_values") as execute_values:
            result = utils.db.upsert_matching_score_rows([])

        self.assertEqual(result, [])
        db_connection.assert_not_called()
        execute_values.assert_not_called()

    def test_bulk_upsert_rolls_back_on_database_error(self):
        connection = MagicMock()

        with patch("utils.db.db_connection", return_value=connection), \
             patch(
                 "utils.db.execute_values",
                 side_effect=RuntimeError("database unavailable"),
             ):
            with self.assertRaisesRegex(RuntimeError, "database unavailable"):
                utils.db.upsert_matching_score_rows(
                    [matching_score_row("prop-1", "ai_scoring_failed")]
                )

        connection.commit.assert_not_called()
        connection.rollback.assert_called_once_with()
        connection.close.assert_called_once_with()


if __name__ == "__main__":
    unittest.main()
