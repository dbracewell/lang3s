"""Asynchronous stream processing and worker management via asyncio.

Provides `AsyncManager` for managing concurrent coroutines and worker threads within an
asyncio event loop, and `AsyncQueueSource` for asyncio-backed queues.
"""

import asyncio
import inspect
import queue
import signal
import sys
import threading
import time
from collections.abc import AsyncGenerator, Callable
from typing import (
    Any,
    ParamSpec,
    TypeVar,
)

from lang3s.core import DEFAULT_LOGGER

from .core import BaseManager, Event, JobCompleteEvent, QueueSource, StopEvent, SubmittableTask

P = ParamSpec("P")
R = TypeVar("R")


class AsyncQueueSource[T](QueueSource[T]):
    """Queue source backed by an `asyncio.Queue` for asynchronous workflows."""

    def __init__(self, workers: int, maxsize: int = 0) -> None:
        """Initialize the asyncio-backed queue source.

        Args:
            workers: Number of workers coordinated by this queue.
            maxsize: Maximum capacity of the queue (0 for unbounded).
        """
        super().__init__(workers)
        self._queue: asyncio.Queue[Event[T]] = asyncio.Queue(maxsize=maxsize)

    def put(self, item: Event[T]) -> None:
        """Put an event into the queue non-blockingly using `put_nowait`.

        Args:
            item: The `Event` instance to insert.
        """
        self._queue.put_nowait(item)

    def get(self, timeout: float | None = None) -> Event[T]:
        """Poll the queue synchronously until an event is available or `timeout` elapses.

        Args:
            timeout: Maximum time in seconds to wait before raising `queue.Empty`,
                or None to poll indefinitely.

        Returns:
            The dequeued `Event` instance.

        Raises:
            queue.Empty: If no item is available within `timeout` seconds.
        """
        deadline = (time.monotonic() + timeout) if timeout is not None else None
        while True:
            try:
                return self._queue.get_nowait()
            except asyncio.QueueEmpty:
                if deadline is not None:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise queue.Empty()
                    time.sleep(min(0.01, remaining))
                else:
                    time.sleep(0.01)

    async def put_async(self, item: Event[T]) -> None:
        """Wait for available buffer space and enqueue an event asynchronously.

        Args:
            item: The `Event` instance to insert.
        """
        await self._queue.put(item)

    async def get_async(self, timeout: float | None = None) -> Event[T]:
        """Wait asynchronously until an event is available and dequeue it.

        Args:
            timeout: Maximum wait time in seconds before raising `queue.Empty`, or None for unbounded wait.

        Returns:
            The dequeued `Event` instance.

        Raises:
            queue.Empty: If `timeout` expires before an item is available.
        """
        if timeout is None:
            return await self._queue.get()
        try:
            return await asyncio.wait_for(self._queue.get(), timeout=timeout)
        except TimeoutError as exc:
            raise queue.Empty() from exc

    def empty(self) -> bool:
        """Check whether the asyncio queue is empty.

        Returns:
            True if empty, False otherwise.
        """
        return self._queue.empty()


