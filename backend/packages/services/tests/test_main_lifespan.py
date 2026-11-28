"""Tests for the ``lifespan`` in services/apps/main.py (story 033): the topic worker task is kept, cancelled on
shutdown and awaited to completion before the database session manager is closed. The DB, ontology and the worker
are all mocked."""

import asyncio
from unittest.mock import MagicMock

import pytest
from fastapi import FastAPI

from lang3s.services.apps import main


class _FakeSessionManager:
    def __init__(self, log: list[str]):
        self._log = log
        self._initialized = False

    def init(self) -> None:
        self._log.append("session_manager.init")
        self._initialized = True

    @property
    def is_initialized(self) -> bool:
        return self._initialized

    async def close(self) -> None:
        self._log.append("session_manager.close")
        self._initialized = False


@pytest.fixture
def call_log(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    log: list[str] = []
    monkeypatch.setattr(main, "session_manager", _FakeSessionManager(log))
    monkeypatch.setattr(main, "register_ontology_provider", lambda provider: log.append("register_ontology_provider"))
    monkeypatch.setattr(main, "get_ontology", lambda *args, **kwargs: log.append("get_ontology"))
    return log


@pytest.mark.anyio
async def test_shutdown_cancels_and_awaits_worker_before_closing_sessions(
    monkeypatch: pytest.MonkeyPatch, call_log: list[str]
):
    """AC1: on shutdown the worker task is cancelled and finishes before session_manager.close is called."""

    async def blocking_worker():
        call_log.append("worker started")
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            call_log.append("worker cancelled")
            # Simulate cleanup that takes a few loop iterations, so a lifespan that only cancels without awaiting
            # would reach session_manager.close first.
            for _ in range(3):
                await asyncio.sleep(0)
            raise
        finally:
            call_log.append("worker finished")

    monkeypatch.setattr(main, "topic_model_worker", blocking_worker)

    async with main.lifespan(FastAPI()):
        await asyncio.sleep(0)  # let the worker task start
        assert "worker started" in call_log
        assert "session_manager.close" not in call_log

    assert "worker cancelled" in call_log
    assert "worker finished" in call_log
    assert "session_manager.close" in call_log
    assert call_log.index("worker finished") < call_log.index("session_manager.close")


@pytest.mark.anyio
async def test_shutdown_leaves_no_pending_worker_task(monkeypatch: pytest.MonkeyPatch, call_log: list[str]):
    """AC1: after lifespan exits, the worker task is done (not left running in the background)."""
    tasks: list[asyncio.Task] = []

    async def blocking_worker():
        task = asyncio.current_task()
        assert task is not None
        tasks.append(task)
        await asyncio.Event().wait()

    monkeypatch.setattr(main, "topic_model_worker", blocking_worker)

    async with main.lifespan(FastAPI()):
        await asyncio.sleep(0)

    assert len(tasks) == 1
    assert tasks[0].done()
    assert tasks[0].cancelled()


@pytest.mark.anyio
async def test_shutdown_after_worker_crashed_still_closes_sessions(
    monkeypatch: pytest.MonkeyPatch, call_log: list[str]
):
    """AC1 (failure mode): if the worker task already died with an error, shutdown does not raise and still closes
    the session manager."""

    async def crashing_worker():
        call_log.append("worker started")
        raise RuntimeError("worker crashed")

    logger_mock = MagicMock()
    monkeypatch.setattr(main, "topic_model_worker", crashing_worker)
    monkeypatch.setattr(main, "logger", logger_mock)

    async with main.lifespan(FastAPI()):
        for _ in range(3):
            await asyncio.sleep(0)
        assert "worker started" in call_log

    assert call_log[-1] == "session_manager.close"
    assert logger_mock.exception.called


@pytest.mark.anyio
async def test_shutdown_after_worker_returned_still_closes_sessions(
    monkeypatch: pytest.MonkeyPatch, call_log: list[str]
):
    """AC1 (boundary): if the worker task already returned normally, shutdown does not raise and closes sessions."""

    async def finished_worker():
        call_log.append("worker finished")

    monkeypatch.setattr(main, "topic_model_worker", finished_worker)

    async with main.lifespan(FastAPI()):
        for _ in range(3):
            await asyncio.sleep(0)

    assert call_log.index("worker finished") < call_log.index("session_manager.close")
    assert call_log[-1] == "session_manager.close"


class _BodyFailure(RuntimeError):
    """Raised from inside the lifespan body."""


@pytest.mark.anyio
async def test_body_exception_still_stops_worker_closes_sessions_and_propagates(
    monkeypatch: pytest.MonkeyPatch, call_log: list[str]
):
    """AC1 (failure mode): an exception raised inside the lifespan body still cancels and awaits the worker and
    closes the session manager, and the original body exception reaches the caller unchanged."""
    tasks: list[asyncio.Task] = []

    async def blocking_worker():
        task = asyncio.current_task()
        assert task is not None
        tasks.append(task)
        try:
            await asyncio.Event().wait()
        finally:
            call_log.append("worker finished")

    monkeypatch.setattr(main, "topic_model_worker", blocking_worker)

    with pytest.raises(_BodyFailure, match="^app body failed$"):
        async with main.lifespan(FastAPI()):
            await asyncio.sleep(0)
            raise _BodyFailure("app body failed")

    assert len(tasks) == 1
    assert tasks[0].done() and tasks[0].cancelled()
    assert "session_manager.close" in call_log
    assert call_log.index("worker finished") < call_log.index("session_manager.close")


@pytest.mark.anyio
async def test_outer_cancellation_during_worker_cleanup_propagates_and_closes_sessions(
    monkeypatch: pytest.MonkeyPatch, call_log: list[str]
):
    """AC1 (failure mode): if the task running lifespan is itself cancelled while it waits for the worker to finish
    cleaning up, the CancelledError is not swallowed (the lifespan task ends cancelled) and the session manager is
    still closed."""
    cleanup_started = asyncio.Event()
    release_cleanup = asyncio.Event()

    async def slow_cleanup_worker():
        call_log.append("worker started")
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            call_log.append("worker cleanup started")
            cleanup_started.set()
            await release_cleanup.wait()
            raise
        finally:
            call_log.append("worker finished")

    monkeypatch.setattr(main, "topic_model_worker", slow_cleanup_worker)

    async def run_lifespan():
        async with main.lifespan(FastAPI()):
            await asyncio.sleep(0)  # let the worker task start, then shut down

    lifespan_task = asyncio.create_task(run_lifespan())
    try:
        await asyncio.wait_for(cleanup_started.wait(), timeout=2)
        assert "session_manager.close" not in call_log

        lifespan_task.cancel()
        done, _ = await asyncio.wait([lifespan_task], timeout=2)
    finally:
        release_cleanup.set()
        if not lifespan_task.done():
            lifespan_task.cancel()
            await asyncio.wait([lifespan_task], timeout=2)

    assert lifespan_task in done
    assert lifespan_task.cancelled(), "lifespan swallowed the outer cancellation"
    assert "session_manager.close" in call_log
