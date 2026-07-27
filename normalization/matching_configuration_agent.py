"""AI generation for one requirement's matching configuration."""

from __future__ import annotations

import json
from typing import Any

from pydantic_ai import Agent

from agents import create_normalization_agent
from normalization.matching_configuration import (
    MatchingConfiguration,
    MatchingConfigurationSuggestions,
    merge_matching_configuration,
)
from utils.prompts import MATCHING_CONFIGURATION_PROMPT


def create_matching_configuration_agent() -> Agent:
    """Create the dedicated agent that returns nine validated suggestions."""

    return create_normalization_agent(
        name="MatchingConfigurationAgent",
        instructions=MATCHING_CONFIGURATION_PROMPT,
        output_type=MatchingConfigurationSuggestions,
    )


def serialize_raw_requirement(raw_requirement: dict[str, Any]) -> str:
    """Serialize the complete raw requirement as the agent's only user input."""

    if not isinstance(raw_requirement, dict):
        raise TypeError("raw_requirement must be a dictionary")

    try:
        return json.dumps(
            raw_requirement,
            ensure_ascii=False,
            indent=2,
            sort_keys=True,
        )
    except (TypeError, ValueError) as error:
        raise ValueError(
            "raw_requirement must contain JSON-serializable values"
        ) from error


async def generate_matching_configuration(
    raw_requirement: dict[str, Any],
    configuration_agent: Agent,
) -> MatchingConfiguration:
    """Generate, validate, and merge one in-memory matching configuration."""

    agent_input = serialize_raw_requirement(raw_requirement)
    agent_result = await configuration_agent.run(agent_input)
    validated_suggestions = MatchingConfigurationSuggestions.model_validate(
        agent_result.output
    )
    return merge_matching_configuration(validated_suggestions)
