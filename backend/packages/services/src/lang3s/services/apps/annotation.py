import argparse
import asyncio
import base64
import io
import json
import os
import time
import uuid
from dataclasses import dataclass, field
from functools import partial
from threading import Thread
from typing import Any

import numpy as np
from lang3s.services.common.adapters import document_to_db
from lang3s.services.common.db import async_db_session, create_indexes, drop_indexes
from lang3s.services.common.event import EventType, publish_event
from lang3s.services.common.exceptions import NotFoundException
from lang3s.services.common.text_models import ANNOTATION_HNSW_INDEXES, TextAnnotationModel
from lang3s.services.domain.job.queue import redis_get_message_batch
from lang3s.services.domain.job.repository import JobRepository
from lang3s.services.domain.ontology.repository import db_ontology_provider
from lang3s.services.domain.topic.schemas import Task, TaskMethod
from pydantic import BaseModel, ValidationError
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from lang3s.core import config
from lang3s.core.extra.asyncio import run_sync
from lang3s.core.extra.typing import ShutdownEvent
from lang3s.core.formatters import format_duration
from lang3s.core.logger import get_logger
from lang3s.core.parallel import (
    Event,
    MultiprocessingManager,
    QueueSource,
)
from lang3s.core.parallel.core import JobCompleteEvent
from lang3s.core.redis import RedisAsyncClient, RedisClient
from lang3s.core.schema import File, Job, JobMessage, JobStatus, JobUpdateRequest
from lang3s.nlp.ontology import get_ontology, register_ontology_provider
from lang3s.nlp.pipeline import (
    Pipeline,
    build_pipeline,
    coref_pipeline_step,
    event_extraction_step,
    heavy_tagger_step,
    keyphrase_extraction_step,
    ner_pipeline_step,
)
from lang3s.nlp.pipeline.ner import get_ner_model
from lang3s.nlp.schema import Document


def get_local_logger():
    return get_logger("ANNOTATION_WORKER")


class AnnotationTask(BaseModel):
    job_id: int
    files: list[File]


@dataclass
class WorkerResult:
    """Result summary for a worker's processed annotation batch.

    Attributes:
        completed: Number of files successfully processed.
        failed: Number of files that failed processing.
        time_taken: Elapsed wall-clock seconds spent on the batch.
    """

    completed: int = field(default=0)
    failed: int = field(default=0)
    time_taken: float = field(default=0.0)

    @property
    def processed(self) -> int:
        return self.completed + self.failed

    def __iadd__(self, other: object) -> "WorkerResult":
        if isinstance(other, WorkerResult):
            self.completed += other.completed
            self.failed += other.failed
            self.time_taken += other.time_taken
            return self
        return NotImplemented


def _log_error(logger: Any, context: str, exc: Exception) -> None:
    if isinstance(exc, SQLAlchemyError):
        logger.error("%s: %s", context, type(exc).__name__)
    else:
        logger.exception("%s", context)


def _decode_pubsub_data(raw: Any) -> Any:
    if isinstance(raw, bytes):
        text = raw.decode("utf-8", errors="replace")
    elif isinstance(raw, str):
        text = raw
    else:
        return raw
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return text


def ontology_listener() -> None:
    logger = get_local_logger()
    while True:
        try:
            with RedisClient() as client:
                pubsub = client.subscribe(config.ontology_update_channel)
                try:
                    for message in pubsub.listen():
                        if message.get("type") == "message" and _decode_pubsub_data(message.get("data")) == "update":
                            logger.info("Updating ontology")
                            get_ontology(refresh=True)
                            get_ner_model().refresh()
                finally:
                    pubsub.close()
        except Exception as exc:
            logger.error("Redis ontology listener error: %s", type(exc).__name__)
            time.sleep(5)


pipeline: Pipeline | None = None


