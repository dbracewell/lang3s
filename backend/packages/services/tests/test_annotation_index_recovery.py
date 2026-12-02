"""Story 031: vector indexes come back after any annotation job ends, and cancelled jobs stop.

The database and Redis are mocked throughout: ``poll_redis`` is driven by a scripted fake of
``redis_get_message_batch``, ``JobRepository`` is replaced by an in-memory fake, ``async_db_session`` yields an
``AsyncMock`` session, and ``run_sync`` runs coroutines with ``asyncio.run``.
"""

import asyncio
import datetime
import sys
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from pydantic import ValidationError
from sqlalchemy.exc import OperationalError

from lang3s.core import config
from lang3s.core.config import Config
from lang3s.core.parallel.core import Event
from lang3s.core.schema import File, Job, JobMessage, JobStatus, JobType, JobUpdateRequest
from lang3s.services.apps import annotation as annotation_app
from lang3s.services.common import db as db_module
from lang3s.services.common.event import EventType
from lang3s.services.common.exceptions import NotFoundException
from lang3s.services.common.text_models import ANNOTATION_HNSW_INDEXES, TextAnnotationModel

INDEX_ARGS = (TextAnnotationModel, list(ANNOTATION_HNSW_INDEXES))


def _make_job(
    *,
    job_id: int,
    status: JobStatus = JobStatus.Running,
    user_id: str = "owner-1",
    metadata_json: dict[str, Any] | None = None,
) -> Job:
    now = datetime.datetime(2026, 11, 27, 12, 0, tzinfo=datetime.timezone.utc)
    return Job(
        id=job_id,
        name=f"Job {job_id}",
        status=status,
        type_=JobType.Annotation,
        user_id=user_id,
        total=10,
        completed=0,
        failed=0,
        metadata_json=metadata_json or {},
        created_at=now,
        started_at=now,
    )


def _batch(job_id: int, n: int = 1) -> list[JobMessage]:
    return [JobMessage(job_id=job_id, content={"content": f"doc-{job_id}-{i}"}) for i in range(n)]


DELETED = object()


@dataclass
class Step:
    """One scripted return of ``redis_get_message_batch``.

    ``t`` sets the fake monotonic clock before returning. ``set_status`` updates the fake job table first; a value of
    ``DELETED`` removes the job so ``JobRepository.get`` raises ``NotFoundException``.
    """

    t: float = 0.0
    batch: list[JobMessage] = field(default_factory=list)
    completed: JobMessage | None = None
    set_status: dict[int, Any] = field(default_factory=dict)


class FakeShutdown:
    def __init__(self) -> None:
        self.flag = False

    def is_set(self) -> bool:
        return self.flag


class FakeClock:
    def __init__(self) -> None:
        self.now = 0.0

    def monotonic(self) -> float:
        return self.now


class FakeRedisCtx:
    def __enter__(self) -> MagicMock:
        return MagicMock()

    def __exit__(self, *_exc: object) -> bool:
        return False


@dataclass
class PollHarness:
    queue: MagicMock
    logger: MagicMock
    repo: AsyncMock
    jobs: dict[int, Job]
    drop_calls: list[tuple[Any, list[str]]]
    create_calls: list[tuple[Any, list[str]]]
    update_requests: list[JobUpdateRequest]
    publish: AsyncMock
    clock: "FakeClock"

    def queued_job_ids(self) -> list[int]:
        return [call.args[0].payload.job_id for call in self.queue.put.call_args_list]


