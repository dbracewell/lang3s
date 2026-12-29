"""Story 195-requeue-on-worker-stop: a stopped or killed annotation service finishes its jobs after a restart.

- ``AnnotationQueue`` is tested on an in-memory Redis, killed before each of its Redis writes in turn.
- ``annotation.main()`` runs in this process with one inline worker, killed before each of its lasting effects (Redis
  writes, database commits, file renames) in turn, then started again.
- The last tests stop real service processes with ``SIGTERM`` and ``SIGKILL``.

The assertions look at Redis, the database and the analytics files, not at how the service got there. See
``redis_standin.py`` and ``annotation_standins.py`` for the stand-ins.
"""

import contextlib
import inspect
import itertools
import os
import signal
import subprocess
import sys
import threading
import time
from collections import Counter
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pyarrow.parquet as pq
import pytest
from annotation_standins import (
    StandInDatabase,
    annotated_document,
    enqueue_job,
    files,
    install_service_stand_ins,
    patch_file_effects,
    sent_topic_ids,
)
from fakeredis import TcpFakeServer
from redis_standin import FakeRedis, Fuse, Killed, expire_locks, lock_keys, patch_redis_pools, stored_messages

from lang3s.core import config
from lang3s.core.extra.asyncio import run_sync
from lang3s.core.parallel import MultiprocessingManager, WorkerDiedError
from lang3s.core.parallel.core import Event, JobCompleteEvent
from lang3s.core.redis import RedisClient
from lang3s.core.schema import File, JobMessage, JobStatus, JobType
from lang3s.nlp.schema import Document
from lang3s.services.apps import annotation as annotation_app
from lang3s.services.apps import annotation_control
from lang3s.services.domain.analytics.rebuild import ANALYTICS_LOCK_KEY
from lang3s.services.domain.job import queue as job_queue
from lang3s.services.domain.kb.rebuild import KB_LOCK_KEY
from lang3s.services.domain.topic.schemas import Task, TaskMethod

QUEUE = config.annotation_queue_name
TOPICS = config.topic_model_queue_name


def _wait_for(condition: Callable[[], bool], timeout: float, message: Callable[[], str]) -> None:
    deadline = time.monotonic() + timeout
    while not condition():
        if time.monotonic() > deadline:
            pytest.fail(message())
        time.sleep(0.02)


# ====================================================================================================================
# AnnotationQueue: no message is lost, whenever the service is killed (criteria 1, 2, 4)
# ====================================================================================================================


@pytest.fixture
def open_queue(fake_redis: FakeRedis, monkeypatch: pytest.MonkeyPatch) -> Callable[..., Any]:
    """Opens the queue the way a newly started service does; ``Fuse(n)`` kills that service before its write n + 1."""

    def open_(fuse: Fuse | None = None) -> Any:
        fuse = fuse if fuse is not None else Fuse()
        with monkeypatch.context() as patch:
            patch_redis_pools(patch.setattr, fake_redis.sync_pool(fuse), fake_redis.async_pool_factory(fuse))
            return job_queue.AnnotationQueue(RedisClient(), QUEUE)

    return open_


def _claim(queue: Any, batch_size: int = 2) -> Any:
    return queue.next_batch(batch_size, 0.3)


def _contents(batches: list[Any]) -> list[str]:
    """The documents and completion markers of ``batches``, in order, as ``job:document`` or ``job:done``."""
    found: list[str] = []
    for batch in batches:
        found += [f"{message.job_id}:{message.content['doc_id']}" for message in batch.messages]
        found += [f"{batch.job_id}:done"] if batch.completed else []
    return found


def _claim_all(queue: Any) -> list[Any]:
    """Claim batches until the queue is empty."""
    return list(iter(lambda: _claim(queue), None))


def _as_tuple(batch: Any) -> tuple[str, int, list[JobMessage], bool]:
    return batch.batch_id, batch.job_id, batch.messages, batch.completed


TWO_JOBS = ["1:a", "1:b", "1:c", "1:done", "2:d", "2:done"]


def _enqueue_two_jobs(fake_redis: FakeRedis) -> None:
    enqueue_job(fake_redis.client, 1, files("a", "b", "c"))
    enqueue_job(fake_redis.client, 2, files("d"))


