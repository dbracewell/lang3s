import time
from contextlib import nullcontext
from typing import Any

from pydantic import ValidationError

from lang3s.core.extra.typing import ShutdownEvent
from lang3s.core.logger import get_logger
from lang3s.core.redis import RedisClient
from lang3s.core.schema import JobMessage, JobStatus

logger = get_logger(__name__)


def redis_get_message_batch(
    queue_name: str,
    batch_size: int = 250,
    batch_timeout: float = 30.0,
    shutdown_event: ShutdownEvent | None = None,
    redis_client: RedisClient | None = None,
) -> tuple[list[JobMessage], JobMessage | None]:
    """Pop up to `batch_size` messages for a single job from `queue_name`.

    Stops before mixing messages from a different `job_id` (requeueing the next
    job's message at the head) and stops immediately when a `JobStatus.Completed`
    marker is seen for the current job.
    """
    batch: list[JobMessage] = []
    current_job_id: int | None = None
    start_time = time.monotonic()

    cm = nullcontext(redis_client) if redis_client is not None else RedisClient()
    with cm as client:
        while (time.monotonic() - start_time) < batch_timeout and len(batch) < batch_size:
            if shutdown_event and shutdown_event.is_set():
                break

            msg_doc: dict[str, Any] | None = client.dequeue(queue_name, timeout=0.1)
            if msg_doc is None:
                continue

            try:
                job_msg = JobMessage.model_validate(msg_doc)
            except ValidationError:
                logger.warning("Dropping malformed job message from queue %s", queue_name)
                continue

            if current_job_id is None:
                current_job_id = job_msg.job_id
            elif job_msg.job_id != current_job_id:
                client.requeue_front(queue_name, [msg_doc])
                break

            if job_msg.status == JobStatus.Completed:
                return batch, job_msg

            if job_msg.content:
                batch.append(job_msg)
            else:
                logger.warning(
                    "Dropping empty-content non-completed message for job_id=%s",
                    job_msg.job_id,
                )

    return batch, None
