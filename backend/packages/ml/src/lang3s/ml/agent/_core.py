import os
from collections.abc import Callable
from typing import Any, overload

from pydantic import BaseModel
from pydantic_ai import Agent, ModelSettings, NativeOutput
from pydantic_ai.models.openai import OpenAIChatModel
from pydantic_ai.providers.openai import OpenAIProvider
from pydantic_ai_harness import SummarizingCompaction

from lang3s.core import config

from ._local_models import get_local_model

os.environ["PYDANTIC_AI_NO_BANNER"] = "1"

# Sent when AGENT_API_KEY is empty: the OpenAI client rejects an empty key, and without one the provider would
# send OPENAI_API_KEY to AGENT_BASE_URL.
_NO_API_KEY = "no-api-key"


@overload
def get_agent(
    *,
    tools: list[Callable[..., Any]] | None = None,
    output_type: None = None,
) -> Agent[None, str]: ...


@overload
def get_agent[R: BaseModel](
    *,
    tools: list[Callable[..., Any]] | None = None,
    output_type: type[R],
) -> Agent[None, R]: ...


def get_agent[R: BaseModel](
    *,
    tools: list[Callable[..., Any]] | None = None,
    output_type: type[R] | None = None,
) -> Agent[None, R | str]:
    """Create and return an instance of the Lang3s agent.

    Returns:
        Agent: An instance of the Lang3s agent configured with the specified model and output type.
    """
    model = config.agent_model
    context_window = None
    output_model = NativeOutput(output_type) if output_type else str
    if config.agent_base_url:
        api_key = config.agent_api_key.get_secret_value() or _NO_API_KEY
        provider = OpenAIProvider(base_url=config.agent_base_url, api_key=api_key)
        model = OpenAIChatModel(config.agent_model, provider=provider)
        context_window = model.context_window or config.agent_model_context_window

    return Agent(
        model=model,
        output_type=output_model,
        tools=tools or [],
        capabilities=[
            SummarizingCompaction(
                max_fraction=0.9,
                keep_messages=20,
                context_window=context_window,
            )
        ],
    )


def get_lora_agent(adapter_name: str) -> Agent[None, str]:
    """Create and return an instance of the Lang3s LoRA agent.

    Returns:
        Agent: An instance of the Lang3s LoRA agent configured with the specified model.
    """
    provider = OpenAIProvider(base_url=config.agent_base_url, api_key="your_api_key_here")
    local_model = get_local_model(config.lora_agent_base_model)
    model = OpenAIChatModel(
        local_model.filename,
        provider=provider,
    )

    return Agent(
        model=model,
        model_settings=ModelSettings(
            extra_body={
                "id": local_model.adapter_id(adapter_name),
                "scale": 1.0,
            }
        ),
        capabilities=[
            SummarizingCompaction(
                max_fraction=0.9,
                keep_messages=20,
                context_window=4096,
            )
        ],
    )
