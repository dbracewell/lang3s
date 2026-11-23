import time
from typing import Any

from lang3s.core.extra.typing import ShutdownEvent
from lang3s.core.redis import RedisClient
from lang3s.core.schema import JobMessage, JobStatus


def redis_get_message_batch(
    queue_name,
    batch_size=250,
    batch_timeout=30,
    shutdown_event: ShutdownEvent | None = None,
) -> tuple[list[JobMessage], JobMessage | None]:
    with RedisClient() as redis_client:
        batch = []
        start_time = time.time()

        while (time.time() - start_time) < batch_timeout and len(batch) < batch_size:
            if shutdown_event and shutdown_event.is_set():
                return process_messages_for_status(batch)

            msg_doc = redis_client.dequeue(queue_name, timeout=0.1)
            if msg_doc is None:
                continue

            batch.append(msg_doc)

        return process_messages_for_status(batch)


def process_messages_for_status(
    messages: list[dict[str, Any]],
) -> tuple[list[JobMessage], JobMessage | None]:
    completed_message = None
    final_messages = []
    for message in messages:
        job = JobMessage.model_validate(message)
        if job.status == JobStatus.Completed:
            completed_message = job
        elif job.content:
            final_messages.append(job)
    return final_messages, completed_message
