"""How the annotation service starts and stops: signals, and the lock that lets only one service work at a time."""

import signal
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from types import FrameType
from typing import Any

from redis.exceptions import LockNotOwnedError, RedisError

from lang3s.core.logger import get_logger
from lang3s.core.parallel import MultiprocessingManager
from lang3s.core.redis import RedisClient

logger = get_logger("NLP")

LOCK_TIMEOUT = 30.0
"""Seconds after which the lock of a killed service expires."""

_EXTEND_INTERVAL = 3.0
"""Seconds between extensions of the lock."""

_RETRY_INTERVAL = 1.0
"""Seconds before trying again to get the lock, or to extend it when Redis did not answer."""

_EXPIRY_MARGIN = 6.0
"""Seconds before the lock can expire at which the service gives up on it, so that its children are gone by then.

Must cover the time to notice (``_WATCH_INTERVAL``) and the longest ``MultiprocessingManager.shutdown(grace_period=0)``:
2 seconds to release the job barrier, 2 seconds for the children to terminate, then killing them.
"""

_WATCH_INTERVAL = 0.2
"""Seconds between checks for a stop signal or a lost lock while the workers run."""


class StopSignal:
    """Turns ``SIGTERM`` and ``SIGINT`` (Ctrl-C) into a normal stop of the main process.

    Until ``hold`` is called, a signal ends the main thread's current work with ``SystemExit(0)``, whatever it waits
    for. After that it only sets ``requested``, because an exception in the middle of starting or stopping child
    processes could leave one behind.
    """

    def __init__(self) -> None:
        self.requested = False
        self._raises = True

    def install(self) -> None:
        """Handle the signals from now on. Must be called in the main thread."""
        for number in (signal.SIGTERM, signal.SIGINT):
            signal.signal(number, self._handle)

    def hold(self) -> None:
        """Only set ``requested`` from now on."""
        self._raises = False

    def _handle(self, _number: int, _frame: FrameType | None) -> None:
        self.requested = True
        if self._raises:
            # Once is enough. Another signal must not interrupt the cleanup.
            self._raises = False
            raise SystemExit(0)


class ServiceLock:
    """A Redis lock that is extended in the background until it is released.

    ``client`` should not retry by itself (``RedisClient(retry=False)``), so that short outages are noticed and
    survived in time.
    """

    def __init__(self, client: RedisClient, name: str) -> None:
        self._lock = client.lock(name, timeout=LOCK_TIMEOUT)
        self._mutex = threading.Lock()
        self._released = threading.Event()
        self._held = False
        self._valid_until = 0.0
        self._taken_over = False

    def acquire(self) -> None:
        """Wait until no other service holds the lock, take it and start extending it."""
        is_waiting = False
        while True:
            started = time.monotonic()
            try:
                self._held = self._lock.acquire(blocking=False)
            except RedisError as exc:
                logger.error("Cannot reach Redis to start the annotation service: %s", type(exc).__name__)
            else:
                if self._held:
                    break
                if not is_waiting:
                    is_waiting = True
                    logger.info("Waiting until the other annotation service stopped, or its lock expired")
            time.sleep(_RETRY_INTERVAL)
        self._valid_until = started + LOCK_TIMEOUT - _EXPIRY_MARGIN
        threading.Thread(target=self._keep, daemon=True, name="ServiceLock").start()

    @property
    def is_lost(self) -> bool:
        """Whether another service holds the lock, or may get it because it could not be extended in time."""
        return self._held and (self._taken_over or time.monotonic() > self._valid_until)

    def _keep(self) -> None:
        interval = _EXTEND_INTERVAL
        while not self._released.wait(interval):
            with self._mutex:
                if self._released.is_set():
                    return
                started = time.monotonic()
                try:
                    if not self._extend():
                        self._taken_over = True
                        return
                except RedisError as exc:
                    logger.warning("Could not extend the lock of the annotation service: %s", type(exc).__name__)
                    interval = _RETRY_INTERVAL
                else:
                    self._valid_until = started + LOCK_TIMEOUT - _EXPIRY_MARGIN
                    interval = _EXTEND_INTERVAL

    def _extend(self) -> bool:
        try:
            self._lock.extend(LOCK_TIMEOUT, replace_ttl=True)
        except LockNotOwnedError:
            # Redis may have lost the key in a restart. If nobody else has it, take it again.
            return not self.is_lost and self._lock.acquire(blocking=False)
        return True

    def release(self) -> None:
        """Stop extending the lock and give it up, if it is held. If Redis does not answer, the lock expires."""
        self._released.set()
        # The thread holds the mutex for long only when Redis does not answer.
        if not self._held or not self._mutex.acquire(timeout=5):
            return
        try:
            self._held = False
            self._lock.release()
        except RedisError as exc:
            logger.warning("Could not release the lock of the annotation service: %s", type(exc).__name__)
        finally:
            self._mutex.release()


@contextmanager
def stop_children_when_needed(manager: MultiprocessingManager, stop: StopSignal, lock: ServiceLock) -> Iterator[Any]:
    """While the body runs, shut ``manager`` down on a stop signal, and at once when ``lock`` is lost."""
    done = threading.Event()

    def watch() -> None:
        while not done.wait(_WATCH_INTERVAL):
            if lock.is_lost:
                logger.error("The annotation service lost its lock; stopping before another service takes over")
                manager.shutdown(grace_period=0)
                return
            if stop.requested:
                logger.info("Stopping the annotation service")
                manager.shutdown()
                return

    thread = threading.Thread(target=watch, daemon=True, name="StopWatch")
    thread.start()
    try:
        yield
    finally:
        done.set()
        thread.join()
