import json
import unittest
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from pydantic import ValidationError
from pydantic_ai import NativeOutput

from normalization.matching_configuration import (
    AI_SUGGESTED_MANDATORY_THRESHOLD,
    ALL_CRITERIA,
    OPERATOR_SPECIFIC_CRITERIA,
    MatchingConfigurationSuggestions,
)
from normalization.matching_configuration_agent import (
    MatchingConfigurationAgentOutput,
    create_matching_configuration_agent,
    generate_matching_configuration,
    prepare_suggestions_for_strict_validation,
    serialize_raw_requirement,
)
from utils.prompts import MATCHING_CONFIGURATION_PROMPT


def valid_agent_output() -> dict:
    criteria = []

    for criterion in OPERATOR_SPECIFIC_CRITERIA:
        criteria.append(
            {
                "criterion": criterion,
                "weight": 50,
                "weight_reason": (
                    f"The requirement gives {criterion} no clear priority."
                ),
                "mandatory": False,
                "mandatory_reason": None,
            }
        )

    parking = next(
        entry for entry in criteria if entry["criterion"] == "parking"
    )
    parking.update(
        {
            "weight": 100,
            "weight_reason": "Twenty parking spaces are a highest priority.",
            "mandatory": True,
            "mandatory_reason": "The requirement insists on twenty spaces.",
        }
    )

    return {"criteria": criteria}


def valid_provider_output() -> MatchingConfigurationAgentOutput:
    output = valid_agent_output()
    for entry in output["criteria"]:
        entry["weight"] = str(entry["weight"])
        if entry["mandatory_reason"] is None:
            entry["mandatory_reason"] = "null"
    return MatchingConfigurationAgentOutput.model_validate(output)


class MatchingConfigurationPromptTests(unittest.TestCase):
    def test_prompt_is_non_empty_text(self):
        self.assertIsInstance(MATCHING_CONFIGURATION_PROMPT, str)
        self.assertTrue(MATCHING_CONFIGURATION_PROMPT.strip())

    def test_prompt_states_the_strict_json_types(self):
        self.assertIn(
            'JSON strings "25",',
            MATCHING_CONFIGURATION_PROMPT,
        )
        self.assertIn("mandatory as a JSON boolean", MATCHING_CONFIGURATION_PROMPT)
        self.assertIn(
            'provider-compatible string "null"',
            MATCHING_CONFIGURATION_PROMPT,
        )


class MatchingConfigurationAgentTests(unittest.IsolatedAsyncioTestCase):
    def test_agent_factory_uses_dedicated_prompt_and_validated_output(self):
        sentinel_agent = object()

        with patch(
            "normalization.matching_configuration_agent."
            "create_normalization_agent",
            return_value=sentinel_agent,
        ) as create_agent:
            agent = create_matching_configuration_agent()

        self.assertIs(agent, sentinel_agent)
        create_agent.assert_called_once()
        factory_arguments = create_agent.call_args.kwargs
        self.assertEqual(
            factory_arguments["name"],
            "MatchingConfigurationAgent",
        )
        self.assertEqual(
            factory_arguments["instructions"],
            MATCHING_CONFIGURATION_PROMPT,
        )
        native_output = factory_arguments["output_type"]
        self.assertIsInstance(native_output, NativeOutput)
        self.assertIs(
            native_output.outputs,
            MatchingConfigurationAgentOutput,
        )

    def test_provider_weight_strings_are_converted_before_strict_validation(self):
        provider_output = valid_provider_output()

        prepared = prepare_suggestions_for_strict_validation(provider_output)
        validated = MatchingConfigurationSuggestions.model_validate(prepared)

        self.assertTrue(
            all(type(entry.weight) is int for entry in validated.criteria)
        )
        self.assertTrue(
            all(
                entry.mandatory or entry.mandatory_reason is None
                for entry in validated.criteria
            )
        )

    def test_untyped_string_weight_input_remains_strictly_rejected(self):
        untyped_output = valid_agent_output()
        untyped_output["criteria"][0]["weight"] = "50"

        with self.assertRaises(ValidationError):
            MatchingConfigurationSuggestions.model_validate(untyped_output)

    def test_serialization_preserves_the_complete_original_requirement(self):
        raw_requirement = {
            "operator": "Example operator",
            "location": "Bristol",
            "parking_spaces": "20 are essential",
            "nested_details": {
                "building": "Detached",
                "notes": ["vacant possession", None, 3],
            },
        }
        original_copy = deepcopy(raw_requirement)

        serialized = serialize_raw_requirement(raw_requirement)

        self.assertEqual(json.loads(serialized), raw_requirement)
        self.assertEqual(raw_requirement, original_copy)
        self.assertNotIn("normalized", serialized)
        self.assertNotIn("matching configuration", serialized.lower())

    async def test_generation_passes_only_raw_requirement_and_merges_output(self):
        raw_requirement = {
            "operator": "Example operator",
            "parking_spaces": "Must have at least 20 spaces",
            "building_type": "Detached preferred",
            "other_notes": "Vacant possession would be useful",
        }
        configuration_agent = AsyncMock()
        configuration_agent.run.return_value = SimpleNamespace(
            output=valid_agent_output()
        )

        configuration = await generate_matching_configuration(
            raw_requirement,
            configuration_agent,
        )

        configuration_agent.run.assert_awaited_once_with(
            serialize_raw_requirement(raw_requirement)
        )
        self.assertEqual(
            tuple(entry.criterion for entry in configuration.criteria),
            ALL_CRITERIA,
        )
        self.assertEqual(len(configuration.criteria), 14)

        parking = next(
            entry
            for entry in configuration.criteria
            if entry.criterion == "parking"
        )
        self.assertTrue(parking.mandatory)
        self.assertEqual(parking.weight, 100)
        self.assertEqual(parking.source, "ai_suggestion")
        self.assertEqual(
            parking.mandatory_threshold,
            AI_SUGGESTED_MANDATORY_THRESHOLD,
        )

        universal_entries = configuration.criteria[:5]
        self.assertTrue(all(entry.mandatory for entry in universal_entries))
        self.assertTrue(
            all(
                entry.source == "universal_mandatory"
                for entry in universal_entries
            )
        )

    async def test_generation_converts_live_provider_output_then_merges(self):
        configuration_agent = AsyncMock()
        configuration_agent.run.return_value = SimpleNamespace(
            output=valid_provider_output()
        )

        configuration = await generate_matching_configuration(
            {"operator": "Example operator"},
            configuration_agent,
        )

        self.assertEqual(len(configuration.criteria), 14)
        self.assertTrue(
            all(type(entry.weight) is int for entry in configuration.criteria)
        )

    async def test_invalid_mocked_ai_output_fails_before_a_merge_is_returned(self):
        incomplete_output = valid_agent_output()
        incomplete_output["criteria"].pop()
        configuration_agent = AsyncMock()
        configuration_agent.run.return_value = SimpleNamespace(
            output=incomplete_output
        )

        with self.assertRaises(ValidationError) as error:
            await generate_matching_configuration(
                {"operator": "Example operator"},
                configuration_agent,
            )

        self.assertIn("expected 9", str(error.exception))

    async def test_non_json_raw_requirement_fails_before_the_agent_runs(self):
        configuration_agent = AsyncMock()

        with self.assertRaisesRegex(
            ValueError,
            "raw_requirement must contain JSON-serializable values",
        ):
            await generate_matching_configuration(
                {"not_json": object()},
                configuration_agent,
            )

        configuration_agent.run.assert_not_awaited()


if __name__ == "__main__":
    unittest.main()
