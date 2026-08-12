import unittest
from datetime import UTC, datetime
from unittest.mock import AsyncMock, patch

import match
from approved_matching_configuration import (
    parse_approved_matching_configuration,
)
from matching_criteria import ALL_CRITERIA, CRITERION_SCORE_FIELDS
from property_first.worker import process_property_first_run
from scoring.gates import evaluate_hard_gates
from scoring.pair_evaluator import evaluate_property_requirement_pair
from scoring.qualification import MatchResultStatus


CANONICAL_PROPERTY_ID = "11111111-1111-4111-8111-111111111111"
CANONICAL_LISTING_ID = "rightmove-167001234"
CANONICAL_BATCH_ID = 42


def approved_configuration() -> dict:
    return {
        "version": 1,
        "criteria": [
            {
                "criterion": criterion,
                "weight": 1 if criterion == "locality" else 0,
                "mandatory": False,
                "mandatory_threshold": None,
            }
            for criterion in ALL_CRITERIA
        ],
    }


def canonical_property(status: str = "available") -> dict:
    return {
        "id": CANONICAL_PROPERTY_ID,
        "source": "rightmove",
        "listing_id": CANONICAL_LISTING_ID,
        "status": status,
        "normalized": True,
        "batch_id": CANONICAL_BATCH_ID,
        "full_address": "10 Canonical Street, London",
        "postal_code": "EC1A 1BB",
        "sector": "retail_warehouses",
        "sub_sector": "shopping_centre",
        "property_size_sqft": 5_400,
        "price": 1_250_000,
        "website_url": (
            "https://www.rightmove.co.uk/properties/167001234"
        ),
        "normalized_data": {
            "property_size_sqft": 5_400,
            "sector": "retail_warehouses",
            "sub_sector": "shopping_centre",
            "coordinates": (51.5155, -0.0922),
        },
        "raw_data": {
            "source": "rightmove",
            "source_listing_id": CANONICAL_LISTING_ID,
            "status": status,
        },
        "updated_at": datetime(2026, 8, 12, 14, 35, tzinfo=UTC),
    }


def requirement() -> dict:
    return {
        "id": "22222222-2222-4222-8222-222222222222",
        "operator": "Canonical Coffee",
        "updated_at": datetime(2026, 8, 12, 14, 40, tzinfo=UTC),
    }


def detailed_scores() -> dict:
    return {
        score_field.removesuffix("_score"): {
            "criterion": score_field.removesuffix("_score"),
            "score": 8.0,
            "confidence": 0.9,
            "reason": ["Controlled canonical matching proof."],
            "evidence": ["No external scorer was called."],
            "unknowns": [],
        }
        for score_field in CRITERION_SCORE_FIELDS.values()
    }


