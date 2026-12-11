"""Tests for services/domain/topic/worker.py: ``TopicRepository(session).read_topics`` is passed to
``Lang3sTopicModel.read_topics`` while the DB session is open, and ``worker.py`` passes ruff."""

import asyncio
import importlib
import inspect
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


# ---------------------------------------------------------------------------------------------------------------------
# Story 082 (AC4, AC5): FINALIZE flushes, writes topics through TopicRepository + SearchRepository, then publishes;
# a failed write is logged and the finished message is still published; startup loads the stored topics.
# ---------------------------------------------------------------------------------------------------------------------


class _Story082Env:
    """Records the order of flush / write_topics / publish and which sessions the repositories were built on."""

    def __init__(
        self,
        write_error: BaseException | None = None,
        flush_error: BaseException | None = None,
        save_error: BaseException | None = None,
        recompute_error: BaseException | None = None,
    ):
        self.events: list[str] = []
        self.recompute_error = recompute_error
        # Story 083: one entry per recompute_sentence_topics call: the session its repository was built on and
        # whether that session was open during the call.
        self.recompute_calls: list[dict] = []
        self.write_error = write_error
        self.flush_error = flush_error
        self.save_error = save_error
        self.save_calls: list[dict] = []
        self.sessions_open = 0
        self.sessions: list[object] = []
        self.topic_repos: list[tuple[object, AsyncMock]] = []
        self.search_repos: list[tuple[object, object]] = []
        self.write_calls: list[dict] = []
        self.read_calls: list[dict] = []
        self.models: list[object] = []
        self.published: list[tuple[str, str]] = []
        # Per-session open/closed state, keyed by id(session).
        self.session_open: dict[int, bool] = {}
        # When set, the fake model's write_topics drives the search it was given (as generate_topic_names does).
        self.drive_search = False
        self.search_calls: list[dict] = []
        self.driven: list[dict] = []

    def db_session(self):
        env = self

        @asynccontextmanager
        async def fake_session(*args, **kwargs):
            session = MagicMock(name=f"session-{len(env.sessions)}")
            env.sessions.append(session)
            env.sessions_open += 1
            env.session_open[id(session)] = True
            try:
                yield session
            finally:
                env.sessions_open -= 1
                env.session_open[id(session)] = False

        return fake_session

    def topic_repository(self, session: object) -> AsyncMock:
        repo = AsyncMock(name="TopicRepository")
        repo.read_topics = AsyncMock(return_value=[])
        repo.write_topics = AsyncMock(return_value=[])
        env = self

        async def recompute(*args, **kwargs):
            env.events.append("recompute")
            env.recompute_calls.append(
                {
                    "session": session,
                    "repo": repo,
                    "open": env.session_open.get(id(session), False),
                    "args": args,
                    "kwargs": kwargs,
                }
            )
            if env.recompute_error is not None:
                raise env.recompute_error

        repo.recompute_sentence_topics = AsyncMock(side_effect=recompute)
        self.topic_repos.append((session, repo))
        return repo

    def search_repository(self, session: object) -> object:
        env = self
        search = MagicMock(name="SearchRepository")

        def recorder(method: str):
            async def call(*args, **kwargs):
                env.search_calls.append(
                    {
                        "method": method,
                        "session": session,
                        "open": env.session_open.get(id(session), False),
                        "args": args,
                        "kwargs": kwargs,
                    }
                )
                return [f"{method}-result-{len(env.search_calls)}"]

            return call

        search.embedding_search = AsyncMock(side_effect=recorder("embedding_search"))
        search.embedding_document_search = AsyncMock(side_effect=recorder("embedding_document_search"))
        search.search = AsyncMock(side_effect=recorder("search"))
        self.search_repos.append((session, search))
        return search

    def model_class(self):
        env = self

        class RecordingTopicModel:
            def __init__(self):
                env.models.append(self)

            async def read_topics(self, **kwargs):
                env.read_calls.append(kwargs)

            def flush(self):
                env.events.append("flush")
                if env.flush_error is not None:
                    raise env.flush_error

            async def write_topics(self, *args, **kwargs):
                env.events.append("write_topics")
                env.write_calls.append(
                    {
                        "args": args,
                        "kwargs": kwargs,
                        "sessions_open": env.sessions_open,
                        "open_sessions": [s for s in env.sessions if env.session_open.get(id(s))],
                    }
                )
                if env.drive_search:
                    search = _write_kwargs(env.write_calls[-1])["search"]
                    for method, call_kwargs in (
                        ("embedding_search", {"embedding": [0.1, 0.2], "annotation_type": "sentence", "limit": 7}),
                        ("embedding_search", {"embedding": [0.3, 0.4], "annotation_type": "sentence", "limit": 9}),
                        ("embedding_document_search", {"embedding": [0.5], "limit": 3, "min_similarity": 0.4}),
                    ):
                        result = await getattr(search, method)(**call_kwargs)
                        used = env.search_calls[-1]["session"] if env.search_calls else None
                        env.driven.append(
                            {
                                "method": method,
                                "kwargs": call_kwargs,
                                "result": result,
                                "session": used,
                                "closed_after": used is not None and not env.session_open.get(id(used), False),
                            }
                        )
                if env.write_error is not None:
                    raise env.write_error

            def save_reducer(self, *args, **kwargs):
                env.events.append("save_reducer")
                env.save_calls.append({"args": args, "kwargs": kwargs, "model": self})
                if env.save_error is not None:
                    raise env.save_error

        return RecordingTopicModel

    def redis_class(self, effects: list):
        env = self

        class FakeRedis:
            async def __aenter__(self):
                return self

            async def __aexit__(self, *exc):
                return False

            async def dequeue(self, *args, **kwargs):
                effect = effects.pop(0)
                if isinstance(effect, BaseException) or (
                    isinstance(effect, type) and issubclass(effect, BaseException)
                ):
                    raise effect
                return effect

            async def publish_message(self, channel: str, message: str):
                env.events.append("publish")
                env.published.append((channel, message))

        return FakeRedis


