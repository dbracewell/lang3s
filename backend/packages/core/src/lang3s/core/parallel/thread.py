"""Thread-based worker management and parallel stream processing.

Provides `ThreadingManager` for managing thread pools and executing parallel
pipelines with barrier synchronization and `BasicQueueSource` for thread-safe
in-memory event queues.
"""

import asyncio
import inspect
import queue
import threading
from collections.abc import Awaitable, Callable, Coroutine, Generator
from typing import Any

from lang3s.core.extra.asyncio import run_sync
from lang3s.core.logger import DEFAULT_LOGGER

from .core import (
    BaseSyncManager,
    Event,
    FailedEvent,
    JobCompleteEvent,
    QueueSource,
    StopEvent,
    SubmittableTask,
)


class BasicQueueSource[T](QueueSource[T]):
    """Thread-safe queue of worker events backed by Python's `queue.Queue`.

    Provides synchronous blocking get/put operations and thread-safe inspection.
    """

    def __init__(self, workers: int, maxsize: int = 0) -> None:
        """Initialize the in-memory queue.

        Args:
            workers: Number of active workers consuming from or coordinating via this queue.
            maxsize: Maximum number of items allowed in the queue (0 for unbounded).
        """
        super().__init__(workers)
        self._queue: queue.Queue[Event[T]] = queue.Queue(maxsize=maxsize)

    def put(self, item: Event[T]) -> None:
        """Put an event into the queue, blocking until space is available if bounded.

        Args:
            item: The `Event` instance to insert.
        """
        self._queue.put(item)

    def get(self, timeout: float | None = None) -> Event[T]:
        """Remove and return an event from the queue, blocking up to `timeout` seconds.

        Args:
            timeout: Maximum wait time in seconds, or None to block indefinitely.

        Returns:
            The dequeued `Event` instance.

        Raises:
            queue.Empty: If no item becomes available within the timeout.
        """
        return self._queue.get(timeout=timeout)

    def empty(self) -> bool:
        """Check whether the internal queue currently contains no items.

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


class ThreadingManager(BaseSyncManager):
    """Manages worker threads executing parallel stream mapping pipelines.

    Uses `threading.Barrier` to ensure synchronized handling of `JobCompleteEvent`
    across all workers, allowing single-worker callbacks (`on_job_complete`) without race conditions.
    """

    def __init__(
        self,
        workers: int,
    ) -> None:
        """Initialize the threading manager with a specified number of worker threads.

        Args:
            workers: Number of concurrent worker threads.
        """
        super().__init__(workers)
        self._threads: list[threading.Thread] = []
        self._threads_lock = threading.Lock()
        self._stop_event = threading.Event()
        self._barrier: threading.Barrier | None = None

    def create_queue[PayloadType](self, maxsize: int = 0) -> QueueSource[PayloadType]:
        """Create a thread-safe `BasicQueueSource` bound to this manager's worker count.

        Args:
            maxsize: Maximum queue capacity (0 for unbounded).

        Returns:
            A new `BasicQueueSource` instance.
        """
        return BasicQueueSource(workers=self._workers, maxsize=maxsize)

    def submit(self, target: SubmittableTask, *args: Any, **kwargs: Any) -> None:
        """Launch a worker thread, passing it `self._stop_event` as the first argument.

        If `target` is a coroutine function, wraps it in `run_sync` to execute safely. The thread is
        started and then recorded under a lock, so `shutdown()` only ever sees threads that have started.

        Args:
            target: Worker callable or coroutine accepting `ShutdownEvent` as its first parameter.
            *args: Additional positional arguments forwarded to `target`.
            **kwargs: Additional keyword arguments forwarded to `target`.
        """

        def async_wrapper(func: Any, *a: Any, **kw: Any) -> Any:
            return run_sync(func(*a, **kw))

        if inspect.iscoroutinefunction(target):
            thread = threading.Thread(
                target=async_wrapper,
                args=(target, self._stop_event, *args),
                kwargs=kwargs,
            )
        else:
            thread = threading.Thread(
                target=target,
                args=(self._stop_event, *args),
                kwargs=kwargs,
            )
        thread.daemon = True
        with self._threads_lock:
            thread.start()
            self._threads.append(thread)

    def imap[PayloadType, ReturnType](
        self,
        func: Callable[[Event[PayloadType]], Event[ReturnType] | None],
        source_queue: QueueSource[PayloadType],
        init_worker: Callable[..., Any] | None = None,
        init_worker_args: tuple = (),
        on_job_complete: Callable[[JobCompleteEvent], None] | None = None,
        *,
        barrier_timeout: float = 300.0,
    ) -> Generator[Event[ReturnType] | None, None, None]:
        """Distribute items from `source_queue` across worker threads and yield mapped results.

        Spawns `self._workers` worker loops reading from `source_queue` and writing to a
        results queue. Results are yielded as they arrive until all workers encounter
        `StopEvent` and shut down.

        Args:
            func: Mapping function or coroutine applied to each event.
            source_queue: Input queue supplying items.
            init_worker: Optional initialization callable invoked once per worker upon launch.
            init_worker_args: Arguments for `init_worker`.
            on_job_complete: Optional callback invoked when a `JobCompleteEvent` is reached.
            barrier_timeout: Maximum seconds a worker waits at the job-complete barrier for the
                other workers. On timeout the barrier breaks, and waiting workers log an error and stop.

        Yields:
            `Event[ReturnType]` results produced by `func`, or a `FailedEvent` for each item
            on which `func` raised.
        """
        result_queue = self.create_queue()
        barrier = threading.Barrier(self._workers, timeout=barrier_timeout)
        self._barrier = barrier
        for _ in range(self._workers):
            self.submit(
                ThreadingManager._worker_loop,
                source_queue,
                result_queue,
                func,
                barrier,
                init_worker,
                init_worker_args,
                on_job_complete,
            )

        active_workers = self._workers
        while active_workers > 0:
            try:
                res = result_queue.get(timeout=1.0)
                # Count down active workers when a StopEvent poison pill is received back
                if isinstance(res, StopEvent):
                    active_workers -= 1
                    continue
                yield res
            except queue.Empty:
                pass
            except KeyboardInterrupt:
                self._stop_event.set()
                barrier.abort()
                DEFAULT_LOGGER.info("Interrupt received. Shutting down generator.")
                return

    def shutdown(self) -> None:
        """Signal all worker threads to stop, abort the job barrier, and join them with a 2-second timeout.

        Safe to call while `submit` is starting workers: it holds the same lock as `submit` while joining,
        so no worker can start unjoined before it returns.
        """
        self._stop_event.set()
        if self._barrier is not None:
            self._barrier.abort()
        with self._threads_lock:
            for thread in self._threads:
                thread.join(timeout=2.0)
                if thread.is_alive():
                    DEFAULT_LOGGER.warning("Thread %s refused to die.", thread.name)

    @staticmethod
    def _worker_loop(
        shutdown_event: threading.Event,
        in_q: QueueSource,
        out_q: QueueSource,
        map_func: Callable[[Event], Event] | Coroutine[Any, Event, Event],
        barrier: threading.Barrier,
        init_worker: Callable[..., Any] | None = None,
        init_worker_args: tuple = (),
        on_job_complete: Callable[[Event], None | Awaitable[None]] | None = None,
    ) -> None:
        """Worker loop method executed inside each thread.

        Continuously fetches events from `in_q`, executes `map_func`, and places results in `out_q`.
        When `map_func` raises, the exception is logged and a `FailedEvent` is placed in `out_q`
        instead. Coordinates `JobCompleteEvent` across workers using a double barrier; if the
        barrier breaks (timeout or `shutdown()`), the worker logs an error and stops.

        Args:
            shutdown_event: Cooperative shutdown flag signaling the loop to terminate.
            in_q: Source input queue.
            out_q: Destination output queue.
            map_func: Mapping callable or coroutine.
            barrier: Threading barrier coordinating all workers.
            init_worker: Optional worker initialization function.
            init_worker_args: Arguments for `init_worker`.
            on_job_complete: Optional callback executed when a job completes.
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

                    # Poison pill received: relay to output queue and terminate this worker
                    if isinstance(item, StopEvent):
                        out_q.put(item)
                        sent_stop = True
                        return

                    # Job boundary reached: synchronize across all workers
                    if isinstance(item, JobCompleteEvent):
                        try:
                            # First barrier: wait for all workers to arrive at the job boundary
                            rank = barrier.wait()
                            # Exactly one worker (rank 0) executes the completion callback
                            if rank == 0 and on_job_complete:
                                if inspect.iscoroutinefunction(on_job_complete):
                                    run_sync(on_job_complete(item))
                                else:
                                    on_job_complete(item)
                            # Second barrier: ensure callback completes before any worker resumes
                            barrier.wait()
                        except threading.BrokenBarrierError:
                            DEFAULT_LOGGER.error("Job-complete barrier broke (timeout or shutdown); stopping worker.")
                            return
                        except Exception:
                            barrier.abort()
                            raise
                        continue

                    if not isinstance(item, Event):
                        item = Event(payload=item)

                    # Execute synchronous or asynchronous mapping function
                    try:
                        if inspect.iscoroutinefunction(map_func):
                            result = run_sync(map_func(item))
                        else:
                            result = map_func(item)  # type: ignore
                    except Exception as e:
                        DEFAULT_LOGGER.exception("Worker failed to process an item; reporting it as failed.")
                        out_q.put(FailedEvent(item=item, error=f"{type(e).__name__}: {e}"))
                        continue

                    if result is not None:
                        out_q.put(result)

                except queue.Empty:
                    continue
                except KeyboardInterrupt:
                    shutdown_event.set()
                    break
        except Exception:
            DEFAULT_LOGGER.exception("Worker thread failed with an unhandled exception.")
        finally:
            if not sent_stop:
                try:
                    out_q.put(StopEvent())
                except Exception:
                    pass
