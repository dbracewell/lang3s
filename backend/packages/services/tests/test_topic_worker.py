"""Tests for services/domain/topic/worker.py: ``TopicRepository(session).read_topics`` is passed to
``Lang3sTopicModel.read_topics`` while the DB session is open, and ``worker.py`` passes ruff."""

import asyncio
import subprocess
import sys
from contextlib import asynccontextmanager
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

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


# ---------------------------------------------------------------------------------------------------------------------
# Story 033: the worker survives errors, logs them with the module logger and never prints.
# ---------------------------------------------------------------------------------------------------------------------


@asynccontextmanager
async def _fake_db_session():
    yield AsyncMock()


def _fake_topic_repository(session: object) -> AsyncMock:
    repo = AsyncMock()
    repo.read_topics = AsyncMock(return_value=[])
    return repo


class _StopRedis:
    """Redis client whose context entry stops the worker (reached only once the startup read has succeeded)."""

    entered = 0

    async def __aenter__(self):
        type(self).entered += 1
        raise _StopWorker

    async def __aexit__(self, *exc):
        return False


def _flaky_topic_model(failures: int, attempts: list[int]):
    """A fake Lang3sTopicModel whose read_topics raises ``failures`` times, then succeeds."""

    class FlakyTopicModel:
        async def read_topics(self, **kwargs):
            attempts.append(len(attempts) + 1)
            if len(attempts) <= failures:
                raise RuntimeError(f"db unavailable (attempt {len(attempts)})")

    return FlakyTopicModel


@pytest.fixture
def worker_env(monkeypatch: pytest.MonkeyPatch):
    """Patch the DB session, repository, logger and asyncio.sleep in the worker module; record sleep delays."""
    sleeps: list[float] = []

    async def fake_sleep(delay: float, *args, **kwargs):
        sleeps.append(delay)

    logger_mock = MagicMock()
    monkeypatch.setattr(worker, "async_db_session", _fake_db_session)
    monkeypatch.setattr(worker, "TopicRepository", _fake_topic_repository)
    monkeypatch.setattr(worker, "logger", logger_mock)
    monkeypatch.setattr(worker.asyncio, "sleep", fake_sleep)
    _StopRedis.entered = 0
    return {"sleeps": sleeps, "logger": logger_mock}


def test_read_topics_retry_delay_is_a_positive_number():
    """AC2: the retry delay is a module constant, a positive number of seconds."""
    delay = worker.READ_TOPICS_RETRY_DELAY
    assert isinstance(delay, (int, float)) and not isinstance(delay, bool)
    assert delay > 0


@pytest.mark.anyio
async def test_read_topics_failure_is_logged_not_printed(
    monkeypatch: pytest.MonkeyPatch, worker_env: dict, capsys: pytest.CaptureFixture[str]
):
    """AC2: a failing startup read_topics is logged with the module logger, and nothing is printed."""
    attempts: list[int] = []
    monkeypatch.setattr(worker, "Lang3sTopicModel", _flaky_topic_model(1, attempts))
    monkeypatch.setattr(worker, "RedisAsyncClient", _StopRedis)

    with pytest.raises(_StopWorker):
        await worker.topic_model_worker()

    log = worker_env["logger"]
    assert log.exception.called
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == ""


@pytest.mark.anyio
async def test_read_topics_failure_is_retried_after_delay(monkeypatch: pytest.MonkeyPatch, worker_env: dict):
    """AC2: the worker does not exit after read_topics fails; it sleeps the retry delay and tries again, and after
    a successful read it goes on to the Redis loop."""
    attempts: list[int] = []
    monkeypatch.setattr(worker, "Lang3sTopicModel", _flaky_topic_model(2, attempts))
    monkeypatch.setattr(worker, "RedisAsyncClient", _StopRedis)

    with pytest.raises(_StopWorker):
        await worker.topic_model_worker()

    assert attempts == [1, 2, 3]
    assert worker_env["sleeps"] == [worker.READ_TOPICS_RETRY_DELAY, worker.READ_TOPICS_RETRY_DELAY]
    assert _StopRedis.entered == 1


@pytest.mark.anyio
async def test_read_topics_success_does_not_sleep(monkeypatch: pytest.MonkeyPatch, worker_env: dict):
    """AC2 (boundary): when the first read succeeds there is no retry delay before the Redis loop."""
    attempts: list[int] = []
    monkeypatch.setattr(worker, "Lang3sTopicModel", _flaky_topic_model(0, attempts))
    monkeypatch.setattr(worker, "RedisAsyncClient", _StopRedis)

    with pytest.raises(_StopWorker):
        await worker.topic_model_worker()

    assert attempts == [1]
    assert worker_env["sleeps"] == []
    assert _StopRedis.entered == 1


