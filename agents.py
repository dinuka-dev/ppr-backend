from __future__ import annotations

from typing import Any, Sequence

import logfire
from dotenv import load_dotenv
from httpx import AsyncClient, HTTPStatusError
from pydantic_ai import Agent, ModelSettings
from pydantic_ai.models.openrouter import OpenRouterModel, OpenRouterModelSettings
from pydantic_ai.providers.openrouter import OpenRouterProvider
from pydantic_ai.retries import AsyncTenacityTransport, RetryConfig, wait_retry_after
from pydantic_ai.capabilities import Thinking
from tenacity import retry_if_exception_type, stop_after_attempt, wait_exponential
from scoring.scoring_tools import build_google_maps_tools

load_dotenv()

DEFAULT_MODEL = "google/gemini-3-flash-preview" #"google/gemini-3-flash-preview"  "openai/gpt-5.4-mini" "x-ai/grok-4.3"
DEFAULT_REASONING = {"effort": "high"}

def configure_observability() -> None:
    logfire.configure(send_to_logfire="if-token-present")
    logfire.instrument_pydantic_ai()
    logfire.instrument_httpx(capture_all=True)


def log_openrouter_retry_sleep(retry_state):
    exc = retry_state.outcome.exception() if retry_state.outcome else None
    sleep_for = retry_state.next_action.sleep if retry_state.next_action else None

    if isinstance(exc, HTTPStatusError):
        response = exc.response
        retry_after = response.headers.get("retry-after")
        print(
            "OpenRouter retry backoff: "
            f"attempt={retry_state.attempt_number}, "
            f"status={response.status_code}, "
            f"sleep={sleep_for:.1f}s, "
            f"retry_after={retry_after}"
        )
    else:
        print(
            "OpenRouter retry backoff: "
            f"attempt={retry_state.attempt_number}, "
            f"sleep={sleep_for:.1f}s, "
            f"error={exc}"
        )


def create_retrying_http_client() -> AsyncClient:
    transport = AsyncTenacityTransport(
        config=RetryConfig(
            retry=retry_if_exception_type(HTTPStatusError),
            wait=wait_retry_after(
                fallback_strategy=wait_exponential(multiplier=1, max=60),
                max_wait=300,
            ),
            stop=stop_after_attempt(5),
            reraise=True,
            before_sleep=log_openrouter_retry_sleep,
        ),
        validate_response=lambda response: (
            response.raise_for_status()
            if response.status_code in {429, 502, 503, 504}
            else None
        ),
    )

    return AsyncClient(transport=transport)


model = OpenRouterModel(
    DEFAULT_MODEL,
    provider=OpenRouterProvider(http_client=create_retrying_http_client()),
)


# =====================================================================
# AGENT 1: NORMALIZATION AGENT
# =====================================================================

def create_normalization_agent(name: str, instructions: str, output_type: Any, tools: Sequence[Any] | None = None) -> Agent[str]:
    return Agent(
        model,
        capabilities=[Thinking(effort="high")],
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
        model,
        capabilities=[Thinking(effort="high")],
        name=name,
        instructions=instructions,
        output_type=output_type,
        tools=tuple(tools or ()),
        defer_model_check=True,
        model_settings=OpenRouterModelSettings(timeout=300.0)
    )
