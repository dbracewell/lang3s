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
from .search import SessionPerCallSearch

logger = get_logger(__name__)

READ_TOPICS_RETRY_DELAY = 5.0


async def _finalize(topic_model: Lang3sTopicModel) -> None:
    """Flush the model, save its topics and reducer, then recompute the sentence-topic assignments.

    Failures are logged so the caller can still publish.
    """
    logger.info("Finalizing topics (flushing and saving)")

    try:
        await asyncio.to_thread(topic_model.flush)
    except Exception:
        logger.exception("Failed to flush topics; skipping the topic write")
        return

    try:
        async with async_db_session() as write_session:
            await topic_model.write_topics(
                writer=TopicRepository(write_session).write_topics,
                search=SessionPerCallSearch(),
            )
    except Exception:
        logger.exception("Failed to write topics; keeping the in-memory topics")
        return

    try:
        await asyncio.to_thread(topic_model.save_reducer)
    except Exception:
        logger.exception("Failed to save the topic reducer")

    try:
        async with async_db_session() as session:
            await TopicRepository(session).recompute_sentence_topics()
    except Exception:
        logger.exception("Failed to recompute the sentence-topic assignments")


async def topic_model_worker():
    """
    Worker function to process topic modeling tasks.
    This function is designed to be run in an asynchronous context and will handle
    the retrieval and processing of data related to topic modeling.
    """
    topic_model = Lang3sTopicModel()
    while True:
        try:
            async with async_db_session() as session:
                await topic_model.read_topics(reader=TopicRepository(session).read_topics)
            break
        except Exception:
            logger.exception("Failed to read topics, retrying in %s seconds", READ_TOPICS_RETRY_DELAY)
            await asyncio.sleep(READ_TOPICS_RETRY_DELAY)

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
                            await _finalize(topic_model)
                        finally:
                            logger.info("Topic finalization finished")
                            await client.publish_message(
                                config.topic_model_finished_channel,
                                task.id,
                            )
                    elif task.method == TaskMethod.RESET:
                        try:
                            topic_model.reset()
                            logger.info("Topic model reset: dropped all topics and the reducer")
                        except Exception:
                            logger.exception("Failed to reset the topic model")

                    continue
        except Exception:
            logger.exception("Error in topic_model_worker")
            await asyncio.sleep(5)
