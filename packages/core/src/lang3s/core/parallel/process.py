import asyncio
import inspect
import multiprocessing as mp
import sys
from collections.abc import Callable, Generator
from multiprocessing.context import BaseContext
from queue import Empty
from typing import Any

from lang3s.core.extra.asyncio import run_sync

from .core import (
    BaseSyncManager,
    Event,
    JobCompleteEvent,
    QueueSource,
    ShutdownEvent,
    StopEvent,
    SubmittableTask,
)


class MultiprocessingQueueSource[T](QueueSource[T]):
    """Queue of events shared between worker processes."""
    def __init__(
        self,
        context: BaseContext,
        workers: int,
        maxsize: int = 0,
    ):
        super().__init__(workers)
        self._queue = context.Queue(maxsize)

    def put(self, item: Event[T]) -> None:
        """Put an event into the process queue."""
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


default_ctx = "spawn" if sys.platform == "darwin" else "fork"


class MultiprocessingManager(BaseSyncManager):
    """Run workers in separate processes using a multiprocessing context."""
    def __init__(
        self,
        context_type: str = default_ctx,
        workers: int = 1,
    ):
        super().__init__(workers)
        self.ctx = mp.get_context(context_type)
        self._stop_event = self.ctx.Event()
        self.processes: list[mp.Process] = []

    def create_queue[PayloadType](self, maxsize: int = 0) -> MultiprocessingQueueSource[PayloadType]:
        """Creates a managed queue source."""
        return MultiprocessingQueueSource(
            self.ctx,
            workers=self._workers,
            maxsize=maxsize,
        )

    def submit(self, target: SubmittableTask, *args, **kwargs) -> None:
        """Start and track a process, passing it the shutdown event."""
        def async_wrapper(func, *args, **kwargs):
            return asyncio.run(func(*args, **kwargs))

        """Submits a raw process and tracks it."""
        if inspect.iscoroutinefunction(target):
            process: mp.Process = self.ctx.Process(  # type: ignore
                target=async_wrapper,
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
    ):
        if init_worker is not None:
            init_worker(*init_worker_args)

        """Top-level/Static method so it can be pickled by the spawn context."""
        while not shutdown_event.is_set():
            try:
                item = in_q.get(timeout=1.0)
                if item is None:
                    continue

                if not isinstance(item, Event):
                    item = Event(payload=item)

                if isinstance(item, StopEvent):
                    out_q.put(item)
                    return

                if isinstance(item, JobCompleteEvent):
                    rank = barrier.wait()
                    if rank == 0 and on_job_complete is not None:
                        if inspect.iscoroutinefunction(on_job_complete):
                            run_sync(on_job_complete(item))
                        else:
                            on_job_complete(item)

                    barrier.wait()
                    continue

                if inspect.iscoroutinefunction(map_func):
                    result = run_sync(map_func(item))
                else:
                    result = map_func(item)

                out_q.put(result)

            except Empty:
                continue
            except KeyboardInterrupt:
                shutdown_event.set()
                break

    def imap[PayloadType, ReturnType](
        self,
        func: Callable[[Event[PayloadType]], Event[ReturnType] | None],
        source_queue: QueueSource[PayloadType],
        init_worker: Callable[..., Any] | None = None,
        init_worker_args: tuple = (),
        on_job_complete: Callable[[JobCompleteEvent], None] | None = None,
    ) -> Generator[Event[ReturnType] | None, None, None]:
        """Map queued events across processes and yield their results."""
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

    def shutdown(self) -> None:
        """Signal shutdown and terminate tracked processes."""
        self._stop_event.set()
        for process in self.processes:
            process.terminate()