@pytest.fixture
def story082(monkeypatch: pytest.MonkeyPatch):
    def install(effects: list, **kwargs) -> _Story082Env:
        env = _Story082Env(**kwargs)
        logger_mock = MagicMock()

        async def fake_sleep(delay: float, *args, **kw):
            return None

        monkeypatch.setattr(worker, "async_db_session", env.db_session())
        monkeypatch.setattr(worker, "TopicRepository", env.topic_repository)
        monkeypatch.setattr(worker, "SearchRepository", env.search_repository, raising=False)
        # The per-call search adapter (review C1) opens its own sessions; route them to the same fakes.
        try:
            search_module = importlib.import_module("lang3s.services.domain.topic.search")
        except ModuleNotFoundError:
            search_module = None
        if search_module is not None:
            monkeypatch.setattr(search_module, "async_db_session", env.db_session(), raising=False)
            monkeypatch.setattr(search_module, "SearchRepository", env.search_repository, raising=False)
        monkeypatch.setattr(worker, "Lang3sTopicModel", env.model_class())
        monkeypatch.setattr(worker, "RedisAsyncClient", env.redis_class(effects))
        monkeypatch.setattr(worker, "logger", logger_mock)
        monkeypatch.setattr(worker.asyncio, "sleep", fake_sleep)
        env.logger = logger_mock  # type: ignore[attr-defined]
        return env

    return install


def _finalize(task_id: str = "job-82"):
    from lang3s.services.domain.topic.schemas import Task, TaskMethod

    return Task(method=TaskMethod.FINALIZE, id=task_id, data=None)


def _bound(method: str, args: tuple, kwargs: dict) -> dict:
    """A search call's arguments by name (defaults applied), whether passed by position or by keyword."""
    from lang3s.nlp.schema.search import AnnotationSearch

    bound = inspect.signature(getattr(AnnotationSearch, method)).bind(None, *args, **kwargs)
    bound.apply_defaults()
    arguments = dict(bound.arguments)
    arguments.pop("self")
    return arguments


def _write_kwargs(call: dict) -> dict:
    """write_topics arguments as keywords (writer=, search=), whether passed by keyword or by position."""
    kwargs = dict(call["kwargs"])
    for name, value in zip(("writer", "search"), call["args"]):
        kwargs.setdefault(name, value)
    return kwargs


@pytest.mark.anyio
async def test_ac4_finalize_flushes_then_writes_topics_then_publishes(story082):
    from lang3s.core import config

    effects: list = [_finalize("job-82"), _StopWorker]
    env = story082(effects)

    with pytest.raises(_StopWorker):
        await worker.topic_model_worker()

    # The reducer is saved after a successful write so a restart can transform the stored topics (082 AC5); the
    # sentence-topic assignments are recomputed after that and before the finished message (083 AC3).
    assert env.events == ["flush", "write_topics", "save_reducer", "recompute", "publish"]
    assert env.published == [(config.topic_model_finished_channel, "job-82")]
    assert effects == []
    assert not env.logger.exception.called


@pytest.mark.anyio
async def test_ac4_finalize_writes_with_the_repository_writer_and_a_session_per_call_search(story082):
    """Review C1: the writer is TopicRepository(write_session).write_topics; each search call runs on its own
    short-lived session (distinct from the other search calls and from the writer's session), closed after the call."""
    from lang3s.nlp.schema.search import AnnotationSearch

    env = story082([_finalize(), _StopWorker])
    env.drive_search = True

    with pytest.raises(_StopWorker):
        await worker.topic_model_worker()

    (call,) = env.write_calls
    kwargs = _write_kwargs(call)
    assert set(kwargs) == {"writer", "search"}
    # The startup read built one TopicRepository; the write builds another on the write session (story 083 builds a
    # third one, for the recompute, after the write).
    write_session, write_repo = env.topic_repos[1]
    assert write_session is not env.topic_repos[0][0]
    assert kwargs["writer"] == write_repo.write_topics
    assert write_session in call["open_sessions"], "the writer's session must be open while write_topics runs"

    assert [d["method"] for d in env.driven] == ["embedding_search", "embedding_search", "embedding_document_search"]
    search_sessions = [d["session"] for d in env.driven]
    assert all(s is not None for s in search_sessions), "the search did not delegate to SearchRepository"
    assert len({id(s) for s in search_sessions}) == 3, "each search call needs its own session"
    assert all(s is not write_session for s in search_sessions), "search calls must not use the writer's session"
    assert all(c["open"] for c in env.search_calls), "SearchRepository must be used while its session is open"
    assert all(d["closed_after"] for d in env.driven), "each search session must be closed after its call"
    # The calls and their results are passed through unchanged.
    for i, (driven, recorded) in enumerate(zip(env.driven, env.search_calls, strict=True), start=1):
        assert recorded["method"] == driven["method"]
        assert _bound(recorded["method"], recorded["args"], recorded["kwargs"]) == _bound(
            driven["method"], (), driven["kwargs"]
        )
        assert driven["result"] == [f"{driven['method']}-result-{i}"]
    assert env.sessions_open == 0
    assert isinstance(kwargs["search"], AnnotationSearch)