def test_a_kill_while_taking_messages_or_recovering_loses_and_reorders_nothing(
    fake_redis: FakeRedis, open_queue: Callable[..., Any]
):
    """The recovery is killed as well, first before its first write, then before its second, and so on."""
    for limit in itertools.count():
        fake_redis.client.flushall()
        _enqueue_two_jobs(fake_redis)
        fuse = Fuse(limit)
        claimed: list[Any] = []
        with contextlib.suppress(Killed):
            queue = open_queue(fuse)
            while len(_contents(claimed)) < len(TWO_JOBS):
                claimed.append(_claim(queue))

        for recovery_limit in itertools.count():
            recovery_fuse = Fuse(recovery_limit)
            with contextlib.suppress(Killed):
                open_queue(recovery_fuse).recover()
            if not recovery_fuse.blown:
                break
        recovered = open_queue().recover()

        at = f"killed before write {limit + 1}, after {fuse.effects[-3:]}"
        # A batch that was formed but not handed out yet may be recovered too.
        assert [_as_tuple(b) for b in recovered[: len(claimed)]] == [_as_tuple(b) for b in claimed], at
        assert _contents(recovered + _claim_all(open_queue())) == TWO_JOBS, at
        if not fuse.blown:
            return


def test_a_batch_that_was_not_finished_is_recovered_unchanged_every_time(
    fake_redis: FakeRedis, open_queue: Callable[..., Any]
):
    enqueue_job(fake_redis.client, 1, files("a", "b", "c"), complete=False)
    enqueue_job(fake_redis.client, 2, files("d"))
    first, second, third = _claim_all(open_queue())
    open_queue().finish(second.batch_id)

    for _restart in range(2):
        assert [_as_tuple(b) for b in open_queue().recover()] == [_as_tuple(first), _as_tuple(third)]


def test_a_completion_marker_is_recovered_until_its_job_is_finished(
    fake_redis: FakeRedis, open_queue: Callable[..., Any]
):
    _enqueue_two_jobs(fake_redis)
    for batch in _claim_all(open_queue()):
        open_queue().finish(batch.batch_id)

    assert _contents(open_queue().recover()) == ["1:done", "2:done"]
    open_queue().finish_job(1)
    assert _contents(open_queue().recover()) == ["2:done"]
    open_queue().finish_job(2)
    assert open_queue().recover() == []
    assert stored_messages(fake_redis.client) == 0


def test_a_kill_while_finishing_a_batch_neither_loses_nor_repeats_its_topics(
    fake_redis: FakeRedis, open_queue: Callable[..., Any]
):
    tasks = [Task(method=TaskMethod.ADD, id=doc_id, data="") for doc_id in ("a", "b")]
    for limit in itertools.count():
        fake_redis.client.flushall()
        enqueue_job(fake_redis.client, 1, files("a", "b"), complete=False)
        batch = _claim(open_queue())
        fuse = Fuse(limit)
        with contextlib.suppress(Killed):
            open_queue(fuse).finish(batch.batch_id, (TOPICS, tasks))

        at = f"killed before write {limit + 1}, after {fuse.effects[-3:]}"
        is_finished = open_queue().recover() == []
        assert fake_redis.client.llen(TOPICS) == (2 if is_finished else 0), at
        # A restarted service repeats the last step of a batch that it still finds in progress.
        open_queue().finish(batch.batch_id, (TOPICS, tasks))
        sent = [Task.model_validate_json(task) for task in fake_redis.client.lrange(TOPICS, 0, -1)]
        assert sent == tasks, at
        assert open_queue().recover() == [], at
        if not fuse.blown:
            return


def test_attempts_are_counted_across_restarts_until_a_normal_stop(
    fake_redis: FakeRedis, open_queue: Callable[..., Any]
):
    enqueue_job(fake_redis.client, 1, files("a", "b", "c"), complete=False)
    first, second = _claim_all(open_queue())

    assert [open_queue().start(first.batch_id) for _ in range(3)] == [1, 2, 3]
    assert open_queue().start(second.batch_id) == 1
    open_queue().forget_attempts()
    assert open_queue().start(first.batch_id) == 1
    assert [_as_tuple(b) for b in open_queue().recover()] == [_as_tuple(first), _as_tuple(second)]


# ====================================================================================================================
# What a job must look like in the end
# ====================================================================================================================


