"""Tests for services/domain/topic/worker.py: ``TopicRepository(session).read_topics`` is passed to
``Lang3sTopicModel.read_topics`` while the DB session is open, and ``worker.py`` passes ruff."""

import subprocess
import sys
from contextlib import asynccontextmanager
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

from lang3s.services.domain.topic import worker

WORKER_PATH = Path(worker.__file__).resolve()


class _StopWorker(BaseException):
    """Raised from the fake Redis client to break the worker's infinite loop (not caught by `except Exception`)."""


@pytest.mark.anyio
async def test_read_topics_runs_while_db_session_is_open(monkeypatch: pytest.MonkeyPatch):
    """The session stays open around read_topics with TopicRepository bound to it and is closed afterwards."""
    state = {"open": False, "entered": 0, "exited": 0}
    calls: list[tuple[bool, dict]] = []
    repo_calls: list[tuple[bool, object]] = []
    session_obj = AsyncMock()
    repo_mock = AsyncMock()
    repo_mock.read_topics = AsyncMock(return_value=[])

    @asynccontextmanager
    async def fake_session():
        state["open"] = True
        state["entered"] += 1
        try:
            yield session_obj
        finally:
            state["open"] = False
            state["exited"] += 1

    def fake_topic_repository(session: object) -> AsyncMock:
        repo_calls.append((state["open"], session))
        return repo_mock

    class FakeTopicModel:
        async def read_topics(self, **kwargs):
            calls.append((state["open"], kwargs))

    class StopRedis:
        async def __aenter__(self):
            raise _StopWorker

        async def __aexit__(self, *exc):
            return False

    monkeypatch.setattr(worker, "async_db_session", fake_session)
    monkeypatch.setattr(worker, "TopicRepository", fake_topic_repository)
    monkeypatch.setattr(worker, "Lang3sTopicModel", FakeTopicModel)
    monkeypatch.setattr(worker, "RedisAsyncClient", StopRedis)

    with pytest.raises(_StopWorker):
        await worker.topic_model_worker()

    assert repo_calls == [(True, session_obj)]
    assert calls == [(True, {"reader": repo_mock.read_topics})]
    assert state == {"open": False, "entered": 1, "exited": 1}


def test_worker_module_passes_ruff():
    """worker.py has no ruff errors (the unused `as session` binding, F841, is gone)."""
    proc = subprocess.run(
        [sys.executable, "-m", "ruff", "check", "--no-cache", str(WORKER_PATH)],
        capture_output=True,
        text=True,
        cwd=Path(__file__).resolve().parents[3],
        timeout=120,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "F841" not in proc.stdout
