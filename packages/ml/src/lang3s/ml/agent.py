import os
from collections.abc import Callable
from typing import Any, overload

from pydantic import BaseModel
from pydantic_ai import Agent, NativeOutput
from pydantic_ai.models.openai import OpenAIChatModel
from pydantic_ai.providers.openai import OpenAIProvider

from lang3s.core import config

os.environ["PYDANTIC_AI_NO_BANNER"] = "1"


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
) -> Agent[None, R] | Agent[None, str]:
    """Create and return an instance of the Lang3s agent.

    Returns:
        Agent: An instance of the Lang3s agent configured with the specified model and output type.
    """
    model = config.agent_model

    if config.agent_base_url:
        provider = OpenAIProvider(base_url=config.agent_base_url)
        model = OpenAIChatModel(config.agent_model, provider=provider)

    if output_type:
        agent = Agent(
            model=model,
            output_type=NativeOutput(output_type),
            tools=tools or [],
        )
    else:
        agent = Agent(model=model, tools=tools or [])

    return agent
