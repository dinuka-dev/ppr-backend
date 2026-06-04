import asyncio

import utils.db
from scoring.qualification import evaluate_match_qualification
from utils.utils import get_matching_scores_by_task_id, calculate_weighted_score

MAX_REPEAT_ERRORS = 3


def get_qualified_source_scores(source_scores: list[dict]) -> list[dict]:
    return [
        score_row
        for score_row in source_scores
        if evaluate_match_qualification(score_row).qualified
    ]


async def process_a_score(score_row: dict, new_weights: dict, task_id: int) -> dict:
    # Step 1: Remove "id" from the row if it exists
    new_row = dict(score_row)
    new_row.pop("id", None)
    new_row.pop("created_at", None)
    new_row.pop("updated_at", None)

    # Step 2: Calculate new weighted score using the new weights
    new_score = calculate_weighted_score(new_row, new_weights)
    new_row["score"] = new_score
    new_row["task_id"] = task_id
    return new_row


async def run_weight_adjusted_task(task: dict) -> None:
    task_id = task["id"]
    try:
        # Step 1: Prepare Task Data
        utils.db.update_matching_task_status(task_id, "running")
        new_weights = task["weights"]
        source_task_id = task["source_task_id"]
        source_scores = get_matching_scores_by_task_id(source_task_id)
        qualified_source_scores = get_qualified_source_scores(source_scores)
        utils.db.update_matching_task_progress_total(task_id, len(qualified_source_scores))
        skipped_count = len(source_scores) - len(qualified_source_scores)

        # Step 2: Process Each Score Row With New Weights
        processed_rows = []
        for score_row in qualified_source_scores:
            new_row = await process_a_score(score_row, new_weights, task_id)
            processed_rows.append(new_row)
        print(f"Qualified Source Rows: {len(qualified_source_scores)}")
        print(f"Skipped Unqualified Source Rows: {skipped_count}")
        print(f"All Rows Processed: {len(processed_rows)}")

        # Step 3: Update The Database
        if processed_rows:
            utils.db.insert_weight_adjusted_score_rows(processed_rows)
        utils.db.update_matching_task_progress_done(task_id, len(processed_rows))
        utils.db.update_matching_task_status(task_id, "completed")

    except Exception as e:
        print(f"Error processing task {task['id']}: {e}")
        utils.db.update_matching_task_status(task_id, "failed")
        utils.db.update_matching_task_error(task_id, str(e))


async def weight_adjustment():
    pending_tasks = utils.db.get_matching_tasks_by_status("pending", task_type="weights_adjusted")
    print(f"Found {len(pending_tasks)} pending weight adjustment tasks.")
    if len(pending_tasks) == 0:
        print("No pending weight adjustment tasks found. Exiting.")
        return
    
    task  = pending_tasks[0]
    await run_weight_adjusted_task(task)


if __name__ == "__main__":
    asyncio.run(weight_adjustment())
