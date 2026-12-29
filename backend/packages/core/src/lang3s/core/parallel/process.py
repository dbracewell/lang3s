"""Multiprocessing worker management and cross-process pipeline processing.

Provides `MultiprocessingManager` for spawning isolated worker processes to bypass
the Python Global Interpreter Lock (GIL), and `MultiprocessingQueueSource` for inter-process
event message queues.
"""

import asyncio
import inspect
import multiprocessing as mp
import os
import signal
import sys
import threading
import time
from collections.abc import Callable, Generator
from multiprocessing.context import BaseContext
from queue import Empty
from typing import Any

from lang3s.core.extra.asyncio import run_sync
from lang3s.core.logger import DEFAULT_LOGGER

from .core import (
    BaseSyncManager,
    Event,
    FailedEvent,
    JobCompleteEvent,
    QueueSource,
    ShutdownEvent,
    StopEvent,
    SubmittableTask,
    WorkerDiedError,
)


def _run_async_target(func: Any, *args: Any, **kwargs: Any) -> Any:
    """Module-level picklable wrapper to run a coroutine target in a spawned process."""
    return asyncio.run(func(*args, **kwargs))


def _run_child(parent_pid: int | None, target: Callable[..., Any], *args: Any, **kwargs: Any) -> None:
    """Run ``target`` in a child process that neither inherits the parent's `SIGTERM` handler nor outlives the parent.

    A forked child inherits the handler, which would swallow the signal of `Process.terminate()` or delay it until
    the child's current C call returns.

    Args:
        parent_pid: The process whose end also ends this one, or None to not watch any.
        target: Function to run.
        *args: Positional arguments forwarded to `target`.
        **kwargs: Keyword arguments forwarded to `target`.
    """
    signal.signal(signal.SIGTERM, signal.SIG_DFL)
    if parent_pid is not None:
        threading.Thread(target=_exit_with_parent, args=(parent_pid,), daemon=True, name="ParentWatch").start()
    target(*args, **kwargs)


def _exit_with_parent(parent_pid: int) -> None:
    """End this process at once when its parent is gone, for example after `SIGKILL`.

    Polls the parent's process ID. `multiprocessing.parent_process()` would not notice in time, because forked
    siblings hold each other's sentinel pipes open.
    """
    while os.getppid() == parent_pid:
        time.sleep(_PARENT_CHECK_INTERVAL)
    os._exit(1)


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

_LIVENESS_CHECK_INTERVAL = 1.0
"""Maximum seconds between worker liveness checks in `MultiprocessingManager.imap`."""

_SHUTDOWN_GRACE_PERIOD = 2.0
"""Seconds `MultiprocessingManager.shutdown()` waits for workers to exit before terminating them."""

_TERMINATE_TIMEOUT = 2.0
"""Seconds `MultiprocessingManager.shutdown()` waits for terminated workers to exit before killing them."""

_BARRIER_ABORT_TIMEOUT = 2.0
"""Seconds to wait until the workers at the job-complete barrier are released."""

_PARENT_CHECK_INTERVAL = 1.0
"""Seconds between a child's checks that its parent process still exists."""


