import json
import unittest
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import call, patch

from pydantic import ValidationError

import normalize
from normalization.matching_configuration import OPERATOR_SPECIFIC_CRITERIA


class DumpableOutput:
    def __init__(self, value: dict):
        self.value = value

    def model_dump(self) -> dict:
        return deepcopy(self.value)


class RecordingAgent:
    def __init__(
        self,
        name: str,
        calls: list[str],
        output,
        error: Exception | None = None,
    ):
        self.name = name
        self.calls = calls
        self.output = output
        self.error = error
        self.prompts = []

    async def run(self, prompt: str):
        self.calls.append(self.name)
        self.prompts.append(prompt)

        if self.error is not None:
            raise self.error

        return SimpleNamespace(output=self.output)


def valid_configuration_suggestions() -> dict:
    criteria = []

    for criterion in OPERATOR_SPECIFIC_CRITERIA:
        is_mandatory = criterion == "parking"
        criteria.append(
            {
                "criterion": criterion,
                "weight": 100 if is_mandatory else 50,
                "weight_reason": (
                    "The requirement makes parking essential."
                    if is_mandatory
                    else "The requirement gives no clear priority."
                ),
                "mandatory": is_mandatory,
                "mandatory_reason": (
                    "The requirement requires twenty parking spaces."
                    if is_mandatory
                    else None
                ),
            }
        )

    return {"criteria": criteria}


def raw_requirement() -> dict:
    return {
        "operator": "Example Operator",
        "location": "Central Bristol",
        "size": "1,500 to 2,000 sq ft",
        "outdoor_space": "Preferred",
        "parking_spaces": "At least 20 spaces are essential",
        "use_class": "Class E",
        "planning_restriction_minimum_requirement": "None stated",
        "building_type": "Detached preferred",
    }


def successful_agents(calls: list[str]):
    location_agent = RecordingAgent(
        "location",
        calls,
        DumpableOutput(
            {
                "raw_text": "Central Bristol",
                "target_locations": [],
            }
        ),
    )
    size_and_use_agent = RecordingAgent(
        "size_and_use",
        calls,
        DumpableOutput(
            {
                "size": {
                    "min_sq_ft": 1500,
                    "max_sq_ft": 2000,
                },
                "parking": {
                    "required": True,
                    "min_spaces": 20,
                },
            }
        ),
    )
    configuration_agent = RecordingAgent(
        "configuration",
        calls,
        valid_configuration_suggestions(),
    )
    return location_agent, size_and_use_agent, configuration_agent


