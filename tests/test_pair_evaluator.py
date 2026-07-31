import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from approved_matching_configuration import (
    parse_approved_matching_configuration,
)
from matching_criteria import ALL_CRITERIA, CRITERION_SCORE_FIELDS
from scoring.gates import GateResult, HardGateEvaluation
from scoring.pair_evaluator import (
    evaluate_property_requirement_pair,
    score_property_requirement_pair,
)
from scoring.qualification import MatchResultStatus


def matching_configuration(
    *,
    weights: dict[str, int] | None = None,
    mandatory_thresholds: dict[str, float] | None = None,
):
    weights = weights or {"locality": 1}
    mandatory_thresholds = mandatory_thresholds or {}
    return parse_approved_matching_configuration(
        {
            "version": 1,
            "criteria": [
                {
                    "criterion": criterion,
                    "weight": weights.get(criterion, 0),
                    "mandatory": criterion in mandatory_thresholds,
                    "mandatory_threshold": mandatory_thresholds.get(criterion),
                }
                for criterion in ALL_CRITERIA
            ],
        }
    )


def property_row() -> dict:
    return {
        "id": "prop-1",
        "listing_id": "listing-1",
        "full_address": "1 High Street",
        "website_url": "https://example.test/prop-1",
    }


def requirement_row() -> dict:
    return {
        "id": "req-1",
        "operator": "Aldi",
    }


def hard_gate_evaluation(keep: bool = True) -> HardGateEvaluation:
    return HardGateEvaluation(
        property_id="prop-1",
        listing_id="listing-1",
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
                details={
                    "property_status": "available" if keep else "withdrawn"
                },
            )
        ],
    )


def detailed_scores(**overrides) -> dict:
    scores = {}
    for score_field in CRITERION_SCORE_FIELDS.values():
        assessment_name = score_field.removesuffix("_score")
        scores[assessment_name] = {
            "criterion": assessment_name,
            "score": 8.0,
            "confidence": 0.9,
            "reason": [f"{assessment_name} meets the requirement"],
            "evidence": [f"{assessment_name} evidence"],
            "unknowns": [],
        }

    for assessment_name, override in overrides.items():
        if isinstance(override, dict):
            scores[assessment_name].update(override)
        else:
            scores[assessment_name]["score"] = override
    return scores


class FakeOutput:
    def __init__(self, value: dict):
        self.value = value

    def model_dump(self) -> dict:
        return self.value


