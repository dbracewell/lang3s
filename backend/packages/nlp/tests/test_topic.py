import json
import logging
import threading
from collections.abc import Callable, Iterator
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from pydantic import SecretStr

from lang3s.core import config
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


# Keyword names have five words, so with five words per topic no topic's name uses a word of another topic.
GREEK = "alpha beta gamma delta epsilon"
FRUIT = "apple banana cherry grape lemon"


def _search_by_topic(sentences: dict[float, list[str]], *, fail_on_second_search: float | None = None) -> MagicMock:
    """A search returning the sentences of the topic whose embedding is ``[key]``.

    The first search for a topic is for its keyword name, the second collects the sentences for the LLM prompt.
    """
    searched: list[float] = []

    async def embedding_search(embedding: list[float], **_kwargs: Any) -> list[SimpleNamespace]:
        key = embedding[0]
        searched.append(key)
        if key == fail_on_second_search and searched.count(key) == 2:
            raise RuntimeError("search failed")
        return [SimpleNamespace(content=text) for text in sentences[key]]

    search = MagicMock()
    search.embedding_search = AsyncMock(side_effect=embedding_search)
    return search


@pytest.fixture
def llm_on(monkeypatch: pytest.MonkeyPatch) -> None:
    """Turn LLM naming on. Tests using only this fixture replace ``get_agent``, so the URL is never called."""
    monkeypatch.setattr(config, "agent_base_url", "http://127.0.0.1:9/v1")


def _problems(caplog: pytest.LogCaptureFixture) -> list[logging.LogRecord]:
    """The warnings and errors logged by topic naming."""
    return [r for r in caplog.records if r.name == naming.logger.name and r.levelno >= logging.WARNING]


def _assert_warning_without_traceback(record: logging.LogRecord) -> None:
    assert record.levelno == logging.WARNING
    assert not record.exc_info
    assert not record.exc_text


@pytest.mark.anyio
async def test_generate_topic_names_without_a_base_url_uses_keyword_names_only(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
):
    """story 182 criterion 1: no LLM call, keyword names, and one log line however many topics there are."""
    monkeypatch.setattr(config, "agent_base_url", None)
    get_agent = MagicMock()
    monkeypatch.setattr(naming, "get_agent", get_agent)
    first = _topic_stub(last_updated=datetime.now(), embedding=[1.0])
    second = _topic_stub(last_updated=datetime.now(), embedding=[2.0])
    fixed = _topic_stub(name="Fixed Name", is_fixed=True, last_updated=datetime.now(), embedding=[3.0])
    topics = [first, second, fixed]
    search = _search_by_topic({1.0: [GREEK], 2.0: [FRUIT], 3.0: ["quantum"]})

    await generate_topic_names(topics, search)  # type: ignore[arg-type]

    get_agent.assert_not_called()
    assert set(first.name.split(", ")) == set(GREEK.split())
    assert set(second.name.split(", ")) == set(FRUIT.split())
    assert fixed.name == "Fixed Name"
    # Only the keyword step searched: nothing was collected for a prompt.
    assert search.embedding_search.await_count == len(topics)
    assert len([r for r in caplog.records if "llm naming is off" in r.getMessage().lower()]) == 1
    assert _problems(caplog) == []


@pytest.mark.anyio
async def test_generate_topic_names_updates_only_non_fixed_updated_topics(
    monkeypatch: pytest.MonkeyPatch, llm_on: None
):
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
@pytest.mark.parametrize("failing_step", ["build", "run"])
async def test_generate_topic_names_warns_and_preserves_keyword_name_on_agent_error(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, llm_on: None, failing_step: str
):
    """story 182 criteria 3 and 5: one warning per failed topic, naming the error type but not its message."""
    topics = [_topic_stub(last_updated=datetime.now()), _topic_stub(last_updated=datetime.now())]
    fixed = _topic_stub(name="Fixed Name", is_fixed=True, last_updated=datetime.now())
    search = _search_stub(["alpha beta gamma", "alpha beta delta"])
    error = RuntimeError("LLM unavailable")
    agent = MagicMock()
    agent.run = AsyncMock(side_effect=error)
    get_agent = MagicMock(side_effect=error) if failing_step == "build" else MagicMock(return_value=agent)
    monkeypatch.setattr(naming, "get_agent", get_agent)

    await generate_topic_names([*topics, fixed], search)  # type: ignore[arg-type]

    # Keyword-based names were generated before the agent step and preserved when the agent failed.
    assert all("alpha" in topic.name for topic in topics)
    assert fixed.name == "Fixed Name"
    problems = _problems(caplog)
    assert len(problems) == len(topics)
    for record in problems:
        _assert_warning_without_traceback(record)
        assert "RuntimeError" in record.getMessage()
    assert "LLM unavailable" not in caplog.text


@pytest.mark.anyio
async def test_generate_topic_names_continues_other_topics_when_one_agent_call_fails(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, llm_on: None
):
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

    await generate_topic_names([failing_topic, succeeding_topic], search)  # type: ignore[arg-type]

    assert "alpha" in failing_topic.name
    assert succeeding_topic.name == "Succeeded Name"
    [record] = _problems(caplog)
    _assert_warning_without_traceback(record)


@pytest.mark.anyio
@pytest.mark.parametrize("answer", ["", " \n\t "])
async def test_generate_topic_names_keeps_the_keyword_name_on_a_blank_answer(
    monkeypatch: pytest.MonkeyPatch, llm_on: None, answer: str
):
    """story 182 criterion 3 (edge): a blank answer does not erase the keyword name."""
    topic = _topic_stub(last_updated=datetime.now())
    agent = MagicMock()
    agent.run = AsyncMock(return_value=SimpleNamespace(output=answer))
    monkeypatch.setattr(naming, "get_agent", lambda: agent)

    await generate_topic_names([topic], _search_stub(["alpha beta"]))  # type: ignore[arg-type]

    agent.run.assert_awaited_once()
    assert "alpha" in topic.name


