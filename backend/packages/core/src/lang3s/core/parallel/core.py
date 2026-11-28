"""Core abstractions, event primitives, queues, and base manager interfaces for parallelism.

Defines the message envelopes (`Event`, `StopEvent`, `JobCompleteEvent`), the abstract
queue source interface (`QueueSource`), synchronous/asynchronous broadcast mechanisms,
the base worker managers (`BaseManager`, `BaseSyncManager`), and the distributed
Redis-backed queue source (`RedisQueueSource`).
"""

import abc
import queue
from collections.abc import Callable, Generator
from typing import Any, Concatenate, ParamSpec, cast

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from lang3s.core.extra.typing import ShutdownEvent
from lang3s.core.redis import RedisAsyncClient, RedisClient

P = ParamSpec("P")

# Type alias for worker functions that accept a cooperative ShutdownEvent as their first argument
type SubmittableTask = Callable[Concatenate[ShutdownEvent, ...], Any]


class Event[T](BaseModel):
    """Generic event wrapper passed through worker queue pipelines.

    Attributes:
        payload: The wrapped data item of type `T` (or None).
        is_terminated: Flag indicating whether this is a terminal lifecycle marker
            signaling pipeline completion or worker shutdown.
    """

    payload: T | None = Field(default=None, description="The payload of the event")
    is_terminated: bool = Field(
        default=False,
        description="Indicates whether this event marks the end of a stream",
    )


class JobCompleteEvent(Event[None]):
    """Marker event emitted when a specific batch or job finishes processing across workers.

    Allows worker pools with barrier synchronization to coordinate post-job tasks
    (e.g., flushing buffers or running `on_job_complete` callbacks) before moving
    to subsequent tasks.

    Attributes:
        job_id: Integer identifier for the completed job.
        payload: Always None for JobCompleteEvent.
        is_terminated: Always True.
    """

    model_config = ConfigDict(frozen=True)
    job_id: int
    payload: None = None
    is_terminated: bool = Field(default=True)

    @field_validator("is_terminated")
    @classmethod
    def ensure_terminated_is_true(cls, v: bool) -> bool:
        """Enforce that `is_terminated` is strictly True for JobCompleteEvents.

        Args:
            v: The boolean value to validate.

        Returns:
            True if valid.

        Raises:
            ValueError: If `v` is not True.
        """
        if v is not True:
            raise ValueError("is_terminated must always be True for JobCompleteEvents")
        return v


class StopEvent(Event[str]):
    """Terminal poison-pill event instructing a worker to shut down its processing loop.

    Attributes:
        payload: String signal (defaults to "STOP").
        is_terminated: Always True.
    """

    model_config = ConfigDict(frozen=True)
    payload: str | None = Field(default="STOP")
    is_terminated: bool = Field(default=True)

    @field_validator("is_terminated")
    @classmethod
    def ensure_terminated_is_true(cls, v: bool) -> bool:
        """Enforce that `is_terminated` is strictly True for StopEvents.

        Args:
            v: The boolean value to validate.

        Returns:
            True if valid.

        Raises:
            ValueError: If `v` is not True.
        """
        if v is not True:
            raise ValueError("is_terminated must always be True for JobCompleteEvents")
        return v


class FailedEvent(Event[None]):
    """Result event reporting that the mapping function raised for one input item.

    Workers emit a `FailedEvent` in place of a result so the caller learns which item
    failed and why, while the worker keeps processing later items.

    Attributes:
        item: The input event that `map_func` failed on.
        error: Failure summary formatted as `"<ExceptionType>: <message>"`.
        payload: Always None for FailedEvent.
        is_terminated: Always False.
    """

    model_config = ConfigDict(frozen=True)

    item: Event
    error: str
    payload: None = None


class WorkerDiedError(RuntimeError):
    """Raised when a worker exits without sending its `StopEvent` (for example after `SIGKILL`)."""


_EVENT_KEYS = frozenset({"payload", "is_terminated"})
"""Exact key set of a serialized `Event` or `StopEvent` envelope."""

_JOB_COMPLETE_KEYS = frozenset({"payload", "is_terminated", "job_id"})
"""Exact key set of a serialized `JobCompleteEvent` envelope."""