@pytest.mark.anyio
async def test_cancel_during_read_topics_retry_sleep_stops_worker(monkeypatch: pytest.MonkeyPatch, worker_env: dict):
    """AC2: cancellation while waiting to retry read_topics propagates, so the worker stops."""
    attempts: list[int] = []
    monkeypatch.setattr(worker, "Lang3sTopicModel", _flaky_topic_model(5, attempts))
    monkeypatch.setattr(worker, "RedisAsyncClient", _StopRedis)

    async def cancelled_sleep(delay: float, *args, **kwargs):
        raise asyncio.CancelledError

    monkeypatch.setattr(worker.asyncio, "sleep", cancelled_sleep)

    with pytest.raises(asyncio.CancelledError):
        await worker.topic_model_worker()

    assert attempts == [1]
    assert _StopRedis.entered == 0


@pytest.mark.anyio
async def test_cancel_during_read_topics_stops_worker(monkeypatch: pytest.MonkeyPatch, worker_env: dict):
    """AC2: a CancelledError raised by read_topics itself is not treated as a failure: it propagates (the worker
    stops), with no retry sleep and nothing logged as an exception."""
    attempts: list[int] = []

    class CancelledTopicModel:
        async def read_topics(self, **kwargs):
            attempts.append(1)
            raise asyncio.CancelledError

    monkeypatch.setattr(worker, "Lang3sTopicModel", CancelledTopicModel)
    monkeypatch.setattr(worker, "RedisAsyncClient", _StopRedis)

    with pytest.raises(asyncio.CancelledError):
        await worker.topic_model_worker()

    assert attempts == [1]
    assert worker_env["sleeps"] == []
    assert not worker_env["logger"].exception.called
    assert _StopRedis.entered == 0


def _redis_client_factory(dequeue_effects: list, published: list[tuple[str, str]], entered: list[int]):
    """A fake RedisAsyncClient class; each dequeue call pops the next effect (an exception is raised, else returned)."""

    class FakeRedis:
        async def __aenter__(self):
            entered.append(1)
            return self

        async def __aexit__(self, *exc):
            return False

        async def dequeue(self, *args, **kwargs):
            effect = dequeue_effects.pop(0)
            if isinstance(effect, BaseException) or (isinstance(effect, type) and issubclass(effect, BaseException)):
                raise effect
            return effect

        async def publish_message(self, channel: str, message: str):
            published.append((channel, message))

    return FakeRedis


@pytest.mark.anyio
async def test_redis_loop_error_is_logged_and_worker_continues(
    monkeypatch: pytest.MonkeyPatch, worker_env: dict, capsys: pytest.CaptureFixture[str]
):
    """AC3: an error inside the Redis loop is logged with logger.exception (not printed); the worker sleeps and
    reconnects instead of exiting."""
    attempts: list[int] = []
    entered: list[int] = []
    effects: list = [RuntimeError("redis connection lost"), _StopWorker]
    monkeypatch.setattr(worker, "Lang3sTopicModel", _flaky_topic_model(0, attempts))
    monkeypatch.setattr(worker, "RedisAsyncClient", _redis_client_factory(effects, [], entered))

    with pytest.raises(_StopWorker):
        await worker.topic_model_worker()

    log = worker_env["logger"]
    assert log.exception.call_count == 1
    assert effects == []
    assert len(entered) == 2
    assert len(worker_env["sleeps"]) == 1 and worker_env["sleeps"][0] > 0
    assert capsys.readouterr().out == ""


@pytest.mark.anyio
async def test_finalize_error_is_logged_and_finished_message_still_published(
    monkeypatch: pytest.MonkeyPatch, worker_env: dict, capsys: pytest.CaptureFixture[str]
):
    """AC3: a failing flush during FINALIZE is logged with logger.exception, the finished message is still
    published, nothing is printed, and the worker keeps going."""
    from lang3s.core import config
    from lang3s.services.domain.topic.schemas import Task, TaskMethod

    class FailingFlushModel:
        async def read_topics(self, **kwargs):
            return None

        def flush(self):
            raise RuntimeError("merge failed")

    entered: list[int] = []
    published: list[tuple[str, str]] = []
    effects: list = [Task(method=TaskMethod.FINALIZE, id="job-1", data=None), _StopWorker]
    monkeypatch.setattr(worker, "Lang3sTopicModel", FailingFlushModel)
    monkeypatch.setattr(worker, "RedisAsyncClient", _redis_client_factory(effects, published, entered))

    with pytest.raises(_StopWorker):
        await worker.topic_model_worker()

    assert published == [(config.topic_model_finished_channel, "job-1")]
    assert worker_env["logger"].exception.call_count == 1
    assert effects == []
    assert capsys.readouterr().out == ""


def test_worker_module_has_no_print_calls():
    """AC3: no print remains in domain/topic/worker.py."""
    assert "print(" not in WORKER_PATH.read_text()