def init_annotation_worker() -> None:
    global pipeline
    logger = get_local_logger()
    pid = os.getpid()
    logger.info("Worker %d started.", pid)
    register_ontology_provider(db_ontology_provider)
    get_ontology(refresh=True)
    if pipeline is None:
        logger.info("Initializing NLP Pipeline (WORKER %d)", pid)
        pipeline = build_pipeline(
            steps=[
                heavy_tagger_step,
                ner_pipeline_step,
                coref_pipeline_step,
                event_extraction_step,
                keyphrase_extraction_step,
            ],
            task_runner="process",
            warmup=True,
        )
        logger.info("NLP Pipeline initialized (WORKER %d)", pid)
    thread = Thread(target=ontology_listener, daemon=True)
    thread.start()


async def send_annotations_to_analytics_db(job_id: int, docs: list[Document]) -> None:
    messages: list[JobMessage] = []
    for doc in docs:
        payload: list[dict[str, Any]] = [
            {
                "id": annotation.id,
                "content": annotation.coref.content,
                "normalized": annotation.coref.normalized,
                "type": annotation.type_,
                "mapping": annotation.mapping,
                "value": annotation.value,
                "sentence_id": annotation.sentence.id,
                "document_id": annotation.document_id,
                "metadata_json": annotation.metadata_json,
            }
            for annotation in doc.text.annotations
        ]
        messages.append(JobMessage(job_id=job_id, content={"payload": payload}))

    if messages:
        async with RedisAsyncClient() as redis_client:
            await redis_client.enqueue_many(config.analytics_update_queue_name, messages)


async def save_docs_to_db(docs: list[Document], session: AsyncSession) -> None:
    logger = get_local_logger()
    start_time = time.perf_counter()
    for doc in docs:
        session.add(document_to_db(doc))
    await session.commit()
    logger.info(
        "Wrote %d documents to the database: %s (WORKER %d)",
        len(docs),
        format_duration(start_time, time.perf_counter()),
        os.getpid(),
    )


async def send_to_topic_model(docs: list[Document]) -> None:
    tasks: list[Task] = []
    for doc in docs:
        current_batch = [s.embedding for s in doc.text.sentences if not s.is_stopword and s.embedding is not None]
        if not current_batch:
            continue
        embeddings = np.stack(current_batch)
        with io.BytesIO() as buf:
            np.save(buf, embeddings)
            buf.seek(0)
            tasks.append(
                Task(
                    method=TaskMethod.ADD,
                    data=base64.b64encode(buf.read()).decode("utf-8"),
                    id=doc.id,
                )
            )
    if tasks:
        async with RedisAsyncClient() as client:
            await client.enqueue_many(config.topic_model_queue_name, tasks)


def _run_pipeline(files: list[File], tasks: set[str] | None) -> list[Document]:
    if pipeline is None:
        raise RuntimeError("Pipeline is not initialized")
    return [
        doc
        for batch in pipeline(
            files,
            batch_size=len(files),
            max_workers=1,
            tasks=tasks,
        )
        for doc in batch
    ]