@pytest.mark.anyio
async def test_ac4_failed_write_is_logged_and_finished_message_still_published(
    story082, capsys: pytest.CaptureFixture[str]
):
    from lang3s.core import config

    effects: list = [_finalize("job-err"), _StopWorker]
    env = story082(effects, write_error=RuntimeError("database down"))

    with pytest.raises(_StopWorker):
        await worker.topic_model_worker()

    assert env.events == ["flush", "write_topics", "publish"]
    assert env.recompute_calls == []
    assert env.published == [(config.topic_model_finished_channel, "job-err")]
    assert env.logger.exception.call_count == 1
    # The worker carried on to the next task instead of exiting.
    assert effects == []
    assert capsys.readouterr().out == ""


@pytest.mark.anyio
async def test_ac4_failed_write_keeps_the_same_model_and_its_topics(story082):
    """After a failed write the worker keeps using the same model (topics are not reloaded or reset), and a later
    FINALIZE writes again."""
    effects: list = [_finalize("job-1"), _finalize("job-2"), _StopWorker]
    env = story082(effects, write_error=RuntimeError("database down"))

    with pytest.raises(_StopWorker):
        await worker.topic_model_worker()

    assert len(env.models) == 1
    assert len(env.read_calls) == 1
    assert env.events == ["flush", "write_topics", "publish", "flush", "write_topics", "publish"]
    assert [m for _, m in env.published] == ["job-1", "job-2"]


@pytest.mark.anyio
async def test_ac4_failed_flush_skips_the_write_and_still_publishes(story082):
    from lang3s.core import config

    effects: list = [_finalize("job-flush"), _StopWorker]
    env = story082(effects, flush_error=RuntimeError("merge failed"))

    with pytest.raises(_StopWorker):
        await worker.topic_model_worker()

    assert env.events == ["flush", "publish"]
    assert env.published == [(config.topic_model_finished_channel, "job-flush")]
    assert env.logger.exception.call_count == 1
    assert effects == []


@pytest.mark.anyio
async def test_ac5_startup_loads_stored_topics_through_the_repository_reader(story082):
    env = story082([_StopWorker])

    with pytest.raises(_StopWorker):
        await worker.topic_model_worker()

    assert len(env.models) == 1
    (read_call,) = env.read_calls
    (session, repo), *_ = env.topic_repos
    assert read_call == {"reader": repo.read_topics}
    assert session is env.sessions[0]
    assert env.write_calls == []


# ---------------------------------------------------------------------------------------------------------------------
# Story 082 (AC5): after a successful write, FINALIZE saves the topic model's reducer so that, after a restart, the
# stored topics can be transformed by a fitted reducer. A failed write skips the save; a failed save is logged and the
# finished message is still published.
# ---------------------------------------------------------------------------------------------------------------------


@pytest.mark.anyio
async def test_ac5_finalize_saves_the_reducer_once_on_the_worker_model_after_a_successful_write(story082):
    effects: list = [_finalize("job-save"), _StopWorker]
    env = story082(effects)

    with pytest.raises(_StopWorker):
        await worker.topic_model_worker()

    assert env.events == ["flush", "write_topics", "save_reducer", "recompute", "publish"]
    (call,) = env.save_calls
    assert call["args"] == () and call["kwargs"] == {}
    (model,) = env.models
    assert call["model"] is model
    assert not env.logger.exception.called


@pytest.mark.anyio
async def test_ac5_failed_write_does_not_save_the_reducer(story082):
    from lang3s.core import config

    effects: list = [_finalize("job-err"), _StopWorker]
    env = story082(effects, write_error=RuntimeError("database down"))

    with pytest.raises(_StopWorker):
        await worker.topic_model_worker()

    assert env.save_calls == []
    assert "save_reducer" not in env.events
    assert env.published == [(config.topic_model_finished_channel, "job-err")]


@pytest.mark.anyio
async def test_ac5_failed_flush_does_not_save_the_reducer(story082):
    env = story082([_finalize("job-flush"), _StopWorker], flush_error=RuntimeError("merge failed"))

    with pytest.raises(_StopWorker):
        await worker.topic_model_worker()

    assert env.save_calls == []
    assert env.events == ["flush", "publish"]


@pytest.mark.anyio
async def test_ac5_failed_reducer_save_is_logged_and_finished_message_still_published(
    story082, capsys: pytest.CaptureFixture[str]
):
    from lang3s.core import config

    effects: list = [_finalize("job-1"), _finalize("job-2"), _StopWorker]
    env = story082(effects, save_error=OSError("disk full"))

    with pytest.raises(_StopWorker):
        await worker.topic_model_worker()

    # Story 083: a failed reducer save does not skip the recompute.
    assert env.events == [
        "flush",
        "write_topics",
        "save_reducer",
        "recompute",
        "publish",
        "flush",
        "write_topics",
        "save_reducer",
        "recompute",
        "publish",
    ]
    assert env.published == [
        (config.topic_model_finished_channel, "job-1"),
        (config.topic_model_finished_channel, "job-2"),
    ]
    assert env.logger.exception.call_count == 2
    assert len(env.models) == 1
    assert effects == []
    assert capsys.readouterr().out == ""


