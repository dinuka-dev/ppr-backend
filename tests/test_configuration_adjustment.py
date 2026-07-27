import unittest
from unittest.mock import call, patch

import configuration_adjustment
from matching_criteria import ALL_CRITERIA, CRITERION_SCORE_FIELDS, UNIVERSAL_CRITERIA
from scoring.qualification import MatchResultStatus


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
        "result_status": MatchResultStatus.QUALIFIED.value,
        "hard_gate_rejected_by": [],
        "hard_gates": [],
        "detailed_scores": {},
        "created_at": "created",
        "updated_at": "updated",
    }
    for field_name in MANDATORY_SCORE_FIELDS:
        row[field_name] = 8.0

    row.update(overrides)
    return row


def approved_configuration(
    weighted_criterion: str,
    mandatory_thresholds: dict[str, float] | None = None,
) -> dict:
    threshold_overrides = mandatory_thresholds or {}
    return {
        "version": 1,
        "criteria": [
            {
                "criterion": criterion,
                "weight": 1 if criterion == weighted_criterion else 0,
                "mandatory": criterion in UNIVERSAL_CRITERIA,
                "mandatory_threshold": (
                    threshold_overrides.get(criterion, 8.0)
                    if criterion in UNIVERSAL_CRITERIA
                    else None
                ),
            }
            for criterion in ALL_CRITERIA
        ],
    }


