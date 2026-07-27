"""AI generation for one requirement's matching configuration."""

from __future__ import annotations

import json
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict
from pydantic_ai import Agent, NativeOutput

from agents import create_normalization_agent
from normalization.matching_configuration import (
    MatchingConfiguration,
    MatchingConfigurationSuggestions,
    OperatorSpecificCriterionName,
    merge_matching_configuration,
)
from utils.prompts import MATCHING_CONFIGURATION_PROMPT


class AgentCriterionSuggestion(BaseModel):
    """Provider-compatible wire shape for one AI-managed suggestion."""

    model_config = ConfigDict(extra="forbid", strict=True)

    criterion: OperatorSpecificCriterionName
    weight: Literal["25", "50", "75", "100"]
    weight_reason: str
    mandatory: bool
    mandatory_reason: str | None = None


class MatchingConfigurationAgentOutput(BaseModel):
    """Provider-compatible wire shape returned by the live Google model."""

    model_config = ConfigDict(extra="forbid", strict=True)

    criteria: list[AgentCriterionSuggestion]


def create_matching_configuration_agent() -> Agent:
    """Create the agent that returns provider-compatible suggestions."""

    return create_normalization_agent(
        name="MatchingConfigurationAgent",
        instructions=MATCHING_CONFIGURATION_PROMPT,
        output_type=NativeOutput(MatchingConfigurationAgentOutput),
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


def prepare_suggestions_for_strict_validation(agent_output: Any) -> Any:
    """Convert the provider's weight and null wire strings to domain values."""

    if not isinstance(agent_output, MatchingConfigurationAgentOutput):
        return agent_output

    suggestion_data = agent_output.model_dump()
    for suggestion in suggestion_data["criteria"]:
        suggestion["weight"] = int(suggestion["weight"])
        if suggestion["mandatory_reason"] == "null":
            suggestion["mandatory_reason"] = None
    return suggestion_data


async def generate_matching_configuration(
    raw_requirement: dict[str, Any],
    configuration_agent: Agent,
) -> MatchingConfiguration:
    """Generate, validate, and merge one in-memory matching configuration."""

    agent_input = serialize_raw_requirement(raw_requirement)
    agent_result = await configuration_agent.run(agent_input)
    suggestion_data = prepare_suggestions_for_strict_validation(
        agent_result.output
    )
    validated_suggestions = MatchingConfigurationSuggestions.model_validate(
        suggestion_data
    )
    return merge_matching_configuration(validated_suggestions)
