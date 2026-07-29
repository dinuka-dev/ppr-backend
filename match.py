import json
import asyncio
import time

from scoring.gates import (
    get_hard_gate_eval_for_property_id,
    summarize_evaluations,
    evaluate_hard_gates,
    HardGateEvaluation
)

import utils.db
from approved_matching_configuration import (
    get_score_field_weights,
    parse_approved_matching_configuration,
)
from agents import create_scoring_agent, configure_observability
from utils.prompts import SCORE_PROMPTS
from scoring.scoring_schemas import OUTPUT_SCHEMAS
# from scoring.scoring_tools import build_google_maps_tools
from scoring.scoring_tools_optimized import build_google_maps_tools
from scoring.qualification import MatchResultStatus, evaluate_match_qualification
from utils.utils import format_user_prompt, build_matching_score_data, calculate_weighted_score

MAX_REPEAT_ERRORS = 3
MATCHING_CONCURRENCY = 5


async def score_a_property(req_id: str, prop_id: str):
    try:
        # Step 1: Get [property, requirement] data from DB
        req = utils.db.get_requirement_by_id(req_id)
        prop = utils.db.get_property_by_id(prop_id)
        if not req or not prop:
            print(f"Requirement or property not found for IDs: {req_id}, {prop_id}")
            return None

        # Step 2: Start scoring for each criterion group
        criteria_groups = ["location", "building_and_space", "planning_and_legal", "others"]
        results: dict = {}
        total_time_taken = 0.0

        for criteria in criteria_groups:
            # Step 2.1: Prepare prompts and output schema for the criteria group
            start_time = time.time()
            system_prompt = SCORE_PROMPTS[criteria]
            user_prompt = format_user_prompt(prop, req, criteria)
            output_schema = OUTPUT_SCHEMAS[criteria]

            # Step 2.2: Load Tools
            tools = None
            if criteria == "location":
                tools = build_google_maps_tools()

            # Step 2.3: Create the scoring agent
            agent = create_scoring_agent(
                name=f"{criteria.capitalize()}ScoringAgent",
                instructions=system_prompt,
                output_type=output_schema,
                tools=tools
            )

            # Step 2.4: Run the agent and get the scores
            for attempt in range(1, MAX_REPEAT_ERRORS + 1):
                try:
                    agent_result = await agent.run(user_prompt)
                    break
                except Exception as e:
                    print(
                        f"Error in {criteria} scoring agent for property {prop_id} "
                        f"(attempt {attempt}/{MAX_REPEAT_ERRORS}): {e}"
                    )
                    if attempt >= MAX_REPEAT_ERRORS:
                        raise RuntimeError(
                            f"Too many errors in {criteria} scoring for property {prop_id}"
                        ) from e
                    await asyncio.sleep(3.0)
                
            results[criteria] = agent_result.output

            # Step 2.5: Optional Output the time taken and token usage
            end_time = time.time()
            time_taken = end_time - start_time
            total_time_taken += time_taken
            # print(f"------------ USAGE FOR {criteria.upper()} ------------")
            # print(f"- TIME TAKEN: {time_taken} seconds")
            # print(f"- TOKEN USAGE: {agent_result.usage()}")

        # Step 2.6: Total time taken for all criteria groups
        print(f"============ TOTAL TIME TAKEN FOR ALL CRITERIA: {total_time_taken} seconds ============")

        # Step 3: Combine results
        combined_scores = {
            **results["location"].model_dump(),
            **results["building_and_space"].model_dump(),
            **results["planning_and_legal"].model_dump(),
            **results["others"].model_dump(),
        }
        return combined_scores

    except Exception as e:
        print(f"Error scoring property {prop_id}: {e}")
        return None     


