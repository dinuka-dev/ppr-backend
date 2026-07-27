import json
import unittest
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from pydantic import ValidationError

from normalization.matching_configuration import (
    ALL_CRITERIA,
    OPERATOR_SPECIFIC_CRITERIA,
    MatchingConfigurationSuggestions,
)
from normalization.matching_configuration_agent import (
    create_matching_configuration_agent,
    generate_matching_configuration,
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


class MatchingConfigurationPromptTests(unittest.TestCase):
    def test_prompt_defines_the_nine_operator_criteria_and_weight_scale(self):
        criterion_definitions = {
            "outside_space": "external land",
            "site_footprint": "overall plot or site area",
            "parking": "vehicle parking provision",
            "building_type": "physical form or format",
            "use_class": "planning use class",
            "planning_restrictions": "planning, zoning, consent",
            "current_use": "present use",
            "occupational_status": "vacancy, possession, tenancy",
            "conversion_complexity": "difficulty or work needed",
        }

        for criterion, definition in criterion_definitions.items():
            with self.subTest(criterion=criterion):
                self.assertIn(f"- {criterion}:", MATCHING_CONFIGURATION_PROMPT)
                self.assertIn(definition, MATCHING_CONFIGURATION_PROMPT)

        for weight in (25, 50, 75, 100):
            with self.subTest(weight=weight):
                self.assertIn(f"- {weight}:", MATCHING_CONFIGURATION_PROMPT)

        self.assertIn(
            "use this when the requirement gives no clear priority",
            MATCHING_CONFIGURATION_PROMPT,
        )

    def test_prompt_explains_the_agent_boundary_without_project_assumptions(self):
        workflow_context = (
            "configuration stage of a commercial property matching workflow",
            "one JSON object containing the complete original imported",
            "whether properties are suitable",
            "criterion should influence their ranking",
            "`mandatory`: whether a property that fails the criterion",
            "`weight`: how strongly the criterion should influence ranking",
            "complete matching configuration covers fourteen criteria",
            "After your response,\nthe workflow adds fixed settings",
            "Do not evaluate or include those five criteria",
        )

        for explanation in workflow_context:
            with self.subTest(explanation=explanation):
                self.assertIn(explanation, MATCHING_CONFIGURATION_PROMPT)

        self.assertNotIn(
            "Python owns those criteria",
            MATCHING_CONFIGURATION_PROMPT,
        )

    def test_prompt_keeps_ai_decisions_grounded_and_output_minimal(self):
        required_guidance = (
            "supplied requirement as your only source of facts",
            "only on its details",
            "Do not use unstated general knowledge",
            "Interpret the intended meaning of any wording",
            "rather than\n  looking for a fixed list of mandatory keywords",
            "explicitly mandatory priority should normally receive weight 100",
            "This is guidance, not a validation rule",
            "Return exactly one entry for each of the nine",
            "contain only criterion, weight, weight_reason, mandatory",
            "Do not return evidence, confidence, ambiguity, human-review",
        )

        for guidance in required_guidance:
            with self.subTest(guidance=guidance):
                self.assertIn(guidance, MATCHING_CONFIGURATION_PROMPT)

        for universal_criterion in (
            "locality",
            "micro_location",
            "transport",
            "demand",
            "property_size",
        ):
            self.assertIn(universal_criterion, MATCHING_CONFIGURATION_PROMPT)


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
        create_agent.assert_called_once_with(
            name="MatchingConfigurationAgent",
            instructions=MATCHING_CONFIGURATION_PROMPT,
            output_type=MatchingConfigurationSuggestions,
        )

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
        self.assertEqual(parking.mandatory_threshold, 8.0)

        universal_entries = configuration.criteria[:5]
        self.assertTrue(all(entry.mandatory for entry in universal_entries))
        self.assertTrue(
            all(
                entry.source == "universal_mandatory"
                for entry in universal_entries
            )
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
