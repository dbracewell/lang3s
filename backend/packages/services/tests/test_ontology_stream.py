"""Story 004-stream-system-key, criterion 4.

The backend's ``GET /ontology/stream`` route sends ``config.system_key`` as the ``x-lang3s-system-key`` header instead
of the hard-coded ``"changeme"``. ``httpx.AsyncClient`` is mocked, so no network is used.
"""

from typing import Any
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from lang3s.services.domain.ontology.router import ontology_router

from lang3s.core.config import config

SYSTEM_KEY_VALUE = "3f9c1e0b7a6d4c2e8b5a9f1d0c3e7b6a"


class _RecordingAsyncClient:
    """Stand-in for ``httpx.AsyncClient`` that records every ``post`` call."""

    calls: list[dict[str, Any]] = []

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        response = MagicMock()
        response.raise_for_status = MagicMock(return_value=None)
        response.json = MagicMock(return_value={"message": "Event accepted"})
        self.post = AsyncMock(side_effect=self._record(response))

    def _record(self, response: MagicMock):
        def record(*args: Any, **kwargs: Any) -> MagicMock:
            _RecordingAsyncClient.calls.append({"args": args, "kwargs": kwargs})
            return response

        return record

    async def __aenter__(self) -> "_RecordingAsyncClient":
        return self

    async def __aexit__(self, *exc: Any) -> None:
        return None


@pytest.fixture
def recorded_calls(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    _RecordingAsyncClient.calls = []
    monkeypatch.setattr(httpx, "AsyncClient", _RecordingAsyncClient)
    return _RecordingAsyncClient.calls


@pytest.fixture
def client() -> TestClient:
    app = FastAPI()
    app.include_router(ontology_router)
    return TestClient(app)


def _sent_headers(calls: list[dict[str, Any]]) -> dict[str, str]:
    assert len(calls) == 1, f"expected exactly one POST to the frontend, got {len(calls)}"
    headers = calls[0]["kwargs"].get("headers")
    assert isinstance(headers, dict), "the POST must pass headers as a dict"
    return {str(k).lower(): v for k, v in headers.items()}


def test_c4_ontology_stream_sends_config_system_key_header(
    monkeypatch: pytest.MonkeyPatch, recorded_calls: list[dict[str, Any]], client: TestClient
):
    """criterion 4: GET /ontology/stream sends config.system_key as the x-lang3s-system-key header."""
    monkeypatch.setattr(config, "system_key", SYSTEM_KEY_VALUE)

    response = client.get("/ontology/stream")

    assert response.status_code == 200
    headers = _sent_headers(recorded_calls)
    assert headers.get("x-lang3s-system-key") == SYSTEM_KEY_VALUE


def test_c4_ontology_stream_header_follows_the_configured_value(
    monkeypatch: pytest.MonkeyPatch, recorded_calls: list[dict[str, Any]], client: TestClient
):
    """criterion 4: the header is read from config.system_key at request time, not a constant."""
    other_value = "a1b2c3d4e5f60718293a4b5c6d7e8f90"
    monkeypatch.setattr(config, "system_key", other_value)

    client.get("/ontology/stream")

    assert _sent_headers(recorded_calls).get("x-lang3s-system-key") == other_value


def test_c4_ontology_stream_never_sends_the_hard_coded_changeme(
    monkeypatch: pytest.MonkeyPatch, recorded_calls: list[dict[str, Any]], client: TestClient
):
    """criterion 4: the hard-coded "changeme" header value is gone."""
    monkeypatch.setattr(config, "system_key", SYSTEM_KEY_VALUE)

    client.get("/ontology/stream")

    assert _sent_headers(recorded_calls).get("x-lang3s-system-key") != "changeme"
