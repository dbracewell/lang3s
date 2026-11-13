"""Multiprocessing worker management and cross-process pipeline processing.

Provides `MultiprocessingManager` for spawning isolated worker processes to bypass
the Python Global Interpreter Lock (GIL), and `MultiprocessingQueueSource` for inter-process
event message queues.
"""

import asyncio
import inspect
import multiprocessing as mp
import sys
from collections.abc import Callable, Generator
from multiprocessing.context import BaseContext
from queue import Empty
from typing import Any

from lang3s.core.extra.asyncio import run_sync
from lang3s.core.logger import DEFAULT_LOGGER

from .core import (
    BaseSyncManager,
    Event,
    JobCompleteEvent,
    QueueSource,
    ShutdownEvent,
    StopEvent,
    SubmittableTask,
)


def _run_async_target(func: Any, *args: Any, **kwargs: Any) -> Any:
    """Module-level picklable wrapper to run a coroutine target in a spawned process."""
    return asyncio.run(func(*args, **kwargs))


class MultiprocessingQueueSource[T](QueueSource[T]):
    """Queue of events shared across worker processes using `multiprocessing.Queue`."""

    def __init__(
        self,
        context: BaseContext,
        workers: int,
        maxsize: int = 0,
    ) -> None:
        """Initialize the inter-process queue within a specific multiprocessing context.

        Args:
            context: Multiprocessing context (spawn or fork).
            workers: Number of active workers.
            maxsize: Maximum queue capacity (0 for unbounded).
        """
        super().__init__(workers)
        self._queue = context.Queue(maxsize)

    def put(self, item: Event[T]) -> None:
        """Put an event into the cross-process queue.

        Args:
            item: The `Event` instance to insert.
        """
        self._queue.put(item)

    def get(self, timeout: float | None = None) -> Event[T]:
        """Get an event from the cross-process queue, optionally waiting up to `timeout`.

        Args:
            timeout: Maximum wait time in seconds, or None to block indefinitely.

        Returns:
            The dequeued `Event` instance.

        Raises:
            queue.Empty: If no item becomes available within the timeout.
        """
        return self._queue.get(timeout=timeout)

    def close(self) -> None:
        """Close the underlying multiprocessing queue and join its feeder thread."""
        self._queue.close()
        self._queue.join_thread()

    def empty(self) -> bool:
        """Check whether the process queue appears empty.

        Returns:
            True if empty, False otherwise.
        """
        return self._queue.empty()

    async def put_async(self, item: Event[T]) -> None:
        """Asynchronously enqueue an event using a worker thread.

        Args:
            item: The `Event` instance to insert.
        """
        await asyncio.to_thread(self.put, item)

    async def get_async(self, timeout: float | None = None) -> Event[T]:
        """Asynchronously dequeue an event using a worker thread.

        Args:
            timeout: Optional wait timeout.

        Returns:
            The dequeued `Event` instance.
        """
        return await asyncio.to_thread(self.get, timeout)


# Default multiprocessing start method: 'spawn' on macOS avoids deadlock issues with threads/fork;
# 'fork' is default on Linux for faster process initialization.
default_ctx = "spawn" if sys.platform == "darwin" else "fork"


