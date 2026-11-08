import abc
from collections.abc import Callable, Generator
from typing import Any, Concatenate, ParamSpec, cast

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from lang3s.core.extra.typing import ShutdownEvent
from lang3s.core.redis import RedisClient

P = ParamSpec("P")
type SubmittableTask = Callable[Concatenate[ShutdownEvent, ...], Any]


class Event[T](BaseModel):
    """A queue event containing an optional payload and termination flag."""
    payload: T | None = Field(default=None, description="The payload of the event")
    is_terminated: bool = Field(default=False)


class JobCompleteEvent(Event):
    """A terminating marker identifying a completed job."""
    model_config = ConfigDict(frozen=True)
    job_id: int
    payload: None = None
    is_terminated: bool = Field(default=True)

    @field_validator("is_terminated")
    @classmethod
    def ensure_terminated_is_true(cls, v: bool) -> bool:
        """Reject a false termination flag."""
        if v is not True:
            raise ValueError("is_terminated must always be True for StopEvents")
        return v


class StopEvent(Event[str]):
    """A terminating marker requesting a worker stop."""
    model_config = ConfigDict(frozen=True)
    payload: str | None = Field(default="STOP")
    is_terminated: bool = Field(default=True)

    @field_validator("is_terminated")
    @classmethod
    def ensure_terminated_is_true(cls, v: bool) -> bool:
        """Reject a false termination flag."""
        if v is not True:
            raise ValueError("is_terminated must always be True for StopEvents")
        return v


class QueueSource[T](abc.ABC):
    """Queue interface for distributing events to workers."""
    def __init__(self, workers: int) -> None:
        self._workers = workers

    @abc.abstractmethod
    def put(self, item: Event[T]) -> None:
        """Put an event into the queue."""
        ...

    @abc.abstractmethod
    def get(self, timeout: float | None = None) -> Event[T]:
        """Get an event from the queue, optionally using a timeout."""
        ...

    @abc.abstractmethod
    async def put_async(self, item: Event[T]) -> None:
        """Put an event into the queue asynchronously."""
        ...

    @abc.abstractmethod
    async def get_async(self, timeout: float | None = None) -> Event[T]:
        """Get an event from the queue asynchronously."""
        ...

    def broadcast(self, item: Event[T]) -> None:
        """Enqueue the event once per worker."""
        for _ in range(self._workers):
            self.put(item)

    def stop(self) -> None:
        """Broadcast a stop marker to the workers."""
        self.broadcast(StopEvent())

    def job_complete(self, job_id: int) -> None:
        """Broadcast a completion marker for a job."""
        self.broadcast(JobCompleteEvent(job_id=job_id))

    async def broadcast_async(self, item: Event[T]) -> None:
        """Asynchronously enqueue the event once per worker."""
        for _ in range(self._workers):
            await self.put_async(item)

    async def stop_async(self) -> None:
        """Asynchronously broadcast a stop marker."""
        await self.broadcast_async(StopEvent())

    async def job_complete_async(self, job_id: int) -> None:
        """Asynchronously broadcast a job completion marker."""
        await self.broadcast_async(JobCompleteEvent(job_id=job_id))

    @abc.abstractmethod
    def empty(self) -> bool:
        """Return whether the queue appears empty."""
        ...


class BaseManager(abc.ABC):
    """Common interface for worker managers."""
    def __init__(self, workers: int) -> None:
        self._workers = workers

    @property
    def num_workers(self) -> int:
        """Return the configured worker count."""
        return self._workers

    @abc.abstractmethod
    def create_queue[PayloadType](self, maxsize: int = 0) -> QueueSource[PayloadType]:
        """Create a queue for worker events."""
        ...

    @abc.abstractmethod
    def submit(self, target: SubmittableTask, *args, **kwargs) -> None:
        """Submit a worker function with its arguments."""
        ...


class BaseSyncManager(BaseManager, abc.ABC):
    """Synchronous worker manager supporting context-managed shutdown."""
    def __init__(self, workers: int) -> None:
        super().__init__(workers)

    @abc.abstractmethod
    def shutdown(self) -> None:
        """Stop managed workers."""
        ...

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        self.shutdown()

    @abc.abstractmethod
    def imap[PayloadType, ReturnType](
        self,
        func: Callable[[Event[PayloadType]], Event[ReturnType] | None],
        source_queue: QueueSource[PayloadType],
        init_worker: Callable[..., Any] | None = None,
        init_worker_args: tuple = (),
        on_job_complete: Callable[[JobCompleteEvent], None] | None = None,
    ) -> Generator[Event[ReturnType] | None, None, None]:
        """Map a function over queued events and yield results."""
        ...


class RedisQueueSource[T](QueueSource[T]):
    """Queue source backed by Redis with optional payload validation."""
    def __init__(
        self,
        queue_name: str,
        workers: int,
        payload_model: BaseModel | None = None,
    ) -> None:
        super().__init__(workers)
        self.queue_name = queue_name
        self._queue = RedisClient()
        self._payload_model = payload_model

    def put(self, item: Event[T]) -> None:
        """Put an event into the queue."""
        self._queue.enqueue(
            queue_name=self.queue_name,
            item=item,
        )

    def _deserialize_payload(self, item: Any) -> Any:
        try:
            if self._payload_model:
                if isinstance(item, list):
                    return [self._payload_model.model_validate(i) for i in item]
                return self._payload_model.model_validate(item)
            return item
        except ValidationError:
            return item

    @staticmethod
    def _can_deserialize(item: Any, model: BaseModel | None) -> bool:
        if model is None:
            return False
        try:
            model.model_validate(item)
            return True
        except ValidationError:
            return False

    def get(self, timeout: float | None = None) -> Event[T]:
        """Get an event from the queue, optionally using a timeout."""
        item = self._queue.dequeue(
            queue_name=self.queue_name,
            timeout=timeout,
        )
        if isinstance(item, list):
            if self._can_deserialize(item[0], self._payload_model):
                item = self._deserialize_payload(item)
                item = cast(Event[T], Event(payload=item))
            elif self._can_deserialize(item, StopEvent):
                item = StopEvent.model_validate(item)
            elif self._can_deserialize(item, JobCompleteEvent):
                item = JobCompleteEvent.model_validate(item)
            else:
                item = cast(Event[T], Event(payload=item))
        elif self._can_deserialize(item, self._payload_model):
            item = self._deserialize_payload(item)
            item = cast(Event[T], Event(payload=item))
        elif self._can_deserialize(item, StopEvent):
            item = StopEvent.model_validate(item)
        elif self._can_deserialize(item, JobCompleteEvent):
            item = JobCompleteEvent.model_validate(item)
        elif self._can_deserialize(item, Event):
            item = Event.model_validate(item)

        return item
