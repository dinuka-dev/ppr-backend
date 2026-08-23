import asyncio
import json
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

import utils.db
from agents import configure_observability
from approved_matching_configuration import (
    parse_approved_matching_configuration,
)
from scoring.concurrency import (
    PROCESS_SCORING_LIMITER,
    ScoringConcurrencyLimiter,
)
from scoring.gates import evaluate_hard_gates
from scoring.pair_evaluator import (
    PairEvaluation,
    evaluate_property_requirement_pair,
    score_property_requirement_pair,
)
from scoring.qualification import MatchResultStatus
from utils.utils import build_matching_score_data, calculate_weighted_score


RequirementFirstPairEvaluator = Callable[
    [dict[str, Any]],
    Awaitable[PairEvaluation],
]


# Set this to an absolute .json file path to enable the temporary debug dump.
# Set it back to None to disable the dump.
REQUIREMENT_FIRST_DEBUG_RESULTS_PATH: str | None = None #"/Users/dinuka/Desktop/test-run-2.json"


def _save_requirement_first_debug_results(
    *,
    task_id: int | str | None,
    requirement: dict[str, Any],
    terminal_pairs: list[tuple[dict[str, Any], PairEvaluation]],
) -> None:
    """Save hard-gate survivors from one requirement-first matching run."""

    if REQUIREMENT_FIRST_DEBUG_RESULTS_PATH is None:
        return

    results = []
    for property_record, evaluation in terminal_pairs:
        if not evaluation.hard_gate_evaluation.keep:
            continue

        results.append(
            {
                "property": property_record,
                "result_status": evaluation.result_status.value,
                "overall_score": evaluation.overall_score,
                "failed_mandatory_criteria": list(
                    evaluation.failed_mandatory_criteria
                ),
                "hard_gates": evaluation.hard_gate_evaluation.to_dict(),
                "scores": evaluation.detailed_scores,
                "error": evaluation.error,
            }
        )

    debug_data = {
        "run_id": task_id,
        **requirement,
        "results": results,
    }
    output_path = Path(REQUIREMENT_FIRST_DEBUG_RESULTS_PATH)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with output_path.open("w", encoding="utf-8") as output_file:
        json.dump(
            debug_data,
            output_file,
            indent=2,
            ensure_ascii=False,
            default=str,
        )

    print(f"Saved requirement-first debug results to {output_path}")


async def score_a_property(req_id: str, prop_id: str):
    """Compatibility entry point for scoring one pair by database IDs."""

    try:
        requirement = utils.db.get_requirement_by_id(req_id)
        property_record = utils.db.get_property_by_id(prop_id)
        if not requirement or not property_record:
            print(
                "Requirement or property not found for IDs: "
                f"{req_id}, {prop_id}"
            )
            return None

        return await score_property_requirement_pair(
            property_record,
            requirement,
        )
    except Exception as error:
        print(f"Error scoring property {prop_id}: {error}")
        return None


def _build_requirement_first_score_row(
    *,
    task_id: int | str | None,
    requirement_id: str,
    property_record: dict[str, Any],
    evaluation: PairEvaluation,
) -> dict[str, Any]:
    """Adapt a workflow-neutral evaluation to existing score persistence."""

    data = build_matching_score_data(
        req_id=requirement_id,
        prop={
            "property": property_record,
            "hard_gate_eval": evaluation.hard_gate_evaluation.to_dict(),
        },
        combined_scores=(
            evaluation.detailed_scores
            if evaluation.scoring_succeeded
            else None
        ),
        task_id=task_id,
        success=(
            evaluation.result_status is not MatchResultStatus.AI_SCORING_FAILED
        ),
    )
    data["result_status"] = evaluation.result_status.value
    if evaluation.overall_score is not None:
        data["score"] = evaluation.overall_score
    return data


