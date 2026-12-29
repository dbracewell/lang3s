"""The annotation queue: hands out job messages in batches and keeps each batch in Redis until it is finished.

Besides the queue itself (the list ``<name>``, which uploads append to), these keys hold what has been taken from it:

- ``<name>:taken``: messages that are not part of a batch yet.
- ``<name>:batch:<batch_id>``: the messages of an unfinished batch.
- ``<name>:batches``: one ``_BatchEntry`` per batch, in order. A batch that ended with its job's completion marker keeps
  its entry until the job is finished, so the entry stands for the marker.
- ``<name>:attempts``: a hash that counts how often each batch was started.

Every message is always in exactly one of these places, so a process that is killed at any point loses nothing: the next
one continues with ``AnnotationQueue.recover``. Only one process may take messages at a time.
"""

import time
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING

from pydantic import BaseModel, ValidationError

from lang3s.core.extra.typing import ShutdownEvent
from lang3s.core.logger import get_logger
from lang3s.core.redis import RedisClient
from lang3s.core.schema import JobMessage, JobStatus

if TYPE_CHECKING:
    from redis.client import Pipeline

logger = get_logger(__name__)

_POLL_TIMEOUT = 0.1
"""Seconds to wait for one message before looking at the shutdown event again."""


@dataclass(frozen=True)
class ClaimedBatch:
    """Messages of one job that were taken off the queue together.

    Attributes:
        batch_id: Identifies the batch, also after a restart.
        job_id: The job that all messages belong to.
        messages: The messages, in queue order. Empty when only the job's completion marker is left.
        completed: Whether the job's completion marker followed the messages, so this is the job's last batch.
    """

    batch_id: str
    job_id: int
    messages: list[JobMessage]
    completed: bool


class _BatchEntry(BaseModel):
    batch_id: str
    job_id: int
    completed: bool