async def annotation_worker(event: Event[AnnotationTask]) -> Event[WorkerResult]:
    if not event.payload or not event.payload.files:
        return Event(payload=WorkerResult())

    pid = os.getpid()
    logger = get_local_logger()
    task = event.payload

    logger.info("Began processing %d files (WORKER %d)", len(task.files), pid)

    async with async_db_session() as session:
        global_start_time = time.perf_counter()
        job_repository: JobRepository | None = None
        job: Job | None = None

        try:
            job_repository = JobRepository(session)
            try:
                job = await job_repository.get(task.job_id)
            except NotFoundException:
                logger.error("Error getting Job: %s (WORKER %d)", task.job_id, pid)
                return Event(payload=WorkerResult())

            raw_tasks = job.metadata_json.get("tasks")
            tasks: set[str] | None = (
                {str(t) for t in raw_tasks} if isinstance(raw_tasks, (list, tuple, set)) else None
            )

            global_start_time = time.perf_counter()
            if pipeline is None:
                logger.error("Pipeline is not initialized (WORKER %d)", pid)
                return Event(payload=WorkerResult())

            docs = await asyncio.to_thread(_run_pipeline, task.files, tasks)

            logger.info(
                "Annotated %d documents: %s (WORKER %d)",
                len(docs),
                format_duration(global_start_time, time.perf_counter()),
                pid,
            )

            await save_docs_to_db(docs, session)
            await send_annotations_to_analytics_db(job.id, docs)
            await send_to_topic_model(docs)

            for doc in docs:
                doc.detach()

            updated_job = await job_repository.update(
                JobUpdateRequest(
                    id=job.id,
                    completed=len(task.files),
                ),
            )

            await publish_event(
                event_type=EventType.JOB_UPDATE,
                user_id=updated_job.user_id,
                payload=updated_job.model_dump(mode="json"),
            )

            return Event(
                payload=WorkerResult(
                    completed=len(task.files),
                    failed=0,
                    time_taken=time.perf_counter() - global_start_time,
                )
            )
        except KeyboardInterrupt:
            logger.info("KeyboardInterrupt in annotation_worker (WORKER %d)", pid)
            return Event(payload=WorkerResult())
        except Exception as exc:
            _log_error(logger, f"Annotation batch failed (WORKER {pid})", exc)
            await session.rollback()
            if job_repository is not None and job is not None:
                try:
                    updated_job = await job_repository.update(
                        JobUpdateRequest(
                            id=job.id,
                            failed=len(task.files),
                        ),
                    )
                    await publish_event(
                        event_type=EventType.JOB_UPDATE,
                        user_id=updated_job.user_id,
                        payload=updated_job.model_dump(mode="json"),
                    )
                except Exception as update_exc:
                    _log_error(
                        logger,
                        f"Failed to record batch failure for job {job.id} (WORKER {pid})",
                        update_exc,
                    )

            return Event(
                payload=WorkerResult(
                    failed=len(task.files),
                    time_taken=time.perf_counter() - global_start_time,
                )
            )


def poll_redis(
    shutdown_event: ShutdownEvent,
    queue: QueueSource[AnnotationTask],
    batch_size: int,
) -> None:
    logger = get_local_logger()
    active_jobs: set[int] = set()
    try:
        while not shutdown_event.is_set():
            try:
                with RedisClient() as client:
                    while not shutdown_event.is_set():
                        batch, completed_message = redis_get_message_batch(
                            config.annotation_queue_name,
                            batch_size=batch_size,
                            batch_timeout=10,
                            shutdown_event=shutdown_event,
                            redis_client=client,
                        )
                        if batch:
                            job_id = batch[0].job_id
                            files: list[File] = []
                            for msg in batch:
                                try:
                                    files.append(File.model_validate(msg.content))
                                except ValidationError:
                                    logger.warning("Skipping invalid file payload for job_id=%s", job_id)
                            if files:
                                if job_id not in active_jobs:
                                    try:
                                        run_sync(drop_indexes(TextAnnotationModel, list(ANNOTATION_HNSW_INDEXES)))
                                    except Exception as exc:
                                        _log_error(logger, f"Index drop failed for job {job_id}", exc)
                                    active_jobs.add(job_id)
                                task = AnnotationTask(job_id=job_id, files=files)
                                queue.put(Event(payload=task))

                        if completed_message is not None:
                            active_jobs.discard(completed_message.job_id)
                            queue.job_complete(completed_message.job_id)
                            continue

                        if not batch:
                            time.sleep(1)
            except KeyboardInterrupt:
                return
            except Exception as exc:
                _log_error(logger, "Redis poll error", exc)
                if not shutdown_event.is_set():
                    time.sleep(5)
    except KeyboardInterrupt:
        return


