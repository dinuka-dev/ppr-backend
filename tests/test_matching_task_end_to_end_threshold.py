import unittest
from unittest.mock import AsyncMock, patch

import match
from scoring.gates import HardGateEvaluation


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
        gates=[],
    )


def combined_scores(**overrides) -> dict:
    scores = {
        criterion: {
            "score": 8.0,
            "confidence": 0.9,
        }
        for criterion in SCORE_CRITERIA
    }
    for criterion, score in overrides.items():
        scores[criterion]["score"] = score
    return scores


class MatchingTaskEndToEndThresholdTests(unittest.IsolatedAsyncioTestCase):
    async def test_fresh_task_inserts_only_qualified_matches(self):
        properties = [property_row("qualified"), property_row("micro-fail")]
        scores_by_property = {
            "qualified": combined_scores(),
            "micro-fail": combined_scores(micro_location_fit=7.5),
        }

        async def score_property(_req_id, prop_id):
            return scores_by_property[prop_id]

        with patch("match.utils.db.update_matching_task_status") as update_status, \
             patch("match.utils.db.get_properties_by_ids", return_value=properties), \
             patch("match.utils.db.get_requirement_by_id", return_value=requirement_row()), \
             patch("match.utils.db.update_matching_task_progress_total") as update_total, \
             patch("match.utils.db.update_matching_task_progress_done") as update_done, \
             patch("match.utils.db.insert_matching_score") as insert_score, \
             patch("match.evaluate_hard_gates", side_effect=lambda prop, _req: hard_gate_eval(prop["id"])), \
             patch("match.score_a_property", new=AsyncMock(side_effect=score_property)), \
             patch("match.calculate_weighted_score", return_value=91.0) as calculate_score:
            await match.run_matching_task(
                {
                    "id": 10,
                    "requirement_id": "req-1",
                    "property_ids": ["qualified", "micro-fail"],
                    "weights": {"micro_location_fit_score": 1},
                }
            )

        update_total.assert_called_once_with(10, 2)
        self.assertEqual(update_done.call_args.args, (10, 2))
        update_status.assert_any_call(10, "running")
        update_status.assert_any_call(10, "completed")
        calculate_score.assert_called_once()
        insert_score.assert_called_once()

        inserted_row = insert_score.call_args.args[0]
        self.assertEqual(inserted_row["property_id"], "qualified")
        self.assertEqual(inserted_row["task_id"], 10)
        self.assertEqual(inserted_row["score"], 91.0)
        self.assertEqual(inserted_row["micro_location_fit_score"], 8.0)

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
             patch("match.utils.db.insert_matching_score") as insert_score, \
             patch("match.evaluate_hard_gates", side_effect=lambda prop, _req: hard_gate_eval(prop["id"])), \
             patch("match.score_a_property", new=AsyncMock(side_effect=score_property)), \
             patch("match.calculate_weighted_score") as calculate_score:
            await match.run_matching_task(
                {
                    "id": 11,
                    "requirement_id": "req-1",
                    "property_ids": ["micro-fail", "demand-fail"],
                    "weights": {"micro_location_fit_score": 1},
                }
            )

        update_total.assert_called_once_with(11, 2)
        self.assertEqual(update_done.call_args.args, (11, 2))
        update_status.assert_any_call(11, "running")
        update_status.assert_any_call(11, "completed")
        insert_score.assert_not_called()
        calculate_score.assert_not_called()


if __name__ == "__main__":
    unittest.main()