async def run_matching_task(task: dict = None):
    # Step 0: Prepare task data
    task_id = task.get("id", None)
    req_id = task.get("requirement_id", None)
    property_ids = task.get("property_ids", [])
    semaphore = asyncio.Semaphore(MATCHING_CONCURRENCY)

    # Step 1: Update task status to "running" in DB
    utils.db.update_matching_task_status(task_id, "running")

    # Step 2: Get properties and requirements from DB
    if not property_ids:
        utils.db.update_matching_task_status(task_id, "failed")
        utils.db.update_matching_task_error(task_id, "No property IDs provided for matching.")
        print("No property IDs provided for matching.")
        return

    try:
        approved_configuration = parse_approved_matching_configuration(
            task.get("approved_matching_configuration")
        )
        score_field_weights = get_score_field_weights(approved_configuration)
        properties = utils.db.get_properties_by_ids(property_ids)
        requirement = utils.db.get_requirement_by_id(req_id)
        await asyncio.to_thread(
            utils.db.update_matching_task_progress_total,
            task_id,
            len(properties),
        )
        
        if not requirement or not properties:
            utils.db.update_matching_task_status(task_id, "failed")
            utils.db.update_matching_task_error(task_id, "Requirement or properties not found.")
            print(f"Requirement or properties not found for Task: {task_id}")
            return
        
        # Step 3: Apply Hard Gates to filter out properties that don't meet minimum criteria
        hard_gate_evaluations: list[HardGateEvaluation] = []
        for prop in properties:
            res = evaluate_hard_gates(prop, requirement)
            hard_gate_evaluations.append(res)

        # Step 3.1: Optional - Show summary of hard gate evaluations
        # summary = summarize_evaluations(hard_gate_evaluations)
        # print(json.dumps(summary, indent=4))

        # Step 4: Link Hard Gate evaluation results to properties
        props_with_hard_gate_results = []
        for prop in properties:
            eval_result = get_hard_gate_eval_for_property_id(prop["id"], hard_gate_evaluations)
            props_with_hard_gate_results.append({"property": prop, "hard_gate_eval": eval_result.to_dict()})

        # Step 5: Start Scoring for properties that passed hard gates
        retry_properties = []
        ready_properties = []
        failed_properties = []
        completely_failed_count = 0

        # Step 5.1: Scoring First Attempt
        async def process_property(prop: dict):
            if prop["hard_gate_eval"]["keep"] == False:
                data = build_matching_score_data(
                    req_id=req_id,
                    prop=prop,
                    combined_scores=None,
                    task_id=task_id,
                    success=True,
                )
                return prop, data

            async with semaphore:
                combined_scores = await score_a_property(req_id, prop['property']['id'])

            if combined_scores is None:
                return prop, None

            data = build_matching_score_data(
                req_id=req_id,
                prop=prop,
                combined_scores=combined_scores,
                task_id=task_id,
                success=True,
            )
            return prop, data

        first_attempt_tasks = [
            process_property(prop)
            for prop in props_with_hard_gate_results
        ]

        for completed_task in asyncio.as_completed(first_attempt_tasks):
            prop, data = await completed_task

            if data is None:
                retry_properties.append(prop)
            else:
                ready_properties.append(data)

                await asyncio.to_thread(
                    utils.db.update_matching_task_progress_done,
                    task_id,
                    len(ready_properties),
                )

        # Step 7: Check for failed properties and retry if needed
        total_properties = len(properties)
        failed_count = len(retry_properties)
        as_a_percent = (failed_count / total_properties * 100) if total_properties > 0 else 0
        if as_a_percent > 30:
            print(f"Something went wrong {failed_count} properties failed to score out of {total_properties} properties")

            # Step 7.1: Add these as "failed" in DB and move on (instead of retrying) to avoid infinite loops and long delays
            for prop in retry_properties:
                data = build_matching_score_data(
                    req_id=req_id,
                    prop=prop,
                    combined_scores=None,
                    task_id=task_id,
                    success=False,
                )
                ready_properties.append(data)
                failed_properties.append(data)

                # Update progress in DB after each property is marked as failed
                await asyncio.to_thread(
                    utils.db.update_matching_task_progress_done,
                    task_id,
                    len(ready_properties),
                )

            completely_failed_count = len(failed_properties)

        else:
            # Step 7.2: Retry failed properties
            async def retry_property(prop: dict):
                async with semaphore:
                    combined_scores = await score_a_property(req_id, prop['property']['id'])

                if combined_scores is None:
                    data = build_matching_score_data(
                        req_id=req_id,
                        prop=prop,
                        combined_scores=None,
                        task_id=task_id,
                        success=False,
                    )
                    return data, True

                data = build_matching_score_data(
                    req_id=req_id,
                    prop=prop,
                    combined_scores=combined_scores,
                    task_id=task_id,
                    success=True,
                )
                return data, False

            retry_tasks = [
                retry_property(prop)
                for prop in retry_properties
            ]

            for completed_task in asyncio.as_completed(retry_tasks):
                data, failed = await completed_task

                if failed:
                    completely_failed_count += 1
                else:
                    print(data)

                ready_properties.append(data)

                await asyncio.to_thread(
                    utils.db.update_matching_task_progress_done,
                    task_id,
                    len(ready_properties),
                )

        # Step 8: Optional - Print summary of results
        hard_gate_failure_count = len([
            p for p in props_with_hard_gate_results
            if p["hard_gate_eval"]["keep"] == False
        ])
        ai_scoring_failure_count = completely_failed_count
        print(f"Total Selected Properties: {total_properties}")
        print(f"Hard Gates Failed: {hard_gate_failure_count}")
        print(f"Failed to Score: {ai_scoring_failure_count}")

        # Step 9: Finalize and persist one auditable result for every property
        mandatory_threshold_failure_count = 0
        qualified_match_count = 0
        finalized_rows = []
        for prop in ready_properties:
            qualification = evaluate_match_qualification(
                prop,
                approved_configuration,
            )
            prop["result_status"] = qualification.result_status.value

            if (
                qualification.result_status
                is MatchResultStatus.MANDATORY_CRITERIA_REJECTED
            ):
                mandatory_threshold_failure_count += 1
                print(
                    "Mandatory threshold failed for property "
                    f"{prop.get('property_id')}: "
                    f"{qualification.failed_mandatory_criteria}"
                )

            if qualification.qualified:
                qualified_match_count += 1

            if qualification.result_status in {
                MatchResultStatus.QUALIFIED,
                MatchResultStatus.MANDATORY_CRITERIA_REJECTED,
            }:
                prop["score"] = calculate_weighted_score(
                    prop,
                    score_field_weights,
                )

            finalized_rows.append(prop)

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

        print(f"Mandatory Threshold Failed: {mandatory_threshold_failure_count}")
        print(f"Qualified Matches: {qualified_match_count}")
        print(f"Persisted Matching Results: {len(persisted_score_ids)}")

        # Step 11: Update task status to "completed" in DB
        utils.db.update_matching_task_status(task_id, "completed")

    except Exception as e:
        print(f"Error processing matching task {task_id}: {e}")
        utils.db.update_matching_task_status(task_id, "failed")
        utils.db.update_matching_task_error(task_id, str(e))


async def matching():
    pending_tasks = utils.db.get_matching_tasks_by_status("pending", task_type="normal")
    print(f"Found {len(pending_tasks)} pending matching tasks in the database.")
    if not pending_tasks:
        return
    
    task = pending_tasks[0]
    await run_matching_task(task)


if __name__ == "__main__":
    configure_observability()
    asyncio.run(matching())