class PairEvaluatorTests(unittest.IsolatedAsyncioTestCase):
    async def test_hard_gate_rejection_is_terminal_without_ai_scoring(self):
        pair_scorer = AsyncMock()

        result = await evaluate_property_requirement_pair(
            property_row(),
            requirement_row(),
            matching_configuration(),
            hard_gate_evaluator=lambda _property, _requirement: (
                hard_gate_evaluation(keep=False)
            ),
            pair_scorer=pair_scorer,
        )

        self.assertIs(
            result.result_status,
            MatchResultStatus.HARD_GATE_REJECTED,
        )
        self.assertFalse(result.hard_gate_evaluation.keep)
        self.assertEqual(result.detailed_scores, {})
        self.assertIsNone(result.overall_score)
        pair_scorer.assert_not_awaited()

    async def test_qualified_result_preserves_scores_confidence_and_details(self):
        scores = detailed_scores(
            micro_location_fit={
                "score": 7.25,
                "confidence": 0.55,
                "reason": ["Micro-location evidence is mixed"],
                "evidence": ["Only a broad town location is available"],
                "unknowns": ["Pedestrian footfall is unknown"],
            },
            locality_fit=8.0,
            parking_space_fit=6.0,
        )

        result = await evaluate_property_requirement_pair(
            property_row(),
            requirement_row(),
            matching_configuration(
                weights={"locality": 3, "parking": 1},
            ),
            hard_gate_evaluator=lambda _property, _requirement: (
                hard_gate_evaluation()
            ),
            pair_scorer=AsyncMock(return_value=scores),
        )

        self.assertIs(result.result_status, MatchResultStatus.QUALIFIED)
        self.assertEqual(result.overall_score, 75.0)
        self.assertEqual(result.criterion_scores["micro_location"], 7.25)
        self.assertEqual(
            result.criterion_confidences["micro_location"],
            0.55,
        )
        self.assertEqual(
            result.detailed_scores["micro_location_fit"],
            {
                "criterion": "micro_location_fit",
                "score": 7.25,
                "confidence": 0.55,
                "reason": ["Micro-location evidence is mixed"],
                "evidence": ["Only a broad town location is available"],
                "unknowns": ["Pedestrian footfall is unknown"],
            },
        )
        self.assertEqual(len(result.criterion_scores), 14)
        self.assertEqual(len(result.criterion_confidences), 14)

    async def test_mandatory_rejection_retains_its_meaningful_overall_score(self):
        result = await evaluate_property_requirement_pair(
            property_row(),
            requirement_row(),
            matching_configuration(
                mandatory_thresholds={"outside_space": 8.5},
            ),
            hard_gate_evaluator=lambda _property, _requirement: (
                hard_gate_evaluation()
            ),
            pair_scorer=AsyncMock(
                return_value=detailed_scores(outside_space_fit=8.49)
            ),
        )

        self.assertIs(
            result.result_status,
            MatchResultStatus.MANDATORY_CRITERIA_REJECTED,
        )
        self.assertEqual(
            result.failed_mandatory_criteria,
            ("outside_space",),
        )
        self.assertEqual(result.overall_score, 80.0)

    async def test_scoring_failure_returns_a_terminal_ai_failure(self):
        async def fail_scoring(_property, _requirement):
            raise RuntimeError("provider unavailable")

        result = await evaluate_property_requirement_pair(
            property_row(),
            requirement_row(),
            matching_configuration(),
            hard_gate_evaluator=lambda _property, _requirement: (
                hard_gate_evaluation()
            ),
            pair_scorer=fail_scoring,
        )

        self.assertIs(
            result.result_status,
            MatchResultStatus.AI_SCORING_FAILED,
        )
        self.assertEqual(result.error, "provider unavailable")
        self.assertEqual(result.detailed_scores, {})
        self.assertIsNone(result.overall_score)

    async def test_exhausted_group_retry_becomes_a_terminal_ai_failure(self):
        agent = SimpleNamespace(
            run=AsyncMock(side_effect=RuntimeError("provider unavailable"))
        )

        with patch(
            "scoring.pair_evaluator.create_scoring_agent",
            return_value=agent,
        ), patch(
            "scoring.pair_evaluator.build_google_maps_tools",
            return_value=[],
        ), patch(
            "scoring.pair_evaluator.format_user_prompt",
            return_value="score this pair",
        ), patch(
            "scoring.pair_evaluator.asyncio.sleep",
            new=AsyncMock(),
        ) as sleep:
            result = await evaluate_property_requirement_pair(
                property_row(),
                requirement_row(),
                matching_configuration(),
                hard_gate_evaluator=lambda _property, _requirement: (
                    hard_gate_evaluation()
                ),
            )

        self.assertIs(
            result.result_status,
            MatchResultStatus.AI_SCORING_FAILED,
        )
        self.assertIn("Too many errors in location scoring", result.error)
        self.assertEqual(agent.run.await_count, 3)
        self.assertEqual(sleep.await_count, 2)

    async def test_existing_four_scoring_groups_combine_into_one_result(self):
        scores = detailed_scores()
        group_score_names = (
            (
                "locality_fit",
                "micro_location_fit",
                "transport_proximity_fit",
                "demand_signal_fit",
            ),
            (
                "property_size_fit",
                "outside_space_fit",
                "site_footprint_fit",
                "parking_space_fit",
                "building_type_fit",
            ),
            (
                "use_class_fit",
                "planning_restriction_fit",
                "current_use_fit",
            ),
            (
                "occupational_status_fit",
                "conversion_complexity_fit",
            ),
        )
        agents = [
            SimpleNamespace(
                run=AsyncMock(
                    return_value=SimpleNamespace(
                        output=FakeOutput(
                            {name: scores[name] for name in group_names}
                        )
                    )
                )
            )
            for group_names in group_score_names
        ]

        with patch(
            "scoring.pair_evaluator.create_scoring_agent",
            side_effect=agents,
        ) as create_agent, patch(
            "scoring.pair_evaluator.build_google_maps_tools",
            return_value=["maps-tool"],
        ) as build_maps_tools, patch(
            "scoring.pair_evaluator.format_user_prompt",
            return_value="score this pair",
        ):
            result = await score_property_requirement_pair(
                property_row(),
                requirement_row(),
            )

        self.assertEqual(result, scores)
        self.assertEqual(create_agent.call_count, 4)
        build_maps_tools.assert_called_once_with()

        first_tools = create_agent.call_args_list[0].kwargs["tools"]
        remaining_tools = [
            call.kwargs["tools"]
            for call in create_agent.call_args_list[1:]
        ]
        self.assertEqual(first_tools, ["maps-tool"])
        self.assertEqual(remaining_tools, [None, None, None])

    def test_terminal_evaluation_has_no_workflow_identifiers(self):
        from scoring.pair_evaluator import PairEvaluation

        field_names = set(PairEvaluation.__dataclass_fields__)

        self.assertNotIn("task_id", field_names)
        self.assertNotIn("run_id", field_names)
        self.assertNotIn("progress", field_names)


if __name__ == "__main__":
    unittest.main()
