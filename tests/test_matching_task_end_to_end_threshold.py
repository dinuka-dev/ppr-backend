import unittest
from collections import Counter
from unittest.mock import AsyncMock, call, patch

import match
from matching_criteria import ALL_CRITERIA, UNIVERSAL_CRITERIA
from scoring.gates import GateResult, HardGateEvaluation


SCORE_CRITERIA = [
    "locality_fit",
    "micro_location_fit",
    "transport_proximity_fit",
    "demand_signal_fit",
    "property_size_fit",
    "outside_space_fit",
    "site_footprint_fit",
    "parking_space_fit",
    "building_type_fit",
    "use_class_fit",
    "planning_restriction_fit",
    "current_use_fit",
    "occupational_status_fit",
    "conversion_complexity_fit",
]

def approved_configuration(weighted_criterion: str = "micro_location") -> dict:
    return {
        "version": 1,
        "criteria": [
            {
                "criterion": criterion,
                "weight": 1 if criterion == weighted_criterion else 0,
                "mandatory": criterion in UNIVERSAL_CRITERIA,
                "mandatory_threshold": (
                    8.0 if criterion in UNIVERSAL_CRITERIA else None
                ),
            }
            for criterion in ALL_CRITERIA
        ],
    }


def property_row(property_id: str) -> dict:
    return {
        "id": property_id,
        "listing_id": f"listing-{property_id}",
        "full_address": f"{property_id} High Street",
        "website_url": f"https://example.test/{property_id}",
    }


def requirement_row() -> dict:
    return {
        "id": "req-1",
        "operator": "Aldi",
    }


def hard_gate_eval(property_id: str, keep: bool = True) -> HardGateEvaluation:
    return HardGateEvaluation(
        property_id=property_id,
        listing_id=f"listing-{property_id}",
        requirement_id="req-1",
        operator="Aldi",
        keep=keep,
        rejected_by=[] if keep else ["status"],
        gates=[
            GateResult(
                gate="status",
                status="pass" if keep else "fail",
                reason=(
                    "property is available"
                    if keep
                    else "property is not available"
                ),
                details={"property_status": "available" if keep else "withdrawn"},
            )
        ],
    )


def combined_scores(**overrides) -> dict:
    scores = {
        criterion: {
            "criterion": criterion,
            "score": 8.0,
            "confidence": 0.9,
            "reason": [f"{criterion} meets the requirement"],
            "evidence": [f"{criterion} evidence"],
            "unknowns": [],
        }
        for criterion in SCORE_CRITERIA
    }
    for criterion, override in overrides.items():
        if isinstance(override, dict):
            scores[criterion].update(override)
        else:
            scores[criterion]["score"] = override
    return scores


