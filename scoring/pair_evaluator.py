"""Workflow-neutral evaluation of one property-requirement pair."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from agents import create_scoring_agent
from approved_matching_configuration import (
    ApprovedMatchingConfiguration,
    get_score_field_weights,
)
from matching_criteria import CRITERION_SCORE_FIELDS
from scoring.gates import HardGateEvaluation, evaluate_hard_gates
from scoring.qualification import (
    MatchResultStatus,
    evaluate_match_qualification,
)
from scoring.scoring_schemas import OUTPUT_SCHEMAS
from scoring.scoring_tools_optimized import build_google_maps_tools
from utils.prompts import SCORE_PROMPTS
from utils.utils import calculate_weighted_score, format_user_prompt


SCORING_GROUPS = (
    "location",
    "building_and_space",
    "planning_and_legal",
    "others",
)
MAX_AI_ATTEMPTS = 3
AI_RETRY_DELAY_SECONDS = 3.0

HardGateEvaluator = Callable[
    [dict[str, Any], dict[str, Any]],
    HardGateEvaluation,
]
PairScorer = Callable[
    [dict[str, Any], dict[str, Any]],
    Awaitable[dict[str, Any] | None],
]
ScoreCalculator = Callable[[dict[str, Any], dict[str, float]], float]


@dataclass(frozen=True)
class PairEvaluation:
    """The terminal, persistence-independent outcome for one evaluated pair."""

    result_status: MatchResultStatus
    hard_gate_evaluation: HardGateEvaluation
    detailed_scores: dict[str, Any] = field(default_factory=dict)
    criterion_scores: dict[str, float] = field(default_factory=dict)
    criterion_confidences: dict[str, float] = field(default_factory=dict)
    overall_score: float | None = None
    failed_mandatory_criteria: tuple[str, ...] = ()
    error: str | None = None

    @property
    def qualified(self) -> bool:
        return self.result_status is MatchResultStatus.QUALIFIED

    @property
    def scoring_succeeded(self) -> bool:
        return self.result_status in {
            MatchResultStatus.QUALIFIED,
            MatchResultStatus.MANDATORY_CRITERIA_REJECTED,
        }


def _build_criterion_values(
    detailed_scores: dict[str, Any],
) -> tuple[dict[str, float], dict[str, float]]:
    """Extract all canonical criterion scores and confidence values."""

    criterion_scores: dict[str, float] = {}
    criterion_confidences: dict[str, float] = {}

    for criterion, score_field in CRITERION_SCORE_FIELDS.items():
        assessment_name = score_field.removesuffix("_score")
        assessment = detailed_scores[assessment_name]
        criterion_scores[criterion] = assessment["score"]
        criterion_confidences[criterion] = assessment["confidence"]

    return criterion_scores, criterion_confidences


async def score_property_requirement_pair(
    property_record: dict[str, Any],
    requirement_record: dict[str, Any],
) -> dict[str, Any]:
    """Run the existing four scoring groups for already-loaded pair records."""

    group_results: dict[str, Any] = {}
    total_time_taken = 0.0
    property_id = property_record.get("id")

    for criteria_group in SCORING_GROUPS:
        start_time = time.time()
        tools = (
            build_google_maps_tools()
            if criteria_group == "location"
            else None
        )
        agent = create_scoring_agent(
            name=f"{criteria_group.capitalize()}ScoringAgent",
            instructions=SCORE_PROMPTS[criteria_group],
            output_type=OUTPUT_SCHEMAS[criteria_group],
            tools=tools,
        )
        user_prompt = format_user_prompt(
            property_record,
            requirement_record,
            criteria_group,
        )

        for attempt in range(1, MAX_AI_ATTEMPTS + 1):
            try:
                agent_result = await agent.run(user_prompt)
                break
            except Exception as error:
                print(
                    f"Error in {criteria_group} scoring agent for property "
                    f"{property_id} (attempt {attempt}/{MAX_AI_ATTEMPTS}): "
                    f"{error}"
                )
                if attempt >= MAX_AI_ATTEMPTS:
                    raise RuntimeError(
                        "Too many errors in "
                        f"{criteria_group} scoring for property {property_id}"
                    ) from error
                await asyncio.sleep(AI_RETRY_DELAY_SECONDS)

        group_results[criteria_group] = agent_result.output
        total_time_taken += time.time() - start_time

    print(
        "============ TOTAL TIME TAKEN FOR ALL CRITERIA: "
        f"{total_time_taken} seconds ============"
    )
    return {
        **group_results["location"].model_dump(),
        **group_results["building_and_space"].model_dump(),
        **group_results["planning_and_legal"].model_dump(),
        **group_results["others"].model_dump(),
    }


async def evaluate_property_requirement_pair(
    property_record: dict[str, Any],
    requirement_record: dict[str, Any],
    matching_configuration: ApprovedMatchingConfiguration,
    *,
    hard_gate_evaluator: HardGateEvaluator | None = None,
    pair_scorer: PairScorer | None = None,
    score_calculator: ScoreCalculator | None = None,
) -> PairEvaluation:
    """Evaluate one loaded pair through gates, AI scoring, and qualification."""

    if hard_gate_evaluator is None:
        hard_gate_evaluator = evaluate_hard_gates
    if pair_scorer is None:
        pair_scorer = score_property_requirement_pair
    if score_calculator is None:
        score_calculator = calculate_weighted_score

    hard_gate_evaluation = hard_gate_evaluator(
        property_record,
        requirement_record,
    )
    if not hard_gate_evaluation.keep:
        return PairEvaluation(
            result_status=MatchResultStatus.HARD_GATE_REJECTED,
            hard_gate_evaluation=hard_gate_evaluation,
        )

    try:
        detailed_scores = await pair_scorer(
            property_record,
            requirement_record,
        )
    except Exception as error:
        return PairEvaluation(
            result_status=MatchResultStatus.AI_SCORING_FAILED,
            hard_gate_evaluation=hard_gate_evaluation,
            error=str(error),
        )

    if detailed_scores is None:
        return PairEvaluation(
            result_status=MatchResultStatus.AI_SCORING_FAILED,
            hard_gate_evaluation=hard_gate_evaluation,
            error="AI scoring did not return a result.",
        )

    criterion_scores, criterion_confidences = _build_criterion_values(
        detailed_scores
    )
    score_fields = {
        CRITERION_SCORE_FIELDS[criterion]: score
        for criterion, score in criterion_scores.items()
    }
    qualification_row = {
        "success": True,
        "hard_gate_passed": True,
        **score_fields,
    }
    qualification = evaluate_match_qualification(
        qualification_row,
        matching_configuration,
    )
    overall_score = score_calculator(
        {
            "property_id": property_record.get("id"),
            **score_fields,
        },
        get_score_field_weights(matching_configuration),
    )

    return PairEvaluation(
        result_status=qualification.result_status,
        hard_gate_evaluation=hard_gate_evaluation,
        detailed_scores=detailed_scores,
        criterion_scores=criterion_scores,
        criterion_confidences=criterion_confidences,
        overall_score=overall_score,
        failed_mandatory_criteria=tuple(
            qualification.failed_mandatory_criteria
        ),
    )
