"""Story 001: the ruff error in services/domain/topic/worker.py is fixed by removing the unused ``as session``
binding while keeping the session open around ``read_topics``."""

import subprocess
import sys
from contextlib import asynccontextmanager
from pathlib import Path

import pytest
from lang3s.services.domain.topic import worker

WORKER_PATH = Path(worker.__file__).resolve()


class _StopWorker(BaseException):
    """Raised from the fake Redis client to break the worker's infinite loop (not caught by `except Exception`)."""


@pytest.mark.anyio
async def test_read_topics_runs_while_db_session_is_open(monkeypatch: pytest.MonkeyPatch):
    """The session stays open around read_topics and is closed afterwards."""
    state = {"open": False, "entered": 0, "exited": 0}
    calls: list[tuple[bool, dict]] = []

    @asynccontextmanager
    async def fake_session():
        state["open"] = True
        state["entered"] += 1
        try:
            yield object()
        finally:
            state["open"] = False
            state["exited"] += 1

    class FakeTopicModel:
        async def read_topics(self, **kwargs):
            calls.append((state["open"], kwargs))

    class StopRedis:
        async def __aenter__(self):
            raise _StopWorker

        async def __aexit__(self, *exc):
            return False

    monkeypatch.setattr(worker, "async_db_session", fake_session)
    monkeypatch.setattr(worker, "Lang3sTopicModel", FakeTopicModel)
    monkeypatch.setattr(worker, "RedisAsyncClient", StopRedis)

    with pytest.raises(_StopWorker):
        await worker.topic_model_worker()

    assert calls == [(True, {"reader": None})]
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
