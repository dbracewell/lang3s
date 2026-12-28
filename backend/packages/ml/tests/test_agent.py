"""Story 182-optional-llm, criteria 2, 5 and 6: which API key ``get_agent`` sends to ``AGENT_BASE_URL``.

The real pydantic-ai/OpenAI client talks to a fake chat completions server on localhost, so nothing leaves the machine.
"""

import json
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import pytest
from pydantic import SecretStr

from lang3s.core import config
from lang3s.ml.agent import get_agent


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture
def llm_requests(monkeypatch: pytest.MonkeyPatch) -> Iterator[list[dict[str, Any]]]:
    """Point the agent settings at a fake server that always answers "Pong", and return the requests it receives."""
    requests: list[dict[str, Any]] = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            headers = {name.lower(): value for name, value in self.headers.items()}
            requests.append({"path": self.path, "headers": headers, "body": body})
            message = {"role": "assistant", "content": "Pong"}
            answer = {
                "id": "1",
                "object": "chat.completion",
                "created": 1,
                "model": "m",
                "choices": [{"index": 0, "finish_reason": "stop", "message": message}],
            }
            payload = json.dumps(answer).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, format: str, *args: Any) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
    thread.start()
    monkeypatch.setattr(config, "agent_base_url", f"http://127.0.0.1:{server.server_port}/v1")
    monkeypatch.setattr(config, "agent_model", "configured-model")
    yield requests
    server.shutdown()
    server.server_close()
    thread.join()


@pytest.mark.anyio
async def test_get_agent_sends_the_configured_key_and_model(
    llm_requests: list[dict[str, Any]], monkeypatch: pytest.MonkeyPatch
):
    """criteria 2 and 5: the real key value is sent, not its mask, and it beats OPENAI_API_KEY."""
    monkeypatch.setenv("OPENAI_API_KEY", "openai-key-from-env")
    monkeypatch.setattr(config, "agent_api_key", SecretStr("configured-key"))

    result = await get_agent().run("Ping")

    assert result.output == "Pong"
    [request] = llm_requests
    assert request["path"] == "/v1/chat/completions"
    assert request["headers"]["authorization"] == "Bearer configured-key"
    assert request["body"]["model"] == "configured-model"


@pytest.mark.anyio
@pytest.mark.parametrize("openai_key", [None, "openai-key-from-env"])
async def test_get_agent_works_without_a_key_and_never_sends_openai_api_key(
    llm_requests: list[dict[str, Any]], monkeypatch: pytest.MonkeyPatch, openai_key: str | None
):
    """criterion 6: an endpoint that needs no key works, and OPENAI_API_KEY is not leaked to it."""
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    if openai_key is not None:
        monkeypatch.setenv("OPENAI_API_KEY", openai_key)
    monkeypatch.setattr(config, "agent_api_key", SecretStr(""))

    result = await get_agent().run("Ping")

    assert result.output == "Pong"
    [request] = llm_requests
    assert "openai-key-from-env" not in str(request)
