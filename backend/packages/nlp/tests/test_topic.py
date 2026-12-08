from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from lang3s.nlp.pipeline.topic import naming
from lang3s.nlp.pipeline.topic.naming import generate_topic_keyphrase_names, generate_topic_names


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


def test_generate_topic_keyphrase_names():
    # Mock topics
    topic1 = MagicMock()
    topic1.is_fixed = False
    topic1.last_updated = datetime.now()
    topic1.keyword_counts = {"ai": 10, "deep learning": 8, "neural networks": 5}
    topic1.name = ""

    topic2 = MagicMock()
    topic2.is_fixed = False
    topic2.last_updated = datetime.now()
    topic2.keyword_counts = {"cooking": 12, "recipe": 7, "baking": 4}
    topic2.name = ""

    # Fixed topic should not be renamed
    topic_fixed = MagicMock()
    topic_fixed.is_fixed = True
    topic_fixed.last_updated = datetime.now()
    topic_fixed.keyword_counts = {"quantum": 20}
    topic_fixed.name = "Fixed Name"

    topics = [topic1, topic2, topic_fixed]
    generate_topic_keyphrase_names(topics)

    assert "ai" in topic1.name
    assert "cooking" in topic2.name
    assert topic_fixed.name == "Fixed Name"


def _topic_stub(*, name: str = "", is_fixed: bool = False, last_updated: datetime | None = None, embedding=None):
    return SimpleNamespace(
        name=name,
        is_fixed=is_fixed,
        last_updated=last_updated,
        embedding=[0.1, 0.2] if embedding is None else embedding,
    )


def _search_stub(sentences: list[str]) -> MagicMock:
    search = MagicMock()
    search.embedding_search = AsyncMock(return_value=[SimpleNamespace(content=text) for text in sentences])
    return search


@pytest.mark.anyio
async def test_generate_topic_names_updates_only_non_fixed_updated_topics(monkeypatch: pytest.MonkeyPatch):
    active = _topic_stub(last_updated=datetime.now())
    fixed = _topic_stub(name="Fixed Name", is_fixed=True, last_updated=datetime.now())
    stale = _topic_stub(name="Old Name", is_fixed=False, last_updated=None)
    topics = [active, fixed, stale]

    search = _search_stub(["machine learning models", "neural network training"])
    agent = MagicMock()
    agent.run = AsyncMock(return_value=SimpleNamespace(output="  Machine Learning  \n"))
    monkeypatch.setattr(naming, "get_agent", lambda: agent)

    await generate_topic_names(topics, search)  # type: ignore[arg-type]

    assert active.name == "Machine Learning"
    assert fixed.name == "Fixed Name"
    assert stale.name == "Old Name"
    agent.run.assert_awaited_once()


@pytest.mark.anyio
async def test_generate_topic_names_logs_and_preserves_keyword_name_on_agent_error(monkeypatch: pytest.MonkeyPatch):
    topic = _topic_stub(last_updated=datetime.now())
    fixed = _topic_stub(name="Fixed Name", is_fixed=True, last_updated=datetime.now())
    search = _search_stub(["alpha beta gamma", "alpha beta delta"])

    agent = MagicMock()
    agent.run = AsyncMock(side_effect=RuntimeError("LLM unavailable"))
    monkeypatch.setattr(naming, "get_agent", lambda: agent)

    logged: list[str] = []
    monkeypatch.setattr(naming.logger, "exception", lambda msg, *args, **kwargs: logged.append(msg))

    await generate_topic_names([topic, fixed], search)  # type: ignore[arg-type]

    # Keyword-based name was generated before the agent step and preserved when the agent failed.
    assert topic.name != ""
    assert "alpha" in topic.name
    assert fixed.name == "Fixed Name"
    assert logged == ["Failed to generate topic name from agent"]


@pytest.mark.anyio
async def test_generate_topic_names_continues_other_topics_when_one_agent_call_fails(monkeypatch: pytest.MonkeyPatch):
    failing_topic = _topic_stub(last_updated=datetime.now())
    succeeding_topic = _topic_stub(last_updated=datetime.now())
    search = _search_stub(["alpha beta gamma", "alpha beta delta"])

    agent = MagicMock()
    agent.run = AsyncMock(
        side_effect=[
            RuntimeError("LLM rate limit"),
            SimpleNamespace(output="  Succeeded Name  "),
        ]
    )
    monkeypatch.setattr(naming, "get_agent", lambda: agent)

    logged: list[str] = []
    monkeypatch.setattr(naming.logger, "exception", lambda msg, *args, **kwargs: logged.append(msg))

    await generate_topic_names([failing_topic, succeeding_topic], search)  # type: ignore[arg-type]

    assert failing_topic.name != ""
    assert "alpha" in failing_topic.name
    assert succeeding_topic.name == "Succeeded Name"
    assert logged == ["Failed to generate topic name from agent"]