class QueueSource[T](abc.ABC):
    """Abstract interface for queues that distribute events to concurrent workers.

    Supports synchronous and asynchronous push/pull, as well as worker-targeted broadcasts
    (e.g., replicating stop markers so every worker receives one).
    """

    def __init__(self, workers: int) -> None:
        """Initialize the queue source with the worker count.

        Args:
            workers: Number of active workers reading from or coordinated by this queue.
        """
        self._workers = workers

    @abc.abstractmethod
    def put(self, item: Event[T]) -> None:
        """Enqueues an event synchronously, blocking if the queue is bounded and full.

        Args:
            item: The `Event` instance to enqueue.
        """
        ...

    @abc.abstractmethod
    def get(self, timeout: float | None = None) -> Event[T]:
        """Dequeues an event synchronously, optionally waiting up to `timeout` seconds.

        Args:
            timeout: Maximum time to wait in seconds, or None to block indefinitely.

        Returns:
            The dequeued `Event` instance.
        """
        ...

    @abc.abstractmethod
    async def put_async(self, item: Event[T]) -> None:
        """Enqueues an event asynchronously.

        Args:
            item: The `Event` instance to enqueue.
        """
        ...

    @abc.abstractmethod
    async def get_async(self, timeout: float | None = None) -> Event[T]:
        """Dequeues an event asynchronously.

        Args:
            timeout: Optional timeout for the get operation.

        Returns:
            The dequeued `Event` instance.
        """
        ...

    def broadcast(self, item: Event[T]) -> None:
        """Enqueue an event once for every worker, ensuring all workers receive a copy.

        Args:
            item: Event to broadcast (typically a StopEvent or JobCompleteEvent).
        """
        for _ in range(self._workers):
            self.put(item)

    def stop(self) -> None:
        """Broadcast a `StopEvent` poison pill to all workers."""
        self.broadcast(StopEvent())

    def job_complete(self, job_id: int) -> None:
        """Broadcast a `JobCompleteEvent` marker to all workers.

        Args:
            job_id: Integer job identifier.
        """
        self.broadcast(JobCompleteEvent(job_id=job_id))

    async def broadcast_async(self, item: Event[T]) -> None:
        """Asynchronously enqueue an event once for every worker.

        Args:
            item: Event to broadcast.
        """
        for _ in range(self._workers):
            await self.put_async(item)

    async def stop_async(self) -> None:
        """Asynchronously broadcast a `StopEvent` poison pill to all workers."""
        await self.broadcast_async(StopEvent())

    async def job_complete_async(self, job_id: int) -> None:
        """Asynchronously broadcast a `JobCompleteEvent` marker to all workers.

        Args:
            job_id: Integer job identifier.
        """
        await self.broadcast_async(JobCompleteEvent(job_id=job_id))

    @abc.abstractmethod
    def empty(self) -> bool:
        """Check whether the queue currently has no items.

        Returns:
            True if the queue is empty, False otherwise.
        """
        ...


class BaseManager(abc.ABC):
    """Abstract base manager interface for configuring and orchestrating concurrent workers."""

    def __init__(self, workers: int) -> None:
        """Initialize the manager with a fixed worker pool count.

        Args:
            workers: Number of concurrent workers to manage.
        """
        self._workers = workers

    @property
    def num_workers(self) -> int:
        """The configured number of worker threads, processes, or tasks.

        Returns:
            Integer worker count.
        """
        return self._workers

    @abc.abstractmethod
    def create_queue[PayloadType](self, maxsize: int = 0) -> QueueSource[PayloadType]:
        """Create a queue compatible with this manager's execution model.

        Args:
            maxsize: Maximum queue capacity (0 for unbounded).

        Returns:
            A new `QueueSource` instance.
        """
        ...

    @abc.abstractmethod
    def submit(self, target: SubmittableTask, *args: Any, **kwargs: Any) -> None:
        """Launch an individual worker function, passing it a cooperative shutdown event.

        Args:
            target: Function to execute, accepting `ShutdownEvent` as its first parameter.
            *args: Additional positional arguments forwarded to `target`.
            **kwargs: Additional keyword arguments forwarded to `target`.
        """
        ...


class BaseSyncManager(BaseManager, abc.ABC):
    """Abstract synchronous manager supporting context-managed shutdown and stream mapping (`imap`)."""

    def __init__(self, workers: int) -> None:
        """Initialize the synchronous worker manager.

        Args:
            workers: Number of concurrent workers.
        """
        super().__init__(workers)

    @abc.abstractmethod
    def shutdown(self) -> None:
        """Terminate all active workers and release execution resources."""
        ...

    def __enter__(self) -> "BaseSyncManager":
        """Enter the context manager."""
        return self

    def __exit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        """Exit the context manager and guarantee worker shutdown."""
        self.shutdown()

    @abc.abstractmethod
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
        """Apply a mapping function across queued items in parallel and yield results.

        Args:
            func: Mapping function to execute on each event.
            source_queue: Input queue supplying `Event[PayloadType]` items.
            init_worker: Optional initialization callable executed by each worker upon startup.
            init_worker_args: Arguments passed to `init_worker`.
            on_job_complete: Callback executed when a `JobCompleteEvent` is encountered.
            barrier_timeout: Maximum seconds a worker waits at the job-complete barrier for the
                other workers before the barrier breaks.

        Yields:
            Mapped `Event[ReturnType]` results as they are produced.
        """
        ...


