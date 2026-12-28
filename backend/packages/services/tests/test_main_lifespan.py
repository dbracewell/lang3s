"""Tests for the ``lifespan`` in services/apps/main.py (story 033): the topic worker task is kept, cancelled on
shutdown and awaited to completion before the database session manager is closed. The DB, ontology and the worker
are all mocked.

The process-level tests at the end (story 183-backend-image) start the API's real ``main.run()`` in a subprocess and
send it SIGTERM."""

import asyncio
import os
import signal
import socket
import subprocess
import sys
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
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


# --------------------------------------------------------------------------------------------------------------------
# Story 183-backend-image, criterion 7: the API process exits within 30 seconds of SIGTERM
# --------------------------------------------------------------------------------------------------------------------

_STARTUP_TIMEOUT = 120
# Well above the shortened limits in the script, well below its 120 s of blocking work and the default limits.
_EXIT_TIMEOUT = 9

_API_SCRIPT = """
import asyncio
import sys
import time

from fastapi import Request

from lang3s.services.apps import main


class FakeSessionManager:
    is_initialized = True

    def init(self):
        pass

    async def close(self):
        print("@@SESSIONS_CLOSED", flush=True)


async def worker():
    print("@@WORKER_STARTED", flush=True)
    if sys.argv[1] == "stuck":
        await asyncio.to_thread(time.sleep, 120)
    await asyncio.Event().wait()


@main.app.post("/__test_183/upload")
async def upload(request: Request):
    print("@@UPLOAD_STARTED", flush=True)
    await request.body()


main.session_manager = FakeSessionManager()
main.register_ontology_provider = lambda provider: None
main.get_ontology = lambda *args, **kwargs: None
main.topic_model_worker = worker
main.GRACEFUL_SHUTDOWN_TIMEOUT_SECONDS = 1
main.FORCED_EXIT_TIMEOUT_SECONDS = 3
main.run()
"""


class _ApiProcess:
    def __init__(self, process: subprocess.Popen[bytes], port: int, log: Path) -> None:
        self.process = process
        self.port = port
        self._log = log

    def output(self) -> str:
        return self._log.read_text(encoding="utf-8", errors="replace")

    def wait_until(self, condition: Callable[[], bool], what: str) -> None:
        deadline = time.monotonic() + _STARTUP_TIMEOUT
        while not condition():
            if self.process.poll() is not None:
                pytest.fail(f"API exited ({self.process.returncode}) before {what}:\n{self.output()[-4000:]}")
            if time.monotonic() > deadline:
                pytest.fail(f"Timed out waiting for {what}:\n{self.output()[-4000:]}")
            time.sleep(0.05)

    def accepts_connections(self) -> bool:
        try:
            socket.create_connection(("127.0.0.1", self.port), timeout=1).close()
        except OSError:
            return False
        return True


@contextmanager
def _running_api(tmp_path: Path, mode: str) -> Iterator[_ApiProcess]:
    """Run ``main.run()`` in a subprocess that has started its worker and accepts connections; always kill it."""
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    env = dict(os.environ)
    env.pop("LANG3S_ENV_FILE", None)
    env["MAIN_API_PORT"] = str(port)
    env["ROOT_DIR"] = str(tmp_path / "filestore")
    log = tmp_path / "api.log"
    with log.open("wb") as log_file:
        process = subprocess.Popen(
            [sys.executable, "-c", _API_SCRIPT, mode],
            stdout=log_file,
            stderr=subprocess.STDOUT,
            env=env,
            cwd=tmp_path,
        )
    api = _ApiProcess(process, port, log)
    try:
        api.wait_until(lambda: "@@WORKER_STARTED" in api.output(), "the topic worker started")
        api.wait_until(api.accepts_connections, "it accepted connections")
        yield api
    finally:
        process.kill()
        process.wait(timeout=10)


def _terminate(api: _ApiProcess) -> int:
    """Send SIGTERM and return the exit code."""
    api.process.send_signal(signal.SIGTERM)
    try:
        return api.process.wait(timeout=_EXIT_TIMEOUT)
    except subprocess.TimeoutExpired:
        pytest.fail(f"API still running {_EXIT_TIMEOUT} s after SIGTERM:\n{api.output()[-4000:]}")


def test_sigterm_with_nothing_running_closes_sessions_and_exits_with_code_zero(tmp_path: Path):
    with _running_api(tmp_path, "idle") as api:
        exit_code = _terminate(api)

    assert "@@SESSIONS_CLOSED" in api.output()
    assert exit_code == 0


def test_sigterm_ends_the_process_despite_an_unfinished_upload_and_a_blocked_worker_thread(tmp_path: Path):
    """Neither the open request nor the thread, which cannot be cancelled, keeps the process alive. The normal
    shutdown still runs first, so the sessions are closed."""
    with _running_api(tmp_path, "stuck") as api:
        with socket.create_connection(("127.0.0.1", api.port), timeout=5) as upload:
            upload.sendall(b"POST /__test_183/upload HTTP/1.1\r\nHost: test\r\nContent-Length: 1000\r\n\r\npartial")
            api.wait_until(lambda: "@@UPLOAD_STARTED" in api.output(), "the upload started")
            _terminate(api)

    assert "@@SESSIONS_CLOSED" in api.output()


def test_default_shutdown_limits_end_the_process_within_30_seconds():
    """The forced exit counts from SIGTERM; it leaves time for the graceful part and a margin before 30 seconds."""
    assert 0 < main.GRACEFUL_SHUTDOWN_TIMEOUT_SECONDS < main.FORCED_EXIT_TIMEOUT_SECONDS <= 25