class MultiprocessingManager(BaseSyncManager):
    """Manages a pool of worker processes to execute parallel tasks outside the GIL.

    Supports inter-process queues, barrier synchronization for batch boundaries,
    and graceful or forced process termination. The processes exit by themselves when the
    manager's process dies without a shutdown.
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
        self._barrier: threading.Barrier | None = None
        self._shutdown_lock = threading.Lock()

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

        # The parent of a "forkserver" child is the fork server, not this process.
        parent_pid = os.getpid() if self.ctx.get_start_method() != "forkserver" else None
        run = (_run_async_target, target) if inspect.iscoroutinefunction(target) else (target,)
        process: mp.Process = self.ctx.Process(  # type: ignore
            target=_run_child,
            args=(parent_pid, *run, self._stop_event, *args),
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
        'spawn' multiprocessing contexts. When `map_func` raises, the exception is logged
        and a `FailedEvent` is placed in `out_q` instead. If the job-complete barrier breaks
        (timeout or `shutdown()`), the worker logs an error and stops.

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
                        except threading.BrokenBarrierError:
                            DEFAULT_LOGGER.error("Job-complete barrier broke (timeout or shutdown); stopping worker.")
                            return
                        except Exception:
                            barrier.abort()
                            raise
                        continue

                    # Execute synchronous or asynchronous mapping function
                    try:
                        if inspect.iscoroutinefunction(map_func):
                            result = run_sync(map_func(item))
                        else:
                            result = map_func(item)
                    except Exception as e:
                        DEFAULT_LOGGER.exception("Worker failed to process an item; reporting it as failed.")
                        out_q.put(FailedEvent(item=item, error=f"{type(e).__name__}: {e}"))
                        continue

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
        *,
        barrier_timeout: float = 3000.0,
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
            barrier_timeout: Maximum seconds a worker waits at the job-complete barrier for the
                other workers. On timeout the barrier breaks, and waiting workers log an error and stop.

        Yields:
            Mapped `Event[ReturnType]` results, or a `FailedEvent` for each item on which `func` raised.

        Raises:
            WorkerDiedError: If a worker process exits with a non-zero code without sending its `StopEvent`.
        """
        result_queue = None
        try:
            result_queue = self.create_queue()
            barrier = self.ctx.Barrier(self._workers, timeout=barrier_timeout)
            self._barrier = barrier
            first_process = len(self.processes)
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

            worker_processes = self.processes[first_process : first_process + self._workers]

            active_workers = self._workers
            last_liveness_check = time.monotonic()
            while active_workers > 0 and not self._stop_event.is_set():
                try:
                    # Check worker liveness at least once per second, even while results keep flowing
                    if time.monotonic() - last_liveness_check >= _LIVENESS_CHECK_INTERVAL:
                        last_liveness_check = time.monotonic()
                        self._raise_if_worker_died(worker_processes)
                    res = result_queue.get(timeout=1.0)
                    if isinstance(res, StopEvent):
                        active_workers -= 1
                        continue
                    yield res
                except Empty:
                    last_liveness_check = time.monotonic()
                    self._raise_if_worker_died(worker_processes)
                except KeyboardInterrupt:
                    self._stop_event.set()
                    self._abort_barrier()
                    break
        except KeyboardInterrupt:
            self._stop_event.set()
            self._abort_barrier()
        finally:
            if isinstance(result_queue, MultiprocessingQueueSource):
                result_queue.close()

    def _raise_if_worker_died(self, processes: list[mp.Process]) -> None:
        """Stop the pipeline and raise if a worker exited abnormally before sending its `StopEvent`.

        Only called while some workers still owe a `StopEvent`. A worker that exits with code 0
        has already sent its `StopEvent`, so only non-zero exit codes count as a dead worker.

        Args:
            processes: Worker processes spawned for the current `imap` call.

        Does nothing while a shutdown is in progress, because `shutdown()` may terminate workers itself.

        Raises:
            WorkerDiedError: If any process exited with a non-zero code.
        """
        if self._stop_event.is_set():
            return
        for process in processes:
            if process.exitcode is not None and process.exitcode != 0:
                self._stop_event.set()
                self._abort_barrier()
                message = (
                    f"Worker process {process.name} (pid {process.pid}) exited with code {process.exitcode} "
                    "without sending its StopEvent"
                )
                DEFAULT_LOGGER.error(message)
                raise WorkerDiedError(message)

    def shutdown(self, grace_period: float = _SHUTDOWN_GRACE_PERIOD) -> None:
        """Signal shutdown, abort the job barrier, and stop all tracked child processes.

        Workers first get a shared grace period to exit on their own (released from the barrier
        or their queue poll). Processes still alive after it are terminated, and killed if that does not
        end them soon either. May be called from any thread and more than once.

        Args:
            grace_period: Seconds the workers get to exit on their own.
        """
        self._stop_event.set()
        self._abort_barrier()
        with self._shutdown_lock:
            processes = list(self.processes)
            self._join(processes, grace_period)
            for process in processes:
                if process.is_alive():
                    process.terminate()
            self._join(processes, _TERMINATE_TIMEOUT)
            for process in processes:
                if process.is_alive():
                    process.kill()
                    process.join()

    def _abort_barrier(self) -> None:
        """Release the workers that wait at the job-complete barrier.

        ``Barrier.abort()`` waits until each of them woke up, which never happens for a worker that was killed there.
        It therefore runs in a thread that is given up on after a while.
        """
        if self._barrier is None:
            return
        abort = threading.Thread(target=self._barrier.abort, daemon=True)
        abort.start()
        abort.join(timeout=_BARRIER_ABORT_TIMEOUT)

    @staticmethod
    def _join(processes: list[mp.Process], timeout: float) -> None:
        """Wait until all processes have exited, but no longer than ``timeout`` seconds in total."""
        deadline = time.monotonic() + timeout
        for process in processes:
            process.join(timeout=max(0.0, deadline - time.monotonic()))