class CanonicalMatchingEligibilityTests(unittest.IsolatedAsyncioTestCase):
    def assert_canonical_property_survived(self, property_record: dict) -> None:
        self.assertEqual(property_record["source"], "rightmove")
        self.assertEqual(property_record["listing_id"], CANONICAL_LISTING_ID)
        self.assertEqual(property_record["status"], "available")
        self.assertTrue(property_record["normalized"])
        self.assertEqual(property_record["batch_id"], CANONICAL_BATCH_ID)
        self.assertEqual(property_record["sector"], "retail_warehouses")
        self.assertEqual(property_record["property_size_sqft"], 5_400)
        self.assertEqual(
            property_record["normalized_data"]["coordinates"],
            (51.5155, -0.0922),
        )

    async def test_requirement_first_receives_canonical_snapshot_property(self):
        property_record = canonical_property()
        requirement_record = requirement()

        def inspect_hard_gate(property_value, requirement_value):
            self.assert_canonical_property_survived(property_value)
            self.assertIs(requirement_value, requirement_record)
            return evaluate_hard_gates(property_value, requirement_value)

        with (
            patch("match.utils.db.update_matching_task_status") as update_status,
            patch(
                "match.utils.db.get_properties_by_ids",
                return_value=[property_record],
            ) as get_properties,
            patch(
                "match.utils.db.get_requirement_by_id",
                return_value=requirement_record,
            ),
            patch("match.utils.db.update_matching_task_progress_total"),
            patch("match.utils.db.update_matching_task_progress_done"),
            patch(
                "match.utils.db.upsert_matching_score_rows",
                return_value=[701],
            ) as upsert_scores,
            patch(
                "match.evaluate_hard_gates",
                side_effect=inspect_hard_gate,
            ),
            patch(
                "match.score_a_property",
                new=AsyncMock(return_value=detailed_scores()),
            ) as score_property,
            patch("match._save_requirement_first_debug_results"),
        ):
            await match.run_matching_task(
                {
                    "id": 70,
                    "requirement_id": requirement_record["id"],
                    "property_ids": [CANONICAL_PROPERTY_ID],
                    "approved_matching_configuration": (
                        approved_configuration()
                    ),
                }
            )

        get_properties.assert_called_once_with([CANONICAL_PROPERTY_ID])
        score_property.assert_awaited_once_with(
            requirement_record["id"],
            CANONICAL_PROPERTY_ID,
        )
        persisted_row = upsert_scores.call_args.args[0][0]
        self.assertEqual(persisted_row["result_status"], "qualified")
        self.assertEqual(persisted_row["listing_id"], CANONICAL_LISTING_ID)
        self.assertTrue(persisted_row["hard_gate_passed"])
        update_status.assert_any_call(70, "completed")

    async def test_property_first_receives_same_canonical_target_property(self):
        property_record = canonical_property()
        requirement_record = requirement()
        controlled_scorer = AsyncMock(return_value=detailed_scores())
        configuration_snapshot = approved_configuration()
        work = {
            "run": {
                "id": 80,
                "property_id": CANONICAL_PROPERTY_ID,
                "status": "running",
            },
            "property": property_record,
            "pending_results": [
                {
                    "id": 801,
                    "matching_configuration_snapshot": configuration_snapshot,
                    "requirement": requirement_record,
                }
            ],
        }

        async def controlled_pair_evaluator(
            property_value,
            requirement_value,
            configuration,
        ):
            self.assert_canonical_property_survived(property_value)
            self.assertIs(requirement_value, requirement_record)
            return await evaluate_property_requirement_pair(
                property_value,
                requirement_value,
                configuration,
                pair_scorer=controlled_scorer,
            )

        with (
            patch(
                "property_first.worker.database.mark_property_first_run_running"
            ),
            patch(
                "property_first.worker.database.load_property_first_run_work",
                return_value=work,
            ),
            patch(
                "property_first.worker.database.persist_terminal_property_first_result"
            ) as persist_result,
            patch(
                "property_first.worker.database.complete_property_first_run"
            ) as complete_run,
            patch(
                "property_first.worker.database.fail_property_first_run"
            ) as fail_run,
        ):
            status = await process_property_first_run(
                80,
                pair_evaluator=controlled_pair_evaluator,
            )

        self.assertEqual(status, "completed")
        controlled_scorer.assert_awaited_once_with(
            property_record,
            requirement_record,
        )
        persisted_row = persist_result.call_args.args[2]
        self.assertEqual(persisted_row["result_status"], "qualified")
        self.assertTrue(persisted_row["hard_gate_passed"])
        complete_run.assert_called_once_with(80)
        fail_run.assert_not_called()

    async def test_canonical_availability_status_controls_qualification(self):
        configuration = parse_approved_matching_configuration(
            approved_configuration()
        )

        for canonical_status in (
            "available",
            "under_offer",
            "unavailable",
            "unknown",
        ):
            with self.subTest(status=canonical_status):
                property_record = canonical_property(canonical_status)
                controlled_scorer = AsyncMock(return_value=detailed_scores())

                result = await evaluate_property_requirement_pair(
                    property_record,
                    requirement(),
                    configuration,
                    pair_scorer=controlled_scorer,
                )

                status_gate = next(
                    gate
                    for gate in result.hard_gate_evaluation.gates
                    if gate.gate == "status"
                )
                self.assertEqual(
                    status_gate.details["property_status"],
                    canonical_status,
                )

                if canonical_status == "available":
                    self.assertIs(
                        result.result_status,
                        MatchResultStatus.QUALIFIED,
                    )
                    self.assertTrue(result.qualified)
                    self.assertEqual(status_gate.status, "pass")
                    controlled_scorer.assert_awaited_once()
                else:
                    self.assertIs(
                        result.result_status,
                        MatchResultStatus.HARD_GATE_REJECTED,
                    )
                    self.assertFalse(result.qualified)
                    self.assertTrue(property_record["normalized"])
                    self.assertEqual(status_gate.status, "fail")
                    self.assertEqual(
                        result.hard_gate_evaluation.rejected_by,
                        ["status"],
                    )
                    controlled_scorer.assert_not_awaited()


if __name__ == "__main__":
    unittest.main()
