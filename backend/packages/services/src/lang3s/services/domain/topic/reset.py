"""Reset the topic model after every document is deleted.

The saved reducer file is removed so a restarted worker starts unfitted, and a RESET task tells the running topic
worker to drop its in-memory topics and reducer before it processes its next task.
"""

from uuid import uuid4

from lang3s.core import config
from lang3s.core.redis import RedisAsyncClient
from lang3s.nlp.pipeline.topic import REDUCER_FILE_NAME

from .schemas import Task, TaskMethod


def delete_reducer_file() -> None:
    """Remove the saved topic reducer under ``config.models_dir``. A missing file is fine."""
    (config.models_dir / REDUCER_FILE_NAME).unlink(missing_ok=True)


async def request_topic_reset(client: RedisAsyncClient) -> None:
    """Queue one RESET task for the topic worker. Errors reach the caller."""
    await client.enqueue(config.topic_model_queue_name, Task(method=TaskMethod.RESET, id=uuid4().hex, data=None))
