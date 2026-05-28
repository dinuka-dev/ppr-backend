from __future__ import annotations

from typing import Any, Sequence

import logfire
from dotenv import load_dotenv
from pydantic_ai import Agent, ModelSettings
from pydantic_ai.models.openrouter import OpenRouterModel, OpenRouterModelSettings
from scoring.scoring_tools import build_google_maps_tools

load_dotenv()

DEFAULT_MODEL = "openrouter:google/gemini-3-flash-preview"


def configure_observability() -> None:
    logfire.configure()
    logfire.instrument_pydantic_ai()
    logfire.instrument_httpx(capture_all=True)


# =====================================================================
# AGENT 1: NORMALIZATION AGENT
# =====================================================================

def create_normalization_agent(name: str, instructions: str, output_type: Any, tools: Sequence[Any] | None = None) -> Agent[str]:
    return Agent(
        DEFAULT_MODEL,
        name=name,
        instructions=instructions,
        output_type=output_type,
        tools=tuple(tools or ()),
        defer_model_check=True,
        model_settings=OpenRouterModelSettings(timeout=300)
    )


async def run_agent(
    agent: Agent[Any, Any],
    user_prompt: str,
    *,
    deps: Any = None,
) -> Any:
    result = await agent.run(user_prompt, deps=deps)
    return result.output


# =====================================================================
# AGENT 2: SCORING AGENT
# =====================================================================

def create_scoring_agent(name: str, instructions: str, output_type: Any, tools: Sequence[Any] | None = None) -> Agent[str]:
    """Create an agent for scoring the property against the operator requirements."""

    return Agent(
        DEFAULT_MODEL,
        name=name,
        instructions=instructions,
        output_type=output_type,
        tools=tuple(tools or ()),
        defer_model_check=True,
        model_settings=OpenRouterModelSettings(timeout=300.0)
    )