async def on_annotation_job_complete(event: JobCompleteEvent) -> None:
    logger = get_local_logger()

    logger.info("Constructing Indexes")
    try:
        await create_indexes(
            TextAnnotationModel,
            list(ANNOTATION_HNSW_INDEXES),
        )
        logger.info("Indexes created")
    except Exception as exc:
        _log_error(logger, f"Index creation failed for job {event.job_id}", exc)

    logger.info("Sending JobComplete message to analytics server")
    try:
        async with RedisAsyncClient() as redis_client:
            await redis_client.enqueue(
                config.analytics_update_queue_name,
                JobMessage(
                    job_id=event.job_id,
                    status=JobStatus.Completed,
                ),
            )
        logger.info("Sent JobComplete message to analytics server")
    except Exception as exc:
        _log_error(logger, f"Failed to send JobComplete message to analytics server (job_id={event.job_id})", exc)

    logger.info("Finalizing Topics")
    try:
        async with RedisAsyncClient() as redis_client:
            uid = uuid.uuid4().hex
            pubsub = await redis_client.subscribe(config.topic_model_finished_channel)
            try:
                await redis_client.enqueue(
                    config.topic_model_queue_name,
                    Task(
                        method=TaskMethod.FINALIZE,
                        data=None,
                        id=uid,
                    ),
                )
                deadline = time.monotonic() + config.topic_model_finalize_timeout
                while True:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        logger.warning(
                            "Timed out waiting for topic model finalization (job_id=%s, uid=%s)",
                            event.job_id,
                            uid,
                        )
                        break
                    msg = await pubsub.get_message(
                        ignore_subscribe_messages=True,
                        timeout=min(1.0, remaining),
                    )
                    if msg is None:
                        await asyncio.sleep(0.05)
                        continue
                    if msg.get("type") == "message" and _decode_pubsub_data(msg.get("data")) == uid:
                        break
            finally:
                await pubsub.unsubscribe(config.topic_model_finished_channel)
                await pubsub.aclose()
        logger.info("Topics finalized")
    except Exception as exc:
        _log_error(logger, f"Topic finalization failed (job_id={event.job_id})", exc)

    try:
        async with async_db_session() as session:
            repository = JobRepository(session)
            updated_job = await repository.update(
                JobUpdateRequest(
                    id=event.job_id,
                    status=JobStatus.Completed,
                ),
            )
            await publish_event(
                event_type=EventType.JOB_UPDATE,
                user_id=updated_job.user_id,
                payload=updated_job.model_dump(mode="json"),
            )
    except Exception as exc:
        _log_error(logger, f"Updating Job Status failed (job_id={event.job_id})", exc)

    logger.info("Job completed %s", event.job_id)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--num-workers",
        help="The number of worker processes to use",
        default=1,
        type=int,
    )
    parser.add_argument(
        "--batch-size",
        help="The number of documents to process in each worker process",
        default=150,
        type=int,
    )
    args = parser.parse_args()
    logger = get_logger("NLP")
    with MultiprocessingManager(workers=args.num_workers) as manager:
        q: QueueSource[AnnotationTask] = manager.create_queue(maxsize=args.num_workers)
        manager.submit(
            partial(poll_redis, batch_size=args.batch_size),
            queue=q,
        )
        running_total: WorkerResult = WorkerResult()
        r: Event[WorkerResult] | None = None
        for r in manager.imap(
            annotation_worker,
            q,
            init_worker=init_annotation_worker,
            on_job_complete=on_annotation_job_complete,
        ):
            if r and r.payload:
                running_total += r.payload
                docs_per_minute = (
                    (running_total.processed / running_total.time_taken * 60)
                    if running_total.time_taken > 0
                    else 0.0
                )
                logger.info(
                    "Processed %d documents (failed=%d, %.2f docs/minute)",
                    running_total.processed,
                    running_total.failed,
                    docs_per_minute,
                )


if __name__ == "__main__":
    main()
