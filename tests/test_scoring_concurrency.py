import asyncio
import unittest
from unittest.mock import patch

import match
from property_first.worker import process_property_first_run
from scoring.pair_evaluator import PairEvaluation
from scoring.qualification import MatchResultStatus
from tests.test_matching_task_end_to_end_threshold import (
    approved_configuration,
    property_row,
    requirement_row,
)
from tests.test_property_first_worker import frozen_work, hard_gate_evaluation


class SharedScoringConcurrencyTests(unittest.IsolatedAsyncioTestCase):
    async def test_both_workflows_draw_from_one_bounded_limit(self):
        requirement_first_started = asyncio.Event()
        property_first_started = asyncio.Event()
        release_evaluations = asyncio.Event()
        active_workflows = []
        maximum_active_evaluations = 0

        async def evaluator(
            property_record,
            requirement,
            _configuration,
            **_evaluation_options,
        ):
            nonlocal maximum_active_evaluations

            workflow = (
                "requirement-first"
                if property_record["id"].startswith("requirement-property")
                else "property-first"
            )
            active_workflows.append(workflow)
            maximum_active_evaluations = max(
                maximum_active_evaluations,
                len(active_workflows),
            )
            if active_workflows.count("requirement-first") == 4:
                requirement_first_started.set()
            if workflow == "property-first":
                property_first_started.set()

            try:
                await release_evaluations.wait()
                return PairEvaluation(
                    result_status=MatchResultStatus.HARD_GATE_REJECTED,
                    hard_gate_evaluation=hard_gate_evaluation(
                        requirement["id"],
                        keep=False,
                    ),
                )
            finally:
                active_workflows.remove(workflow)

        requirement_task = {
            "id": 81,
            "requirement_id": "req-1",
            "property_ids": [
                "requirement-property",
                "requirement-property-2",
                "requirement-property-3",
                "requirement-property-4",
            ],
            "approved_matching_configuration": approved_configuration(),
        }
        property_work = frozen_work(["property-req-1", "property-req-2"])

        with patch(
            "match.utils.db.update_matching_task_status"
        ) as update_matching_status, patch(
            "match.utils.db.get_properties_by_ids",
            return_value=[
                property_row(property_id)
                for property_id in requirement_task["property_ids"]
            ],
        ), patch(
            "match.utils.db.get_requirement_by_id",
            return_value=requirement_row(),
        ), patch(
            "match.utils.db.update_matching_task_progress_total"
        ), patch(
            "match.utils.db.update_matching_task_progress_done"
        ), patch(
            "match.utils.db.upsert_matching_score_rows",
            return_value=[901, 902, 903, 904],
        ), patch(
            "match.evaluate_property_requirement_pair",
            side_effect=evaluator,
        ), patch(
            "property_first.worker.database.mark_property_first_run_running"
        ), patch(
            "property_first.worker.database.load_property_first_run_work",
            return_value=property_work,
        ), patch(
            "property_first.worker.database.persist_terminal_property_first_result"
        ) as persist_property_result, patch(
            "property_first.worker.database.complete_property_first_run"
        ) as complete_property_run, patch(
            "property_first.worker.database.fail_property_first_run"
        ) as fail_property_run:
            requirement_run = asyncio.create_task(
                match.run_matching_task(
                    requirement_task,
                )
            )
            await requirement_first_started.wait()

            property_run = asyncio.create_task(
                process_property_first_run(
                    41,
                    pair_evaluator=evaluator,
                )
            )
            await property_first_started.wait()
            await asyncio.sleep(0)

            self.assertEqual(
                sorted(active_workflows),
                [
                    "property-first",
                    "requirement-first",
                    "requirement-first",
                    "requirement-first",
                    "requirement-first",
                ],
            )
            self.assertEqual(maximum_active_evaluations, 5)

            release_evaluations.set()
            property_status, _ = await asyncio.gather(
                property_run,
                requirement_run,
            )

        self.assertEqual(property_status, "completed")
        self.assertEqual(maximum_active_evaluations, 5)
        self.assertEqual(persist_property_result.call_count, 2)
        complete_property_run.assert_called_once_with(41)
        fail_property_run.assert_not_called()
        update_matching_status.assert_any_call(81, "completed")


if __name__ == "__main__":
    unittest.main()