@dataclass
class World:
    """What outlives the service: Redis, the database and the files."""

    redis: FakeRedis
    database: StandInDatabase
    root: Path

    @property
    def kb_log(self) -> Path:
        return self.root / "kb"

    def _published(self, job_id: int, pattern: str, column: str) -> list[str]:
        paths = (self.root / "analytics").glob(f"gen-*/annotations/job-{job_id}/{pattern}")
        return sorted(value for path in paths for value in pq.read_table(path)[column].to_pylist())

    def assert_nothing_in_progress(self) -> None:
        assert stored_messages(self.redis.client) == 0
        with pytest.MonkeyPatch.context() as patch:
            fuse = Fuse()
            patch_redis_pools(patch.setattr, self.redis.sync_pool(fuse), self.redis.async_pool_factory(fuse))
            assert job_queue.AnnotationQueue(RedisClient(), QUEUE).recover() == []

    def assert_completed(self, job_id: int, saved: list[str], *, failed: int = 0) -> None:
        """The job is completed and every document in ``saved`` was stored, counted and passed on exactly once."""
        job = self.database.job(job_id)
        assert (job.status, job.completed, job.failed) == (JobStatus.Completed, len(saved), failed)

        stored = [(doc_id, source) for doc_id, source, _id in self.database.annotations() if doc_id in saved]
        assert stored == sorted([(doc_id, "stand-in") for doc_id in saved] * 2), "one sentence and one entity each"
        assert set(self.kb_log.read_text(encoding="utf-8").split()) == set(saved)

        # Reannotation leaves topics alone and rebuilds analytics instead of publishing the job's files.
        fan_out = [] if job.type_ == JobType.Reannotation else sorted(saved)
        annotation_ids = sorted(a for doc_id, _source, a in self.database.annotations() if doc_id in fan_out)
        assert sent_topic_ids(self.redis.client) == fan_out
        assert self._published(job_id, "documents/*.parquet", "document_id") == fan_out
        assert self._published(job_id, "*.parquet", "annotation_id") == annotation_ids
        self.assert_nothing_in_progress()


# ====================================================================================================================
# annotation.main() in this process, killed at any step (criteria 1 to 5)
# ====================================================================================================================


class _WorkerGone(BaseException):
    """Raised by the stand-in pipeline when only its worker process dies."""


class _InlineQueue:
    deliver: Callable[[Event[Any]], None]

    def put(self, item: Event[Any]) -> None:
        self.deliver(item)

    def job_complete(self, job_id: int) -> None:
        self.deliver(JobCompleteEvent(job_id=job_id))


class _InlineShutdown:
    """Stops the service once nothing is left to do: Redis holds no message and no job runs."""

    def __init__(self, service: "InlineService", fuse: Fuse) -> None:
        self._service = service
        self._fuse = fuse
        self._deadline = time.monotonic() + 15
        self._no_message_since: float | None = None

    def is_set(self) -> bool:
        now = time.monotonic()
        if self._fuse.blown or now > self._deadline:
            return True
        if stored_messages(self._service.redis.client):
            self._no_message_since = None
            return False
        if self._no_message_since is None:
            self._no_message_since = now
        return not self._service.has_running_job() or now - self._no_message_since > 1


class _InlineManager:
    """``MultiprocessingManager`` without processes: the poller calls the worker, and a kill hits both at once."""

    def __init__(self, service: "InlineService", fuse: Fuse) -> None:
        self._service = service
        self._shutdown_event = _InlineShutdown(service, fuse)
        self._submitted: list[Callable[[], Any]] = []

    def __enter__(self) -> "_InlineManager":
        return self

    def __exit__(self, *_exc: object) -> None:
        return None

    def create_queue(self, maxsize: int = 0) -> _InlineQueue:
        return _InlineQueue()

    def submit(self, target: Callable[..., Any], *args: Any, **kwargs: Any) -> None:
        self._submitted.append(lambda: target(self._shutdown_event, *args, **kwargs))

    def shutdown(self, grace_period: float = 0) -> None:
        self._service.stopped.set()

    def imap(
        self, func: Callable[..., Any], source: _InlineQueue, *, on_job_complete: Callable[..., Any], **_kwargs: Any
    ) -> Iterator[Any]:
        results: list[Any] = []

        def call(function: Callable[..., Any], item: Event[Any]) -> Any:
            result = function(item)
            return run_sync(result) if inspect.iscoroutine(result) else result

        def deliver(item: Event[Any]) -> None:
            if isinstance(item, JobCompleteEvent):
                call(on_job_complete, item)
            else:
                results.append(call(func, item))

        source.deliver = deliver
        try:
            for run in self._submitted:
                run()
        except _WorkerGone:
            if not self._service.stopped.is_set():
                raise WorkerDiedError("Worker process exited") from None
        yield from results