# ---------------------------------------------------------------------------------------------------------------------
# Story 083 (AC3, AC5): after write_topics succeeds (and after the reducer save), FINALIZE recomputes the sentence-topic
# assignments through ``TopicRepository(session).recompute_sentence_topics()`` on its own DB session, before the
# finished message is published. A failed recompute is logged, the finished message is still published and the worker
# keeps going. A failed flush or write skips the recompute.
# ---------------------------------------------------------------------------------------------------------------------


@pytest.mark.anyio
async def test_083_ac3_finalize_recomputes_once_after_write_and_reducer_save_and_before_publish(story082):
    from lang3s.core import config

    effects: list = [_finalize("job-83"), _StopWorker]
    env = story082(effects)

    with pytest.raises(_StopWorker):
        await worker.topic_model_worker()

    assert env.events == ["flush", "write_topics", "save_reducer", "recompute", "publish"]
    assert env.published == [(config.topic_model_finished_channel, "job-83")]
    (call,) = env.recompute_calls
    assert call["args"] == () and call["kwargs"] == {}
    assert not env.logger.exception.called
    assert effects == []


@pytest.mark.anyio
async def test_083_ac3_recompute_runs_on_its_own_open_session(story082):
    env = story082([_finalize("job-83"), _StopWorker])

    with pytest.raises(_StopWorker):
        await worker.topic_model_worker()

    (call,) = env.recompute_calls
    assert call["open"], "the recompute's session must be open while it runs"
    # Its repository is the last one built, on a session of its own (not the startup read's or the writer's).
    recompute_session, recompute_repo = env.topic_repos[-1]
    assert call["session"] is recompute_session and call["repo"] is recompute_repo
    (write_call,) = env.write_calls
    write_session, write_repo = next(
        (s, r) for s, r in env.topic_repos if r.write_topics == _write_kwargs(write_call)["writer"]
    )
    assert recompute_session is not write_session
    assert recompute_session is not env.topic_repos[0][0]
    assert recompute_repo.write_topics.await_count == 0
    assert write_repo.recompute_sentence_topics.await_count == 0
    assert env.sessions_open == 0


@pytest.mark.anyio
async def test_083_ac3_failed_write_skips_the_recompute(story082):
    env = story082([_finalize("job-err"), _StopWorker], write_error=RuntimeError("database down"))

    with pytest.raises(_StopWorker):
        await worker.topic_model_worker()

    assert env.recompute_calls == []
    assert env.events == ["flush", "write_topics", "publish"]


@pytest.mark.anyio
async def test_083_ac3_failed_flush_skips_the_recompute(story082):
    env = story082([_finalize("job-flush"), _StopWorker], flush_error=RuntimeError("merge failed"))

    with pytest.raises(_StopWorker):
        await worker.topic_model_worker()

    assert env.recompute_calls == []
    assert env.events == ["flush", "publish"]


@pytest.mark.anyio
async def test_083_ac3_failed_reducer_save_still_recomputes(story082):
    from lang3s.core import config

    env = story082([_finalize("job-save"), _StopWorker], save_error=OSError("disk full"))

    with pytest.raises(_StopWorker):
        await worker.topic_model_worker()

    assert env.events == ["flush", "write_topics", "save_reducer", "recompute", "publish"]
    assert len(env.recompute_calls) == 1
    assert env.published == [(config.topic_model_finished_channel, "job-save")]
    assert env.logger.exception.call_count == 1


@pytest.mark.anyio
async def test_083_ac5_failed_recompute_is_logged_and_finished_message_still_published(
    story082, capsys: pytest.CaptureFixture[str]
):
    from lang3s.core import config

    effects: list = [_finalize("job-1"), _finalize("job-2"), _StopWorker]
    env = story082(effects, recompute_error=RuntimeError("recompute failed"))

    with pytest.raises(_StopWorker):
        await worker.topic_model_worker()

    # The reducer was saved before the failed recompute; the worker keeps going and handles the next task.
    assert env.events == [
        "flush",
        "write_topics",
        "save_reducer",
        "recompute",
        "publish",
        "flush",
        "write_topics",
        "save_reducer",
        "recompute",
        "publish",
    ]
    assert env.published == [
        (config.topic_model_finished_channel, "job-1"),
        (config.topic_model_finished_channel, "job-2"),
    ]
    assert env.logger.exception.call_count == 2
    assert len(env.save_calls) == 2
    assert len(env.models) == 1
    assert effects == []
    assert env.sessions_open == 0
    assert capsys.readouterr().out == ""


# ---------------------------------------------------------------------------------------------------------------------
# Review C1: ``SessionPerCallSearch`` (lang3s.services.domain.topic.search) is an AnnotationSearch that opens its own
# short-lived session for every call and delegates to ``SearchRepository(that_session)``. generate_topic_names runs
# up to 10 searches concurrently, which a single AsyncSession cannot do; these tests use fake sessions that raise if
# two operations overlap on the same session, and the real SearchRepository on top of them.
# ---------------------------------------------------------------------------------------------------------------------


class _OverlapError(RuntimeError):
    pass


