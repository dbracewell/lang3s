"""Asynchronous execution utilities and dedicated background event loop runner.

Enables synchronous code (or worker threads) to safely execute asynchronous coroutines
and await their results without conflicting with or blocking existing event loops.
"""

import asyncio
import atexit
import os
import threading
from collections.abc import Coroutine
from concurrent.futures import Future
from typing import Any


class BackgroundAsyncRunner:
    """Manages a dedicated background thread running an asyncio event loop.

    Allows synchronous functions or background worker threads to schedule coroutines
    thread-safely and synchronously wait for their completion via concurrent.futures.
    """

    def __init__(self) -> None:
        """Initialize and start the background event loop thread.

        Creates an isolated new event loop, launches a daemon thread to run it,
        and registers an `atexit` cleanup hook to guarantee graceful shutdown.
        """
        self._loop = asyncio.new_event_loop()
        self._started = threading.Event()
        self._thread = threading.Thread(
            target=self._start_background_loop,
            daemon=True,
            name="BackgroundAsyncRunnerLoop",
        )
        self._thread.start()
        self._started.wait(timeout=5.0)
        # Ensure the loop shuts down gracefully when the Python process exits
        atexit.register(self.shutdown)

    def _start_background_loop(self) -> None:
        """Target method executing inside the background daemon thread.

        Sets the thread's event loop, runs it indefinitely, and upon stopping,
        cancels and drains any remaining pending tasks before closing the loop.
        """
        asyncio.set_event_loop(self._loop)
        self._loop.call_soon(self._started.set)
        self._loop.run_forever()

        # Clean up any pending tasks when run_forever() stops
        pending = asyncio.all_tasks(self._loop)
        for task in pending:
            task.cancel()

        # Run the loop briefly to allow cancellations to process cleanly
        self._loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
        self._loop.close()

    def submit[_ReturnType](
        self,
        coro: Coroutine[Any, Any, _ReturnType],
    ) -> Future[_ReturnType]:
        """Thread-safely schedule a coroutine onto the background event loop.

        Args:
            coro: The async coroutine to execute.

        Returns:
            A `concurrent.futures.Future` representing the scheduled coroutine.

        Raises:
            RuntimeError: If the background event loop is not running.
        """
        if not self._loop.is_running():
            raise RuntimeError("Background event loop is not running.")
        return asyncio.run_coroutine_threadsafe(coro, self._loop)

    def run[_ReturnType](
        self,
        coro: Coroutine[Any, Any, _ReturnType],
    ) -> _ReturnType:
        """Execute a coroutine on the background event loop and block until it completes.

        Args:
            coro: The async coroutine to execute.

        Returns:
            The return value of the resolved coroutine.

        Raises:
            Exception: Re-raises any exception raised by the executed coroutine.
        """
        try:
            # Disallow blocking an already-running event loop in the caller's thread
            asyncio.get_running_loop()
        except RuntimeError:
            pass
        else:
            raise RuntimeError(
                "BackgroundAsyncRunner.run() cannot be called from a running event loop; "
                "await the coroutine directly instead."
            )

        future = self.submit(coro)
        return future.result()

    def shutdown(self) -> None:
        """Stop the background event loop and cleanly join the worker thread."""
        if self._loop.is_running():
            self._loop.call_soon_threadsafe(self._loop.stop)
            self._thread.join(timeout=5.0)


_runner_lock = threading.Lock()
_runner: BackgroundAsyncRunner | None = None


def _reset_runner_after_fork() -> None:
    global _runner
    _runner = None


if hasattr(os, "register_at_fork"):
    os.register_at_fork(after_in_child=_reset_runner_after_fork)


def get_runner() -> BackgroundAsyncRunner:
    """Return the lazily initialized process-wide `BackgroundAsyncRunner`."""
    global _runner
    if _runner is None:
        with _runner_lock:
            if _runner is None:
                _runner = BackgroundAsyncRunner()
    return _runner


def run_sync[_ReturnType](
    coro: Coroutine[Any, Any, _ReturnType],
) -> _ReturnType:
    """Execute a coroutine synchronously on the global background event loop.

    Blocks the calling thread until the coroutine returns a result or raises an exception.

    Args:
        coro: The async coroutine to run.

    Returns:
        The result produced by the coroutine.
    """
    return get_runner().run(coro)