class MatchingTaskEndToEndThresholdTests(unittest.IsolatedAsyncioTestCase):
    async def test_fresh_task_fails_before_scoring_with_malformed_configuration(
        self,
    ):
        with patch(
            "match.utils.db.update_matching_task_status"
        ) as update_status, patch(
            "match.utils.db.update_matching_task_error"
        ) as update_error, patch(
            "match.utils.db.get_properties_by_ids"
        ) as get_properties:
            await match.run_matching_task(
                {
                    "id": 9,
                    "requirement_id": "req-1",
                    "property_ids": ["prop-1"],
                    "approved_matching_configuration": {
                        "version": 1,
                        "criteria": [],
                    },
                }
            )

        update_status.assert_has_calls([
            call(9, "running"),
            call(9, "failed"),
        ])
        get_properties.assert_not_called()
        update_error.assert_called_once()
        self.assertIn(
            "invalid approved criterion coverage",
            update_error.call_args.args[1],
        )

    async def test_fresh_task_persists_all_four_result_statuses(self):
        properties = [
            property_row("qualified"),
            property_row("hard-gate-fail"),
            property_row("mandatory-fail"),
            property_row("ai-fail"),
        ]
        scores_by_property = {
            "qualified": combined_scores(),
            "mandatory-fail": combined_scores(
                micro_location_fit={
                    "score": 7.5,
                    "confidence": 0.55,
                    "reason": ["Micro-location evidence is too weak"],
                    "evidence": ["The listing gives only a broad town name"],
                    "unknowns": ["Exact pedestrian footfall is unknown"],
                }
            ),
            "ai-fail": None,
        }

        async def score_property(_req_id, prop_id):
            return scores_by_property[prop_id]

        with patch("match.utils.db.update_matching_task_status") as update_status, \
             patch("match.utils.db.get_properties_by_ids", return_value=properties), \
             patch("match.utils.db.get_requirement_by_id", return_value=requirement_row()), \
             patch("match.utils.db.update_matching_task_progress_total") as update_total, \
             patch("match.utils.db.update_matching_task_progress_done") as update_done, \
             patch(
                 "match.utils.db.upsert_matching_score_rows",
                 return_value=[101, 102, 103, 104],
             ) as upsert_scores, \
             patch(
                 "match.evaluate_hard_gates",
                 side_effect=lambda prop, _req: hard_gate_eval(
                     prop["id"],
                     keep=prop["id"] != "hard-gate-fail",
                 ),
             ), \
             patch(
                 "match.score_a_property",
                 new=AsyncMock(side_effect=score_property),
             ) as score_property_mock, \
             patch(
                 "match.calculate_weighted_score",
                 side_effect=lambda row, _weights: {
                     "qualified": 91.0,
                     "mandatory-fail": 73.5,
                 }[row["property_id"]],
             ) as calculate_score:
            await match.run_matching_task(
                {
                    "id": 10,
                    "requirement_id": "req-1",
                    "property_ids": [
                        "qualified",
                        "hard-gate-fail",
                        "mandatory-fail",
                        "ai-fail",
                    ],
                    "approved_matching_configuration": approved_configuration(),
                }
            )

        update_total.assert_called_once_with(10, 4)
        self.assertEqual(update_done.call_args.args, (10, 4))
        update_status.assert_any_call(10, "running")
        update_status.assert_any_call(10, "completed")
        self.assertEqual(calculate_score.call_count, 2)
        upsert_scores.assert_called_once()

        persisted_rows = {
            row["property_id"]: row
            for row in upsert_scores.call_args.args[0]
        }
        self.assertEqual(len(upsert_scores.call_args.args[0]), 4)
        self.assertEqual(len(persisted_rows), 4)
        self.assertEqual(
            Counter(
                row["result_status"]
                for row in upsert_scores.call_args.args[0]
            ),
            {
                "qualified": 1,
                "hard_gate_rejected": 1,
                "mandatory_criteria_rejected": 1,
                "ai_scoring_failed": 1,
            },
        )
        self.assertEqual(set(persisted_rows), {
            "qualified",
            "hard-gate-fail",
            "mandatory-fail",
            "ai-fail",
        })

        qualified_row = persisted_rows["qualified"]
        self.assertEqual(qualified_row["result_status"], "qualified")
        self.assertEqual(qualified_row["task_id"], 10)
        self.assertEqual(qualified_row["score"], 91.0)

        hard_gate_row = persisted_rows["hard-gate-fail"]
        self.assertEqual(hard_gate_row["result_status"], "hard_gate_rejected")
        self.assertFalse(hard_gate_row["hard_gate_passed"])
        self.assertEqual(hard_gate_row["hard_gate_rejected_by"], ["status"])
        self.assertEqual(
            hard_gate_row["hard_gates"][0],
            {
                "gate": "status",
                "status": "fail",
                "reason": "property is not available",
                "details": {"property_status": "withdrawn"},
            },
        )

        mandatory_row = persisted_rows["mandatory-fail"]
        self.assertEqual(
            mandatory_row["result_status"],
            "mandatory_criteria_rejected",
        )
        self.assertEqual(mandatory_row["score"], 73.5)
        self.assertEqual(mandatory_row["micro_location_fit_score"], 7.5)
        self.assertEqual(
            mandatory_row["detailed_scores"]["micro_location_fit"],
            {
                "criterion": "micro_location_fit",
                "score": 7.5,
                "confidence": 0.55,
                "reason": ["Micro-location evidence is too weak"],
                "evidence": ["The listing gives only a broad town name"],
                "unknowns": ["Exact pedestrian footfall is unknown"],
            },
        )

        ai_failed_row = persisted_rows["ai-fail"]
        self.assertEqual(ai_failed_row["result_status"], "ai_scoring_failed")
        self.assertTrue(ai_failed_row["hard_gate_passed"])
        self.assertFalse(ai_failed_row["success"])
        self.assertNotIn("error", ai_failed_row)
        self.assertNotIn("score", ai_failed_row)

        scored_property_ids = [
            call.args[1]
            for call in score_property_mock.await_args_list
        ]
        self.assertNotIn("hard-gate-fail", scored_property_ids)
        self.assertEqual(scored_property_ids.count("ai-fail"), 2)

    async def test_fresh_task_completes_with_zero_qualified_matches(self):
        properties = [property_row("micro-fail"), property_row("demand-fail")]
        scores_by_property = {
            "micro-fail": combined_scores(micro_location_fit=7.5),
            "demand-fail": combined_scores(demand_signal_fit=7.0),
        }

        async def score_property(_req_id, prop_id):
            return scores_by_property[prop_id]

        with patch("match.utils.db.update_matching_task_status") as update_status, \
             patch("match.utils.db.get_properties_by_ids", return_value=properties), \
             patch("match.utils.db.get_requirement_by_id", return_value=requirement_row()), \
             patch("match.utils.db.update_matching_task_progress_total") as update_total, \
             patch("match.utils.db.update_matching_task_progress_done") as update_done, \
             patch(
                 "match.utils.db.upsert_matching_score_rows",
                 return_value=[201, 202],
             ) as upsert_scores, \
             patch("match.evaluate_hard_gates", side_effect=lambda prop, _req: hard_gate_eval(prop["id"])), \
             patch("match.score_a_property", new=AsyncMock(side_effect=score_property)), \
             patch("match.calculate_weighted_score", return_value=70.0) as calculate_score:
            await match.run_matching_task(
                {
                    "id": 11,
                    "requirement_id": "req-1",
                    "property_ids": ["micro-fail", "demand-fail"],
                    "approved_matching_configuration": approved_configuration(),
                }
            )

        update_total.assert_called_once_with(11, 2)
        self.assertEqual(update_done.call_args.args, (11, 2))
        update_status.assert_any_call(11, "running")
        update_status.assert_any_call(11, "completed")
        self.assertEqual(calculate_score.call_count, 2)
        upsert_scores.assert_called_once()
        persisted_rows = upsert_scores.call_args.args[0]
        self.assertEqual(len(persisted_rows), 2)
        self.assertEqual(
            {row["result_status"] for row in persisted_rows},
            {"mandatory_criteria_rejected"},
        )

    async def test_task_fails_when_persisted_count_is_incomplete(self):
        properties = [property_row("qualified")]

        with patch("match.utils.db.update_matching_task_status") as update_status, \
             patch("match.utils.db.update_matching_task_error") as update_error, \
             patch("match.utils.db.get_properties_by_ids", return_value=properties), \
             patch("match.utils.db.get_requirement_by_id", return_value=requirement_row()), \
             patch("match.utils.db.update_matching_task_progress_total"), \
             patch("match.utils.db.update_matching_task_progress_done"), \
             patch("match.utils.db.upsert_matching_score_rows", return_value=[]), \
             patch(
                 "match.evaluate_hard_gates",
                 return_value=hard_gate_eval("qualified"),
             ), \
             patch(
                 "match.score_a_property",
                 new=AsyncMock(return_value=combined_scores()),
             ), \
             patch("match.calculate_weighted_score", return_value=91.0):
            await match.run_matching_task(
                {
                    "id": 12,
                    "requirement_id": "req-1",
                    "property_ids": ["qualified"],
                    "approved_matching_configuration": approved_configuration(),
                }
            )

        update_status.assert_any_call(12, "running")
        update_status.assert_any_call(12, "failed")
        self.assertFalse(
            any(
                status_call.args == (12, "completed")
                for status_call in update_status.call_args_list
            )
        )
        update_error.assert_called_once()
        self.assertIn(
            "Persisted result count does not match completed property count",
            update_error.call_args.args[1],
        )


if __name__ == "__main__":
    unittest.main()
