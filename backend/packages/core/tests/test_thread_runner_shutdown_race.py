"""Story 045: ``ThreadingManager.shutdown()`` never fails on a worker thread that has not started yet.

The race test pauses ``submit`` inside ``Thread.start`` (only for calls made from the submitting helper thread),
runs ``shutdown()`` in its own helper thread while ``submit`` is paused, then releases ``submit``. ``shutdown()``
runs in a helper thread so an implementation that makes it wait for an in-flight ``submit`` cannot deadlock the
test. Every helper is joined with a timeout.
"""

import logging
import threading
from typing import Any

import pytest

from lang3s.core.parallel.thread import ThreadingManager

JOIN_TIMEOUT = 10.0


def _loop_until_stopped(stop_event: threading.Event) -> None:
    """A cooperative worker: returns as soon as the manager's stop event is set."""
    stop_event.wait(timeout=JOIN_TIMEOUT)


class _ShutdownRunner(threading.Thread):
    """Runs ``manager.shutdown()`` and records any exception it raised."""

    def __init__(self, manager: ThreadingManager) -> None:
        super().__init__(name="shutdown-runner", daemon=True)
        self.manager = manager
        self.error: BaseException | None = None
        self.returned = False

    def run(self) -> None:
        try:
            self.manager.shutdown()
            self.returned = True
        except BaseException as exc:
            self.error = exc


# AC1, AC2, AC4: shutdown() while submit is between creating and starting a thread. AC3: a worker started before
# the race is joined by shutdown() itself.
def test_shutdown_during_submit_does_not_join_an_unstarted_thread(monkeypatch: pytest.MonkeyPatch) -> None:
    manager = ThreadingManager(workers=1)
    paused = threading.Event()
    gate = threading.Event()
    submitter_name = "submitter"
    real_start = threading.Thread.start
    # Whether the paused thread was already in _threads before its real start ran (AC2).
    listed_before_start: list[bool] = []

    def pausing_start(self: threading.Thread, *args: Any, **kwargs: Any) -> None:
        # Only pause the first start issued from the submitting helper; every other thread starts normally.
        if threading.current_thread().name == submitter_name and not paused.is_set():
            listed_before_start.append(any(t is self for t in manager._threads))
            paused.set()
            gate.wait(timeout=JOIN_TIMEOUT)
        real_start(self, *args, **kwargs)

    monkeypatch.setattr(threading.Thread, "start", pausing_start)

    # A cooperative worker started normally before the race; shutdown() must join it (AC3).
    manager.submit(_loop_until_stopped)
    assert len(manager._threads) == 1
    pre_started = manager._threads[0]
    assert pre_started.ident is not None

    submit_errors: list[BaseException] = []

    def do_submit() -> None:
        try:
            manager.submit(_loop_until_stopped)
        except BaseException as exc:
            submit_errors.append(exc)

    submitter = threading.Thread(target=do_submit, name=submitter_name, daemon=True)
    shutdown_runner = _ShutdownRunner(manager)
    try:
        submitter.start()
        assert paused.wait(timeout=JOIN_TIMEOUT), "submit never reached Thread.start"

        shutdown_runner.start()
        # shutdown() has provably begun (it sets the stop event first) while submit is still paused.
        assert manager._stop_event.wait(timeout=JOIN_TIMEOUT), "shutdown() never set the stop event"
        # Give shutdown() a chance to run on while submit is still paused before starting its thread.
        shutdown_runner.join(timeout=0.5)
    finally:
        gate.set()
        submitter.join(timeout=JOIN_TIMEOUT)
        shutdown_runner.join(timeout=JOIN_TIMEOUT)

    assert not submitter.is_alive(), "submit did not finish after it was released"
    assert not shutdown_runner.is_alive(), "shutdown() did not return after submit was released"
    assert shutdown_runner.error is None, f"shutdown() raised during submit: {shutdown_runner.error!r}"
    assert shutdown_runner.returned
    assert submit_errors == []

    # AC2: submit had not added the thread to _threads before starting it.
    assert listed_before_start == [False], "submit added the thread to _threads before starting it"

    # AC3: shutdown() itself joined the worker started before the race; the test does not join it.
    assert not pre_started.is_alive(), "shutdown() returned without joining a worker started before it"

    # AC2: nothing in _threads is an unstarted thread.
    unstarted = [t.name for t in manager._threads if t.ident is None]
    assert unstarted == [], f"_threads holds threads that never started: {unstarted}"

    # AC3: the worker that did start stops promptly, because the stop event is already set.
    for thread in manager._threads:
        thread.join(timeout=JOIN_TIMEOUT)
        assert not thread.is_alive(), f"worker {thread.name} is still alive after shutdown"


# AC3: a started worker that ignores the stop event is logged as still alive, as today.
def test_shutdown_logs_a_worker_that_refuses_to_die(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG, logger="lang3s")
    manager = ThreadingManager(workers=1)
    release = threading.Event()

    def stubborn(_stop_event: threading.Event) -> None:
        release.wait(timeout=JOIN_TIMEOUT)

    manager.submit(stubborn)
    assert len(manager._threads) == 1
    worker = manager._threads[0]

    shutdown_runner = _ShutdownRunner(manager)
    try:
        shutdown_runner.start()
        shutdown_runner.join(timeout=JOIN_TIMEOUT)
        assert not shutdown_runner.is_alive(), "shutdown() did not return"
        assert shutdown_runner.error is None, f"shutdown() raised: {shutdown_runner.error!r}"
        assert worker.is_alive()
        warnings = [
            r
            for r in caplog.records
            if r.levelno == logging.WARNING and "refused to die" in r.getMessage() and worker.name in r.getMessage()
        ]
        assert warnings, "shutdown() did not log the still-alive worker"
    finally:
        release.set()
        worker.join(timeout=JOIN_TIMEOUT)
    assert not worker.is_alive()


# AC3: in the normal case, shutdown() joins every started worker.
def test_shutdown_joins_every_started_worker(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG, logger="lang3s")
    manager = ThreadingManager(workers=3)
    for _ in range(3):
        manager.submit(_loop_until_stopped)
    threads = list(manager._threads)
    assert len(threads) == 3
    assert all(t.ident is not None for t in threads)

    shutdown_runner = _ShutdownRunner(manager)
    shutdown_runner.start()
    shutdown_runner.join(timeout=JOIN_TIMEOUT)

    assert not shutdown_runner.is_alive(), "shutdown() did not return"
    assert shutdown_runner.error is None, f"shutdown() raised: {shutdown_runner.error!r}"
    assert [t.name for t in threads if t.is_alive()] == []
    assert not [r for r in caplog.records if "refused to die" in r.getMessage()]
