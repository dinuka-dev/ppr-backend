import unittest
from collections import Counter
from unittest.mock import AsyncMock, call, patch

import match
from matching_criteria import ALL_CRITERIA, CRITERION_SCORE_FIELDS, UNIVERSAL_CRITERIA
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

def approved_configuration(
    weighted_criterion: str = "micro_location",
    mandatory_thresholds: dict[str, float] | None = None,
) -> dict:
    if mandatory_thresholds is None:
        mandatory_thresholds = {
            criterion: 8.0
            for criterion in UNIVERSAL_CRITERIA
        }
    return {
        "version": 1,
        "criteria": [
            {
                "criterion": criterion,
                "weight": 1 if criterion == weighted_criterion else 0,
                "mandatory": criterion in mandatory_thresholds,
                "mandatory_threshold": mandatory_thresholds.get(criterion),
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
    async def test_fresh_task_fails_before_scoring_with_each_invalid_configuration(
        self,
    ):
        incomplete = approved_configuration()
        incomplete["criteria"].pop()

        duplicate = approved_configuration()
        duplicate["criteria"][-1]["criterion"] = "locality"

        unknown = approved_configuration()
        unknown["criteria"][-1]["criterion"] = "loading_bays"

        all_zero = approved_configuration()
        for criterion in all_zero["criteria"]:
            criterion["weight"] = 0

        invalid_configurations = {
            "malformed": (
                "not-an-object",
                "valid dictionary",
            ),
            "incomplete": (
                incomplete,
                "invalid approved criterion coverage",
            ),
            "duplicate": (
                duplicate,
                "duplicate criteria: locality",
            ),
            "unknown": (
                unknown,
                "unknown criteria: loading_bays",
            ),
            "all-zero": (
                all_zero,
                "at least one criterion weight must be greater than zero",
            ),
        }

        for task_id, (case_name, case) in enumerate(
            invalid_configurations.items(),
            start=9,
        ):
            configuration, expected_error = case
            with self.subTest(case=case_name), patch(
                "match.utils.db.update_matching_task_status"
            ) as update_status, patch(
                "match.utils.db.update_matching_task_error"
            ) as update_error, patch(
                "match.utils.db.get_properties_by_ids"
            ) as get_properties:
                await match.run_matching_task(
                    {
                        "id": task_id,
                        "requirement_id": "req-1",
                        "property_ids": ["prop-1"],
                        "approved_matching_configuration": configuration,
                    }
                )

                update_status.assert_has_calls([
                    call(task_id, "running"),
                    call(task_id, "failed"),
                ])
                get_properties.assert_not_called()
                update_error.assert_called_once()
                self.assertIn(
                    expected_error,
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

    async def test_fresh_task_uses_one_configuration_for_qualification_and_ranking(
        self,
    ):
        properties = [
            property_row("mandatory-zero-weight-fail"),
            property_row("optional-high-rank"),
            property_row("optional-low-rank"),
        ]
        scores_by_property = {
            "mandatory-zero-weight-fail": combined_scores(
                locality_fit=1.0,
                outside_space_fit=8.49,
                parking_space_fit=10.0,
            ),
            "optional-high-rank": combined_scores(
                locality_fit=1.0,
                outside_space_fit=8.5,
                parking_space_fit=9.0,
            ),
            "optional-low-rank": combined_scores(
                locality_fit=1.0,
                outside_space_fit=9.0,
                parking_space_fit=4.0,
            ),
        }

        async def score_property(_req_id, prop_id):
            return scores_by_property[prop_id]

        configuration = approved_configuration(
            weighted_criterion="parking",
            mandatory_thresholds={"outside_space": 8.5},
        )
        with patch("match.utils.db.update_matching_task_status") as update_status, \
             patch("match.utils.db.get_properties_by_ids", return_value=properties), \
             patch("match.utils.db.get_requirement_by_id", return_value=requirement_row()), \
             patch("match.utils.db.update_matching_task_progress_total") as update_total, \
             patch("match.utils.db.update_matching_task_progress_done") as update_done, \
             patch(
                 "match.utils.db.upsert_matching_score_rows",
                 return_value=[301, 302, 303],
             ) as upsert_scores, \
             patch(
                 "match.evaluate_hard_gates",
                 side_effect=lambda prop, _req: hard_gate_eval(prop["id"]),
             ), \
             patch(
                 "match.score_a_property",
                 new=AsyncMock(side_effect=score_property),
             ):
            await match.run_matching_task(
                {
                    "id": 13,
                    "requirement_id": "req-1",
                    "property_ids": [
                        "mandatory-zero-weight-fail",
                        "optional-high-rank",
                        "optional-low-rank",
                    ],
                    "approved_matching_configuration": configuration,
                }
            )

        update_total.assert_called_once_with(13, 3)
        self.assertEqual(update_done.call_args.args, (13, 3))
        update_status.assert_any_call(13, "completed")
        persisted_rows = {
            row["property_id"]: row
            for row in upsert_scores.call_args.args[0]
        }

        rejected = persisted_rows["mandatory-zero-weight-fail"]
        self.assertEqual(
            rejected["result_status"],
            "mandatory_criteria_rejected",
        )
        self.assertEqual(rejected["score"], 100.0)

        high_rank = persisted_rows["optional-high-rank"]
        low_rank = persisted_rows["optional-low-rank"]
        self.assertEqual(high_rank["result_status"], "qualified")
        self.assertEqual(low_rank["result_status"], "qualified")
        self.assertEqual(high_rank["score"], 90.0)
        self.assertEqual(low_rank["score"], 40.0)
        self.assertGreater(high_rank["score"], low_rank["score"])

        self.assertEqual(
            {
                criterion["criterion"]: criterion["weight"]
                for criterion in configuration["criteria"]
            }["outside_space"],
            0,
        )
        self.assertEqual(
            {
                criterion["criterion"]: criterion["mandatory"]
                for criterion in configuration["criteria"]
            }["parking"],
            False,
        )
        self.assertEqual(
            set(CRITERION_SCORE_FIELDS),
            set(ALL_CRITERIA),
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
