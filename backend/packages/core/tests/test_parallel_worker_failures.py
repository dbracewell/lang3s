"""Story 035: a failing item or a dead worker never hangs the thread or process runners.

Every test that could hang on a runner bug consumes ``imap`` in a daemon thread and joins it with a short
timeout, then always calls ``manager.shutdown()``. ``FailedEvent`` and ``WorkerDiedError`` are looked up per test
through ``_parallel_attr`` so a missing name fails only the tests that need it, with a clear message.
"""

import contextlib
import functools
import inspect
import logging
import multiprocessing as mp
import os
import pickle
import signal
import subprocess
import sys
import threading
import time
import traceback
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest

import lang3s.core.parallel as parallel
import lang3s.core.parallel.core as parallel_core
from lang3s.core.parallel.core import Event, JobCompleteEvent, StopEvent
from lang3s.core.parallel.process import MultiprocessingManager
from lang3s.core.parallel.thread import BasicQueueSource, ThreadingManager

JOIN_TIMEOUT = 10.0


def _parallel_attr(name: str) -> Any:
    """Return ``name`` from ``lang3s.core.parallel.core``, checking it is also exported from the package."""
    value = getattr(parallel_core, name, None)
    if value is None:
        pytest.fail(f"lang3s.core.parallel.core.{name} is not implemented")
    assert getattr(parallel, name, None) is value, f"{name} is not exported from lang3s.core.parallel"
    return value


# Module-level, picklable helpers (the process runner uses the spawn context on macOS).


def fail_on_two(event: Event) -> Event:
    if event.payload == 2:
        raise ValueError("boom 2")
    return Event(payload=event.payload * 10)


def fail_on_two_slowly(event: Event) -> Event:
    # Give the other worker a chance to pick up items so both workers take part.
    time.sleep(0.05)
    return fail_on_two(event)


def record_job_complete(path: str, event: JobCompleteEvent) -> None:
    with open(path, "a", encoding="utf-8") as handle:
        handle.write(f"{event.job_id}\n")


def identity(event: Event) -> Event:
    return event


def sleep_then_echo(event: Event) -> Event:
    time.sleep(0.1)
    return event


def sleep_long_then_echo(event: Event) -> Event:
    time.sleep(2.5)
    return Event(payload=event.payload * 10)


def record_pid_then_sleep(path: str, event: Event) -> Event:
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(str(os.getpid()))
    time.sleep(60)
    return event