class MultiprocessingManager(BaseSyncManager):
    """Manages a pool of worker processes to execute parallel tasks outside the GIL.

    Supports inter-process queues, barrier synchronization for batch boundaries,
    and graceful or forced process termination.
    """

    def __init__(
        self,
        context_type: str = default_ctx,
        workers: int = 1,
    ) -> None:
        """Initialize the multiprocessing manager.

        Args:
            context_type: Multiprocessing start method ('spawn', 'fork', or 'forkserver').
            workers: Number of worker processes to manage.
        """
        super().__init__(workers)
        self.ctx = mp.get_context(context_type)
        self._stop_event = self.ctx.Event()
        self.processes: list[mp.Process] = []

    def create_queue[PayloadType](self, maxsize: int = 0) -> MultiprocessingQueueSource[PayloadType]:
        """Create an inter-process queue bound to this manager's context.

        Args:
            maxsize: Maximum queue capacity (0 for unbounded).

        Returns:
            A new `MultiprocessingQueueSource` instance.
        """
        return MultiprocessingQueueSource(
            self.ctx,
            workers=self._workers,
            maxsize=maxsize,
        )

    def submit(self, target: SubmittableTask, *args: Any, **kwargs: Any) -> None:
        """Spawn and track a worker process, passing `self._stop_event` as the first argument.

        If `target` is a coroutine function, wraps it in `asyncio.run`.

        Args:
            target: Function to execute in the child process.
            *args: Additional positional arguments forwarded to `target`.
            **kwargs: Additional keyword arguments forwarded to `target`.
        """

        if inspect.iscoroutinefunction(target):
            process: mp.Process = self.ctx.Process(  # type: ignore
                target=_run_async_target,
                args=(target, self._stop_event, *args),
                kwargs=kwargs,
            )
        else:
            process: mp.Process = self.ctx.Process(  # type: ignore
                target=target,
                args=(self._stop_event, *args),
                kwargs=kwargs,
            )

        process.start()
        self.processes.append(process)

    @staticmethod
    def _worker_loop[PayloadType, ReturnType](
        shutdown_event: ShutdownEvent,
        in_q: QueueSource,
        out_q: QueueSource,
        map_func: Callable[[Event[PayloadType]], Event[ReturnType] | None],
        barrier: Any,
        init_worker: Callable[..., Any] | None = None,
        init_worker_args: tuple = (),
        on_job_complete: Callable[[JobCompleteEvent], None] | None = None,
    ) -> None:
        """Worker loop method executed inside each child process.

        Defined as a static method so it can be pickled and spawned cleanly under
        'spawn' multiprocessing contexts.

        Args:
            shutdown_event: Shutdown event signaling the process loop to terminate.
            in_q: Input queue supplying incoming items.
            out_q: Output queue receiving mapped results.
            map_func: Mapping callable to apply to each event.
            barrier: Multiprocessing barrier synchronizing batch completion.
            init_worker: Optional worker initialization function.
            init_worker_args: Arguments for `init_worker`.
            on_job_complete: Optional callback invoked when a job boundary is hit.
        """
        sent_stop = False
        try:
            if init_worker is not None:
                init_worker(*init_worker_args)

            while not shutdown_event.is_set():
                try:
                    item = in_q.get(timeout=1.0)
                    if item is None:
                        continue

                    if not isinstance(item, Event):
                        item = Event(payload=item)

                    # Poison pill received: relay to output queue and exit process loop
                    if isinstance(item, StopEvent):
                        out_q.put(item)
                        sent_stop = True
                        return

                    # Synchronize across all worker processes when a job boundary is reached
                    if isinstance(item, JobCompleteEvent):
                        try:
                            rank = barrier.wait()
                            if rank == 0 and on_job_complete is not None:
                                if inspect.iscoroutinefunction(on_job_complete):
                                    run_sync(on_job_complete(item))
                                else:
                                    on_job_complete(item)
                            barrier.wait()
                        except Exception:
                            barrier.abort()
                            raise
                        continue

                    # Execute synchronous or asynchronous mapping function
                    if inspect.iscoroutinefunction(map_func):
                        result = run_sync(map_func(item))
                    else:
                        result = map_func(item)

                    if result is not None:
                        out_q.put(result)

                except Empty:
                    continue
                except KeyboardInterrupt:
                    shutdown_event.set()
                    break
        except Exception:
            DEFAULT_LOGGER.exception("Worker process failed with an unhandled exception.")
        finally:
            if not sent_stop:
                try:
                    out_q.put(StopEvent())
                except Exception:
                    pass

    def imap[PayloadType, ReturnType](
        self,
        func: Callable[[Event[PayloadType]], Event[ReturnType] | None],
        source_queue: QueueSource[PayloadType],
        init_worker: Callable[..., Any] | None = None,
        init_worker_args: tuple = (),
        on_job_complete: Callable[[JobCompleteEvent], None] | None = None,
    ) -> Generator[Event[ReturnType] | None, None, None]:
        """Map items from `source_queue` across worker processes and yield mapped results.

        Spawns worker processes, coordinates job completion via process barriers,
        and yields results from the result queue until all workers exit on `StopEvent`.

        Args:
            func: Mapping function executed in worker processes.
            source_queue: Queue delivering events to process.
            init_worker: Optional function executed once per process upon launch.
            init_worker_args: Arguments for `init_worker`.
            on_job_complete: Optional callback invoked when a job finishes.

        Yields:
            Mapped `Event[ReturnType]` results.
        """
        result_queue = None
        try:
            result_queue = self.create_queue()
            barrier = self.ctx.Barrier(self._workers)
            for _ in range(self._workers):
                self.submit(
                    MultiprocessingManager._worker_loop,  # type:ignore
                    source_queue,
                    result_queue,
                    func,
                    barrier,
                    init_worker,
                    init_worker_args,
                    on_job_complete,
                )

            active_workers = self._workers
            while active_workers > 0 and not self._stop_event.is_set():
                try:
                    res = result_queue.get(timeout=1.0)
                    if isinstance(res, StopEvent):
                        active_workers -= 1
                        continue
                    yield res
                except Empty:
                    pass
                except KeyboardInterrupt:
                    self._stop_event.set()
                    break
        except KeyboardInterrupt:
            self._stop_event.set()
        finally:
            if isinstance(result_queue, MultiprocessingQueueSource):
                result_queue.close()

    def shutdown(self) -> None:
        """Signal shutdown and terminate all tracked child processes."""
        self._stop_event.set()
        for process in self.processes:
            process.terminate()
            process.join(timeout=2.0)