def _run_poll(
    monkeypatch: pytest.MonkeyPatch,
    steps: list[Step],
    jobs: dict[int, Job],
    *,
    on_put: Callable[["FakeClock"], None] | None = None,
    lookup_errors: dict[int, Exception] | None = None,
    failed_update_error: Exception | None = None,
) -> PollHarness:
    clock = FakeClock()
    shutdown = FakeShutdown()
    script = iter(steps)
    remaining = [len(steps)]

    def fake_get_batch(*_a: Any, **_kw: Any) -> tuple[list[JobMessage], JobMessage | None]:
        try:
            step = next(script)
        except StopIteration:
            shutdown.flag = True
            return [], None
        remaining[0] -= 1
        clock.now = step.t
        for job_id, status in step.set_status.items():
            if status is DELETED:
                jobs.pop(job_id, None)
            else:
                jobs[job_id] = jobs[job_id].model_copy(update={"status": status})
        if remaining[0] == 0:
            shutdown.flag = True
        return step.batch, step.completed

    drop_calls: list[tuple[Any, list[str]]] = []
    create_calls: list[tuple[Any, list[str]]] = []
    update_requests: list[JobUpdateRequest] = []

    async def fake_drop(table: Any, indexes: list[str]) -> None:
        drop_calls.append((table, list(indexes)))

    async def fake_create(table: Any, indexes: list[str]) -> None:
        create_calls.append((table, list(indexes)))

    async def fake_get(job_id: int) -> Job:
        if lookup_errors and job_id in lookup_errors:
            raise lookup_errors[job_id]
        if job_id not in jobs:
            raise NotFoundException()
        return jobs[job_id]

    async def fake_update(req: JobUpdateRequest) -> Job:
        update_requests.append(req)
        if failed_update_error is not None and req.status == JobStatus.Failed:
            raise failed_update_error
        job = jobs.get(req.id) or _make_job(job_id=req.id)
        if req.status is not None:
            job = job.model_copy(update={"status": req.status})
            jobs[req.id] = job
        return job

    repo = AsyncMock()
    repo.get.side_effect = fake_get
    repo.update.side_effect = fake_update
    repo.get_running_count.return_value = 0

    @asynccontextmanager
    async def fake_db_ctx(*_a: Any, **_kw: Any) -> AsyncIterator[AsyncMock]:
        yield AsyncMock()

    publish = AsyncMock(return_value=1)
    logger = MagicMock()
    queue = MagicMock()
    if on_put is not None:
        queue.put.side_effect = lambda *_a, **_kw: on_put(clock)

    fake_time = SimpleNamespace(
        monotonic=clock.monotonic,
        perf_counter=clock.monotonic,
        time=clock.monotonic,
        sleep=lambda _s: None,
    )

    monkeypatch.setattr(annotation_app, "RedisClient", FakeRedisCtx)
    monkeypatch.setattr(annotation_app, "redis_get_message_batch", fake_get_batch)
    monkeypatch.setattr(annotation_app, "drop_indexes", fake_drop)
    monkeypatch.setattr(annotation_app, "create_indexes", fake_create)
    monkeypatch.setattr(annotation_app, "run_sync", lambda coro: asyncio.run(coro))
    monkeypatch.setattr(annotation_app, "async_db_session", fake_db_ctx)
    monkeypatch.setattr(annotation_app, "JobRepository", lambda _s: repo)
    monkeypatch.setattr(annotation_app, "publish_event", publish)
    monkeypatch.setattr(annotation_app, "get_local_logger", lambda: logger)
    monkeypatch.setattr(annotation_app, "time", fake_time)

    annotation_app.poll_redis(shutdown, queue, batch_size=10)  # type: ignore[arg-type]

    return PollHarness(
        queue=queue,
        logger=logger,
        repo=repo,
        jobs=jobs,
        drop_calls=drop_calls,
        create_calls=create_calls,
        update_requests=update_requests,
        publish=publish,
        clock=clock,
    )


def _log_calls(logger: MagicMock) -> list[Any]:
    return [c for c in logger.method_calls if c[0] in {"debug", "info", "warning", "error", "exception", "critical"}]


# --------------------------------------------------------------------------------------------------------------------
# Config: idle timeout (AC3)
# --------------------------------------------------------------------------------------------------------------------