@pytest.mark.anyio
async def test_generate_topic_names_logs_the_traceback_when_collecting_sentences_fails(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, llm_on: None
):
    """story 182 (guard): a search error is ours, not the endpoint's, so its traceback is still logged."""
    failing_topic = _topic_stub(last_updated=datetime.now(), embedding=[1.0])
    succeeding_topic = _topic_stub(last_updated=datetime.now(), embedding=[2.0])
    search = _search_by_topic({1.0: [GREEK], 2.0: [FRUIT]}, fail_on_second_search=1.0)
    agent = MagicMock()
    agent.run = AsyncMock(return_value=SimpleNamespace(output="Succeeded Name"))
    monkeypatch.setattr(naming, "get_agent", lambda: agent)

    await generate_topic_names([failing_topic, succeeding_topic], search)  # type: ignore[arg-type]

    assert "alpha" in failing_topic.name
    assert succeeding_topic.name == "Succeeded Name"
    [record] = _problems(caplog)
    assert record.levelno == logging.ERROR
    assert record.exc_info
    assert "search failed" in str(record.exc_info[1])


# --------------------------------------------------------------------------------------------------------------------
# Story 182-optional-llm: the real client against a fake chat completions server on localhost
# --------------------------------------------------------------------------------------------------------------------

RAW_AGENT_KEY = "s182-raw-agent-key-0123456789"

# Gets the authorization header and the JSON body of a request, and returns the status and JSON body of the response.
Responder = Callable[[str, dict[str, Any]], tuple[int, dict[str, Any]]]


def _completion(content: str) -> dict[str, Any]:
    message = {"role": "assistant", "content": content}
    return {
        "id": "1",
        "object": "chat.completion",
        "created": 1,
        "model": "m",
        "choices": [{"index": 0, "finish_reason": "stop", "message": message}],
    }


@pytest.fixture
def serve_llm(monkeypatch: pytest.MonkeyPatch) -> Iterator[Callable[[Responder], None]]:
    """Return a function that starts a fake LLM server and points the agent settings at it."""
    servers: list[ThreadingHTTPServer] = []

    def serve(respond: Responder) -> None:
        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                status, answer = respond(self.headers.get("Authorization", ""), body)
                payload = json.dumps(answer).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            def log_message(self, format: str, *args: Any) -> None:
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        servers.append(server)
        threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()
        monkeypatch.setattr(config, "agent_base_url", f"http://127.0.0.1:{server.server_port}/v1")
        monkeypatch.setattr(config, "agent_model", "configured-model")
        monkeypatch.setattr(config, "agent_api_key", SecretStr(RAW_AGENT_KEY))

    yield serve
    for server in servers:
        server.shutdown()
        server.server_close()


@pytest.mark.anyio
async def test_a_rejected_call_never_logs_the_key_and_other_topics_are_still_named(
    serve_llm: Callable[[Responder], None], caplog: pytest.LogCaptureFixture
):
    """story 182 criteria 2, 3 and 5: the endpoint rejects one topic with a 401 that echoes the key, and names the
    other. The log has the error type and status only."""
    authorizations: list[str] = []
    models: list[str] = []

    def respond(authorization: str, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        authorizations.append(authorization)
        models.append(body["model"])
        if "alpha" in json.dumps(body["messages"]):
            return 401, {"error": {"message": f"Invalid credentials: {authorization}", "code": "invalid_api_key"}}
        return 200, _completion("  fresh fruit \n")

    serve_llm(respond)
    rejected = _topic_stub(last_updated=datetime.now(), embedding=[1.0])
    named = _topic_stub(last_updated=datetime.now(), embedding=[2.0])
    search = _search_by_topic({1.0: [GREEK], 2.0: [FRUIT]})

    await generate_topic_names([rejected, named], search)  # type: ignore[arg-type]

    # The key really reached the endpoint, so the 401 body really echoed it.
    assert authorizations == [f"Bearer {RAW_AGENT_KEY}"] * 2
    assert models == ["configured-model"] * 2
    assert "alpha" in rejected.name
    assert named.name == "Fresh Fruit"

    [record] = _problems(caplog)
    _assert_warning_without_traceback(record)
    assert "ModelAuthenticationError" in record.getMessage()
    assert "401" in record.getMessage()
    # caplog.text includes rendered tracebacks. The records hold what other handlers could still print.
    assert RAW_AGENT_KEY not in caplog.text
    assert RAW_AGENT_KEY not in str([vars(r) for r in caplog.records])


@pytest.mark.anyio
async def test_an_unreachable_endpoint_keeps_the_keyword_name(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
):
    """story 182 criterion 3: a refused connection leaves the keyword name and one warning without a traceback."""
    # Bind and close a server to get a local port nothing listens on.
    server = ThreadingHTTPServer(("127.0.0.1", 0), BaseHTTPRequestHandler)
    server.server_close()
    monkeypatch.setattr(config, "agent_base_url", f"http://127.0.0.1:{server.server_port}/v1")
    monkeypatch.setattr(config, "agent_api_key", SecretStr(RAW_AGENT_KEY))
    topic = _topic_stub(last_updated=datetime.now())

    await generate_topic_names([topic], _search_stub(["alpha beta"]))  # type: ignore[arg-type]

    assert "alpha" in topic.name
    [record] = _problems(caplog)
    _assert_warning_without_traceback(record)
    assert RAW_AGENT_KEY not in caplog.text
    assert RAW_AGENT_KEY not in str([vars(r) for r in caplog.records])
    # Without an HTTP response there is no status to report.
    assert "status" not in record.getMessage().lower()
