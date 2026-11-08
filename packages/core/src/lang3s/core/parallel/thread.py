import inspect
import queue
import threading
from collections.abc import Awaitable, Callable, Coroutine, Generator
from typing import Any

from lang3s.core.extra.asyncio import run_sync

from .core import (
    BaseSyncManager,
    Event,
    JobCompleteEvent,
    QueueSource,
    StopEvent,
    SubmittableTask,
)


class BasicQueueSource[T](QueueSource[T]):
    """Thread-safe queue of worker events."""
    def __init__(self, workers: int, maxsize: int) -> None:
        super().__init__(workers)
        self._queue: queue.Queue[Event[T]] = queue.Queue(maxsize=maxsize)

    def put(self, item: Event[T]) -> None:
        """Put an event into the queue, waiting for space if needed."""
        self._queue.put(item)

    def get(self, timeout: float | None = None) -> Event[T]:
        """Get an event from the queue, optionally waiting up to timeout."""
        return self._queue.get(timeout=timeout)

    def empty(self) -> bool:
        """Return whether the queue appears empty."""
        return self._queue.empty()

    async def put_async(self, item: Event[T]) -> None:
        """Put an event using the synchronous queue operation."""
        self.put(item)

    async def get_async(self, timeout: float | None = None) -> Event[T]:
        """Get an event using the synchronous queue operation."""
        return self.get(timeout)


class ThreadingManager(BaseSyncManager):
    """Run worker functions in threads and collect mapped results."""
    def __init__(
        self,
        workers: int,
    ) -> None:
        super().__init__(workers)
        self._threads: list[threading.Thread] = []
        self._stop_event = threading.Event()

    def create_queue[PayloadType](self, maxsize: int = 0) -> QueueSource[PayloadType]:
        """Create a thread-safe queue for this manager."""
        return BasicQueueSource(workers=self._workers, maxsize=maxsize)

    def submit(self, target: SubmittableTask, *args, **kwargs) -> None:
        """Start a worker thread, passing it the shutdown event."""
        def async_wrapper(func, *args, **kwargs):
            return run_sync(func(*args, **kwargs))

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
        self._threads.append(thread)
        thread.start()

    def imap[PayloadType, ReturnType](
        self,
        func: Callable[[Event[PayloadType]], Event[ReturnType] | None],
        source_queue: QueueSource[PayloadType],
        init_worker: Callable[..., Any] | None = None,
        init_worker_args: tuple = (),
        on_job_complete: Callable[[JobCompleteEvent], None] | None = None,
    ) -> Generator[Event[ReturnType] | None, None, None]:
        """Map queued events across workers and yield their results."""
        if init_worker is not None:
            init_worker(*init_worker_args)
        result_queue = self.create_queue()
        barrier = threading.Barrier(self._workers)
        for _ in range(self._workers):
            self.submit(
                ThreadingManager._worker_loop,
                source_queue,
                result_queue,
                func,
                barrier,
                on_job_complete,
            )

        active_workers = self._workers
        while active_workers > 0:
            try:
                res = result_queue.get(timeout=1.0)
                if isinstance(res, StopEvent):
                    active_workers -= 1
                    continue
                yield res
            except queue.Empty:
                pass
            except KeyboardInterrupt:
                print("\nInterrupt received. Shutting down generator.")
                return

    def shutdown(self) -> None:
        """Signal workers to stop and join them with a timeout."""
        self._stop_event.set()
        for thread in self._threads:
            thread.join(timeout=2.0)
            if thread.is_alive():
                print(f"Warning: Thread {thread.name} refused to die.")

    @staticmethod
    def _worker_loop(
        shutdown_event: threading.Event,
        in_q: QueueSource,
        out_q: QueueSource,
        map_func: Callable[[Event], Event] | Coroutine[Any, Event, Event],
        barrier: Any,
        on_job_complete: Callable[[Event], None | Awaitable[None]] | None = None,
    ):
        while not shutdown_event.is_set():
            try:
                item = in_q.get(timeout=1.0)

                if item is None:
                    continue

                if isinstance(item, StopEvent):
                    out_q.put(item)
                    return

                if isinstance(item, JobCompleteEvent):
                    rank = barrier.wait()
                    if rank == 0 and on_job_complete:
                        if inspect.iscoroutinefunction(on_job_complete):
                            run_sync(on_job_complete(item))
                        else:
                            on_job_complete(item)
                    barrier.wait()
                    continue

                if not isinstance(item, Event):
                    item = Event(payload=item)

                if inspect.iscoroutinefunction(map_func):
                    result = run_sync(map_func(item))
                else:
                    result = map_func(item)  # type: ignore

                if result is not None:
                    out_q.put(result)

            except queue.Empty:
                continue
            except KeyboardInterrupt:
                shutdown_event.set()
                break