def test_ac3_annotation_job_idle_timeout_defaults_to_thirty_minutes(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.delenv("ANNOTATION_JOB_IDLE_TIMEOUT", raising=False)
    assert Config().annotation_job_idle_timeout == 1800.0


def test_ac3_annotation_job_idle_timeout_reads_environment(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("ANNOTATION_JOB_IDLE_TIMEOUT", "60")
    assert Config().annotation_job_idle_timeout == 60.0


# --------------------------------------------------------------------------------------------------------------------
# AC1: cancelled job
# --------------------------------------------------------------------------------------------------------------------


def test_ac1_cancelled_sole_job_stops_dispatch_and_recreates_indexes(monkeypatch: pytest.MonkeyPatch):
    jobs = {7: _make_job(job_id=7)}
    h = _run_poll(
        monkeypatch,
        [
            Step(t=0, batch=_batch(7)),
            Step(t=1, batch=_batch(7), set_status={7: JobStatus.Cancelled}),
        ],
        jobs,
    )

    assert h.queued_job_ids() == [7]
    assert h.drop_calls == [INDEX_ARGS]
    assert h.create_calls == [INDEX_ARGS]


def test_ac1_cancelled_job_does_not_recreate_indexes_while_another_job_is_active(monkeypatch: pytest.MonkeyPatch):
    jobs = {7: _make_job(job_id=7), 8: _make_job(job_id=8)}
    h = _run_poll(
        monkeypatch,
        [
            Step(t=0, batch=_batch(7)),
            Step(t=1, batch=_batch(8)),
            Step(t=2, batch=_batch(7), set_status={7: JobStatus.Cancelled}),
            Step(t=3, batch=_batch(8)),
        ],
        jobs,
    )

    assert h.queued_job_ids() == [7, 8, 8]
    assert h.create_calls == []


def test_ac1_cancelled_then_other_job_cancelled_recreates_indexes_once_last_job_leaves(
    monkeypatch: pytest.MonkeyPatch,
):
    jobs = {7: _make_job(job_id=7), 8: _make_job(job_id=8)}
    h = _run_poll(
        monkeypatch,
        [
            Step(t=0, batch=_batch(7)),
            Step(t=1, batch=_batch(8)),
            Step(t=2, batch=_batch(7), set_status={7: JobStatus.Cancelled}),
            Step(t=3, batch=_batch(8), set_status={8: JobStatus.Cancelled}),
        ],
        jobs,
    )

    assert h.queued_job_ids() == [7, 8]
    assert h.create_calls == [INDEX_ARGS]


def test_ac1_batch_for_job_cancelled_before_its_first_batch_is_not_dispatched(monkeypatch: pytest.MonkeyPatch):
    jobs = {7: _make_job(job_id=7, status=JobStatus.Cancelled)}
    h = _run_poll(monkeypatch, [Step(t=0, batch=_batch(7))], jobs)

    h.queue.put.assert_not_called()
    assert h.drop_calls == []
    assert h.create_calls == []


def test_ac1_completed_marker_for_cancelled_job_does_not_signal_job_complete(monkeypatch: pytest.MonkeyPatch):
    jobs = {7: _make_job(job_id=7)}
    h = _run_poll(
        monkeypatch,
        [
            Step(t=0, batch=_batch(7)),
            Step(
                t=1,
                batch=_batch(7),
                completed=JobMessage(job_id=7, status=JobStatus.Completed),
                set_status={7: JobStatus.Cancelled},
            ),
        ],
        jobs,
    )

    assert h.queued_job_ids() == [7]
    h.queue.job_complete.assert_not_called()
    assert h.create_calls == [INDEX_ARGS]


def test_ac1_completed_marker_for_running_job_still_signals_job_complete(monkeypatch: pytest.MonkeyPatch):
    jobs = {7: _make_job(job_id=7)}
    h = _run_poll(
        monkeypatch,
        [
            Step(t=0, batch=_batch(7)),
            Step(t=1, batch=_batch(7), completed=JobMessage(job_id=7, status=JobStatus.Completed)),
        ],
        jobs,
    )

    assert h.queued_job_ids() == [7, 7]
    h.queue.job_complete.assert_called_once_with(7)


@pytest.mark.anyio
async def test_ac1_annotation_worker_skips_cancelled_job_without_running_pipeline(monkeypatch: pytest.MonkeyPatch):
    pipeline_calls: list[Any] = []

    def fake_pipeline(files: list[File], **_kw: Any) -> Any:
        pipeline_calls.append(files)
        return iter([])

    monkeypatch.setattr(annotation_app, "pipeline", fake_pipeline)
    save_mock = AsyncMock()
    snapshot_mock = MagicMock(name="write_batch_snapshot")
    topic_mock = AsyncMock()
    publish_mock = AsyncMock(return_value=1)
    monkeypatch.setattr(annotation_app, "save_docs_to_db", save_mock)
    monkeypatch.setattr(annotation_app, "write_batch_snapshot", snapshot_mock)
    monkeypatch.setattr(annotation_app, "send_to_topic_model", topic_mock)
    monkeypatch.setattr(annotation_app, "publish_event", publish_mock)

    @asynccontextmanager
    async def fake_db_ctx(*_a: Any, **_kw: Any) -> AsyncIterator[AsyncMock]:
        yield AsyncMock()

    monkeypatch.setattr(annotation_app, "async_db_session", fake_db_ctx)
    repo_mock = AsyncMock()
    repo_mock.get.return_value = _make_job(job_id=21, status=JobStatus.Cancelled)
    monkeypatch.setattr(annotation_app, "JobRepository", lambda _s: repo_mock)

    result = await annotation_app.annotation_worker(
        Event(payload=annotation_app.AnnotationTask(job_id=21, files=[File(content="a"), File(content="b")]))
    )

    assert result.payload is not None
    assert result.payload.completed == 0
    assert result.payload.failed == 0
    assert pipeline_calls == []
    save_mock.assert_not_awaited()
    snapshot_mock.assert_not_called()
    topic_mock.assert_not_awaited()
    repo_mock.update.assert_not_awaited()
    publish_mock.assert_not_awaited()


# --------------------------------------------------------------------------------------------------------------------
# AC2: deleted job
# --------------------------------------------------------------------------------------------------------------------


def test_ac2_deleted_sole_job_stops_dispatch_and_recreates_indexes(monkeypatch: pytest.MonkeyPatch):
    jobs = {7: _make_job(job_id=7)}
    h = _run_poll(
        monkeypatch,
        [
            Step(t=0, batch=_batch(7)),
            Step(t=1, batch=_batch(7), set_status={7: DELETED}),
        ],
        jobs,
    )

    assert h.queued_job_ids() == [7]
    assert h.create_calls == [INDEX_ARGS]


def test_ac2_deleted_job_does_not_recreate_indexes_while_another_job_is_active(monkeypatch: pytest.MonkeyPatch):
    jobs = {7: _make_job(job_id=7), 8: _make_job(job_id=8)}
    h = _run_poll(
        monkeypatch,
        [
            Step(t=0, batch=_batch(7)),
            Step(t=1, batch=_batch(8)),
            Step(t=2, batch=_batch(7), set_status={7: DELETED}),
            Step(t=3, batch=_batch(8)),
        ],
        jobs,
    )

    assert h.queued_job_ids() == [7, 8, 8]
    assert h.create_calls == []


def test_ac2_completed_marker_for_deleted_job_does_not_signal_job_complete(monkeypatch: pytest.MonkeyPatch):
    jobs = {7: _make_job(job_id=7)}
    h = _run_poll(
        monkeypatch,
        [
            Step(t=0, batch=_batch(7)),
            Step(
                t=1,
                batch=_batch(7),
                completed=JobMessage(job_id=7, status=JobStatus.Completed),
                set_status={7: DELETED},
            ),
        ],
        jobs,
    )

    assert h.queued_job_ids() == [7]
    h.queue.job_complete.assert_not_called()
    assert h.create_calls == [INDEX_ARGS]


def test_ac2_deleted_job_later_batches_are_skipped_without_updates(monkeypatch: pytest.MonkeyPatch):
    jobs = {7: _make_job(job_id=7)}
    h = _run_poll(
        monkeypatch,
        [
            Step(t=0, batch=_batch(7)),
            Step(t=1, batch=_batch(7), set_status={7: DELETED}),
            Step(t=2, batch=_batch(7)),
            Step(t=3, batch=_batch(7)),
        ],
        jobs,
    )

    assert h.queued_job_ids() == [7]
    assert h.update_requests == []
    assert h.create_calls == [INDEX_ARGS]


@pytest.mark.anyio
async def test_ac2_annotation_worker_returns_empty_result_for_missing_job(monkeypatch: pytest.MonkeyPatch):
    pipeline_calls: list[Any] = []
    monkeypatch.setattr(annotation_app, "pipeline", lambda files, **_kw: pipeline_calls.append(files) or iter([]))

    @asynccontextmanager
    async def fake_db_ctx(*_a: Any, **_kw: Any) -> AsyncIterator[AsyncMock]:
        yield AsyncMock()

    monkeypatch.setattr(annotation_app, "async_db_session", fake_db_ctx)
    repo_mock = AsyncMock()
    repo_mock.get.side_effect = NotFoundException()
    monkeypatch.setattr(annotation_app, "JobRepository", lambda _s: repo_mock)

    result = await annotation_app.annotation_worker(
        Event(payload=annotation_app.AnnotationTask(job_id=22, files=[File(content="a")]))
    )

    assert result.payload is not None
    assert result.payload.completed == 0
    assert result.payload.failed == 0
    assert pipeline_calls == []
    repo_mock.update.assert_not_awaited()


# --------------------------------------------------------------------------------------------------------------------
# AC5: later batches for a cancelled job are skipped, logged once, not counted
# --------------------------------------------------------------------------------------------------------------------


def _cancel_then_n_batches(n: int) -> list[Step]:
    steps = [
        Step(t=0, batch=_batch(7)),
        Step(t=1, batch=_batch(7, n=3), set_status={7: JobStatus.Cancelled}),
    ]
    steps.extend(Step(t=2 + i, batch=_batch(7, n=2)) for i in range(n))
    return steps


def test_ac5_later_batches_for_cancelled_job_are_not_dispatched_or_counted(monkeypatch: pytest.MonkeyPatch):
    jobs = {7: _make_job(job_id=7)}
    h = _run_poll(monkeypatch, _cancel_then_n_batches(3), jobs)

    assert h.queued_job_ids() == [7]
    assert all(req.completed == 0 and req.failed == 0 for req in h.update_requests)
    assert all(req.status is None or req.status == JobStatus.Cancelled for req in h.update_requests)
    assert h.create_calls == [INDEX_ARGS]
    assert h.drop_calls == [INDEX_ARGS]


def test_ac5_skipped_cancelled_batches_are_logged_once_per_job(monkeypatch: pytest.MonkeyPatch):
    h_one = _run_poll(monkeypatch, _cancel_then_n_batches(0), {7: _make_job(job_id=7)})
    one_calls = _log_calls(h_one.logger)
    h_many = _run_poll(monkeypatch, _cancel_then_n_batches(4), {7: _make_job(job_id=7)})
    many_calls = _log_calls(h_many.logger)

    mentions_job = [c for c in one_calls if 7 in c.args or any("7" in str(a) for a in c.args)]
    assert mentions_job, "expected a log message naming the skipped cancelled job"
    assert len(many_calls) == len(one_calls), "skipping later batches of a cancelled job must not log per batch"


def test_ac5_skipping_cancelled_job_does_not_affect_other_jobs_batches(monkeypatch: pytest.MonkeyPatch):
    jobs = {7: _make_job(job_id=7), 8: _make_job(job_id=8)}
    h = _run_poll(
        monkeypatch,
        [
            Step(t=0, batch=_batch(7)),
            Step(t=1, batch=_batch(7), set_status={7: JobStatus.Cancelled}),
            Step(t=2, batch=_batch(8)),
            Step(t=3, batch=_batch(7)),
            Step(t=4, batch=_batch(8)),
        ],
        jobs,
    )

    assert h.queued_job_ids() == [7, 8, 8]


# --------------------------------------------------------------------------------------------------------------------
# AC3: idle timeout
# --------------------------------------------------------------------------------------------------------------------


def test_ac3_idle_job_is_marked_failed_and_indexes_recreated(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(config, "annotation_job_idle_timeout", 100.0)
    jobs = {7: _make_job(job_id=7, user_id="u-owner")}
    h = _run_poll(
        monkeypatch,
        [
            Step(t=0, batch=_batch(7)),
            Step(t=50),
            Step(t=150),
            Step(t=160),
        ],
        jobs,
    )

    failed_requests = [r for r in h.update_requests if r.status == JobStatus.Failed]
    assert len(failed_requests) == 1
    assert failed_requests[0].id == 7
    assert failed_requests[0].completed == 0 and failed_requests[0].failed == 0

    job_update_events = [c for c in h.publish.await_args_list if c.kwargs.get("event_type") == EventType.JOB_UPDATE]
    assert len(job_update_events) == 1
    assert job_update_events[0].kwargs["user_id"] == "u-owner"
    assert job_update_events[0].kwargs["payload"]["id"] == 7
    assert job_update_events[0].kwargs["payload"]["status"] == JobStatus.Failed.value

    assert h.create_calls == [INDEX_ARGS]


def test_ac3_job_receiving_batches_within_timeout_is_not_failed(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(config, "annotation_job_idle_timeout", 100.0)
    jobs = {7: _make_job(job_id=7)}
    h = _run_poll(
        monkeypatch,
        [
            Step(t=0, batch=_batch(7)),
            Step(t=60, batch=_batch(7)),
            Step(t=90),
            Step(t=120, batch=_batch(7)),
            Step(t=180, batch=_batch(7)),
            Step(t=250),
        ],
        jobs,
    )

    assert [r for r in h.update_requests if r.status == JobStatus.Failed] == []
    h.publish.assert_not_awaited()
    assert h.create_calls == []
    assert h.queued_job_ids() == [7, 7, 7, 7]


def test_ac3_idle_job_does_not_recreate_indexes_while_another_job_is_active_and_is_removed(
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setattr(config, "annotation_job_idle_timeout", 100.0)
    jobs = {7: _make_job(job_id=7), 8: _make_job(job_id=8)}
    h = _run_poll(
        monkeypatch,
        [
            Step(t=0, batch=_batch(7)),
            Step(t=10, batch=_batch(8)),
            Step(t=80, batch=_batch(8)),
            Step(t=150, batch=_batch(8)),  # job 7 idle for 150s > 100s; job 8 still active
            Step(t=200),
            Step(t=300),  # job 8 idle for 150s > 100s; job 7 already removed, so indexes come back
            Step(t=310),
        ],
        jobs,
    )

    failed_ids = [r.id for r in h.update_requests if r.status == JobStatus.Failed]
    assert failed_ids == [7, 8]
    assert h.create_calls == [INDEX_ARGS]


def test_ac3_idle_check_only_fails_once_per_job(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(config, "annotation_job_idle_timeout", 100.0)
    jobs = {7: _make_job(job_id=7)}
    h = _run_poll(
        monkeypatch,
        [Step(t=0, batch=_batch(7)), Step(t=150), Step(t=300), Step(t=450)],
        jobs,
    )

    assert [r.id for r in h.update_requests if r.status == JobStatus.Failed] == [7]
    assert h.create_calls == [INDEX_ARGS]


# --------------------------------------------------------------------------------------------------------------------
# AC4: startup recovery
# --------------------------------------------------------------------------------------------------------------------


def _patch_startup(monkeypatch: pytest.MonkeyPatch, running_count: int) -> tuple[AsyncMock, AsyncMock]:
    repo_mock = AsyncMock()
    repo_mock.get_running_count.return_value = running_count

    @asynccontextmanager
    async def fake_db_ctx(*_a: Any, **_kw: Any) -> AsyncIterator[AsyncMock]:
        yield AsyncMock()

    create_mock = AsyncMock()
    monkeypatch.setattr(annotation_app, "async_db_session", fake_db_ctx)
    monkeypatch.setattr(annotation_app, "JobRepository", lambda _s: repo_mock)
    monkeypatch.setattr(annotation_app, "create_indexes", create_mock)
    return repo_mock, create_mock


def _asked_running_annotation(repo_mock: AsyncMock) -> bool:
    """Whether any ``get_running_count`` call asked about annotation jobs (alone, or with other job types)."""
    for call in repo_mock.get_running_count.await_args_list:
        for arg in [*call.args, *call.kwargs.values()]:
            values = arg if isinstance(arg, (list, tuple, set, frozenset)) else [arg]
            if JobType.Annotation in values:
                return True
    return False


@pytest.mark.anyio
async def test_ac4_startup_recreates_indexes_when_no_annotation_job_running(monkeypatch: pytest.MonkeyPatch):
    repo_mock, create_mock = _patch_startup(monkeypatch, running_count=0)

    await annotation_app.recover_indexes_on_startup()

    # Story 061: recovery also asks about reannotation jobs, so only require that annotation jobs are counted.
    assert _asked_running_annotation(repo_mock)
    create_mock.assert_awaited_once_with(*INDEX_ARGS)


@pytest.mark.anyio
async def test_ac4_startup_leaves_indexes_when_an_annotation_job_is_running(monkeypatch: pytest.MonkeyPatch):
    repo_mock, create_mock = _patch_startup(monkeypatch, running_count=2)

    await annotation_app.recover_indexes_on_startup()

    # Story 061: recovery also asks about reannotation jobs, so only require that annotation jobs are counted.
    assert _asked_running_annotation(repo_mock)
    create_mock.assert_not_awaited()


@pytest.mark.anyio
async def test_ac4_startup_recovery_logs_and_does_not_raise_when_index_creation_fails(
    monkeypatch: pytest.MonkeyPatch,
):
    _, create_mock = _patch_startup(monkeypatch, running_count=0)
    create_mock.side_effect = RuntimeError("index build failed")
    logger = MagicMock()
    monkeypatch.setattr(annotation_app, "get_local_logger", lambda: logger)

    await annotation_app.recover_indexes_on_startup()

    create_mock.assert_awaited_once()
    assert _log_calls(logger), "expected the index creation failure to be logged"


def test_ac4_main_runs_startup_recovery_before_polling(monkeypatch: pytest.MonkeyPatch):
    order: list[str] = []

    async def fake_recover() -> None:
        order.append("recover")

    class FakeManager:
        def __init__(self, *_a: Any, **_kw: Any) -> None:
            pass

        def __enter__(self) -> "FakeManager":
            order.append("manager_enter")
            return self

        def __exit__(self, *_exc: object) -> bool:
            return False

        def create_queue(self, maxsize: int = 0) -> MagicMock:
            return MagicMock()

        def submit(self, target: Any, *_a: Any, **_kw: Any) -> None:
            order.append("submit")

        def imap(self, *_a: Any, **_kw: Any) -> Any:
            order.append("imap")
            return iter([])

    monkeypatch.setattr(sys, "argv", ["annotation"])
    monkeypatch.setattr(annotation_app, "recover_indexes_on_startup", fake_recover)
    monkeypatch.setattr(annotation_app, "MultiprocessingManager", FakeManager)
    monkeypatch.setattr(annotation_app, "run_sync", lambda coro: asyncio.run(coro))

    annotation_app.main()

    assert "recover" in order
    assert order.index("recover") < order.index("submit")


# --------------------------------------------------------------------------------------------------------------------
# Review edge cases: idle clock, idle-tick status checks, completion ordering, skip-before-validate, Failed jobs
# --------------------------------------------------------------------------------------------------------------------


def _invalid_batch(job_id: int, n: int = 2) -> list[JobMessage]:
    return [JobMessage(job_id=job_id, content={"bogus": i}) for i in range(n)]


def _invalid_payload_warnings(logger: MagicMock) -> list[Any]:
    return [
        c
        for c in _log_calls(logger)
        if c.args and isinstance(c.args[0], str) and "invalid file payload" in c.args[0].lower()
    ]


def _failed_updates(h: PollHarness) -> list[JobUpdateRequest]:
    return [r for r in h.update_requests if r.status == JobStatus.Failed]


def test_ac3_time_blocked_in_queue_put_does_not_count_as_idle(monkeypatch: pytest.MonkeyPatch):
    """C1: the idle clock starts when ``queue.put`` returns, so worker backpressure never fails a healthy job."""
    monkeypatch.setattr(config, "annotation_job_idle_timeout", 100.0)

    def slow_put(clock: FakeClock) -> None:
        clock.now += 150.0  # all workers busy: the put blocks longer than the idle timeout

    jobs = {7: _make_job(job_id=7)}
    h = _run_poll(monkeypatch, [Step(t=0, batch=_batch(7)), Step(t=200)], jobs, on_put=slow_put)

    assert h.queued_job_ids() == [7]
    assert _failed_updates(h) == []
    h.publish.assert_not_awaited()
    assert h.create_calls == []


@pytest.mark.parametrize(
    ("status", "label"),
    [(JobStatus.Cancelled, "cancelled"), (DELETED, "deleted")],
)
def test_ac1_ac2_stopped_job_with_no_further_batches_is_released_on_idle_ticks(
    monkeypatch: pytest.MonkeyPatch, status: Any, label: str
):
    """C2: a job cancelled or deleted after its last batch is released on the next empty poll, not at the timeout."""
    monkeypatch.setattr(config, "annotation_job_idle_timeout", 100.0)
    jobs = {7: _make_job(job_id=7)}
    h = _run_poll(
        monkeypatch,
        [
            Step(t=0, batch=_batch(7)),
            Step(t=1, set_status={7: status}),
            Step(t=2),
            Step(t=3),
        ],
        jobs,
    )

    assert h.queued_job_ids() == [7]
    assert h.drop_calls == [INDEX_ARGS]
    assert h.create_calls == [INDEX_ARGS], f"indexes must come back promptly for a {label} job"
    assert _failed_updates(h) == []
    h.queue.job_complete.assert_not_called()


def test_ac1_idle_tick_release_waits_for_other_active_job(monkeypatch: pytest.MonkeyPatch):
    """C2: an idle-tick release of a cancelled job keeps the indexes dropped while another job is active."""
    monkeypatch.setattr(config, "annotation_job_idle_timeout", 100.0)
    jobs = {7: _make_job(job_id=7), 8: _make_job(job_id=8)}
    h = _run_poll(
        monkeypatch,
        [
            Step(t=0, batch=_batch(7)),
            Step(t=1, batch=_batch(8)),
            Step(t=2, set_status={7: JobStatus.Cancelled}),
            Step(t=3),
            Step(t=4, set_status={8: JobStatus.Cancelled}),
            Step(t=5),
        ],
        jobs,
    )

    assert h.queued_job_ids() == [7, 8]
    assert h.create_calls == [INDEX_ARGS]
    assert _failed_updates(h) == []


def test_ac3_completed_marker_after_timeout_completes_job_instead_of_failing_it(monkeypatch: pytest.MonkeyPatch):
    """C3: the Completed marker is handled before the idle check."""
    monkeypatch.setattr(config, "annotation_job_idle_timeout", 100.0)
    jobs = {7: _make_job(job_id=7)}
    h = _run_poll(
        monkeypatch,
        [
            Step(t=0, batch=_batch(7)),
            Step(t=150, completed=JobMessage(job_id=7, status=JobStatus.Completed)),
        ],
        jobs,
    )

    h.queue.job_complete.assert_called_once_with(7)
    assert _failed_updates(h) == []
    h.publish.assert_not_awaited()


def test_ac3_late_batches_after_idle_timeout_are_skipped_and_do_not_redrop_indexes(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(config, "annotation_job_idle_timeout", 100.0)
    jobs = {7: _make_job(job_id=7)}
    h = _run_poll(
        monkeypatch,
        [
            Step(t=0, batch=_batch(7)),
            Step(t=150),
            Step(t=160, batch=_batch(7)),
            Step(t=170, batch=_batch(7)),
        ],
        jobs,
    )

    assert h.queued_job_ids() == [7]
    assert h.drop_calls == [INDEX_ARGS]
    assert h.create_calls == [INDEX_ARGS]
    assert [r.id for r in _failed_updates(h)] == [7]


def test_ac5_cancelled_job_batches_are_skipped_before_payload_validation(monkeypatch: pytest.MonkeyPatch):
    """C5: malformed payloads in a cancelled job's later batches are never validated or warned about."""
    jobs = {7: _make_job(job_id=7)}
    h = _run_poll(
        monkeypatch,
        [
            Step(t=0, batch=_batch(7)),
            Step(t=1, batch=_batch(7), set_status={7: JobStatus.Cancelled}),
            Step(t=2, batch=_invalid_batch(7, n=3)),
        ],
        jobs,
    )

    assert h.queued_job_ids() == [7]
    assert _invalid_payload_warnings(h.logger) == []


def test_ac5_batch_of_only_invalid_payloads_still_releases_cancelled_active_job(monkeypatch: pytest.MonkeyPatch):
    """C5: a cancelled active job is released even when its next batch has no valid payload."""
    jobs = {7: _make_job(job_id=7)}
    h = _run_poll(
        monkeypatch,
        [
            Step(t=0, batch=_batch(7)),
            Step(t=1, batch=_invalid_batch(7), set_status={7: JobStatus.Cancelled}),
        ],
        jobs,
    )

    assert h.queued_job_ids() == [7]
    assert h.create_calls == [INDEX_ARGS]
    assert _invalid_payload_warnings(h.logger) == []


def test_d2_batch_for_job_already_failed_is_not_dispatched(monkeypatch: pytest.MonkeyPatch):
    """D2: a Failed job (e.g. timed out before a worker restart) is treated like a cancelled one."""
    jobs = {7: _make_job(job_id=7, status=JobStatus.Failed)}
    h = _run_poll(monkeypatch, [Step(t=0, batch=_batch(7)), Step(t=1, batch=_batch(7))], jobs)

    h.queue.put.assert_not_called()
    assert h.drop_calls == []
    assert h.create_calls == []
    assert h.update_requests == []


def test_d2_active_job_marked_failed_elsewhere_is_released(monkeypatch: pytest.MonkeyPatch):
    jobs = {7: _make_job(job_id=7)}
    h = _run_poll(
        monkeypatch,
        [
            Step(t=0, batch=_batch(7)),
            Step(t=1, batch=_batch(7), set_status={7: JobStatus.Failed}),
            Step(t=2, batch=_batch(7)),
        ],
        jobs,
    )

    assert h.queued_job_ids() == [7]
    assert h.create_calls == [INDEX_ARGS]
    assert h.update_requests == []


def test_d2_completed_marker_for_failed_job_does_not_signal_job_complete(monkeypatch: pytest.MonkeyPatch):
    jobs = {7: _make_job(job_id=7)}
    h = _run_poll(
        monkeypatch,
        [
            Step(t=0, batch=_batch(7)),
            Step(t=1, completed=JobMessage(job_id=7, status=JobStatus.Completed), set_status={7: JobStatus.Failed}),
        ],
        jobs,
    )

    h.queue.job_complete.assert_not_called()
    assert h.create_calls == [INDEX_ARGS]


@pytest.mark.anyio
async def test_d2_annotation_worker_skips_failed_job_without_running_pipeline(monkeypatch: pytest.MonkeyPatch):
    pipeline_calls: list[Any] = []

    def fake_pipeline(files: list[File], **_kw: Any) -> Any:
        pipeline_calls.append(files)
        return iter([])

    monkeypatch.setattr(annotation_app, "pipeline", fake_pipeline)
    save_mock = AsyncMock()
    publish_mock = AsyncMock(return_value=1)
    monkeypatch.setattr(annotation_app, "save_docs_to_db", save_mock)
    monkeypatch.setattr(annotation_app, "write_batch_snapshot", MagicMock(name="write_batch_snapshot"))
    monkeypatch.setattr(annotation_app, "send_to_topic_model", AsyncMock())
    monkeypatch.setattr(annotation_app, "publish_event", publish_mock)
    monkeypatch.setattr(annotation_app, "_run_pipeline", lambda files, _tasks: pipeline_calls.append(files) or [])

    @asynccontextmanager
    async def fake_db_ctx(*_a: Any, **_kw: Any) -> AsyncIterator[AsyncMock]:
        yield AsyncMock()

    monkeypatch.setattr(annotation_app, "async_db_session", fake_db_ctx)
    repo_mock = AsyncMock()
    repo_mock.get.return_value = _make_job(job_id=23, status=JobStatus.Failed)
    monkeypatch.setattr(annotation_app, "JobRepository", lambda _s: repo_mock)

    result = await annotation_app.annotation_worker(
        Event(payload=annotation_app.AnnotationTask(job_id=23, files=[File(content="a"), File(content="b")]))
    )

    assert result.payload is not None
    assert result.payload.completed == 0
    assert result.payload.failed == 0
    assert pipeline_calls == []
    save_mock.assert_not_awaited()
    repo_mock.update.assert_not_awaited()
    publish_mock.assert_not_awaited()


# --------------------------------------------------------------------------------------------------------------------
# Config validation (D3)
# --------------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("value", ["0", "-5"])
def test_d3_annotation_job_idle_timeout_must_be_positive(monkeypatch: pytest.MonkeyPatch, value: str):
    monkeypatch.setenv("ANNOTATION_JOB_IDLE_TIMEOUT", value)
    with pytest.raises(ValidationError):
        Config()


# --------------------------------------------------------------------------------------------------------------------
# Error paths
# --------------------------------------------------------------------------------------------------------------------


def _db_error() -> OperationalError:
    return OperationalError("SELECT * FROM job WHERE secret", {}, Exception("password=hunter2"))


def test_ac1_job_lookup_database_error_fails_open_and_still_dispatches(monkeypatch: pytest.MonkeyPatch):
    jobs = {7: _make_job(job_id=7)}
    h = _run_poll(monkeypatch, [Step(t=0, batch=_batch(7))], jobs, lookup_errors={7: _db_error()})

    assert h.queued_job_ids() == [7]
    assert h.drop_calls == [INDEX_ARGS]
    errors = [c for c in _log_calls(h.logger) if c[0] in {"error", "exception"}]
    assert errors, "expected the lookup failure to be logged"
    assert all("hunter2" not in str(c) and "secret" not in str(c) for c in _log_calls(h.logger))


def test_ac3_error_marking_idle_job_failed_still_releases_job_and_recreates_indexes(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(config, "annotation_job_idle_timeout", 100.0)
    jobs = {7: _make_job(job_id=7)}
    h = _run_poll(
        monkeypatch,
        [Step(t=0, batch=_batch(7)), Step(t=150), Step(t=160, batch=_batch(7))],
        jobs,
        failed_update_error=_db_error(),
    )

    assert [r.id for r in _failed_updates(h)] == [7]
    assert h.create_calls == [INDEX_ARGS]
    assert h.queued_job_ids() == [7]
    h.publish.assert_not_awaited()
    assert [c for c in _log_calls(h.logger) if c[0] in {"error", "exception"}]


@pytest.mark.anyio
async def test_ac4_startup_recovery_logs_and_does_not_raise_when_running_count_fails(
    monkeypatch: pytest.MonkeyPatch,
):
    repo_mock, create_mock = _patch_startup(monkeypatch, running_count=0)
    repo_mock.get_running_count.side_effect = _db_error()
    logger = MagicMock()
    monkeypatch.setattr(annotation_app, "get_local_logger", lambda: logger)

    await annotation_app.recover_indexes_on_startup()

    create_mock.assert_not_awaited()
    assert [c for c in _log_calls(logger) if c[0] in {"error", "exception"}]
    assert all("hunter2" not in str(c) for c in _log_calls(logger))


# --------------------------------------------------------------------------------------------------------------------
# AC4: main() runs startup recovery without a pre-fork thread and closes the shared engine before forking (C4)
# --------------------------------------------------------------------------------------------------------------------


def test_ac4_main_runs_recovery_with_asyncio_run_and_closes_session_manager_before_forking(
    monkeypatch: pytest.MonkeyPatch,
):
    order: list[str] = []

    async def fake_recover() -> None:
        order.append("recover")

    async def fake_close() -> None:
        order.append("session_close")

    def forbidden_run_sync(coro: Any) -> None:
        order.append("run_sync")
        close = getattr(coro, "close", None)
        if close is not None:
            close()

    real_asyncio_run = asyncio.run

    def recording_asyncio_run(coro: Any, *a: Any, **kw: Any) -> Any:
        order.append("asyncio.run")
        return real_asyncio_run(coro, *a, **kw)

    class FakeManager:
        def __init__(self, *_a: Any, **_kw: Any) -> None:
            pass

        def __enter__(self) -> "FakeManager":
            order.append("manager_enter")
            return self

        def __exit__(self, *_exc: object) -> bool:
            return False

        def create_queue(self, maxsize: int = 0) -> MagicMock:
            return MagicMock()

        def submit(self, target: Any, *_a: Any, **_kw: Any) -> None:
            order.append("submit")

        def imap(self, *_a: Any, **_kw: Any) -> Any:
            return iter([])

    monkeypatch.setattr(sys, "argv", ["annotation"])
    monkeypatch.setattr(annotation_app, "recover_indexes_on_startup", fake_recover)
    monkeypatch.setattr(annotation_app, "MultiprocessingManager", FakeManager)
    monkeypatch.setattr(annotation_app, "run_sync", forbidden_run_sync)
    monkeypatch.setattr(annotation_app.asyncio, "run", recording_asyncio_run)
    monkeypatch.setattr(db_module.DatabaseSessionManager, "is_initialized", property(lambda _self: True))
    monkeypatch.setattr(db_module.session_manager, "close", fake_close)

    annotation_app.main()

    assert "run_sync" not in order, "startup recovery must not spawn the background runner thread before forking"
    assert "asyncio.run" in order
    assert order.index("asyncio.run") < order.index("recover")
    assert order.index("recover") < order.index("session_close") < order.index("manager_enter")
    assert order.index("manager_enter") < order.index("submit")