class _GuardedSession:
    """A fake AsyncSession that raises if a second operation starts while one is in progress (like asyncpg)."""

    def __init__(self, name: str):
        self.name = name
        self.busy = False
        self.closed = False
        self.operations = 0

    async def _operation(self):
        if self.closed:
            raise RuntimeError(f"{self.name} is closed")
        if self.busy:
            raise _OverlapError("cannot perform operation: another operation is in progress")
        self.busy = True
        self.operations += 1
        try:
            for _ in range(3):
                await asyncio.sleep(0)
        finally:
            self.busy = False

    async def execute(self, statement, *args, **kwargs):
        await self._operation()
        row = MagicMock()
        row.id = f"{self.name}-sentence"
        row.content = f"{self.name} content"
        result = MagicMock()
        result.all = MagicMock(return_value=[(row, 0.25)])
        return result

    async def scalars(self, statement, *args, **kwargs):
        await self._operation()
        return [f"{self.name}-doc"]


class _GuardedFactory:
    def __init__(self):
        self.sessions: list[_GuardedSession] = []

    @asynccontextmanager
    async def __call__(self, *args, **kwargs):
        session = _GuardedSession(f"s{len(self.sessions)}")
        self.sessions.append(session)
        try:
            yield session
        finally:
            session.closed = True


def _search_module():
    return importlib.import_module("lang3s.services.domain.topic.search")


@pytest.mark.anyio
async def test_c1_the_guard_session_detects_concurrent_searches_on_one_session():
    """Sanity check of the fake: two concurrent searches on one SearchRepository session overlap and fail."""
    from lang3s.services.domain.search.repository import SearchRepository

    shared = SearchRepository(_GuardedSession("shared"))  # type: ignore[arg-type]

    with pytest.raises(_OverlapError):
        await asyncio.gather(
            shared.embedding_search(embedding=[0.1, 0.2], annotation_type="sentence"),
            shared.embedding_search(embedding=[0.3, 0.4], annotation_type="sentence"),
        )


@pytest.mark.anyio
async def test_c1_session_per_call_search_is_an_annotation_search():
    from lang3s.nlp.schema.search import AnnotationSearch

    search = _search_module().SessionPerCallSearch(_GuardedFactory())

    assert isinstance(search, AnnotationSearch)


@pytest.mark.anyio
async def test_c1_concurrent_embedding_searches_each_run_on_their_own_session():
    factory = _GuardedFactory()
    search = _search_module().SessionPerCallSearch(factory)

    results = await asyncio.gather(
        *(search.embedding_search(embedding=[0.1 * i, 0.2], annotation_type="sentence", limit=5) for i in range(4)),
        *(search.embedding_document_search(embedding=[0.3, 0.1 * i], limit=5) for i in range(2)),
    )

    assert len(factory.sessions) == 6
    assert all(s.operations == 1 for s in factory.sessions), [s.operations for s in factory.sessions]
    assert all(s.closed for s in factory.sessions), "every session must be closed after its call"
    sentence_ids = [r.id for result in results[:4] for r in result]
    doc_ids = [d for result in results[4:] for d in result]
    # Each call returned exactly the SearchRepository result of its own session.
    assert len(set(sentence_ids)) == 4 and all(i.endswith("-sentence") for i in sentence_ids)
    assert len(set(doc_ids)) == 2 and all(d.endswith("-doc") for d in doc_ids)
    assert {i.split("-")[0] for i in sentence_ids} | {d.split("-")[0] for d in doc_ids} == {
        s.name for s in factory.sessions
    }
    assert all(r.score == pytest.approx(0.75) for result in results[:4] for r in result)


@pytest.mark.anyio
async def test_c1_session_per_call_search_delegates_arguments_to_search_repository(monkeypatch: pytest.MonkeyPatch):
    factory = _GuardedFactory()
    module = _search_module()
    built: list[tuple[object, AsyncMock]] = []

    def fake_repository(session: object) -> AsyncMock:
        repo = AsyncMock(name="SearchRepository")
        repo.embedding_search = AsyncMock(return_value=["sentences"])
        repo.embedding_document_search = AsyncMock(return_value=["docs"])
        repo.search = AsyncMock(return_value=["matches"])
        built.append((session, repo))
        return repo

    monkeypatch.setattr(module, "SearchRepository", fake_repository)
    search = module.SessionPerCallSearch(factory)

    assert await search.embedding_search(
        embedding=[0.5], annotation_type="sentence", limit=7, min_similarity=0.4, randomize=True
    ) == ["sentences"]
    assert await search.embedding_document_search(embedding=[0.6], limit=3, annotation_type="sentence") == ["docs"]
    assert await search.search(query="acme", annotation_type="entity", mode="fuzzy") == ["matches"]

    assert [session for session, _ in built] == factory.sessions
    assert all(s.closed for s in factory.sessions)
    (_, first), (_, second), (_, third) = built
    (args, kwargs) = first.embedding_search.await_args
    assert _bound("embedding_search", args, kwargs) == _bound(
        "embedding_search",
        (),
        {"embedding": [0.5], "annotation_type": "sentence", "limit": 7, "min_similarity": 0.4, "randomize": True},
    )
    (args, kwargs) = second.embedding_document_search.await_args
    assert _bound("embedding_document_search", args, kwargs) == _bound(
        "embedding_document_search", (), {"embedding": [0.6], "limit": 3, "annotation_type": "sentence"}
    )
    (args, kwargs) = third.search.await_args
    assert _bound("search", args, kwargs) == _bound(
        "search", (), {"query": "acme", "annotation_type": "entity", "mode": "fuzzy"}
    )