class RequirementNormalizationTests(unittest.IsolatedAsyncioTestCase):
    async def test_process_runs_agents_in_order_and_returns_complete_payload(self):
        calls = []
        agents = successful_agents(calls)
        original_raw_data = raw_requirement()
        unchanged_copy = deepcopy(original_raw_data)

        result = await normalize.process_a_requirement(
            original_raw_data,
            *agents,
        )

        self.assertEqual(calls, ["location", "size_and_use", "configuration"])
        self.assertEqual(original_raw_data, unchanged_copy)
        self.assertIs(result["raw_data"], original_raw_data)
        self.assertTrue(result["normalized"])
        self.assertEqual(
            result["normalized_location"]["raw_text"],
            "Central Bristol",
        )
        self.assertEqual(
            result["normalized_size_and_use"]["size"]["min_sq_ft"],
            1500,
        )
        self.assertEqual(
            json.loads(agents[2].prompts[0]),
            original_raw_data,
        )

        configuration = result["suggested_matching_configuration"]
        self.assertEqual(len(configuration["criteria"]), 14)
        self.assertEqual(
            len(
                [
                    entry
                    for entry in configuration["criteria"]
                    if entry["source"] == "universal_mandatory"
                ]
            ),
            5,
        )
        self.assertEqual(
            len(
                [
                    entry
                    for entry in configuration["criteria"]
                    if entry["source"] == "ai_suggestion"
                ]
            ),
            9,
        )

    async def test_worker_creates_all_agents_and_saves_once_after_success(self):
        calls = []
        agents = successful_agents(calls)
        requirements = [
            {
                "id": "requirement-1",
                "operator": "Example Operator",
                "raw_data": raw_requirement(),
            }
        ]

        with (
            patch(
                "normalize.get_requirements_for_normalization",
                return_value=requirements,
            ),
            patch(
                "normalize.create_normalization_agent",
                side_effect=agents[:2],
            ) as create_normalization_agent,
            patch(
                "normalize.create_matching_configuration_agent",
                return_value=agents[2],
            ) as create_configuration_agent,
            patch(
                "normalize.update_requirement",
                return_value=True,
            ) as update_requirement,
        ):
            await normalize.normalize_requirements()

        self.assertEqual(calls, ["location", "size_and_use", "configuration"])
        self.assertEqual(requirements, [])
        self.assertEqual(
            create_normalization_agent.call_args_list,
            [
                call(
                    name="LocationNormalizationAgent",
                    instructions=(
                        normalize.utils.prompts
                        .LOCATION_REQUIREMENT_NORMALIZATION_PROMPT
                    ),
                    output_type=normalize.LocationExtractionSchema,
                    tools=normalize.LOCATION_TOOLS,
                ),
                call(
                    name="SizeAndUseNormalizationAgent",
                    instructions=(
                        normalize.utils.prompts
                        .SIZE_AND_USE_NORMALIZATION_PROMPT
                    ),
                    output_type=normalize.SizeAndUseExtractionSchema,
                ),
            ],
        )
        create_configuration_agent.assert_called_once_with()
        update_requirement.assert_called_once()
        requirement_id = update_requirement.call_args.kwargs["requirement_id"]
        saved_payload = update_requirement.call_args.kwargs["update_data"]
        self.assertEqual(requirement_id, "requirement-1")
        self.assertTrue(saved_payload["normalized"])
        self.assertEqual(saved_payload["raw_data"], raw_requirement())
        self.assertIn("normalized_location", saved_payload)
        self.assertIn("normalized_size_and_use", saved_payload)
        self.assertEqual(
            len(saved_payload["suggested_matching_configuration"]["criteria"]),
            14,
        )

    async def test_invalid_configuration_never_updates_the_database(self):
        calls = []
        location_agent, size_and_use_agent, configuration_agent = (
            successful_agents(calls)
        )
        configuration_agent.output = {"criteria": []}
        requirements = [
            {
                "id": "requirement-1",
                "operator": "Example Operator",
                "raw_data": raw_requirement(),
            }
        ]

        with (
            patch(
                "normalize.get_requirements_for_normalization",
                return_value=requirements,
            ),
            patch(
                "normalize.create_normalization_agent",
                side_effect=[location_agent, size_and_use_agent],
            ),
            patch(
                "normalize.create_matching_configuration_agent",
                return_value=configuration_agent,
            ),
            patch("normalize.update_requirement") as update_requirement,
        ):
            await normalize.normalize_requirements()

        self.assertEqual(
            calls,
            [
                "location",
                "size_and_use",
                "configuration",
                "location",
                "size_and_use",
                "configuration",
                "location",
                "size_and_use",
                "configuration",
            ],
        )
        update_requirement.assert_not_called()
        self.assertEqual(len(requirements), 1)
        self.assertFalse(requirements[0].get("normalized", False))

    async def test_ai_failure_stops_later_steps_and_never_updates_database(self):
        calls = []
        location_agent, _, configuration_agent = successful_agents(calls)
        size_and_use_agent = RecordingAgent(
            "size_and_use",
            calls,
            output=None,
            error=RuntimeError("AI unavailable"),
        )
        requirements = [
            {
                "id": "requirement-1",
                "operator": "Example Operator",
                "raw_data": raw_requirement(),
            }
        ]

        with (
            patch(
                "normalize.get_requirements_for_normalization",
                return_value=requirements,
            ),
            patch(
                "normalize.create_normalization_agent",
                side_effect=[location_agent, size_and_use_agent],
            ),
            patch(
                "normalize.create_matching_configuration_agent",
                return_value=configuration_agent,
            ),
            patch("normalize.update_requirement") as update_requirement,
        ):
            await normalize.normalize_requirements()

        self.assertEqual(
            calls,
            [
                "location",
                "size_and_use",
                "location",
                "size_and_use",
                "location",
                "size_and_use",
            ],
        )
        self.assertEqual(configuration_agent.prompts, [])
        update_requirement.assert_not_called()
        self.assertEqual(len(requirements), 1)
        self.assertFalse(requirements[0].get("normalized", False))

    async def test_process_propagates_structural_validation_failure(self):
        calls = []
        agents = list(successful_agents(calls))
        agents[2].output = {"criteria": []}

        with self.assertRaises(ValidationError):
            await normalize.process_a_requirement(
                raw_requirement(),
                *agents,
            )

        self.assertEqual(calls, ["location", "size_and_use", "configuration"])

    async def test_unsuccessful_database_result_is_retried_not_counted(self):
        calls = []
        agents = successful_agents(calls)
        requirements = [
            {
                "id": "requirement-1",
                "operator": "Example Operator",
                "raw_data": raw_requirement(),
            }
        ]

        with (
            patch(
                "normalize.get_requirements_for_normalization",
                return_value=requirements,
            ),
            patch(
                "normalize.create_normalization_agent",
                side_effect=agents[:2],
            ),
            patch(
                "normalize.create_matching_configuration_agent",
                return_value=agents[2],
            ),
            patch(
                "normalize.update_requirement",
                return_value=False,
            ) as update_requirement,
        ):
            await normalize.normalize_requirements()

        self.assertEqual(update_requirement.call_count, normalize.MAX_REPEAT_ERRORS)
        self.assertEqual(len(requirements), 1)
        self.assertFalse(requirements[0].get("normalized", False))


if __name__ == "__main__":
    unittest.main()
