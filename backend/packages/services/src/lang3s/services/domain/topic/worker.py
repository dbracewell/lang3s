import asyncio
import base64
import io

import numpy as np

from lang3s.core import config, get_logger
from lang3s.core.redis import RedisAsyncClient
from lang3s.nlp.pipeline.topic import Lang3sTopicModel
from lang3s.services.common.db import async_db_session

from .repository import TopicRepository
from .schemas import Task, TaskMethod

logger = get_logger(__name__)


async def topic_model_worker():
    """
    Worker function to process topic modeling tasks.
    This function is designed to be run in an asynchronous context and will handle
    the retrieval and processing of data related to topic modeling.
    """
    topic_model = Lang3sTopicModel()
    async with async_db_session() as session:
        await topic_model.read_topics(reader=TopicRepository(session).read_topics)

    while True:
        try:
            async with RedisAsyncClient() as client:
                while True:
                    task = await client.dequeue(config.topic_model_queue_name, model=Task)
                    if task is None:
                        await asyncio.sleep(5)
                        continue
                    if task.method == TaskMethod.ADD:
                        raw_bytes = base64.b64decode(task.data)
                        with io.BytesIO(raw_bytes) as buf:
                            embeddings = np.load(buf, allow_pickle=False)
                            await asyncio.to_thread(
                                topic_model.partial_fit_document_sentences,
                                embeddings,
                            )
                    elif task.method == TaskMethod.FINALIZE:
                        try:
                            logger.info("Finalizing topics (flushing and saving)")
                            await asyncio.to_thread(topic_model.flush)
                        finally:
                            logger.info("Topic finalization finished")
                            await client.publish_message(
                                config.topic_model_finished_channel,
                                task.id,
                            )

                    continue
        except Exception as e:
            print(f"Error in topic_model_worker: {e}")
            await asyncio.sleep(5)
