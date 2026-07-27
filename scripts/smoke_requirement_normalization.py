"""Run the complete requirement-normalization workflow without PostgreSQL.

This is a live-AI smoke test, not an automated unit test. It creates the same
three agents as the background worker, calls ``process_a_requirement`` in the
same order, checks the resulting configuration, and prints JSON that can be
inspected or saved. It never calls a database function.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pydantic_ai.capabilities import Thinking


PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from agents import create_normalization_agent
from normalization.matching_configuration_agent import (
    create_matching_configuration_agent,
)
from normalization.normalization_schema import (
    LocationExtractionSchema,
    SizeAndUseExtractionSchema,
)
from normalization.normalization_tools import LOCATION_TOOLS
from normalize import process_a_requirement
from utils.prompts import (
    LOCATION_REQUIREMENT_NORMALIZATION_PROMPT,
    SIZE_AND_USE_NORMALIZATION_PROMPT,
)


EXPECTED_CALL_ORDER = ["location", "size_and_use", "matching_configuration"]
SMOKE_MODEL_SETTINGS = {"max_tokens": 8_192}
SMOKE_CAPABILITIES = [Thinking(effort="low")]
AI_SUGGESTION_FIELDS = (
    "criterion",
    "weight",
    "weight_reason",
    "mandatory",
    "mandatory_reason",
)


@dataclass(frozen=True)
class SmokeScenario:
    """One raw requirement and the configuration behaviour it should prove."""

    name: str
    purpose: str
    raw_requirement: dict[str, Any]
    expected_ai_mandatory: tuple[str, ...]
    expect_all_ai_weights_neutral: bool = False


SCENARIOS = (
    SmokeScenario(
        name="explicit_additional_mandatory",
        purpose=(
            "An explicit parking minimum becomes an additional mandatory "
            "AI-managed criterion."
        ),
        raw_requirement={
            "operator": "Example health-services operator",
            "location": "Bristol",
            "size": "8,000 to 10,000 sq ft",
            "outdoor_space": "Preferred but not essential",
            "parking_spaces": (
                "At least 20 on-site spaces are mandatory; reject any "
                "property with fewer."
            ),
            "use_class": "Not specified",
            "planning_restriction_minimum_requirement": "Not specified",
            "building_type": "No preference",
            "requirement_notes": (
                "Parking is the only additional pass/fail condition."
            ),
        },
        expected_ai_mandatory=("parking",),
    ),
    SmokeScenario(
        name="preferences_without_additional_mandatory",
        purpose=(
            "Preferences can affect ranking without becoming pass/fail "
            "conditions."
        ),
        raw_requirement={
            "operator": "Example community operator",
            "location": "Cardiff",
            "size": "4,000 to 6,000 sq ft",
            "outdoor_space": (
                "A secure yard would be preferred but is not essential."
            ),
            "parking_spaces": "On-site parking preferred, not required",
            "use_class": "No preference",
            "planning_restriction_minimum_requirement": "None stated",
            "building_type": (
                "A detached building is preferred; other formats are acceptable."
            ),
            "requirement_notes": "All operator-specific details are preferences.",
        },
        expected_ai_mandatory=(),
    ),
    SmokeScenario(
        name="little_priority_information",
        purpose=(
            "Missing operator-specific priorities produce neutral AI-managed "
            "weights."
        ),
        raw_requirement={
            "operator": "Example operator",
            "location": "Leeds",
            "size": "5,000 sq ft",
            "outdoor_space": "Not specified",
            "parking_spaces": "Not specified",
            "use_class": "Not specified",
            "planning_restriction_minimum_requirement": "Not specified",
            "building_type": "Not specified",
            "requirement_notes": "No other property priorities were supplied.",
        },
        expected_ai_mandatory=(),
        expect_all_ai_weights_neutral=True,
    ),
)


class OrderedLiveAgent:
    """Record when a real agent starts, then delegate the live AI call."""

    def __init__(self, name: str, agent: Any, call_order: list[str]):
        self.name = name
        self.agent = agent
        self.call_order = call_order

    async def run(self, prompt: str) -> Any:
        self.call_order.append(self.name)
        return await self.agent.run(
            prompt,
            model_settings=SMOKE_MODEL_SETTINGS,
            capabilities=SMOKE_CAPABILITIES,
        )


def create_live_agents(
    call_order: list[str],
) -> tuple[OrderedLiveAgent, OrderedLiveAgent, OrderedLiveAgent]:
    """Create the same three real agents used by ``normalize_requirements``."""

    location_agent = create_normalization_agent(
        name="LocationNormalizationAgent",
        instructions=LOCATION_REQUIREMENT_NORMALIZATION_PROMPT,
        output_type=LocationExtractionSchema,
        tools=LOCATION_TOOLS,
    )
    size_and_use_agent = create_normalization_agent(
        name="SizeAndUseNormalizationAgent",
        instructions=SIZE_AND_USE_NORMALIZATION_PROMPT,
        output_type=SizeAndUseExtractionSchema,
    )
    configuration_agent = create_matching_configuration_agent()

    return (
        OrderedLiveAgent("location", location_agent, call_order),
        OrderedLiveAgent("size_and_use", size_and_use_agent, call_order),
        OrderedLiveAgent(
            "matching_configuration",
            configuration_agent,
            call_order,
        ),
    )


def ai_suggestions_from(configuration: dict[str, Any]) -> list[dict[str, Any]]:
    """Recover the nine AI fields from the complete merged configuration."""

    return [
        {field: entry[field] for field in AI_SUGGESTION_FIELDS}
        for entry in configuration["criteria"]
        if entry["source"] == "ai_suggestion"
    ]


def check_smoke_result(
    scenario: SmokeScenario,
    call_order: list[str],
    payload: dict[str, Any],
) -> dict[str, Any]:
    """Check the workflow invariants and the purpose of one live scenario."""

    configuration = payload["suggested_matching_configuration"]
    criteria = configuration["criteria"]
    ai_suggestions = ai_suggestions_from(configuration)
    universal_entries = [
        entry
        for entry in criteria
        if entry["source"] == "universal_mandatory"
    ]
    actual_ai_mandatory = tuple(
        entry["criterion"] for entry in ai_suggestions if entry["mandatory"]
    )

    if call_order != EXPECTED_CALL_ORDER:
        raise AssertionError(
            f"Expected call order {EXPECTED_CALL_ORDER}, received {call_order}"
        )
    if len(ai_suggestions) != 9:
        raise AssertionError(
            f"Expected 9 AI-managed entries, received {len(ai_suggestions)}"
        )
    if len(universal_entries) != 5 or len(criteria) != 14:
        raise AssertionError(
            "Expected 5 universal entries and 14 complete entries, "
            f"received {len(universal_entries)} and {len(criteria)}"
        )
    if actual_ai_mandatory != scenario.expected_ai_mandatory:
        raise AssertionError(
            "Expected AI-managed mandatory criteria "
            f"{scenario.expected_ai_mandatory}, received {actual_ai_mandatory}"
        )

    neutral_ai_criteria = [
        entry["criterion"]
        for entry in ai_suggestions
        if entry["weight"] == 50
    ]
    if (
        scenario.expect_all_ai_weights_neutral
        and len(neutral_ai_criteria) != len(ai_suggestions)
    ):
        raise AssertionError(
            "Expected all AI-managed weights to be neutral (50), but neutral "
            f"weights were returned only for {neutral_ai_criteria}"
        )

    return {
        "sequential_call_order": True,
        "ai_managed_entry_count": len(ai_suggestions),
        "universal_entry_count": len(universal_entries),
        "complete_entry_count": len(criteria),
        "ai_managed_mandatory_criteria": list(actual_ai_mandatory),
        "neutral_ai_managed_criteria": neutral_ai_criteria,
        "database_functions_called": 0,
    }


async def run_scenario(scenario: SmokeScenario) -> dict[str, Any]:
    """Run one live scenario entirely in memory and return inspectable evidence."""

    call_order: list[str] = []
    agents = create_live_agents(call_order)
    payload = await process_a_requirement(
        scenario.raw_requirement,
        *agents,
    )
    checks = check_smoke_result(scenario, call_order, payload)
    configuration = payload["suggested_matching_configuration"]

    return {
        "scenario": scenario.name,
        "purpose": scenario.purpose,
        "observed_ai_call_order": call_order,
        "raw_requirement": scenario.raw_requirement,
        "normalized_location": payload["normalized_location"],
        "normalized_size_and_use": payload["normalized_size_and_use"],
        "nine_ai_suggestions": ai_suggestions_from(configuration),
        "final_database_ready_configuration": configuration,
        "checks": checks,
    }


def parse_args() -> argparse.Namespace:
    """Read the optional scenario selection and evidence output directory."""

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--scenario",
        action="append",
        choices=[scenario.name for scenario in SCENARIOS],
        help="Run only this scenario. Repeat the option to choose more than one.",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        help="Also save one inspectable JSON evidence file per scenario.",
    )
    return parser.parse_args()


def selected_scenarios(names: list[str] | None) -> tuple[SmokeScenario, ...]:
    """Return all scenarios by default or the explicitly selected subset."""

    if not names:
        return SCENARIOS
    selected_names = set(names)
    return tuple(
        scenario for scenario in SCENARIOS if scenario.name in selected_names
    )


async def main() -> None:
    """Run the chosen scenarios, print evidence, and optionally save it."""

    args = parse_args()
    if args.output_dir:
        args.output_dir.mkdir(parents=True, exist_ok=True)

    for scenario in selected_scenarios(args.scenario):
        evidence = await run_scenario(scenario)
        rendered_evidence = json.dumps(evidence, indent=2, ensure_ascii=False)
        print(rendered_evidence)

        if args.output_dir:
            output_path = args.output_dir / f"{scenario.name}.json"
            output_path.write_text(rendered_evidence + "\n", encoding="utf-8")
            print(f"Saved smoke evidence to {output_path}")


if __name__ == "__main__":
    asyncio.run(main())

