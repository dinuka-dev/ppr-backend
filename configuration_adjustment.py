import asyncio

import utils.db
from approved_matching_configuration import (
    get_score_field_weights,
    parse_approved_matching_configuration,
)
from scoring.qualification import MatchResultStatus
from utils.utils import calculate_weighted_score, get_matching_scores_by_task_id


RERANKABLE_RESULT_STATUSES = {
    MatchResultStatus.QUALIFIED.value,
    MatchResultStatus.MANDATORY_CRITERIA_REJECTED.value,
}


def build_configuration_adjusted_score_row(
    score_row: dict,
    score_field_weights: dict[str, int],
    task_id: int,
) -> dict:
    """Copy and rerank one stored result for a configuration-adjusted task."""
    new_row = dict(score_row)
    new_row.pop("id", None)
    new_row.pop("created_at", None)
    new_row.pop("updated_at", None)
    new_row["task_id"] = task_id

    result_status = new_row.get("result_status")
    if hasattr(result_status, "value"):
        result_status = result_status.value
    new_row["result_status"] = result_status

    if result_status in RERANKABLE_RESULT_STATUSES:
        new_row["score"] = calculate_weighted_score(
            new_row,
            score_field_weights,
        )

    return new_row


async def run_configuration_adjusted_task(task: dict) -> None:
    task_id = task["id"]
    try:
        utils.db.update_matching_task_status(task_id, "running")
        approved_configuration = parse_approved_matching_configuration(
            task.get("approved_matching_configuration")
        )
        score_field_weights = get_score_field_weights(approved_configuration)
        source_task_id = task["source_task_id"]
        source_scores = get_matching_scores_by_task_id(source_task_id)
        source_result_count = len(source_scores)
        utils.db.update_matching_task_progress_total(task_id, source_result_count)

        processed_rows = [
            build_configuration_adjusted_score_row(
                score_row,
                score_field_weights,
                task_id,
            )
            for score_row in source_scores
        ]
        print(f"Source Results: {source_result_count}")
        print(f"Copied Results: {len(processed_rows)}")

        persisted_score_ids = await asyncio.to_thread(
            utils.db.upsert_matching_score_rows,
            processed_rows,
        )
        if len(persisted_score_ids) != source_result_count:
            raise RuntimeError(
                "Persisted result count does not match source result count: "
                f"{len(persisted_score_ids)} != {source_result_count}"
            )

        utils.db.update_matching_task_progress_done(
            task_id,
            len(persisted_score_ids),
        )
        utils.db.update_matching_task_status(task_id, "completed")

    except Exception as e:
        print(f"Error processing task {task['id']}: {e}")
        utils.db.update_matching_task_status(task_id, "failed")
        utils.db.update_matching_task_error(task_id, str(e))


async def configuration_adjustment() -> None:
    pending_tasks = utils.db.get_matching_tasks_by_status(
        "pending",
        task_type="configuration_adjusted",
    )
    print(f"Found {len(pending_tasks)} pending configuration adjustment tasks.")
    if not pending_tasks:
        print("No pending configuration adjustment tasks found. Exiting.")
        return

    task = pending_tasks[0]
    await run_configuration_adjusted_task(task)


if __name__ == "__main__":
    asyncio.run(configuration_adjustment())