@pytest.mark.anyio
async def test_c1_session_per_call_search_defaults_to_async_db_session(monkeypatch: pytest.MonkeyPatch):
    """Without a factory, the adapter opens sessions with the module's ``async_db_session`` (looked up per call)."""
    factory = _GuardedFactory()
    module = _search_module()
    monkeypatch.setattr(module, "async_db_session", factory)

    search = module.SessionPerCallSearch()
    result = await search.embedding_document_search(embedding=[0.2], limit=2)

    assert result == ["s0-doc"]
    assert len(factory.sessions) == 1 and factory.sessions[0].closed


@pytest.mark.anyio
async def test_c1_a_failed_search_still_closes_its_session(monkeypatch: pytest.MonkeyPatch):
    factory = _GuardedFactory()
    module = _search_module()

    def failing_repository(session: object) -> AsyncMock:
        repo = AsyncMock(name="SearchRepository")
        repo.embedding_search = AsyncMock(side_effect=RuntimeError("query failed"))
        return repo

    monkeypatch.setattr(module, "SearchRepository", failing_repository)
    search = module.SessionPerCallSearch(factory)

    with pytest.raises(RuntimeError, match="query failed"):
        await search.embedding_search(embedding=[0.1], annotation_type="sentence")

    assert len(factory.sessions) == 1 and factory.sessions[0].closed


# ---------------------------------------------------------------------------------------------------------------------
# Story 102 (AC2, AC3): a RESET task (``TaskMethod.RESET = "reset"``, queued by ``DELETE /documents``) makes the
# running worker call ``reset()`` on its own model (no new model, no restart, no re-read from the database) and log it
# at INFO, in queue order, before it processes the next task. A failing reset is logged with ``logger.exception`` and
# the worker goes on to the next task. RESET publishes nothing on ``topic_model_finished_channel``.
# ---------------------------------------------------------------------------------------------------------------------


class _Story102Env(_Story082Env):
    """The story-082 recording env, with a model that also records ``reset`` and ADD's partial fit."""

    def __init__(self, reset_error: BaseException | None = None, **kwargs):
        super().__init__(**kwargs)
        self.reset_error = reset_error
        self.reset_models: list[object] = []
        self.fit_calls: list[object] = []

    def model_class(self):
        env = self
        base = super().model_class()

        class ResettableTopicModel(base):
            def reset(self, *args, **kwargs):
                env.events.append("reset")
                env.reset_models.append(self)
                assert args == () and kwargs == {}, "reset takes no arguments"
                if env.reset_error is not None:
                    raise env.reset_error

            def partial_fit_document_sentences(self, embeddings, *args, **kwargs):
                env.events.append("partial_fit")
                env.fit_calls.append(embeddings)

        return ResettableTopicModel


@pytest.fixture
def story102(monkeypatch: pytest.MonkeyPatch):
    def install(effects: list, **kwargs) -> _Story102Env:
        env = _Story102Env(**kwargs)
        logger_mock = MagicMock()

        async def fake_sleep(delay: float, *args, **kw):
            return None

        search_module = importlib.import_module("lang3s.services.domain.topic.search")
        monkeypatch.setattr(worker, "async_db_session", env.db_session())
        monkeypatch.setattr(worker, "TopicRepository", env.topic_repository)
        monkeypatch.setattr(search_module, "async_db_session", env.db_session())
        monkeypatch.setattr(search_module, "SearchRepository", env.search_repository)
        monkeypatch.setattr(worker, "Lang3sTopicModel", env.model_class())
        monkeypatch.setattr(worker, "RedisAsyncClient", env.redis_class(effects))
        monkeypatch.setattr(worker, "logger", logger_mock)
        monkeypatch.setattr(worker.asyncio, "sleep", fake_sleep)
        env.logger = logger_mock  # type: ignore[attr-defined]
        return env

    return install


def _reset(task_id: str = "reset-102"):
    from lang3s.services.domain.topic.schemas import Task, TaskMethod

    # TaskMethod("reset") is TaskMethod.RESET once it exists; until then this raises ValueError.
    return Task(method=TaskMethod("reset"), id=task_id, data=None)


def _add(embeddings, task_id: str = "doc-1"):
    import base64
    import io

    import numpy as np

    from lang3s.services.domain.topic.schemas import Task, TaskMethod

    with io.BytesIO() as buf:
        np.save(buf, np.asarray(embeddings, dtype=np.float32))
        data = base64.b64encode(buf.getvalue()).decode("utf-8")
    return Task(method=TaskMethod.ADD, id=task_id, data=data)


def test_102_ac2_task_method_reset_is_the_reset_string():
    from lang3s.services.domain.topic.schemas import Task, TaskMethod

    assert getattr(TaskMethod, "RESET") == "reset"
    task = Task.model_validate({"method": "reset", "id": "abc", "data": None})
    assert task.method == getattr(TaskMethod, "RESET")
    # Existing methods are unchanged.
    assert TaskMethod.ADD == "add" and TaskMethod.FINALIZE == "finalize"