class InlineService(World):
    """Runs ``annotation.main()`` in this process on stand-ins. A run ends when no work is left, or with a kill."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, root: Path) -> None:
        root.mkdir(exist_ok=True)
        super().__init__(FakeRedis(), StandInDatabase(root / "database.sqlite").create(), root)
        self._monkeypatch = monkeypatch
        self.annotated: list[list[str]] = []
        """The document IDs of every batch that the pipeline was called with, over all runs."""
        self.on_annotate: Callable[[list[str], Fuse], None] = lambda _doc_ids, _fuse: None
        self.stopped = threading.Event()
        """Set when the service stops its children."""
        # A thread that outlives a killed run must not reach anything.
        dead = Fuse()
        dead.blown = True
        patch_redis_pools(monkeypatch.setattr, self.redis.sync_pool(dead), self.redis.async_pool_factory(dead))

    def has_running_job(self) -> bool:
        with contextlib.suppress(Exception):
            return any(not self.database.job(job_id).status.is_completed() for job_id in (1, 2))
        return False

    def run(self, fuse: Fuse | None = None, *, exit_code: int = 0) -> Fuse:
        fuse = fuse if fuse is not None else Fuse()
        self.stopped.clear()
        exited_with: Any = 0

        def pipeline(batch: list[File], **_kwargs: Any) -> Iterator[list[Document]]:
            fuse.check()
            doc_ids = [str(file.doc_id) for file in batch]
            self.annotated.append(doc_ids)
            self.on_annotate(doc_ids, fuse)
            yield [annotated_document(doc_id) for doc_id in doc_ids]

        with self._monkeypatch.context() as patch:
            patch_redis_pools(patch.setattr, self.redis.sync_pool(fuse), self.redis.async_pool_factory(fuse))
            patch_file_effects(patch.setattr, fuse)
            install_service_stand_ins(patch.setattr, StandInDatabase(self.database.path, fuse), self.kb_log)
            patch.setattr(annotation_app, "pipeline", pipeline)
            patch.setattr(annotation_app, "MultiprocessingManager", lambda **_kwargs: _InlineManager(self, fuse))
            patch.setattr(config, "root_dir", self.root)
            patch.setattr(config, "topic_model_finalize_timeout", 0.0)
            patch.setattr(sys, "argv", ["annotation", "--num-workers", "1", "--batch-size", "2"])
            try:
                annotation_app.main()
            except Killed:
                assert fuse.blown
            except WorkerDiedError:
                expire_locks(self.redis.client)
                raise
            except SystemExit as exit_:
                exited_with = exit_.code or 0
        assert exited_with == exit_code
        if fuse.blown:
            expire_locks(self.redis.client)
        return fuse


@pytest.fixture
def service(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, restore_signal_handlers: None) -> InlineService:
    return InlineService(monkeypatch, tmp_path)


def _start_annotation(service: InlineService) -> None:
    """``stored`` exists before the job, so the job must count exactly that document as failed."""
    service.database.add_documents([annotated_document("stored", source="old")])
    service.database.add_job(1, total=4)
    enqueue_job(service.redis.client, 1, files("a", "b", "c", "stored"))


def _start_reannotation(service: InlineService) -> None:
    service.database.add_documents([annotated_document(doc_id, source="old") for doc_id in "abc"])
    service.database.add_job(1, total=4, type_=JobType.Reannotation)
    enqueue_job(service.redis.client, 1, files("a", "b", "c", "unknown"))


def _start_annotation_with_a_failing_batch(service: InlineService) -> None:
    def fail(doc_ids: list[str], _fuse: Fuse) -> None:
        if "c" in doc_ids:
            raise RuntimeError("the model failed")

    service.on_annotate = fail
    service.database.add_job(1, total=4)
    enqueue_job(service.redis.client, 1, files("a", "b", "c", "d"))


@pytest.mark.usefixtures("restore_signal_handlers")
@pytest.mark.parametrize(
    ("start_job", "saved", "failed"),
    [
        pytest.param(_start_annotation, ["a", "b", "c"], 1, id="annotation"),
        pytest.param(_start_reannotation, ["a", "b", "c"], 1, id="reannotation"),
        pytest.param(_start_annotation_with_a_failing_batch, ["a", "b"], 2, id="failing-batch"),
    ],
)
def test_a_job_ends_the_same_wherever_the_service_was_killed(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    start_job: Callable[[InlineService], None],
    saved: list[str],
    failed: int,
):
    """Kills the service before each of its lasting effects in turn, twice each time, then lets it finish."""
    for limit in itertools.count():
        service = InlineService(monkeypatch, tmp_path / str(limit))
        start_job(service)
        fuse = Fuse(limit)
        try:
            for run_fuse in (fuse, Fuse(limit), Fuse()):
                stored_before = {doc_id for doc_id in service.database.document_ids() if doc_id in saved}
                runs_before = len(service.annotated)
                is_reannotation = service.database.job(1).type_ == JobType.Reannotation
                service.run(run_fuse)

                if not is_reannotation:
                    stored = [doc_id for doc_id in service.database.document_ids() if doc_id in saved]
                    assert service.database.job(1).completed == len(stored), "saved but not counted, or the reverse"
                    repeated = {doc_id for batch in service.annotated[runs_before:] for doc_id in batch}
                    assert not stored_before & repeated, "a saved document was annotated again"
                if not run_fuse.blown:
                    break
            service.assert_completed(1, saved, failed=failed)
        except AssertionError as error:
            error.add_note(f"The service was killed before effect {limit + 1}, after {fuse.effects[-4:]}")
            raise
        if not fuse.blown:
            return


@pytest.mark.parametrize("status", [JobStatus.Cancelled, JobStatus.Failed, JobStatus.Completed, None])
def test_the_unfinished_batch_of_a_job_that_ended_is_dropped(service: InlineService, status: JobStatus | None):
    """``None`` is a deleted job."""
    service.database.add_job(1, total=4)
    enqueue_job(service.redis.client, 1, files("a", "b", "c", "d"))
    service.on_annotate = lambda doc_ids, fuse: fuse.blow() if "c" in doc_ids else None
    assert service.run().blown
    if status is None:
        service.database.delete_job(1)
    else:
        service.database.set_job_status(1, status)

    service.run()

    assert service.annotated == [["a", "b"], ["c", "d"]], "the batch was annotated again"
    assert service.database.document_ids() == ["a", "b"]
    if status is not None:
        job = service.database.job(1)
        assert (job.status, job.completed, job.failed) == (status, 2, 0)
    service.assert_nothing_in_progress()


def test_a_batch_without_a_valid_file_does_not_stay_in_progress(service: InlineService):
    service.database.add_job(1, total=4)
    invalid = [JobMessage(job_id=1, content={"no": "file"}).model_dump_json()] * 2
    service.redis.client.rpush(QUEUE, *invalid)
    enqueue_job(service.redis.client, 1, files("a", "b"))

    service.run()

    service.assert_completed(1, ["a", "b"])


# ====================================================================================================================
# A batch that takes the service down does not do so forever
# ====================================================================================================================


def _worker_dies(_fuse: Fuse) -> None:
    raise _WorkerGone


@pytest.mark.parametrize("die", [pytest.param(Fuse.blow, id="service"), pytest.param(_worker_dies, id="worker")])
def test_a_batch_that_crashed_the_service_three_times_is_failed(service: InlineService, die: Callable[[Fuse], None]):
    service.on_annotate = lambda doc_ids, fuse: die(fuse) if "a" in doc_ids else None
    service.database.add_job(1, total=4)
    enqueue_job(service.redis.client, 1, files("a", "b", "c", "d"))

    for _crash in range(3):
        with contextlib.suppress(WorkerDiedError):
            service.run()
        assert service.database.job(1).failed == 0
    service.run()

    assert service.annotated.count(["a", "b"]) == 3
    service.assert_completed(1, ["c", "d"], failed=2)


def test_a_saved_batch_is_not_failed_after_more_than_three_crashes(service: InlineService):
    """The service dies each time it writes the analytics files of a batch whose documents are already counted."""
    service.database.add_job(1, total=2)
    enqueue_job(service.redis.client, 1, files("a", "b"))
    for _crash in range(4):
        fuse = Fuse()
        fuse.kill_before = lambda effect: effect.startswith("file:") and effect.endswith(".parquet")
        assert service.run(fuse).blown
    service.run()

    job = service.database.job(1)
    assert (job.status, job.completed, job.failed) == (JobStatus.Completed, 2, 0)
    assert service.annotated == [["a", "b"]]
    assert sent_topic_ids(service.redis.client) == ["a", "b"]
    service.assert_nothing_in_progress()


# ====================================================================================================================
# One active service, and the locks it uses (criterion 7)
# ====================================================================================================================


def test_a_second_service_takes_nothing_until_the_first_released_the_lock(service: InlineService):
    keys: list[bytes] = []
    service.on_annotate = lambda _doc_ids, _fuse: keys.extend(lock_keys(service.redis.client))
    service.database.add_job(1, total=1)
    enqueue_job(service.redis.client, 1, files("a"))
    service.run()
    assert len(keys) == 1, "a running service must hold a lock that expires within 30 seconds"
    assert not service.redis.client.exists(keys[0]), "the lock was not released"

    service.redis.client.set(keys[0], "another service", px=30_000)
    service.database.add_job(2, total=1)
    enqueue_job(service.redis.client, 2, files("b"))
    queued = service.redis.client.lrange(QUEUE, 0, -1)
    fuse = Fuse()
    seen: list[Any] = []

    def release_after_three_tries() -> None:
        deadline = time.monotonic() + 10
        while len(fuse.effects) < 3 and time.monotonic() < deadline:
            time.sleep(0.02)
        seen.extend([service.redis.client.lrange(QUEUE, 0, -1), list(service.annotated)])
        service.redis.client.delete(keys[0])

    other_service = threading.Thread(target=release_after_three_tries, daemon=True)
    other_service.start()
    service.run(fuse)
    other_service.join(timeout=15)

    assert seen == [queued, [["a"]]], "the second service took work while the first one held the lock"
    assert service.annotated == [["a"], ["b"]]
    assert service.database.job(2).status == JobStatus.Completed


def _lock_key(service: InlineService) -> bytes:
    (key,) = lock_keys(service.redis.client)
    return key


def test_a_service_stops_when_another_one_took_its_lock(service: InlineService, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(annotation_control, "_EXTEND_INTERVAL", 0.05)
    client = service.redis.client
    keys: list[bytes] = []

    def lose_the_lock(_doc_ids: list[str], _fuse: Fuse) -> None:
        keys.append(_lock_key(service))
        client.set(keys[0], "another service")
        if service.stopped.wait(timeout=20):
            raise _WorkerGone

    service.on_annotate = lose_the_lock
    service.database.add_job(1, total=2)
    enqueue_job(client, 1, files("a", "b"))
    service.run(exit_code=1)

    assert service.stopped.is_set()
    assert client.get(keys[0]) == b"another service"
    job = service.database.job(1)
    assert (job.status, job.completed, job.failed) == (JobStatus.Running, 0, 0)

    client.delete(keys[0])
    service.on_annotate = lambda _doc_ids, _fuse: None
    service.run()
    service.assert_completed(1, ["a", "b"])


def test_a_service_takes_a_lock_that_redis_lost_again(service: InlineService, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(annotation_control, "_EXTEND_INTERVAL", 0.05)
    client = service.redis.client
    was_retaken: list[bool] = []

    def lose_the_key(_doc_ids: list[str], _fuse: Fuse) -> None:
        key = _lock_key(service)
        client.delete(key)
        _wait_for(lambda: bool(client.exists(key)), 20, lambda: "the lock was not taken again")
        was_retaken.append(True)

    service.on_annotate = lose_the_key
    service.database.add_job(1, total=2)
    enqueue_job(client, 1, files("a", "b"))
    service.run()

    assert was_retaken == [True]
    service.assert_completed(1, ["a", "b"])


class _StubbornChild:
    """A child process that only ``SIGKILL`` ends."""

    def __init__(self) -> None:
        self.killed = threading.Event()

    def is_alive(self) -> bool:
        return not self.killed.is_set()

    def join(self, timeout: float | None = None) -> None:
        self.killed.wait(timeout)

    def terminate(self) -> None:
        return None

    def kill(self) -> None:
        self.killed.set()


def test_the_children_are_gone_before_the_lock_of_an_unreachable_redis_expires(
    fake_redis: FakeRedis, monkeypatch: pytest.MonkeyPatch
):
    """Also in the slowest case: a child ignores ``SIGTERM``, and aborting the barrier hangs on a dead worker."""
    # Only the time before the service gives up on the lock is shortened, not the time it leaves for the shutdown.
    monkeypatch.setattr(annotation_control, "LOCK_TIMEOUT", 7.0)
    child, end_of_test = _StubbornChild(), threading.Event()
    manager = MultiprocessingManager(workers=1)
    monkeypatch.setattr(manager, "processes", [child])
    monkeypatch.setattr(manager, "_barrier", SimpleNamespace(abort=end_of_test.wait))
    lock = annotation_control.ServiceLock(RedisClient(retry=False), "service-lock")
    lock.acquire()
    try:
        fake_redis.server.connected = False
        with annotation_control.stop_children_when_needed(manager, annotation_control.StopSignal(), lock):
            assert child.killed.wait(timeout=30), "the child was not stopped"
        fake_redis.server.connected = True
        assert fake_redis.client.exists("service-lock"), "another service could start before the child was gone"
    finally:
        fake_redis.server.connected = True
        end_of_test.set()
        lock.release()


def test_a_new_service_releases_only_the_locks_that_a_killed_service_left_behind(service: InlineService):
    client = service.redis.client
    names = (ANALYTICS_LOCK_KEY, KB_LOCK_KEY)
    service.database.add_job(1, total=1)
    enqueue_job(client, 1, files("a"))
    fuse = Fuse()
    fuse.kill_before = lambda _effect: bool(client.exists(ANALYTICS_LOCK_KEY))
    assert service.run(fuse).blown
    token_of_a_killed_service = client.get(ANALYTICS_LOCK_KEY)
    assert token_of_a_killed_service

    # From here on there is no work, so nothing else takes or releases these locks.
    client.flushall()
    service.database.set_job_status(1, JobStatus.Completed)
    for token, is_kept in ((token_of_a_killed_service, False), (b"a rebuild of the API", True)):
        for name in names:
            client.set(name, token)
        service.run()
        assert [client.get(name) for name in names] == [token if is_kept else None] * 2


# ====================================================================================================================
# Real processes and signals (criteria 1, 2, 5, 6, 7)
# ====================================================================================================================


def _is_running(pid: int) -> bool:
    state = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True, check=False)
    return state.stdout.strip() not in ("", "Z", "Z+")


class ServiceProcess:
    """``annotation_service_standin.py`` in its own process group, which ``kill`` removes whatever happened."""

    def __init__(self, directory: Path, redis_port: int) -> None:
        self._directory = directory
        self._log = (directory / "output").open("a+", encoding="utf-8")
        environment = {name: value for name, value in os.environ.items() if name != "DATABASE_URL"}
        script = Path(__file__).with_name("annotation_service_standin.py")
        self.process = subprocess.Popen(
            [sys.executable, str(script), "--num-workers", "2", "--batch-size", "2"],
            env=environment
            | {
                "ROOT_DIR": str(directory),
                "REDIS_HOST": "redis.invalid",
                "TOPIC_MODEL_FINALIZE_TIMEOUT": "0.01",
                "STAND_IN_DIR": str(directory),
                "STAND_IN_REDIS_PORT": str(redis_port),
            },
            stdout=self._log,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )

    def pids(self) -> list[int]:
        path = self._directory / "pids"
        return [int(pid) for pid in path.read_text(encoding="utf-8").split()] if path.exists() else []

    def output(self) -> str:
        return (self._directory / "output").read_text(encoding="utf-8")[-4000:]

    def wait_for(self, condition: Callable[[], bool], what: str, timeout: float = 90) -> None:
        def is_over() -> bool:
            assert self.process.poll() is None, f"the service exited while waiting for {what}:\n{self.output()}"
            return condition()

        _wait_for(is_over, timeout, lambda: f"timed out waiting for {what}:\n{self.output()}")

    def stop(self, stop_signal: signal.Signals) -> int:
        """Send the signal to the main process only and return its exit code."""
        self.process.send_signal(stop_signal)
        try:
            return self.process.wait(timeout=30)
        except subprocess.TimeoutExpired:
            pytest.fail(f"the service did not exit within 30 seconds:\n{self.output()}")

    def assert_no_process_left(self, timeout: float) -> None:
        _wait_for(
            lambda: not any(_is_running(pid) for pid in self.pids()),
            timeout,
            lambda: f"child processes are still running:\n{self.output()}",
        )

    def kill(self) -> None:
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.killpg(self.process.pid, signal.SIGKILL)
        self.process.wait(timeout=10)
        self._log.close()


class RealWorld(World):
    """The world of real service processes, with the fake Redis behind a TCP port."""

    def __init__(self, root: Path) -> None:
        self.server = TcpFakeServer(("127.0.0.1", 0), server_type="redis")
        self.server.daemon_threads = True
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        super().__init__(FakeRedis(self.server.fake_server), StandInDatabase(root / "database.sqlite").create(), root)
        self._processes: list[ServiceProcess] = []

    def start(self) -> ServiceProcess:
        (self.root / "pids").unlink(missing_ok=True)
        self._processes.append(ServiceProcess(self.root, self.server.server_address[1]))
        return self._processes[-1]

    def hold(self, *doc_ids: str) -> None:
        (self.root / "hold").write_text(" ".join(doc_ids), encoding="utf-8")

    def release(self) -> None:
        (self.root / "hold").unlink()

    def batches(self, step: str) -> Counter[str]:
        """How often each batch, as its space-separated document IDs, did ``step`` (``begin`` or ``end``)."""
        path = self.root / "batches"
        lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
        return Counter(line.removeprefix(f"{step} ") for line in lines if line.startswith(f"{step} "))

    def close(self) -> None:
        for process in self._processes:
            process.kill()
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture
def world(tmp_path: Path) -> Iterator[RealWorld]:
    world = RealWorld(tmp_path)
    try:
        yield world
    finally:
        world.close()


@pytest.mark.parametrize(
    ("stop_signal", "exit_code", "job_type"),
    [
        pytest.param(signal.SIGTERM, 0, JobType.Annotation, id="SIGTERM"),
        pytest.param(signal.SIGKILL, -signal.SIGKILL, JobType.Annotation, id="SIGKILL"),
        pytest.param(signal.SIGKILL, -signal.SIGKILL, JobType.Reannotation, id="SIGKILL-reannotation"),
    ],
)
def test_a_job_continues_after_the_service_was_stopped_during_its_batches(
    world: RealWorld, stop_signal: signal.Signals, exit_code: int, job_type: JobType
):
    """Both workers are in the middle of a batch, one batch is done and the completion marker has been taken."""
    doc_ids = ["a", "b", "c", "d", "e", "f"]
    if job_type == JobType.Reannotation:
        world.database.add_documents([annotated_document(doc_id, source="old") for doc_id in doc_ids])
    world.database.add_job(1, total=6, type_=job_type)
    enqueue_job(world.redis.client, 1, files(*doc_ids))
    world.hold("c", "e")
    first = world.start()
    first.wait_for(lambda: set(world.batches("begin")) == {"a b", "c d", "e f"}, "all batches to begin")
    first.wait_for(lambda: world.database.job(1).completed == 2, "the first batch to be saved")
    first.wait_for(lambda: not world.redis.client.exists(QUEUE), "the completion marker to be taken")

    assert first.stop(stop_signal) == exit_code, first.output()
    first.assert_no_process_left(timeout=2 if stop_signal == signal.SIGTERM else 15)
    job = world.database.job(1)
    assert (job.status, job.completed, job.failed) == (JobStatus.Running, 2, 0)
    if stop_signal == signal.SIGTERM:
        assert lock_keys(world.redis.client) == [], "the lock was not released"
    else:
        expire_locks(world.redis.client)

    world.release()
    second = world.start()
    second.wait_for(lambda: world.database.job(1).status == JobStatus.Completed, "the job to be completed")
    second.wait_for(lambda: stored_messages(world.redis.client) == 0, "the completion marker to be removed")
    assert second.stop(signal.SIGTERM) == 0, second.output()
    second.assert_no_process_left(timeout=2)

    world.assert_completed(1, doc_ids)
    assert world.batches("begin") == {"a b": 1, "c d": 2, "e f": 2}, "a batch was annotated twice after the restart"
    assert world.batches("end") == {"a b": 1, "c d": 1, "e f": 1}


def test_a_running_service_keeps_its_lock_and_a_waiting_one_stops_on_sigterm(world: RealWorld):
    world.database.add_job(1, total=1)
    enqueue_job(world.redis.client, 1, files("a"))
    world.hold("a")
    client = world.redis.client
    first = world.start()
    first.wait_for(lambda: world.batches("begin") == {"a": 1}, "the batch to begin")
    keys = lock_keys(client)
    assert len(keys) == 1, "a running service must hold a lock that expires within 30 seconds"
    client.pexpire(keys[0], 25_000)
    first.wait_for(lambda: client.pttl(keys[0]) > 25_000, "the lock to be extended", timeout=24)

    # A normal stop is not a crash of the batch that was running.
    assert first.stop(signal.SIGTERM) == 0, first.output()
    with pytest.MonkeyPatch.context() as patch:
        patch_redis_pools(patch.setattr, world.redis.sync_pool(Fuse()), world.redis.async_pool_factory(Fuse()))
        queue = job_queue.AnnotationQueue(RedisClient(), QUEUE)
    (batch,) = [batch for batch in queue.recover() if batch.messages]
    assert queue.start(batch.batch_id) == 1, "the stop was counted as a crash"

    client.set(keys[0], "another service")
    _wait_for(lambda: not world.server.clients, 10, lambda: "the first service is still connected")
    waiting = world.start()
    waiting.wait_for(lambda: bool(world.server.clients), "the second service to ask for the lock")
    assert waiting.stop(signal.SIGTERM) == 0, waiting.output()
    waiting.assert_no_process_left(timeout=2)
    assert world.batches("begin") == {"a": 1}
    assert client.get(keys[0]) == b"another service"
