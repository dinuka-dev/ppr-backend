import unittest
from unittest.mock import patch

import adjust


MANDATORY_SCORE_FIELDS = [
    "locality_fit_score",
    "micro_location_fit_score",
    "transport_proximity_fit_score",
    "demand_signal_fit_score",
    "property_size_fit_score",
]


def score_row(property_id: str, **overrides) -> dict:
    row = {
        "id": 100,
        "task_id": 1,
        "property_id": property_id,
        "requirement_id": "req-1",
        "success": True,
        "hard_gate_passed": True,
        "score": 500,
        "created_at": "created",
        "updated_at": "updated",
    }
    for field_name in MANDATORY_SCORE_FIELDS:
        row[field_name] = 8.0

    row.update(overrides)
    return row


class WeightAdjustmentTests(unittest.IsolatedAsyncioTestCase):
    async def test_filters_source_scores_with_shared_qualification_helper(self):
        source_scores = [
            score_row("qualified-1"),
            score_row("hard-gate-failed", hard_gate_passed=False),
            score_row("ai-failed", success=False),
            score_row("threshold-failed", micro_location_fit_score=7.5),
        ]

        with patch("adjust.get_matching_scores_by_task_id", return_value=source_scores), \
             patch("adjust.calculate_weighted_score", return_value=42.0), \
             patch("adjust.utils.db.update_matching_task_status") as update_status, \
             patch("adjust.utils.db.update_matching_task_progress_total") as update_total, \
             patch("adjust.utils.db.insert_weight_adjusted_score_rows") as insert_rows, \
             patch("adjust.utils.db.update_matching_task_progress_done") as update_done:
            await adjust.run_weight_adjusted_task(
                {
                    "id": 2,
                    "source_task_id": 1,
                    "weights": {"micro_location_fit_score": 1},
                }
            )

        update_total.assert_called_once_with(2, 1)
        update_done.assert_called_once_with(2, 1)
        update_status.assert_any_call(2, "running")
        update_status.assert_any_call(2, "completed")
        insert_rows.assert_called_once()

        inserted_rows = insert_rows.call_args.args[0]
        self.assertEqual(len(inserted_rows), 1)
        self.assertEqual(inserted_rows[0]["property_id"], "qualified-1")
        self.assertEqual(inserted_rows[0]["task_id"], 2)
        self.assertEqual(inserted_rows[0]["score"], 42.0)
        self.assertNotIn("id", inserted_rows[0])
        self.assertNotIn("created_at", inserted_rows[0])
        self.assertNotIn("updated_at", inserted_rows[0])

    async def test_completes_with_zero_qualified_source_rows(self):
        source_scores = [
            score_row("hard-gate-failed", hard_gate_passed=False),
            score_row("ai-failed", success=False),
            score_row("threshold-failed", demand_signal_fit_score=7.0),
        ]

        with patch("adjust.get_matching_scores_by_task_id", return_value=source_scores), \
             patch("adjust.utils.db.update_matching_task_status") as update_status, \
             patch("adjust.utils.db.update_matching_task_progress_total") as update_total, \
             patch("adjust.utils.db.insert_weight_adjusted_score_rows") as insert_rows, \
             patch("adjust.utils.db.update_matching_task_progress_done") as update_done:
            await adjust.run_weight_adjusted_task(
                {
                    "id": 2,
                    "source_task_id": 1,
                    "weights": {"demand_signal_fit_score": 1},
                }
            )

        update_total.assert_called_once_with(2, 0)
        update_done.assert_called_once_with(2, 0)
        insert_rows.assert_not_called()
        update_status.assert_any_call(2, "running")
        update_status.assert_any_call(2, "completed")


if __name__ == "__main__":
    unittest.main()