class ConfigurationAdjustmentTests(unittest.IsolatedAsyncioTestCase):
    async def test_requalifies_reranks_and_preserves_non_scoring_outcomes(self):
        self.assertFalse(hasattr(configuration_adjustment, "score_a_property"))
        self.assertFalse(
            hasattr(configuration_adjustment, "build_google_maps_tools")
        )

        hard_gates = [
            {
                "gate": "status",
                "status": "fail",
                "reason": "Property is unavailable",
                "details": {"property_status": "withdrawn"},
            }
        ]
        source_scores = [
            score_row(
                "previously-qualified",
                demand_signal_fit_score=8.0,
            ),
            score_row(
                "hard-gate-failed",
                hard_gate_passed=False,
                score=0,
                result_status=MatchResultStatus.HARD_GATE_REJECTED.value,
                hard_gate_rejected_by=["status"],
                hard_gates=hard_gates,
            ),
            score_row(
                "mandatory-failed",
                score=60,
                result_status=(
                    MatchResultStatus.MANDATORY_CRITERIA_REJECTED.value
                ),
                micro_location_fit_score=7.5,
                demand_signal_fit_score=9.0,
                detailed_scores={
                    "micro_location_fit": {
                        "score": 7.5,
                        "confidence": 0.7,
                        "reason": ["Location evidence is weak"],
                        "evidence": ["Outside the preferred catchment"],
                        "unknowns": ["Exact travel time"],
                    }
                },
            ),
            score_row(
                "ai-failed",
                success=False,
                score=0,
                result_status=MatchResultStatus.AI_SCORING_FAILED.value,
            ),
        ]

        with patch("configuration_adjustment.get_matching_scores_by_task_id", return_value=source_scores), \
             patch(
                 "configuration_adjustment.calculate_weighted_score",
                 wraps=configuration_adjustment.calculate_weighted_score,
             ) as calculate_score, \
             patch("configuration_adjustment.utils.db.update_matching_task_status") as update_status, \
             patch("configuration_adjustment.utils.db.update_matching_task_progress_total") as update_total, \
             patch(
                 "configuration_adjustment.utils.db.upsert_matching_score_rows",
                 return_value=[501, 502, 503, 504],
             ) as upsert_rows, \
             patch("configuration_adjustment.utils.db.update_matching_task_progress_done") as update_done:
            await configuration_adjustment.run_configuration_adjusted_task(
                {
                    "id": 2,
                    "source_task_id": 1,
                    "approved_matching_configuration": (
                        approved_configuration(
                            "micro_location",
                            mandatory_thresholds={
                                "micro_location": 7.0,
                                "demand": 8.5,
                            },
                        )
                    ),
                }
            )

        update_total.assert_called_once_with(2, 4)
        update_done.assert_called_once_with(2, 4)
        update_status.assert_any_call(2, "running")
        update_status.assert_any_call(2, "completed")
        upsert_rows.assert_called_once()
        self.assertEqual(calculate_score.call_count, 2)
        self.assertEqual(
            [
                score_call.args[0]["property_id"]
                for score_call in calculate_score.call_args_list
            ],
            ["previously-qualified", "mandatory-failed"],
        )
        for score_call in calculate_score.call_args_list:
            calculated_row, weights = score_call.args
            self.assertEqual(calculated_row["task_id"], 2)
            self.assertNotIn("id", calculated_row)
            self.assertNotIn("created_at", calculated_row)
            self.assertNotIn("updated_at", calculated_row)
            self.assertEqual(
                weights,
                {
                    score_field: (
                        1 if criterion == "micro_location" else 0
                    )
                    for criterion, score_field in CRITERION_SCORE_FIELDS.items()
                },
            )
        inserted_rows = upsert_rows.call_args.args[0]
        self.assertEqual(len(inserted_rows), 4)
        rows_by_property = {
            row["property_id"]: row
            for row in inserted_rows
        }
        self.assertEqual(
            {
                property_id: row["result_status"]
                for property_id, row in rows_by_property.items()
            },
            {
                "previously-qualified": (
                    MatchResultStatus.MANDATORY_CRITERIA_REJECTED.value
                ),
                "hard-gate-failed": MatchResultStatus.HARD_GATE_REJECTED.value,
                "mandatory-failed": MatchResultStatus.QUALIFIED.value,
                "ai-failed": MatchResultStatus.AI_SCORING_FAILED.value,
            },
        )
        self.assertEqual(rows_by_property["previously-qualified"]["score"], 80.0)
        self.assertEqual(rows_by_property["mandatory-failed"]["score"], 75.0)
        self.assertEqual(rows_by_property["hard-gate-failed"]["score"], 0)
        self.assertEqual(rows_by_property["ai-failed"]["score"], 0)
        self.assertEqual(
            rows_by_property["hard-gate-failed"]["hard_gate_rejected_by"],
            ["status"],
        )
        self.assertEqual(
            rows_by_property["hard-gate-failed"]["hard_gates"],
            hard_gates,
        )
        self.assertEqual(
            rows_by_property["mandatory-failed"]["detailed_scores"],
            source_scores[2]["detailed_scores"],
        )
        for row in inserted_rows:
            self.assertEqual(row["task_id"], 2)
            self.assertNotIn("id", row)
            self.assertNotIn("created_at", row)
            self.assertNotIn("updated_at", row)

    async def test_copies_every_row_when_source_has_zero_qualified_results(self):
        source_scores = [
            score_row(
                "hard-gate-failed",
                hard_gate_passed=False,
                result_status=MatchResultStatus.HARD_GATE_REJECTED.value,
            ),
            score_row(
                "ai-failed",
                success=False,
                result_status=MatchResultStatus.AI_SCORING_FAILED.value,
            ),
            score_row(
                "mandatory-failed",
                demand_signal_fit_score=7.0,
                result_status=(
                    MatchResultStatus.MANDATORY_CRITERIA_REJECTED.value
                ),
            ),
        ]

        with patch("configuration_adjustment.get_matching_scores_by_task_id", return_value=source_scores), \
             patch(
                 "configuration_adjustment.calculate_weighted_score",
                 return_value=68.0,
             ) as calculate_score, \
             patch("configuration_adjustment.utils.db.update_matching_task_status") as update_status, \
             patch("configuration_adjustment.utils.db.update_matching_task_progress_total") as update_total, \
             patch(
                 "configuration_adjustment.utils.db.upsert_matching_score_rows",
                 return_value=[601, 602, 603],
             ) as upsert_rows, \
             patch("configuration_adjustment.utils.db.update_matching_task_progress_done") as update_done:
            await configuration_adjustment.run_configuration_adjusted_task(
                {
                    "id": 2,
                    "source_task_id": 1,
                    "approved_matching_configuration": (
                        approved_configuration("demand")
                    ),
                }
            )

        update_total.assert_called_once_with(2, 3)
        update_done.assert_called_once_with(2, 3)
        upsert_rows.assert_called_once()
        self.assertEqual(len(upsert_rows.call_args.args[0]), 3)
        calculate_score.assert_called_once()
        update_status.assert_any_call(2, "running")
        update_status.assert_any_call(2, "completed")

    async def test_marks_task_failed_when_not_every_source_result_is_persisted(self):
        source_scores = [score_row("qualified-1")]

        with patch("configuration_adjustment.get_matching_scores_by_task_id", return_value=source_scores), \
             patch("configuration_adjustment.calculate_weighted_score", return_value=90.0), \
             patch("configuration_adjustment.utils.db.update_matching_task_status") as update_status, \
             patch("configuration_adjustment.utils.db.update_matching_task_progress_total"), \
             patch(
                 "configuration_adjustment.utils.db.upsert_matching_score_rows",
                 return_value=[],
             ), \
             patch("configuration_adjustment.utils.db.update_matching_task_progress_done") as update_done, \
             patch("configuration_adjustment.utils.db.update_matching_task_error") as update_error:
            await configuration_adjustment.run_configuration_adjusted_task(
                {
                    "id": 2,
                    "source_task_id": 1,
                    "approved_matching_configuration": (
                        approved_configuration("micro_location")
                    ),
                }
            )

        update_done.assert_not_called()
        update_status.assert_has_calls([
            call(2, "running"),
            call(2, "failed"),
        ])
        self.assertNotIn(call(2, "completed"), update_status.call_args_list)
        update_error.assert_called_once_with(
            2,
            "Persisted result count does not match source result count: 0 != 1",
        )

    async def test_rejects_a_malformed_stored_configuration_before_copying_scores(
        self,
    ):
        with patch(
            "configuration_adjustment.get_matching_scores_by_task_id"
        ) as get_source_scores, patch(
            "configuration_adjustment.utils.db.update_matching_task_status"
        ) as update_status, patch(
            "configuration_adjustment.utils.db.upsert_matching_score_rows"
        ) as upsert_rows, patch(
            "configuration_adjustment.utils.db.update_matching_task_error"
        ) as update_error:
            await configuration_adjustment.run_configuration_adjusted_task(
                {
                    "id": 2,
                    "source_task_id": 1,
                    "approved_matching_configuration": "not-an-object",
                }
            )

        get_source_scores.assert_not_called()
        upsert_rows.assert_not_called()
        update_status.assert_has_calls([
            call(2, "running"),
            call(2, "failed"),
        ])
        self.assertIn(
            "ApprovedMatchingConfiguration",
            update_error.call_args.args[1],
        )


if __name__ == "__main__":
    unittest.main()
