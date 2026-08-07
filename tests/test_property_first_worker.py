import asyncio
import unittest
from datetime import UTC, datetime
from unittest.mock import MagicMock, patch

from matching_criteria import ALL_CRITERIA
from property_first.configuration import derive_equal_weight_configuration
from property_first.worker import (
    poll_property_first_runs,
    process_property_first_run,
)
from scoring.concurrency import ScoringConcurrencyLimiter
from scoring.gates import GateResult, HardGateEvaluation
from scoring.pair_evaluator import PairEvaluation
from scoring.qualification import MatchResultStatus
from tests.test_property_first_database import (
    suggested_matching_configuration,
)


def hard_gate_evaluation(
    requirement_id: str,
    *,
    keep: bool = True,
) -> HardGateEvaluation:
    return HardGateEvaluation(
        property_id="property-1",
        listing_id="listing-1",
        requirement_id=requirement_id,
        operator="Operator",
        keep=keep,
        rejected_by=[] if keep else ["availability"],
        gates=[
            GateResult(
                gate="availability",
                status="pass" if keep else "fail",
                reason="Available" if keep else "Unavailable",
            )
        ],
    )


def scored_evaluation(
    requirement_id: str,
    status: MatchResultStatus,
    *,
    overall_score: float,
    failed_mandatory_criteria: tuple[str, ...] = (),
) -> PairEvaluation:
    return PairEvaluation(
        result_status=status,
        hard_gate_evaluation=hard_gate_evaluation(requirement_id),
        detailed_scores={
            "locality_fit": {
                "score": 8.0,
                "confidence": 0.9,
                "explanation": "Good locality fit.",
            }
        },
        criterion_scores={criterion: 8.0 for criterion in ALL_CRITERIA},
        criterion_confidences={
            criterion: 0.9 for criterion in ALL_CRITERIA
        },
        overall_score=overall_score,
        failed_mandatory_criteria=failed_mandatory_criteria,
    )


def frozen_work(
    requirement_ids: list[str],
    *,
    name: str | None = None,
) -> dict:
    snapshot = derive_equal_weight_configuration(
        suggested_matching_configuration()
    ).model_dump(mode="json")
    property_updated_at = datetime(2026, 7, 30, 9, 0, tzinfo=UTC)

    return {
        "run": {
            "id": 41,
            "property_id": "property-1",
            "name": name,
            "status": "running",
            "progress_done": 0,
            "progress_total": len(requirement_ids),
        },
        "property": {
            "id": "property-1",
            "listing_id": "listing-1",
            "updated_at": property_updated_at,
        },
        "pending_results": [
            {
                "id": 100 + position,
                "matching_configuration_snapshot": snapshot,
                "requirement": {
                    "id": requirement_id,
                    "operator": "Operator",
                    "updated_at": datetime(
                        2026,
                        7,
                        30,
                        10,
                        position,
                        tzinfo=UTC,
                    ),
                },
            }
            for position, requirement_id in enumerate(
                requirement_ids,
                start=1,
            )
        ],
    }


