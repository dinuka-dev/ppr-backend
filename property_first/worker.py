"""Evaluation and persistence for one property-first run."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from typing import Any

from approved_matching_configuration import (
    ApprovedMatchingConfiguration,
    parse_approved_matching_configuration,
)
from matching_criteria import CRITERION_SCORE_FIELDS
from property_first import database
from scoring.concurrency import (
    PROCESS_SCORING_LIMITER,
    ScoringConcurrencyLimiter,
)
from scoring.pair_evaluator import (
    PairEvaluation,
    evaluate_property_requirement_pair,
)


PropertyFirstPairEvaluator = Callable[
    [dict[str, Any], dict[str, Any], ApprovedMatchingConfiguration],
    Awaitable[PairEvaluation],
]


def _build_terminal_result_data(
    evaluation: PairEvaluation,
    property_record: dict[str, Any],
    requirement_record: dict[str, Any],
) -> dict[str, Any]:
    """Adapt a workflow-neutral pair result to property-first persistence."""

    hard_gate_data = evaluation.hard_gate_evaluation.to_dict()
    result_data: dict[str, Any] = {
        "result_status": evaluation.result_status.value,
        "hard_gate_passed": evaluation.hard_gate_evaluation.keep,
        "hard_gate_rejected_by": list(
            evaluation.hard_gate_evaluation.rejected_by
        ),
        "hard_gates": hard_gate_data["gates"],
        "overall_score": (
            evaluation.overall_score
            if evaluation.scoring_succeeded
            else None
        ),
        "detailed_scores": (
            evaluation.detailed_scores
            if evaluation.scoring_succeeded
            else {}
        ),
        "failed_mandatory_criteria": list(
            evaluation.failed_mandatory_criteria
        ),
        "error": evaluation.error,
        "evaluated_property_updated_at": property_record.get("updated_at"),
        "evaluated_requirement_updated_at": requirement_record.get(
            "updated_at"
        ),
    }

    for criterion, score_field in CRITERION_SCORE_FIELDS.items():
        result_data[score_field] = (
            evaluation.criterion_scores.get(criterion)
            if evaluation.scoring_succeeded
            else None
        )
        result_data[f"{score_field}_confidence"] = (
            evaluation.criterion_confidences.get(criterion)
            if evaluation.scoring_succeeded
            else None
        )

    return result_data


async def process_property_first_run(
    run_id: int,
    *,
    pair_evaluator: PropertyFirstPairEvaluator | None = None,
    scoring_limiter: ScoringConcurrencyLimiter = PROCESS_SCORING_LIMITER,
) -> str:
    """Evaluate and durably persist every pending pair in one frozen run.

    Pair-level AI exhaustion is a normal terminal result. Any exception that
    prevents the remaining workload from being processed is instead recorded
    as a run-level failure, leaving its unprocessed result rows pending.
    """

    if pair_evaluator is None:
        pair_evaluator = evaluate_property_requirement_pair

    try:
        database.mark_property_first_run_running(run_id)
        work = database.load_property_first_run_work(run_id)
        property_record = work["property"]

        async def evaluate_and_persist(pending_result: dict[str, Any]) -> None:
            requirement_record = pending_result["requirement"]
            matching_configuration = parse_approved_matching_configuration(
                pending_result["matching_configuration_snapshot"]
            )
            async with scoring_limiter.scoring_slot():
                evaluation = await pair_evaluator(
                    property_record,
                    requirement_record,
                    matching_configuration,
                )
            terminal_result_data = _build_terminal_result_data(
                evaluation,
                property_record,
                requirement_record,
            )
            database.persist_terminal_property_first_result(
                run_id,
                pending_result["id"],
                terminal_result_data,
            )

        evaluation_tasks = [
            asyncio.create_task(evaluate_and_persist(pending_result))
            for pending_result in work["pending_results"]
        ]
        try:
            for completed_task in asyncio.as_completed(evaluation_tasks):
                await completed_task
        finally:
            for evaluation_task in evaluation_tasks:
                if not evaluation_task.done():
                    evaluation_task.cancel()
            if evaluation_tasks:
                await asyncio.gather(
                    *evaluation_tasks,
                    return_exceptions=True,
                )

        database.complete_property_first_run(run_id)
        return "completed"
    except Exception as error:
        database.fail_property_first_run(run_id, str(error))
        return "failed"


async def poll_property_first_runs(
    *,
    pair_evaluator: PropertyFirstPairEvaluator | None = None,
    scoring_limiter: ScoringConcurrencyLimiter = PROCESS_SCORING_LIMITER,
) -> str:
    """Claim and process no more than one predictably selected run."""

    selected_run = database.claim_next_property_first_run()
    if selected_run is None:
        return "idle"

    return await process_property_first_run(
        int(selected_run["id"]),
        pair_evaluator=pair_evaluator,
        scoring_limiter=scoring_limiter,
    )
