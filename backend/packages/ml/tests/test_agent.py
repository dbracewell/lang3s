import pytest
from pydantic import BaseModel
from pydantic_ai import Agent
from pydantic_ai.models.test import TestModel as PydanticTestModel

from lang3s.core import config
from lang3s.ml.agent import get_agent


class OutputModel(BaseModel):
    summary: str
    confidence: float


@pytest.fixture(autouse=True)
def offline_agent_config(monkeypatch: pytest.MonkeyPatch):
    # Story 001: test_agent.py uses monkeypatch to set config.agent_model to "test", so the
    # agent never needs AGENT_BASE_URL, a backend/.env, or network access.
    monkeypatch.setattr(config, "agent_model", "test")
    monkeypatch.setattr(config, "agent_base_url", None)


def test_get_agent_default():
    agent = get_agent()
    assert isinstance(agent, Agent)
    assert isinstance(agent.model, PydanticTestModel)
    assert agent.model.model_name == "test"


def test_get_agent_with_output_type_and_tools():
    def dummy_tool(x: int) -> int:
        """Dummy tool."""
        return x + 1

    agent = get_agent(tools=[dummy_tool], output_type=OutputModel)
    assert isinstance(agent, Agent)
    assert isinstance(agent.model, PydanticTestModel)
    assert agent.model.model_name == "test"