class AsyncManager(BaseManager):
    """Manages asynchronous tasks, stream processing, and worker threads.

    Supports handling POSIX process signals (SIGINT, SIGTERM) to initiate cooperative
    async task cancellation and resource draining.
    """

    def __init__(self, workers: int) -> None:
        """Initialize the async manager.

        Args:
            workers: Number of concurrent worker coroutines to maintain in flight.
        """
        super().__init__(workers)
        self._tasks: list[asyncio.Task] = []
        self._threads: list[threading.Thread] = []
        self.shutdown_event = asyncio.Event()
        self._signals_registered = False
        self._register_signals()

    def _register_signals(self) -> None:
        """Attach SIGINT and SIGTERM signal handlers to the running asyncio loop."""
        if self._signals_registered:
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        try:
            loop.add_signal_handler(signal.SIGINT, self._handle_sigint)  # type:ignore
            loop.add_signal_handler(signal.SIGTERM, self._handle_sigint)  # type:ignore
        except NotImplementedError:
            # Fallback on platforms that do not support add_signal_handler (e.g. Windows)
            pass
        self._signals_registered = True

    def _handle_sigint(self) -> None:
        """Signal handler for graceful shutdown on first interrupt, hard exit on second."""
        if self.shutdown_event.is_set():
            sys.exit(1)
        self.shutdown_event.set()

    async def shutdown(self) -> None:
        """Signal shutdown, cancel all active asyncio tasks, and cleanly join worker threads."""
        self.shutdown_event.set()

        for task in self._tasks:
            task.cancel()

        if self._tasks:
            await asyncio.gather(*self._tasks, return_exceptions=True)

        for thread in self._threads:
            await asyncio.to_thread(thread.join, timeout=2.0)
            if thread.is_alive():
                DEFAULT_LOGGER.warning(f"Warning: Thread {thread.name} refused to die.")

    async def __aenter__(self) -> "AsyncManager":
        """Enter the async context manager."""
        return self

    async def __aexit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        """Exit the async context manager and guarantee shutdown."""
        await self.shutdown()

    def create_queue[PayloadType](self, maxsize: int = 0) -> AsyncQueueSource[PayloadType]:
        """Create an `AsyncQueueSource` bound to this manager's worker concurrency.

        Args:
            maxsize: Maximum queue capacity (0 for unbounded).

        Returns:
            A new `AsyncQueueSource` instance.
        """
        return AsyncQueueSource(workers=self._workers, maxsize=maxsize)

    def submit(
        self,
        target: SubmittableTask,
        *args: Any,
        **kwargs: Any,
    ) -> None:
        """Start a background worker thread passing `self.shutdown_event`.

        Args:
            target: Function to run in the background thread.
            *args: Additional positional arguments for `target`.
            **kwargs: Additional keyword arguments for `target`.
        """
        t = threading.Thread(
            target=target,
            args=(self.shutdown_event, *args),
            kwargs=kwargs,
        )
        t.daemon = True
        t.start()
        self._threads.append(t)

    async def imap[PayloadType, ReturnType](
        self,
        func: Callable[[Event[PayloadType]], Event[ReturnType] | None],
        source_queue: QueueSource[PayloadType],
        init_worker: Callable[..., Any] | None = None,
        init_worker_args: tuple = (),
        on_job_complete: Callable[[JobCompleteEvent], None] | None = None,
    ) -> AsyncGenerator[Event[ReturnType] | None, None]:
        """Asynchronously map a coroutine across queued events up to `self._workers` concurrency.

        Throttles in-flight async tasks to `self._workers`, yielding results as tasks complete.
        Synchronizes on `JobCompleteEvent` to await all pending tasks before invoking `on_job_complete`.

        Args:
            func: Async coroutine function mapping an event to a result event.
            source_queue: Queue delivering events to process.
            init_worker: Optional initialization callable.
            init_worker_args: Arguments for `init_worker`.
            on_job_complete: Optional async callback invoked when a job completes.

        Yields:
            Mapped `Event[ReturnType]` results as they complete.

        Raises:
            TypeError: If `func` or `on_job_complete` is not an async coroutine function.
        """
        if not inspect.iscoroutinefunction(func):
            raise TypeError(f"Expected an async function (async def), but got a synchronous function: {func.__name__}")
        if on_job_complete is not None and not inspect.iscoroutinefunction(on_job_complete):
            raise TypeError(
                f"Expected an async function (async def), but got a synchronous function: {on_job_complete.__name__}"
            )
        self._register_signals()
        if init_worker is not None:
            init_worker(*init_worker_args)
        active_workers = self._workers
        skip_job_complete = 0
        try:
            while active_workers > 0 and not self.shutdown_event.is_set():
                try:
                    # When maximum concurrency is reached, wait for at least one task to finish
                    if len(self._tasks) >= active_workers:
                        done, pending = await asyncio.wait(
                            self._tasks,
                            return_when=asyncio.FIRST_COMPLETED,
                        )
                        for result in done:
                            res = result.result()
                            if res is not None:
                                yield res
                        self._tasks = list(pending)
                    elif self._tasks:
                        # Briefly poll running tasks to yield early completed results
                        done, pending = await asyncio.wait(self._tasks, timeout=0.1)
                        for result in done:
                            res = result.result()
                            if res is not None:
                                yield res
                        self._tasks = list(pending)

                    # Fetch next event from source queue
                    try:
                        item = await source_queue.get_async(timeout=0.5)
                    except queue.Empty:
                        continue

                    if item is None:
                        continue

                    # Poison pill received
                    if isinstance(item, StopEvent):
                        active_workers -= 1
                        continue

                    # Job boundary reached: wait for all outstanding tasks to finish before callback
                    if isinstance(item, JobCompleteEvent):
                        if skip_job_complete > 0:
                            skip_job_complete -= 1
                            continue
                        skip_job_complete = max(0, self._workers - 1)
                        if self._tasks:
                            done, _ = await asyncio.wait(
                                self._tasks,
                                return_when=asyncio.ALL_COMPLETED,
                            )
                            for task in done:
                                res = task.result()
                                if res is not None:
                                    yield res
                            self._tasks = []
                        if on_job_complete:
                            await on_job_complete(item)  # type: ignore
                        continue

                    if not isinstance(item, Event):
                        item = Event(payload=item)

                    # Spawn new async worker task
                    self._tasks.append(asyncio.get_running_loop().create_task(func(item)))

                except queue.Empty:
                    await asyncio.sleep(0.1)
                    continue
                except KeyboardInterrupt:
                    # Fallback for keyboard interruption
                    self.shutdown_event.set()
                    break

            if self._tasks:
                done, _ = await asyncio.wait(self._tasks, return_when=asyncio.ALL_COMPLETED)
                for task in done:
                    res = task.result()
                    if res is not None:
                        yield res
                self._tasks = []
        finally:
            if self._tasks:
                for task in self._tasks:
                    task.cancel()
                await asyncio.gather(*self._tasks, return_exceptions=True)
                self._tasks = []