class RedisQueueSource[T](QueueSource[T]):
    """Distributed queue source backed by Redis lists with Pydantic model validation.

    Provides cross-process and cross-machine queue distribution.
    """

    def __init__(
        self,
        queue_name: str,
        workers: int,
        payload_model: type[BaseModel] | None = None,
    ) -> None:
        """Initialize the Redis queue source.

        Args:
            queue_name: Redis list key name used for queuing.
            workers: Number of workers consuming from or coordinating via this queue.
            payload_model: Optional Pydantic model class for automatic deserialization
                and validation of dequeued payloads.
        """
        super().__init__(workers)
        self.queue_name = queue_name
        self._queue = RedisClient()
        self._async_queue: RedisAsyncClient | None = None
        self._payload_model = payload_model

    def _get_async_queue(self) -> RedisAsyncClient:
        if self._async_queue is None:
            self._async_queue = RedisAsyncClient()
        return self._async_queue

    def put(self, item: Event[T]) -> None:
        """Push an event onto the Redis queue list (RPUSH).

        Args:
            item: The `Event` instance to enqueue.
        """
        self._queue.enqueue(
            queue_name=self.queue_name,
            item=item,
        )

    async def put_async(self, item: Event[T]) -> None:
        """Asynchronously push an event onto the Redis queue list (RPUSH).

        Args:
            item: The `Event` instance to enqueue.
        """
        await self._get_async_queue().enqueue(
            queue_name=self.queue_name,
            item=item,
        )

    def empty(self) -> bool:
        """Check whether the Redis queue is currently empty.

        Returns:
            True if the queue length is 0, False otherwise.
        """
        return self._queue.queue_length(self.queue_name) == 0

    def _deserialize_payload(self, item: Any) -> Any:
        """Attempt to validate and deserialize raw JSON data using `self._payload_model`.

        Args:
            item: Raw Python data (dict or list of dicts) parsed from JSON.

        Returns:
            Validated Pydantic model instance(s), or raw item on validation failure.
        """
        try:
            if self._payload_model:
                if isinstance(item, list):
                    return [self._payload_model.model_validate(i) for i in item]
                return self._payload_model.model_validate(item)
            return item
        except ValidationError:
            return item

    def _reconstruct_event(self, item: Any) -> Event[T]:
        """Rebuild the event type from a decoded queue item by inspecting its envelope.

        A dict is treated as a serialized event envelope only when its `is_terminated` value is a JSON boolean
        and its key set is exactly `{payload, is_terminated}` or, when `is_terminated` is true, exactly
        `{payload, is_terminated, job_id}`:

        - `is_terminated` true with keys `{payload, is_terminated, job_id}` -> `JobCompleteEvent`, validated
          strictly
        - `is_terminated` true with keys `{payload, is_terminated}` -> `StopEvent`, validated strictly
        - `is_terminated` false with keys `{payload, is_terminated}` -> `Event`, with a non-None payload
          deserialized through `payload_model`

        If strict validation of a control event fails, or the item is anything else (a raw dict, a list, or a
        scalar), the whole item becomes the payload of a plain `Event`.

        Args:
            item: Python data decoded from the queued JSON.

        Returns:
            The reconstructed `Event` instance.
        """
        if isinstance(item, dict) and isinstance(item.get("is_terminated"), bool):
            keys = set(item)
            if item["is_terminated"]:
                try:
                    if keys == _JOB_COMPLETE_KEYS:
                        return cast(Event[T], JobCompleteEvent.model_validate(item, strict=True))
                    if keys == _EVENT_KEYS:
                        return cast(Event[T], StopEvent.model_validate(item, strict=True))
                except ValidationError:
                    pass
            elif keys == _EVENT_KEYS:
                payload = item["payload"]
                if payload is not None:
                    payload = self._deserialize_payload(payload)
                return cast(Event[T], Event(payload=payload))
        return cast(Event[T], Event(payload=self._deserialize_payload(item)))

    def close(self) -> None:
        """Close the synchronous Redis client connection."""
        self._queue.close()

    async def close_async(self) -> None:
        """Close both synchronous and asynchronous Redis client connections."""
        self._queue.close()
        if self._async_queue is not None:
            await self._async_queue.close()
            self._async_queue = None

    def get(self, timeout: float | None = None) -> Event[T]:
        """Pop an event from the Redis queue, reconstructing appropriate event types.

        Inspects the event envelope of the decoded JSON to re-instantiate `StopEvent`, `JobCompleteEvent`,
        or standard `Event` instances with deserialized payloads.

        Args:
            timeout: Blocking timeout in seconds. `None` or `0` is a non-blocking pop; a value > 0 blocks up to
                that many seconds.

        Returns:
            The reconstructed `Event` instance.

        Raises:
            queue.Empty: If the queue is empty (or stays empty until the timeout expires).
        """
        item = self._queue.dequeue(
            queue_name=self.queue_name,
            timeout=timeout,
        )
        if item is None:
            raise queue.Empty()
        return self._reconstruct_event(item)

    async def get_async(self, timeout: float | None = None) -> Event[T]:
        """Asynchronously pop an event from the Redis queue, reconstructing appropriate event types.

        Args:
            timeout: Blocking timeout in seconds. `None` or `0` is a non-blocking pop; a value > 0 blocks up to
                that many seconds.

        Returns:
            The reconstructed `Event` instance.

        Raises:
            queue.Empty: If the queue is empty (or stays empty until the timeout expires).
        """
        item = await self._get_async_queue().dequeue(
            queue_name=self.queue_name,
            timeout=timeout,
        )
        if item is None:
            raise queue.Empty()
        return self._reconstruct_event(item)