@pytest.mark.anyio
async def test_102_ac2_reset_task_resets_the_running_model_once_without_a_restart(story102):
    effects: list = [_reset(), _StopWorker]
    env = story102(effects)

    with pytest.raises(_StopWorker):
        await worker.topic_model_worker()

    assert env.events == ["reset"]
    # The same model instance is reset: no new model, and the stored topics are not read again.
    (model,) = env.models
    assert env.reset_models == [model]
    assert len(env.read_calls) == 1
    assert effects == []
    assert not env.logger.exception.called


@pytest.mark.anyio
async def test_102_ac2_reset_task_is_logged_at_info(story102):
    env = story102([_reset(), _StopWorker])

    with pytest.raises(_StopWorker):
        await worker.topic_model_worker()

    messages = [" ".join(str(a) for a in c.args).lower() for c in env.logger.info.call_args_list]
    assert any("reset" in m for m in messages), messages


@pytest.mark.anyio
async def test_102_ac2_reset_task_publishes_no_finished_message(story102):
    env = story102([_reset(), _StopWorker])

    with pytest.raises(_StopWorker):
        await worker.topic_model_worker()

    assert env.published == []
    assert "publish" not in env.events


@pytest.mark.anyio
async def test_102_ac2_reset_runs_before_the_next_add_and_finalize(story102):
    from lang3s.core import config

    effects: list = [_reset(), _add([[1.0, 0.0], [0.0, 1.0]]), _finalize("job-102"), _StopWorker]
    env = story102(effects)

    with pytest.raises(_StopWorker):
        await worker.topic_model_worker()

    assert env.events == ["reset", "partial_fit", "flush", "write_topics", "save_reducer", "recompute", "publish"]
    assert env.published == [(config.topic_model_finished_channel, "job-102")]
    assert len(env.models) == 1
    assert effects == []


@pytest.mark.anyio
async def test_102_ac2_tasks_queued_before_a_reset_are_processed_before_it(story102):
    effects: list = [_add([[1.0, 0.0]], "doc-old"), _reset(), _add([[0.0, 1.0]], "doc-new"), _StopWorker]
    env = story102(effects)

    with pytest.raises(_StopWorker):
        await worker.topic_model_worker()

    assert env.events == ["partial_fit", "reset", "partial_fit"]


@pytest.mark.anyio
async def test_102_ac2_two_resets_reset_twice(story102):
    env = story102([_reset("r1"), _reset("r2"), _StopWorker])

    with pytest.raises(_StopWorker):
        await worker.topic_model_worker()

    assert env.events == ["reset", "reset"]
    assert len(env.models) == 1


@pytest.mark.anyio
async def test_102_ac2_failed_reset_is_logged_and_the_next_task_is_still_processed(
    story102, capsys: pytest.CaptureFixture[str]
):
    from lang3s.core import config

    effects: list = [_reset(), _add([[1.0, 0.0]]), _finalize("job-after"), _StopWorker]
    env = story102(effects, reset_error=RuntimeError("reset failed"))

    with pytest.raises(_StopWorker):
        await worker.topic_model_worker()

    assert env.logger.exception.call_count == 1
    assert env.events == ["reset", "partial_fit", "flush", "write_topics", "save_reducer", "recompute", "publish"]
    assert env.published == [(config.topic_model_finished_channel, "job-after")]
    # The worker kept its model and did not reconnect, sleep or restart because of the failed reset.
    assert len(env.models) == 1
    assert effects == []
    assert capsys.readouterr().out == ""


# ---------------------------------------------------------------------------------------------------------------------
# Story 102 (AC3), with a real Lang3sTopicModel: the worker loaded stored topics and a saved reducer at startup; after
# [RESET, ADD..., FINALIZE] the topic writer receives only topics learned from the post-reset documents, and no
# pre-reset topic is written or passed for removal.
# ---------------------------------------------------------------------------------------------------------------------

_102_FULL = 16
_102_REDUCED = 8


def _102_unit(v):
    import numpy as np

    return (v / np.linalg.norm(v)).astype(np.float32)


def _102_axis(i: int):
    import numpy as np

    v = np.zeros(_102_FULL, dtype=np.float32)
    v[i] = 1.0
    return v