class PropertyFirstRunWorkerTests(unittest.IsolatedAsyncioTestCase):
    async def test_pairs_overlap_with_bounded_immediate_persistence(self):
        work = frozen_work(["first", "second", "third", "fourth"])
        scoring_limiter = ScoringConcurrencyLimiter(2)
        allow_remaining_to_finish = asyncio.Event()
        events = []
        active_evaluations = 0
        maximum_active_evaluations = 0

        async def evaluator(_property, requirement, _configuration):
            nonlocal active_evaluations, maximum_active_evaluations

            requirement_id = requirement["id"]
            active_evaluations += 1
            maximum_active_evaluations = max(
                maximum_active_evaluations,
                active_evaluations,
            )
            events.append(("started", requirement_id))
            try:
                if requirement_id == "first":
                    await asyncio.sleep(0)
                else:
                    await allow_remaining_to_finish.wait()
                events.append(("finished", requirement_id))
                return scored_evaluation(
                    requirement_id,
                    MatchResultStatus.QUALIFIED,
                    overall_score=80.0,
                )
            finally:
                active_evaluations -= 1

        def persist_result(_run_id, result_id, _result_data):
            requirement_id = work["pending_results"][result_id - 101][
                "requirement"
            ]["id"]
            events.append(("persisted", requirement_id))
            if requirement_id == "first":
                allow_remaining_to_finish.set()
            return result_id - 100

        with patch(
            "property_first.worker.database.mark_property_first_run_running"
        ), patch(
            "property_first.worker.database.load_property_first_run_work",
            return_value=work,
        ), patch(
            "property_first.worker.database.persist_terminal_property_first_result",
            side_effect=persist_result,
        ) as persist_terminal_result, patch(
            "property_first.worker.database.complete_property_first_run"
        ) as complete_run, patch(
            "property_first.worker.database.fail_property_first_run"
        ) as fail_run:
            final_status = await process_property_first_run(
                41,
                pair_evaluator=evaluator,
                scoring_limiter=scoring_limiter,
            )

        self.assertEqual(final_status, "completed")
        self.assertEqual(maximum_active_evaluations, 2)
        self.assertEqual(persist_terminal_result.call_count, 4)
        self.assertLess(
            events.index(("persisted", "first")),
            events.index(("finished", "second")),
        )
        complete_run.assert_called_once_with(41)
        fail_run.assert_not_called()

    async def test_persists_all_four_terminal_outcomes_and_completes(self):
        work = frozen_work(
            ["qualified", "hard-gate", "mandatory", "ai-failed"]
        )
        evaluations = {
            "qualified": scored_evaluation(
                "qualified",
                MatchResultStatus.QUALIFIED,
                overall_score=82.5,
            ),
            "hard-gate": PairEvaluation(
                result_status=MatchResultStatus.HARD_GATE_REJECTED,
                hard_gate_evaluation=hard_gate_evaluation(
                    "hard-gate",
                    keep=False,
                ),
            ),
            "mandatory": scored_evaluation(
                "mandatory",
                MatchResultStatus.MANDATORY_CRITERIA_REJECTED,
                overall_score=74.0,
                failed_mandatory_criteria=("parking",),
            ),
            "ai-failed": PairEvaluation(
                result_status=MatchResultStatus.AI_SCORING_FAILED,
                hard_gate_evaluation=hard_gate_evaluation("ai-failed"),
                error="AI attempts exhausted",
            ),
        }
        events = []

        async def evaluator(property_record, requirement_record, configuration):
            requirement_id = requirement_record["id"]
            events.append(("evaluated", requirement_id))
            self.assertEqual(property_record["id"], "property-1")
            self.assertTrue(
                all(item.weight == 100 for item in configuration.criteria)
            )
            return evaluations[requirement_id]

        def record_persistence(_run_id, result_id, result_data):
            events.append(("persisted", result_id, result_data))
            return len(events) // 2

        with patch(
            "property_first.worker.database.mark_property_first_run_running"
        ) as mark_running, patch(
            "property_first.worker.database.load_property_first_run_work",
            return_value=work,
        ), patch(
            "property_first.worker.database.persist_terminal_property_first_result",
            side_effect=record_persistence,
        ) as persist_result, patch(
            "property_first.worker.database.complete_property_first_run"
        ) as complete_run, patch(
            "property_first.worker.database.fail_property_first_run"
        ) as fail_run:
            final_status = await process_property_first_run(
                41,
                pair_evaluator=evaluator,
            )

        self.assertEqual(final_status, "completed")
        mark_running.assert_called_once_with(41)
        complete_run.assert_called_once_with(41)
        fail_run.assert_not_called()
        self.assertEqual(persist_result.call_count, 4)
        self.assertEqual(
            [(event[0], event[1]) for event in events],
            [
                ("evaluated", "qualified"),
                ("persisted", 101),
                ("evaluated", "hard-gate"),
                ("persisted", 102),
                ("evaluated", "mandatory"),
                ("persisted", 103),
                ("evaluated", "ai-failed"),
                ("persisted", 104),
            ],
        )

        persisted = [call.args[2] for call in persist_result.call_args_list]
        self.assertEqual(
            [row["result_status"] for row in persisted],
            [
                "qualified",
                "hard_gate_rejected",
                "mandatory_criteria_rejected",
                "ai_scoring_failed",
            ],
        )
        self.assertEqual(persisted[0]["overall_score"], 82.5)
        self.assertEqual(persisted[0]["locality_fit_score"], 8.0)
        self.assertEqual(
            persisted[0]["locality_fit_score_confidence"],
            0.9,
        )
        self.assertEqual(
            persisted[0]["detailed_scores"]["locality_fit"]["explanation"],
            "Good locality fit.",
        )
        self.assertIsNone(persisted[1]["overall_score"])
        self.assertFalse(persisted[1]["hard_gate_passed"])
        self.assertEqual(
            persisted[1]["hard_gate_rejected_by"],
            ["availability"],
        )
        self.assertEqual(persisted[2]["overall_score"], 74.0)
        self.assertEqual(
            persisted[2]["failed_mandatory_criteria"],
            ["parking"],
        )
        self.assertIsNone(persisted[3]["overall_score"])
        self.assertEqual(persisted[3]["error"], "AI attempts exhausted")
        self.assertEqual(
            persisted[0]["evaluated_property_updated_at"],
            work["property"]["updated_at"],
        )
        self.assertEqual(
            persisted[0]["evaluated_requirement_updated_at"],
            work["pending_results"][0]["requirement"]["updated_at"],
        )

    async def test_run_level_error_fails_run_and_leaves_remaining_rows_pending(self):
        work = frozen_work(["first", "broken", "unprocessed"])
        first_result = scored_evaluation(
            "first",
            MatchResultStatus.QUALIFIED,
            overall_score=80.0,
        )

        async def evaluator(_property, requirement, _configuration):
            if requirement["id"] == "first":
                return first_result
            raise RuntimeError("configuration service unavailable")

        with patch(
            "property_first.worker.database.mark_property_first_run_running"
        ), patch(
            "property_first.worker.database.load_property_first_run_work",
            return_value=work,
        ), patch(
            "property_first.worker.database.persist_terminal_property_first_result"
        ) as persist_result, patch(
            "property_first.worker.database.complete_property_first_run"
        ) as complete_run, patch(
            "property_first.worker.database.fail_property_first_run"
        ) as fail_run:
            final_status = await process_property_first_run(
                41,
                pair_evaluator=evaluator,
            )

        self.assertEqual(final_status, "failed")
        self.assertEqual(persist_result.call_count, 1)
        self.assertEqual(
            persist_result.call_args.args[2]["result_status"],
            "qualified",
        )
        complete_run.assert_not_called()
        fail_run.assert_called_once_with(
            41,
            "configuration service unavailable",
        )

    async def test_processing_does_not_use_requirement_first_persistence(self):
        work = frozen_work(["qualified"])

        async def evaluator(_property, _requirement, _configuration):
            return scored_evaluation(
                "qualified",
                MatchResultStatus.QUALIFIED,
                overall_score=88.0,
            )

        requirement_first_functions = (
            "get_matching_scores_by_task_id",
            "upsert_matching_score_rows",
            "update_matching_task_progress_done",
            "update_matching_task_status",
        )
        requirement_first_patches = [
            patch(f"utils.db.{function_name}")
            for function_name in requirement_first_functions
        ]
        requirement_first_mocks = [
            requirement_first_patch.start()
            for requirement_first_patch in requirement_first_patches
        ]
        self.addCleanup(
            lambda: [
                requirement_first_patch.stop()
                for requirement_first_patch in requirement_first_patches
            ]
        )

        with patch(
            "property_first.worker.database.mark_property_first_run_running"
        ), patch(
            "property_first.worker.database.load_property_first_run_work",
            return_value=work,
        ), patch(
            "property_first.worker.database.persist_terminal_property_first_result"
        ), patch(
            "property_first.worker.database.complete_property_first_run"
        ), patch(
            "property_first.worker.database.fail_property_first_run"
        ):
            await process_property_first_run(41, pair_evaluator=evaluator)

        for requirement_first_mock in requirement_first_mocks:
            requirement_first_mock.assert_not_called()

    async def test_resuming_a_partly_completed_run_evaluates_only_pending_pairs(self):
        work = frozen_work(
            ["remaining-1", "remaining-2"],
            name="Bristol August sweep",
        )
        work["run"]["progress_done"] = 2
        work["run"]["progress_total"] = 4
        evaluated_requirement_ids = []

        async def evaluator(_property, requirement, _configuration):
            evaluated_requirement_ids.append(requirement["id"])
            return scored_evaluation(
                requirement["id"],
                MatchResultStatus.QUALIFIED,
                overall_score=81.0,
            )

        with patch(
            "property_first.worker.database.mark_property_first_run_running"
        ), patch(
            "property_first.worker.database.load_property_first_run_work",
            return_value=work,
        ), patch(
            "property_first.worker.database.persist_terminal_property_first_result",
            side_effect=[3, 4],
        ) as persist_result, patch(
            "property_first.worker.database.complete_property_first_run"
        ) as complete_run, patch(
            "property_first.worker.database.fail_property_first_run"
        ) as fail_run:
            final_status = await process_property_first_run(
                41,
                pair_evaluator=evaluator,
            )

        self.assertEqual(final_status, "completed")
        self.assertEqual(
            evaluated_requirement_ids,
            ["remaining-1", "remaining-2"],
        )
        self.assertEqual(
            [call.args[1] for call in persist_result.call_args_list],
            [101, 102],
        )
        for call in persist_result.call_args_list:
            self.assertNotIn("name", call.args[2])
        complete_run.assert_called_once_with(41)
        fail_run.assert_not_called()

    async def test_running_run_with_no_pending_pairs_is_finalized_without_ai(self):
        work = frozen_work([])
        work["run"]["progress_done"] = 2
        work["run"]["progress_total"] = 2

        async def evaluator(_property, _requirement, _configuration):
            self.fail("A terminal result must not be evaluated again")

        with patch(
            "property_first.worker.database.mark_property_first_run_running"
        ), patch(
            "property_first.worker.database.load_property_first_run_work",
            return_value=work,
        ), patch(
            "property_first.worker.database.persist_terminal_property_first_result"
        ) as persist_result, patch(
            "property_first.worker.database.complete_property_first_run"
        ) as complete_run, patch(
            "property_first.worker.database.fail_property_first_run"
        ) as fail_run:
            final_status = await process_property_first_run(
                41,
                pair_evaluator=evaluator,
            )

        self.assertEqual(final_status, "completed")
        persist_result.assert_not_called()
        complete_run.assert_called_once_with(41)
        fail_run.assert_not_called()