def _wait_for(predicate: Callable[[], bool], timeout: float, message: str) -> None:
    """Poll ``predicate`` until it is true, failing the test after ``timeout`` seconds."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.02)
    pytest.fail(message)


def _barrier_waiting(manager: ThreadingManager | MultiprocessingManager, count: int) -> bool:
    barrier = manager._barrier
    return barrier is not None and barrier.n_waiting == count


def _all_workers_alive(manager: MultiprocessingManager, count: int) -> bool:
    return len(manager.processes) == count and all(p.pid is not None and p.is_alive() for p in manager.processes)


def _make_manager(kind: str, workers: int) -> ThreadingManager | MultiprocessingManager:
    if kind == "thread":
        return ThreadingManager(workers=workers)
    return MultiprocessingManager(workers=workers)


class _Consumer:
    """Consume a generator in a daemon thread so a hung runner cannot hang the test."""

    def __init__(self, make_gen: Callable[[], Iterator[Any]]) -> None:
        self.results: list[Any] = []
        self.error: BaseException | None = None
        self._make_gen = make_gen
        self.thread = threading.Thread(target=self._run, daemon=True)

    def _run(self) -> None:
        try:
            for item in self._make_gen():
                self.results.append(item)
        except BaseException as exc:  # noqa: BLE001 - re-raised in the test thread
            self.error = exc

    def start(self) -> "_Consumer":
        self.thread.start()
        return self

    def join(self, timeout: float = JOIN_TIMEOUT) -> bool:
        self.thread.join(timeout=timeout)
        return not self.thread.is_alive()

    def finish(self, timeout: float = JOIN_TIMEOUT) -> list[Any]:
        finished = self.join(timeout)
        if self.error is not None:
            raise self.error
        assert finished, f"imap did not finish within {timeout}s (a worker is hung)"
        return self.results


def _split_results(results: list[Any]) -> tuple[list[Any], list[Any]]:
    failed_cls = _parallel_attr("FailedEvent")
    failed = [r for r in results if isinstance(r, failed_cls)]
    ok = [r for r in results if not isinstance(r, failed_cls)]
    return ok, failed


def _assert_failed_event_for_two(failed: list[Any]) -> None:
    assert len(failed) == 1, f"expected exactly one FailedEvent, got {failed!r}"
    event = failed[0]
    assert event.payload is None
    assert event.is_terminated is False
    assert isinstance(event.item, Event)
    assert event.item.payload == 2
    assert "ValueError" in event.error
    assert "boom 2" in event.error


def _record_text(record: logging.LogRecord) -> str:
    parts = [record.getMessage()]
    if record.exc_text:
        parts.append(record.exc_text)
    if record.exc_info:
        parts.append("".join(traceback.format_exception(*record.exc_info)))
    return "\n".join(parts)


def _traceback_records_mentioning(caplog: pytest.LogCaptureFixture, text: str) -> list[logging.LogRecord]:
    return [
        r
        for r in caplog.records
        if r.name.startswith("lang3s")
        and r.levelno >= logging.ERROR
        and (r.exc_info is not None or r.exc_text)
        and text in _record_text(r)
        and "Traceback" in _record_text(r)
    ]


# AC1: a failing item is logged with its traceback, reported to the caller, and later items still run.


def test_failed_event_is_frozen():
    from pydantic import ValidationError

    failed_cls = _parallel_attr("FailedEvent")
    event = failed_cls(item=Event(payload=2), error="ValueError: boom 2")
    with pytest.raises(ValidationError):
        event.error = "changed"


def test_failed_event_shape_and_pickles():
    failed_cls = _parallel_attr("FailedEvent")
    event = failed_cls(item=Event(payload=2), error="ValueError: boom 2")
    assert isinstance(event, Event)
    assert event.payload is None
    assert event.is_terminated is False
    restored = pickle.loads(pickle.dumps(event))
    assert isinstance(restored, failed_cls)
    assert restored.item.payload == 2
    assert restored.error == "ValueError: boom 2"


@pytest.mark.parametrize("kind", ["thread", "process"])
def test_failing_item_is_reported_and_later_items_still_run(kind):
    manager = _make_manager(kind, workers=1)
    try:
        source = manager.create_queue()
        for value in (1, 2, 3):
            source.put(Event(payload=value))
        source.stop()
        results = _Consumer(lambda: manager.imap(fail_on_two, source)).start().finish()
        ok, failed = _split_results(results)
        assert sorted(r.payload for r in ok) == [10, 30]
        _assert_failed_event_for_two(failed)
    finally:
        manager.shutdown()


def test_thread_runner_logs_failure_with_traceback(caplog):
    caplog.set_level(logging.DEBUG, logger="lang3s")
    manager = ThreadingManager(workers=1)
    try:
        source = manager.create_queue()
        for value in (1, 2, 3):
            source.put(Event(payload=value))
        source.stop()
        results = _Consumer(lambda: manager.imap(fail_on_two, source)).start().finish()
    finally:
        manager.shutdown()
    assert _traceback_records_mentioning(caplog, "boom 2"), "map_func failure was not logged with a traceback"
    assert sorted(r.payload for r in results if r.payload is not None) == [10, 30]


def test_process_worker_loop_logs_reports_and_continues(caplog):
    # Log records from spawned children never reach caplog, so the process worker loop is driven in-process
    # with in-memory queues, a threading barrier, and a threading event (the loop only uses their shared API).
    caplog.set_level(logging.DEBUG, logger="lang3s")
    in_q: BasicQueueSource = BasicQueueSource(workers=1)
    out_q: BasicQueueSource = BasicQueueSource(workers=1)
    for value in (1, 2, 3):
        in_q.put(Event(payload=value))
    in_q.stop()

    runner = threading.Thread(
        target=MultiprocessingManager._worker_loop,
        args=(threading.Event(), in_q, out_q, fail_on_two, threading.Barrier(1)),
        daemon=True,
    )
    runner.start()
    runner.join(timeout=JOIN_TIMEOUT)
    assert not runner.is_alive(), "process worker loop did not return"

    outputs = []
    while not out_q.empty():
        outputs.append(out_q.get(timeout=1))
    assert isinstance(outputs[-1], StopEvent)
    assert sum(isinstance(o, StopEvent) for o in outputs) == 1
    ok, failed = _split_results([o for o in outputs if not isinstance(o, StopEvent)])
    assert [r.payload for r in ok] == [10, 30]
    _assert_failed_event_for_two(failed)
    assert _traceback_records_mentioning(caplog, "boom 2"), "map_func failure was not logged with a traceback"


# AC2: after one item fails, job_complete still runs on_job_complete once and no worker blocks in the barrier.


@pytest.mark.parametrize("kind", ["thread", "process"])
def test_job_complete_runs_once_after_a_failed_item(kind, tmp_path):
    record_path = tmp_path / "job_complete.log"
    on_job_complete = functools.partial(record_job_complete, str(record_path))
    manager = _make_manager(kind, workers=2)
    try:
        source = manager.create_queue()
        for value in (1, 2):
            source.put(Event(payload=value))
        source.job_complete(7)
        for value in (3, 4):
            source.put(Event(payload=value))
        source.stop()
        consumer = _Consumer(lambda: manager.imap(fail_on_two_slowly, source, on_job_complete=on_job_complete)).start()
        results = consumer.finish()
        ok, failed = _split_results(results)
        assert sorted(r.payload for r in ok) == [10, 30, 40]
        _assert_failed_event_for_two(failed)
        assert record_path.read_text(encoding="utf-8").splitlines() == ["7"]
    finally:
        manager.shutdown()


# AC3: the barrier wait has a timeout, and shutdown() aborts the barrier.


# The process manager waits longer (3000s) because LLM topic naming can take more than 300 seconds.
@pytest.mark.parametrize(("kind", "expected_default"), [("thread", 300.0), ("process", 3000.0)])
def test_imap_barrier_timeout_default_per_manager(kind, expected_default):
    manager = _make_manager(kind, workers=1)
    try:
        parameter = inspect.signature(manager.imap).parameters.get("barrier_timeout")
        assert parameter is not None, "imap has no barrier_timeout parameter"
        assert parameter.kind in (inspect.Parameter.KEYWORD_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD)
        assert parameter.default == expected_default
    finally:
        manager.shutdown()


@pytest.mark.parametrize("kind", ["thread", "process"])
def test_barrier_timeout_releases_a_worker_waiting_alone(kind, caplog):
    caplog.set_level(logging.DEBUG, logger="lang3s")
    manager = _make_manager(kind, workers=2)
    try:
        source = manager.create_queue()
        # Only one JobCompleteEvent, so only one of the two workers ever reaches the barrier.
        source.put(JobCompleteEvent(job_id=1))
        source.put(Event(payload=5))
        source.stop()
        started = time.monotonic()
        results = _Consumer(lambda: manager.imap(identity, source, barrier_timeout=0.5)).start().finish()
        assert time.monotonic() - started < JOIN_TIMEOUT
        assert [r.payload for r in results] == [5]
    finally:
        manager.shutdown()
    if kind == "thread":
        errors = [r for r in caplog.records if r.name.startswith("lang3s") and r.levelno >= logging.ERROR]
        assert errors, "the worker released by the barrier timeout did not log an error"


def test_thread_shutdown_aborts_barrier_while_a_worker_waits():
    manager = ThreadingManager(workers=2)
    consumer = None
    try:
        source = manager.create_queue()
        source.put(JobCompleteEvent(job_id=1))
        consumer = _Consumer(lambda: manager.imap(identity, source, barrier_timeout=60.0)).start()

        _wait_for(
            lambda: _barrier_waiting(manager, 1) or not consumer.thread.is_alive(),
            5.0,
            "no worker entered the job-complete barrier",
        )
        if consumer.error is not None:
            raise consumer.error
        assert consumer.thread.is_alive(), f"imap ended before shutdown(): {consumer.error!r}"

        started = time.monotonic()
        manager.shutdown()
        assert consumer.join(timeout=5.0), "imap did not return after shutdown()"
        assert time.monotonic() - started < 5.0
        assert consumer.error is None
        alive = [t.name for t in manager._threads if t.is_alive()]
        assert not alive, f"worker threads still alive after shutdown(): {alive}"
    finally:
        manager.shutdown()


def test_base_sync_manager_imap_has_keyword_only_barrier_timeout():
    parameter = inspect.signature(parallel_core.BaseSyncManager.imap).parameters.get("barrier_timeout")
    assert parameter is not None, "BaseSyncManager.imap has no barrier_timeout parameter"
    assert parameter.kind is inspect.Parameter.KEYWORD_ONLY
    assert parameter.default == 300.0


def test_process_shutdown_aborts_barrier_while_a_worker_waits():
    manager = MultiprocessingManager(workers=2)
    consumer = None
    try:
        source = manager.create_queue()
        # Only one JobCompleteEvent, so only one of the two workers reaches the barrier.
        source.put(JobCompleteEvent(job_id=1))
        consumer = _Consumer(lambda: manager.imap(identity, source, barrier_timeout=60.0)).start()

        _wait_for(
            lambda: _barrier_waiting(manager, 1) or not consumer.thread.is_alive(),
            JOIN_TIMEOUT,
            "no worker process entered the job-complete barrier",
        )
        if consumer.error is not None:
            raise consumer.error
        assert consumer.thread.is_alive(), "imap ended before shutdown()"

        started = time.monotonic()
        manager.shutdown()
        assert consumer.join(timeout=8.0), "imap did not return after shutdown()"
        assert time.monotonic() - started < 8.0
        assert consumer.error is None, f"imap raised after shutdown(): {consumer.error!r}"
        alive = [p.name for p in manager.processes if p.is_alive()]
        assert not alive, f"worker processes still alive after shutdown(): {alive}"
    finally:
        manager.shutdown()


def test_process_shutdown_while_imap_is_idle_returns_cleanly():
    manager = MultiprocessingManager(workers=2)
    consumer = None
    try:
        source = manager.create_queue()
        consumer = _Consumer(lambda: manager.imap(identity, source)).start()
        _wait_for(lambda: _all_workers_alive(manager, 2), JOIN_TIMEOUT, "worker processes did not start")
        time.sleep(0.2)
        assert consumer.thread.is_alive(), f"imap ended before shutdown(): {consumer.error!r}"

        started = time.monotonic()
        manager.shutdown()
        assert consumer.join(timeout=8.0), "imap did not return after shutdown()"
        assert time.monotonic() - started < 8.0
        assert consumer.error is None, f"imap raised after shutdown(): {consumer.error!r}"
        alive = [p.name for p in manager.processes if p.is_alive()]
        assert not alive, f"worker processes still alive after shutdown(): {alive}"
    finally:
        manager.shutdown()


# AC4: the process imap raises an error naming the worker when a worker dies without its StopEvent.


@pytest.mark.skipif(sys.platform == "win32", reason="SIGKILL is not available on Windows")
def test_process_imap_raises_when_a_worker_is_killed():
    worker_died_error = _parallel_attr("WorkerDiedError")
    assert issubclass(worker_died_error, RuntimeError)
    manager = MultiprocessingManager(workers=2)
    try:
        source = manager.create_queue()
        consumer = _Consumer(lambda: manager.imap(identity, source)).start()

        deadline = time.monotonic() + JOIN_TIMEOUT
        while time.monotonic() < deadline:
            if len(manager.processes) == 2 and all(p.pid is not None and p.is_alive() for p in manager.processes):
                break
            time.sleep(0.05)
        assert len(manager.processes) == 2, "worker processes did not start"

        victim = manager.processes[0]
        assert victim.pid is not None
        victim_pid = victim.pid
        os.kill(victim_pid, signal.SIGKILL)

        consumer.join(timeout=JOIN_TIMEOUT)
        assert not consumer.thread.is_alive(), "imap did not stop after a worker was killed"
        assert isinstance(consumer.error, worker_died_error), f"expected WorkerDiedError, got {consumer.error!r}"
        message = str(consumer.error)
        assert victim.name in message
        assert str(victim_pid) in message
    finally:
        manager.shutdown()


@pytest.mark.skipif(sys.platform == "win32", reason="SIGKILL is not available on Windows")
def test_process_imap_detects_a_killed_worker_while_results_keep_flowing():
    worker_died_error = _parallel_attr("WorkerDiedError")
    manager = MultiprocessingManager(workers=2)
    stop_feeding = threading.Event()
    feeder = None
    try:
        source = manager.create_queue()

        def feed() -> None:
            value = 0
            while not stop_feeding.is_set() and value < 1000:
                source.put(Event(payload=value))
                value += 1
                time.sleep(0.05)

        feeder = threading.Thread(target=feed, daemon=True)
        feeder.start()
        consumer = _Consumer(lambda: manager.imap(sleep_then_echo, source)).start()

        _wait_for(lambda: _all_workers_alive(manager, 2), JOIN_TIMEOUT, "worker processes did not start")
        _wait_for(lambda: len(consumer.results) >= 4, JOIN_TIMEOUT, "results did not start flowing")
        if consumer.error is not None:
            raise consumer.error

        victim = manager.processes[0]
        assert victim.pid is not None
        victim_pid = victim.pid
        os.kill(victim_pid, signal.SIGKILL)
        killed_at = time.monotonic()

        consumer.join(timeout=6.0)
        assert not consumer.thread.is_alive(), "imap did not detect the killed worker while results kept flowing"
        assert time.monotonic() - killed_at <= 6.5
        assert isinstance(consumer.error, worker_died_error), f"expected WorkerDiedError, got {consumer.error!r}"
        message = str(consumer.error)
        assert victim.name in message
        assert str(victim_pid) in message
    finally:
        stop_feeding.set()
        if feeder is not None:
            feeder.join(timeout=2.0)
        manager.shutdown()


@pytest.mark.skipif(sys.platform == "win32", reason="SIGKILL is not available on Windows")
def test_process_imap_detects_a_killed_worker_while_the_other_waits_in_the_barrier(tmp_path):
    worker_died_error = _parallel_attr("WorkerDiedError")
    pid_path = tmp_path / "slow_worker.pid"
    manager = MultiprocessingManager(workers=2)
    try:
        source = manager.create_queue()
        # The slow item goes first so one worker sleeps in map_func; the other then takes the JobCompleteEvent.
        source.put(Event(payload=1))
        func = functools.partial(record_pid_then_sleep, str(pid_path))
        consumer = _Consumer(lambda: manager.imap(func, source, barrier_timeout=60.0)).start()

        _wait_for(
            lambda: (
                (pid_path.exists() and pid_path.read_text(encoding="utf-8").strip() != "")
                or not consumer.thread.is_alive()
            ),
            JOIN_TIMEOUT,
            "no worker started the slow item",
        )
        if consumer.error is not None:
            raise consumer.error
        source.put(JobCompleteEvent(job_id=1))
        _wait_for(
            lambda: _barrier_waiting(manager, 1) or not consumer.thread.is_alive(),
            JOIN_TIMEOUT,
            "the other worker did not enter the job-complete barrier",
        )
        if consumer.error is not None:
            raise consumer.error

        victim_pid = int(pid_path.read_text(encoding="utf-8").strip())
        victims = [p for p in manager.processes if p.pid == victim_pid]
        assert len(victims) == 1, "the slow worker is not one of the manager's processes"
        victim = victims[0]
        os.kill(victim_pid, signal.SIGKILL)
        killed_at = time.monotonic()

        consumer.join(timeout=8.0)
        assert not consumer.thread.is_alive(), "imap hung while the surviving worker waited in the barrier"
        assert time.monotonic() - killed_at < 8.5
        assert isinstance(consumer.error, worker_died_error), f"expected WorkerDiedError, got {consumer.error!r}"
        message = str(consumer.error)
        assert victim.name in message
        assert str(victim_pid) in message
    finally:
        manager.shutdown()
    alive = [p.name for p in manager.processes if p.is_alive()]
    assert not alive, f"worker processes still alive after shutdown(): {alive}"


def test_process_imap_no_false_positive_when_a_worker_exits_cleanly_first():
    manager = MultiprocessingManager(workers=2)
    try:
        source = manager.create_queue()
        source.put(Event(payload=4))
        consumer = _Consumer(lambda: manager.imap(sleep_long_then_echo, source)).start()
        _wait_for(lambda: _all_workers_alive(manager, 2), JOIN_TIMEOUT, "worker processes did not start")
        # Wait until a worker took the slow item, then stop: the idle worker exits with code 0 while the
        # other is still sleeping, so imap sees Empty with one process already exited cleanly.
        _wait_for(lambda: source.empty(), JOIN_TIMEOUT, "no worker picked up the slow item")
        source.stop()
        _wait_for(
            lambda: any(p.exitcode == 0 for p in manager.processes) or not consumer.thread.is_alive(),
            JOIN_TIMEOUT,
            "the idle worker did not exit cleanly",
        )
        results = consumer.finish()
        assert [r.payload for r in results] == [40]
    finally:
        manager.shutdown()


# Story 195: no child outlives its manager, whether the child ignores SIGTERM or the manager's process is killed.


def ignore_sigterm_forever(_shutdown_event: Any, pid_dir: str) -> None:
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
    record_pid(pid_dir)
    while True:
        time.sleep(0.1)


def record_pid(pid_dir: str) -> None:
    (Path(pid_dir) / str(os.getpid())).touch()


def run_manager_with_busy_children(pid_dir: str) -> None:
    """Start a submitted task that never checks its shutdown event, a worker with a slow item and an idle worker."""
    manager = MultiprocessingManager(workers=2)
    source = manager.create_queue()
    source.put(Event(payload=1))
    manager.submit(ignore_sigterm_forever, pid_dir)
    for _ in manager.imap(sleep_a_minute, source, init_worker=record_pid, init_worker_args=(pid_dir,)):
        pass


def sleep_a_minute(event: Event) -> Event:
    time.sleep(60)
    return event


def _pids_in(pid_dir: Path) -> list[int]:
    return [int(path.name) for path in pid_dir.iterdir()]


def _is_running(pid: int) -> bool:
    state = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True, check=False)
    return state.stdout.strip()[:1] not in ("", "Z")


def test_process_shutdown_kills_a_child_that_ignores_sigterm(tmp_path):
    manager = MultiprocessingManager(workers=1)
    manager.submit(ignore_sigterm_forever, str(tmp_path))
    try:
        _wait_for(lambda: _pids_in(tmp_path) != [], JOIN_TIMEOUT, "the child did not start")
        started = time.monotonic()
        manager.shutdown()
        assert time.monotonic() - started < 15.0
        assert manager.processes[0].exitcode == -signal.SIGKILL
    finally:
        manager.processes[0].kill()
        manager.processes[0].join(timeout=JOIN_TIMEOUT)


def test_children_exit_after_the_process_of_their_manager_was_killed(tmp_path):
    parent = mp.get_context("spawn").Process(target=run_manager_with_busy_children, args=(str(tmp_path),))
    parent.start()
    try:
        _wait_for(lambda: len(_pids_in(tmp_path)) == 3, 30.0, "the manager's children did not start")
        parent.kill()
        parent.join(timeout=JOIN_TIMEOUT)
        _wait_for(
            lambda: not any(_is_running(pid) for pid in _pids_in(tmp_path)),
            15.0,
            "children are still running although their parent was killed",
        )
    finally:
        parent.kill()
        parent.join(timeout=JOIN_TIMEOUT)
        for pid in _pids_in(tmp_path):
            with contextlib.suppress(ProcessLookupError):
                os.kill(pid, signal.SIGKILL)