class AnnotationQueue:
    """Takes batches from the annotation queue and keeps them in Redis until they are finished."""

    def __init__(self, client: RedisClient, name: str) -> None:
        self._client = client
        self._name = name
        self._taken = f"{name}:taken"
        self._batches = f"{name}:batches"
        self._attempts = f"{name}:attempts"

    def _messages_key(self, batch_id: str) -> str:
        return f"{self._name}:batch:{batch_id}"

    # Taking batches --------------------------------------------------------------------------------------------------

    def next_batch(
        self, batch_size: int, batch_timeout: float, shutdown_event: ShutdownEvent | None = None
    ) -> ClaimedBatch | None:
        """Take up to ``batch_size`` messages of a single job.

        The batch ends before a message of another job, and at the job's completion marker. Malformed messages and
        messages without content are dropped.

        Args:
            batch_size: Most messages to take.
            batch_timeout: Seconds after which a smaller batch is returned.
            shutdown_event: Once set, None is returned. Messages already taken are put back by the next call or by
                ``recover``.

        Returns:
            The batch, or None if the queue stayed empty.
        """
        self._put_back_taken()
        messages: list[JobMessage] = []
        job_id: int | None = None
        completed = False
        deadline = time.monotonic() + batch_timeout
        while len(messages) < batch_size and not completed and time.monotonic() < deadline:
            if shutdown_event is not None and shutdown_event.is_set():
                return None
            raw = self._client.move_message(self._name, self._taken, timeout=_POLL_TIMEOUT)
            if raw is None:
                continue
            message = self._parse(raw)
            if message is None:
                self._client.remove_message(self._taken, raw)
                continue
            if job_id is not None and message.job_id != job_id:
                self._client.move_message_back(self._taken, self._name)
                break
            job_id = message.job_id
            if message.status == JobStatus.Completed:
                completed = True
            else:
                messages.append(message)

        if job_id is None:
            return None
        batch = ClaimedBatch(batch_id=uuid.uuid4().hex, job_id=job_id, messages=messages, completed=completed)
        return batch if self._form(batch) else None

    def _parse(self, raw: bytes) -> JobMessage | None:
        try:
            message = JobMessage.model_validate_json(raw)
        except ValidationError:
            logger.warning("Dropping malformed job message from queue %s", self._name)
            return None
        if not message.content and message.status != JobStatus.Completed:
            logger.warning("Dropping empty-content non-completed message for job_id=%s", message.job_id)
            return None
        return message

    def _put_back_taken(self) -> None:
        while self._client.move_message_back(self._taken, self._name):
            pass

    def _form(self, batch: ClaimedBatch) -> bool:
        """Turn the taken messages into ``batch``, unless they are not the ones that ``batch`` holds.

        That happens when the connection broke and redis-py repeated a move that had been made already. The next call
        of ``next_batch`` puts the messages back and takes them again.
        """
        entry = _BatchEntry(batch_id=batch.batch_id, job_id=batch.job_id, completed=batch.completed).model_dump_json()

        def form(pipe: "Pipeline") -> bool:
            if pipe.lpos(self._batches, entry) is not None:
                return True  # Executed before the connection broke.
            if pipe.llen(self._taken) != len(batch.messages) + batch.completed:
                return False
            pipe.multi()
            if batch.completed:
                pipe.rpop(self._taken)
            if batch.messages:
                pipe.rename(self._taken, self._messages_key(batch.batch_id))
            pipe.rpush(self._batches, entry)
            return True

        return self._client.transaction(form, self._taken)

    def recover(self) -> list[ClaimedBatch]:
        """Return the batches and completion markers that a previous process left unfinished, in order.

        Call it once, before the first ``next_batch``. Messages that were taken but not in a batch yet go back to the
        head of the queue.
        """
        self._put_back_taken()
        batches: list[ClaimedBatch] = []
        for raw in self._client.read_messages(self._batches):
            entry = _BatchEntry.model_validate_json(raw)
            stored = self._client.read_messages(self._messages_key(entry.batch_id))
            messages = [message for message in map(self._parse, stored) if message is not None]
            batches.append(
                ClaimedBatch(batch_id=entry.batch_id, job_id=entry.job_id, messages=messages, completed=entry.completed)
            )
        return batches

    # Working on batches ----------------------------------------------------------------------------------------------

    def start(self, batch_id: str) -> int:
        """Count an attempt to process the batch and return how many there were, including this one."""
        return self._client.increment(self._attempts, batch_id)

    def forget_attempts(self) -> None:
        """Set all attempts to 0. For a normal stop, which is not the fault of the batches that were running."""
        self._client.delete(self._attempts)

    def finish(self, batch_id: str, then_enqueue: tuple[str, Sequence[BaseModel]] | None = None) -> None:
        """Remove a batch and send what follows from it in the same transaction, unless it is finished already.

        The completion marker at the end of the batch stays until ``finish_job``.

        Args:
            batch_id: The batch.
            then_enqueue: The name of another queue and the items to append to it.
        """
        key = self._messages_key(batch_id)
        queue_name, items = then_enqueue if then_enqueue is not None else ("", ())
        payloads = [item.model_dump_json() for item in items]

        def finish(pipe: "Pipeline") -> None:
            if not pipe.exists(key) and not pipe.hexists(self._attempts, batch_id):
                return
            entries = [raw for raw, entry in self._entries(pipe) if entry.batch_id == batch_id and not entry.completed]
            pipe.multi()
            pipe.unlink(key)
            pipe.hdel(self._attempts, batch_id)
            for raw in entries:
                pipe.lrem(self._batches, 0, raw)  # pyright: ignore[reportArgumentType]
            if payloads:
                pipe.rpush(queue_name, *payloads)

        self._client.transaction(finish, key, self._batches)

    def finish_job(self, job_id: int) -> None:
        """Remove the job's completion marker."""

        def finish(pipe: "Pipeline") -> None:
            entries = [
                (index, raw, entry)
                for index, (raw, entry) in enumerate(self._entries(pipe))
                if entry.job_id == job_id and entry.completed
            ]
            if not entries:
                return
            keys = [self._messages_key(entry.batch_id) for _index, _raw, entry in entries]
            pipe.watch(*keys)
            unfinished = [bool(pipe.exists(key)) for key in keys]
            pipe.multi()
            # Setting comes first, because removing an entry moves the later ones.
            for (index, _raw, entry), is_unfinished in zip(entries, unfinished, strict=True):
                if is_unfinished:
                    pipe.lset(self._batches, index, entry.model_copy(update={"completed": False}).model_dump_json())
            for (_index, raw, _entry), is_unfinished in zip(entries, unfinished, strict=True):
                if not is_unfinished:
                    pipe.lrem(self._batches, 0, raw)  # pyright: ignore[reportArgumentType]

        self._client.transaction(finish, self._batches)

    def _entries(self, pipe: "Pipeline") -> list[tuple[bytes, _BatchEntry]]:
        stored: list[bytes] = pipe.lrange(self._batches, 0, -1)  # pyright: ignore[reportAssignmentType]
        return [(raw, _BatchEntry.model_validate_json(raw)) for raw in stored]