class PropertyFirstPollingTests(unittest.IsolatedAsyncioTestCase):
    async def test_one_polling_cycle_processes_only_the_selected_run(self):
        selected_run = {
            "id": 52,
            "property_id": "shared-property",
            "name": "Named polling run",
            "status": "running",
        }

        async def evaluator(_property, _requirement, _configuration):
            raise AssertionError("The processing boundary is mocked")

        scoring_limiter = ScoringConcurrencyLimiter(2)

        with patch(
            "property_first.worker.database.claim_next_property_first_run",
            return_value=selected_run,
        ) as claim_run, patch(
            "property_first.worker.process_property_first_run",
            return_value="completed",
        ) as process_run:
            status = await poll_property_first_runs(
                pair_evaluator=evaluator,
                scoring_limiter=scoring_limiter,
            )

        self.assertEqual(status, "completed")
        claim_run.assert_called_once_with()
        process_run.assert_awaited_once_with(
            52,
            pair_evaluator=evaluator,
            scoring_limiter=scoring_limiter,
        )

    async def test_idle_polling_cycle_does_not_process_a_run(self):
        with patch(
            "property_first.worker.database.claim_next_property_first_run",
            return_value=None,
        ), patch(
            "property_first.worker.process_property_first_run"
        ) as process_run:
            status = await poll_property_first_runs()

        self.assertEqual(status, "idle")
        process_run.assert_not_called()


