from pydantic import BaseModel
from pydantic_ai import Agent

from lang3s.ml.agent import get_agent


class OutputModel(BaseModel):
    summary: str
    confidence: float


def test_get_agent_default():
    agent = get_agent()
    assert isinstance(agent, Agent)


def test_get_agent_with_output_type_and_tools():
    def dummy_tool(x: int) -> int:
        """Dummy tool."""
        return x + 1

    agent = get_agent(tools=[dummy_tool], output_type=OutputModel)
    assert isinstance(agent, Agent)