async def _102_run_real_worker(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, pre_reset_axes: tuple[int, ...] = ()
) -> list[dict]:
    """Run the worker with a real Lang3sTopicModel over ``[ADD per pre-reset axis..., RESET, ADD x4, FINALIZE]``.

    The worker starts with a saved, fitted reducer and two stored topics ("economy" on axis 0, "sports" on axis 1).
    The post-reset documents form two clusters: axis 0 (where "economy" was) and axis 5. Returns the topic writes.
    """
    import numpy as np

    from lang3s.core import config
    from lang3s.ml.decomposition.online import OnlineReducer
    from lang3s.nlp.pipeline.topic import model as model_module
    from lang3s.nlp.schema.topic import Topic

    monkeypatch.setattr(config, "root_dir", tmp_path)
    monkeypatch.setattr(config, "topic_model_reduced_dimension", _102_REDUCED)
    monkeypatch.setattr(config, "topic_model_similarity_threshold", 0.37)
    monkeypatch.setattr(config, "topic_model_fixed_similarity_threshold", 0.9)
    monkeypatch.setattr(config, "topic_model_batch_size", 10_000)
    monkeypatch.setattr(config, "topic_model_merge_frequency", 10_000)
    monkeypatch.setattr(config, "topic_model_merge_similarity_threshold", 0.9)
    monkeypatch.setattr(config, "topic_model_merge_fixed_similarity_threshold", 0.95)
    monkeypatch.setattr(config, "topic_model_min_support", 1)
    monkeypatch.setattr(config, "topic_model_min_document_count", 1)
    monkeypatch.setattr(model_module, "logger", MagicMock())
    monkeypatch.setattr(model_module, "generate_topic_names", AsyncMock())

    # The worker starts with a saved, fitted reducer and two stored topics, as before DELETE /documents.
    saved = OnlineReducer(_102_REDUCED)
    saved.fit_batch(np.random.default_rng(0).standard_normal((40, _102_FULL)).astype(np.float32))
    config.models_dir.mkdir(parents=True, exist_ok=True)
    saved.save(config.models_dir / "topic_reducer.npz")
    stored = [
        Topic(id=7, name="economy", embedding=_102_axis(0), sentence_count=20, document_count=6),
        Topic(id=12, name="sports", embedding=_102_axis(1), sentence_count=20, document_count=6),
    ]

    writes: list[dict] = []

    async def write_topics(to_update, to_remove):
        to_update = list(to_update)
        writes.append({"to_update": to_update, "to_remove": list(to_remove)})
        return [t.model_copy(update={"id": 500 + i, "is_existing": True}) for i, t in enumerate(to_update)]

    def topic_repository(session: object) -> AsyncMock:
        repo = AsyncMock(name="TopicRepository")
        repo.read_topics = AsyncMock(return_value=stored)
        repo.write_topics = AsyncMock(side_effect=write_topics)
        repo.recompute_sentence_topics = AsyncMock()
        return repo

    search = MagicMock(name="search")
    search.embedding_search = AsyncMock(return_value=[object()] * 20)
    search.embedding_document_search = AsyncMock(return_value=[object()] * 5)

    @asynccontextmanager
    async def db_session(*args, **kwargs):
        yield MagicMock(name="session")

    rng = np.random.default_rng(7)
    # Pre-reset documents, queued before the RESET: one tight document per given axis.
    pre_adds = []
    for n, axis in enumerate(pre_reset_axes):
        sentences = [_102_unit(_102_axis(axis) + rng.normal(0, 0.02, _102_FULL)) for _ in range(6)]
        pre_adds.append(_add(sentences, f"pre-doc-{n}"))
    adds = []
    # Post-reset documents: one cluster where the old "economy" topic was (axis 0), one at axis 5.
    for n, axis in enumerate((0, 0, 5, 5)):
        sentences = [_102_unit(_102_axis(axis) + rng.normal(0, 0.02, _102_FULL)) for _ in range(6)]
        adds.append(_add(sentences, f"doc-{n}"))
    effects: list = [*pre_adds, _reset(), *adds, _finalize("job-after-reset"), _StopWorker]
    published: list[tuple[str, str]] = []

    async def fake_sleep(delay: float, *args, **kw):
        return None

    monkeypatch.setattr(worker, "async_db_session", db_session)
    monkeypatch.setattr(worker, "TopicRepository", topic_repository)
    monkeypatch.setattr(worker, "SessionPerCallSearch", lambda *a, **kw: search)
    monkeypatch.setattr(worker, "RedisAsyncClient", _redis_client_factory(effects, published, []))
    monkeypatch.setattr(worker, "logger", MagicMock())
    monkeypatch.setattr(worker.asyncio, "sleep", fake_sleep)

    with pytest.raises(_StopWorker):
        await worker.topic_model_worker()

    assert effects == []
    assert published == [(config.topic_model_finished_channel, "job-after-reset")]
    return writes


def _102_assert_only_post_reset_topics(writes: list[dict]) -> list:
    (call,) = writes
    written = call["to_update"]
    assert written, "the topics learned from the post-reset documents must be written"
    assert call["to_remove"] == [], "no pre-reset topic may be passed for removal"
    for topic in written:
        assert topic.is_existing is False, f"pre-reset topic {topic.id} ({topic.name}) was written"
        assert topic.id not in {7, 12}
        assert topic.name not in {"economy", "sports"}
    assert len(written) == 2
    return written


@pytest.mark.anyio
async def test_102_ac3_after_a_reset_the_real_model_writes_only_post_reset_topics(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
    writes = await _102_run_real_worker(monkeypatch, tmp_path)

    _102_assert_only_post_reset_topics(writes)


@pytest.mark.anyio
async def test_102_ac3_a_document_added_before_the_reset_is_not_learned_after_it(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
    import numpy as np

    # A pre-reset ADD on axis 9, a direction no stored topic and no post-reset document uses, is queued before RESET.
    pre_axis = 9
    writes = await _102_run_real_worker(monkeypatch, tmp_path, pre_reset_axes=(pre_axis,))

    written = _102_assert_only_post_reset_topics(writes)
    direction = _102_axis(pre_axis)
    for topic in written:
        embedding = np.asarray(topic.embedding, dtype=np.float32)
        similarity = float(embedding @ direction / np.linalg.norm(embedding))
        assert similarity < 0.2, f"topic {topic.id} ({topic.name}) points at the pre-reset document ({similarity:.2f})"
    # The written topics are the two post-reset clusters (axes 0 and 5), not the pre-reset one.
    dominant = sorted(int(np.argmax(np.abs(np.asarray(t.embedding)))) for t in written)
    assert dominant == [0, 5]