class PropertyFirstResultPersistenceTests(unittest.TestCase):
    def test_terminal_result_and_recounted_progress_commit_together(self):
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        cursor.fetchone.side_effect = [
            {"status": "running", "progress_total": 4},
            {"id": 104},
            {"terminal_count": 4},
            {"progress_done": 4, "progress_total": 4},
        ]
        result_data = {
            "result_status": "ai_scoring_failed",
            "hard_gate_passed": True,
            "hard_gate_rejected_by": [],
            "hard_gates": [],
            "overall_score": None,
            "detailed_scores": {},
            "failed_mandatory_criteria": [],
            "error": "AI attempts exhausted",
            "evaluated_property_updated_at": None,
            "evaluated_requirement_updated_at": None,
        }
        for score_field in (
            "locality_fit_score",
            "micro_location_fit_score",
            "transport_proximity_fit_score",
            "demand_signal_fit_score",
            "property_size_fit_score",
            "outside_space_fit_score",
            "site_footprint_fit_score",
            "parking_space_fit_score",
            "building_type_fit_score",
            "use_class_fit_score",
            "planning_restriction_fit_score",
            "current_use_fit_score",
            "occupational_status_fit_score",
            "conversion_complexity_fit_score",
        ):
            result_data[score_field] = None
            result_data[f"{score_field}_confidence"] = None

        from property_first.database import (
            persist_terminal_property_first_result,
        )

        with patch(
            "property_first.database.db_connection",
            return_value=connection,
        ):
            progress_done = persist_terminal_property_first_result(
                41,
                104,
                result_data,
            )

        self.assertEqual(progress_done, 4)
        self.assertEqual(cursor.execute.call_count, 4)
        result_sql = cursor.execute.call_args_list[1].args[0]
        progress_sql = cursor.execute.call_args_list[3].args[0]
        self.assertIn("UPDATE property_first_results", result_sql)
        self.assertIn("result_status = 'pending'", result_sql)
        self.assertIn("UPDATE property_first_runs", progress_sql)
        connection.commit.assert_called_once_with()
        connection.rollback.assert_not_called()
        connection.close.assert_called_once_with()


if __name__ == "__main__":
    unittest.main()