async def run_matching_task(
    task: dict = None,
    *,
    scoring_limiter: ScoringConcurrencyLimiter = PROCESS_SCORING_LIMITER,
):
    # Step 0: Prepare task data
    task_id = task.get("id", None)
    requirement_id = task.get("requirement_id", None)
    property_ids = task.get("property_ids", [])
    # Step 1: Update task status to "running" in DB
    utils.db.update_matching_task_status(task_id, "running")

    if not property_ids:
        utils.db.update_matching_task_status(task_id, "failed")
        utils.db.update_matching_task_error(
            task_id,
            "No property IDs provided for matching.",
        )
        print("No property IDs provided for matching.")
        return

    try:
        approved_configuration = parse_approved_matching_configuration(
            task.get("approved_matching_configuration")
        )
        properties = utils.db.get_properties_by_ids(property_ids)
        requirement = utils.db.get_requirement_by_id(requirement_id)
        await asyncio.to_thread(
            utils.db.update_matching_task_progress_total,
            task_id,
            len(properties),
        )

        if not requirement or not properties:
            utils.db.update_matching_task_status(task_id, "failed")
            utils.db.update_matching_task_error(
                task_id,
                "Requirement or properties not found.",
            )
            print(f"Requirement or properties not found for Task: {task_id}")
            return

        async def evaluate_pair(
            property_record: dict[str, Any],
        ) -> PairEvaluation:
            async def score_loaded_pair(
                _property_record: dict[str, Any],
                _requirement: dict[str, Any],
            ) -> dict[str, Any] | None:
                # Keep the accepted requirement-first mocking and ID boundary.
                return await score_a_property(
                    requirement_id,
                    property_record["id"],
                )

            async with scoring_limiter.scoring_slot():
                return await evaluate_property_requirement_pair(
                    property_record,
                    requirement,
                    approved_configuration,
                    hard_gate_evaluator=evaluate_hard_gates,
                    pair_scorer=score_loaded_pair,
                    score_calculator=calculate_weighted_score,
                )

        # Requirement-first keeps its existing batch-level retry decision:
        # retry whole pairs only when at most 30% fail their first AI scoring.
        retry_pairs: list[tuple[dict[str, Any], PairEvaluation]] = []
        terminal_pairs: list[tuple[dict[str, Any], PairEvaluation]] = []

        first_attempt_tasks = [
            _evaluate_property_with_identity(
                property_record,
                evaluate_pair,
            )
            for property_record in properties
        ]
        for completed_task in asyncio.as_completed(first_attempt_tasks):
            property_record, evaluation = await completed_task

            if (
                evaluation.result_status
                is MatchResultStatus.AI_SCORING_FAILED
            ):
                retry_pairs.append((property_record, evaluation))
                continue

            terminal_pairs.append((property_record, evaluation))
            await asyncio.to_thread(
                utils.db.update_matching_task_progress_done,
                task_id,
                len(terminal_pairs),
            )

        total_properties = len(properties)
        failed_count = len(retry_pairs)
        failure_percentage = (
            failed_count / total_properties * 100
            if total_properties > 0
            else 0
        )
        completely_failed_count = 0

        if failure_percentage > 30:
            print(
                f"Something went wrong {failed_count} properties failed "
                f"to score out of {total_properties} properties"
            )
            for property_record, evaluation in retry_pairs:
                terminal_pairs.append((property_record, evaluation))
                await asyncio.to_thread(
                    utils.db.update_matching_task_progress_done,
                    task_id,
                    len(terminal_pairs),
                )
            completely_failed_count = len(retry_pairs)
        else:
            retry_tasks = [
                _evaluate_property_with_identity(
                    property_record,
                    evaluate_pair,
                )
                for property_record, _evaluation in retry_pairs
            ]
            for completed_task in asyncio.as_completed(retry_tasks):
                property_record, evaluation = await completed_task
                if (
                    evaluation.result_status
                    is MatchResultStatus.AI_SCORING_FAILED
                ):
                    completely_failed_count += 1
                else:
                    print(evaluation)

                terminal_pairs.append((property_record, evaluation))
                await asyncio.to_thread(
                    utils.db.update_matching_task_progress_done,
                    task_id,
                    len(terminal_pairs),
                )

        hard_gate_failure_count = sum(
            evaluation.result_status
            is MatchResultStatus.HARD_GATE_REJECTED
            for _property, evaluation in terminal_pairs
        )
        print(f"Total Selected Properties: {total_properties}")
        print(f"Hard Gates Failed: {hard_gate_failure_count}")
        print(f"Failed to Score: {completely_failed_count}")

        try:
            _save_requirement_first_debug_results(
                task_id=task_id,
                requirement=requirement,
                terminal_pairs=terminal_pairs,
            )
        except Exception as error:
            print(f"Could not save requirement-first debug results: {error}")

        mandatory_threshold_failure_count = 0
        qualified_match_count = 0
        finalized_rows = []
        for property_record, evaluation in terminal_pairs:
            if (
                evaluation.result_status
                is MatchResultStatus.MANDATORY_CRITERIA_REJECTED
            ):
                mandatory_threshold_failure_count += 1
                print(
                    "Mandatory threshold failed for property "
                    f"{property_record.get('id')}: "
                    f"{list(evaluation.failed_mandatory_criteria)}"
                )

            if evaluation.qualified:
                qualified_match_count += 1

            finalized_rows.append(
                _build_requirement_first_score_row(
                    task_id=task_id,
                    requirement_id=requirement_id,
                    property_record=property_record,
                    evaluation=evaluation,
                )
            )

        if len(finalized_rows) != total_properties:
            raise RuntimeError(
                "Finalized result count does not match completed property count: "
                f"{len(finalized_rows)} != {total_properties}"
            )

        persisted_score_ids = await asyncio.to_thread(
            utils.db.upsert_matching_score_rows,
            finalized_rows,
        )
        if len(persisted_score_ids) != total_properties:
            raise RuntimeError(
                "Persisted result count does not match completed property count: "
                f"{len(persisted_score_ids)} != {total_properties}"
            )

        print(
            "Mandatory Threshold Failed: "
            f"{mandatory_threshold_failure_count}"
        )
        print(f"Qualified Matches: {qualified_match_count}")
        print(f"Persisted Matching Results: {len(persisted_score_ids)}")
        utils.db.update_matching_task_status(task_id, "completed")

    except Exception as error:
        print(f"Error processing matching task {task_id}: {error}")
        utils.db.update_matching_task_status(task_id, "failed")
        utils.db.update_matching_task_error(task_id, str(error))


async def _evaluate_property_with_identity(
    property_record: dict[str, Any],
    evaluator: RequirementFirstPairEvaluator,
) -> tuple[dict[str, Any], PairEvaluation]:
    return property_record, await evaluator(property_record)


async def matching(
    *,
    scoring_limiter: ScoringConcurrencyLimiter = PROCESS_SCORING_LIMITER,
):
    pending_tasks = utils.db.get_matching_tasks_by_status(
        "pending",
        task_type="normal",
    )
    print(
        f"Found {len(pending_tasks)} pending matching tasks in the database."
    )
    if not pending_tasks:
        return

    await run_matching_task(
        pending_tasks[0],
        scoring_limiter=scoring_limiter,
    )


if __name__ == "__main__":
    # configure_observability()
    asyncio.run(matching())
