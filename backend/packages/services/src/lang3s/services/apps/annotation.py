import argparse
import base64
import io
import os
import sys
import time
import traceback
from dataclasses import dataclass, field
from functools import partial
from threading import Thread

import numpy as np
import shortuuid
from lang3s.services.common.adapters import document_to_db
from lang3s.services.common.db import async_db_session, create_indexes
from lang3s.services.common.event import EventType, publish_event
from lang3s.services.common.exceptions import NotFoundException
from lang3s.services.common.text_models import TextAnnotationModel
from lang3s.services.domain.job.queue import redis_get_message_batch
from lang3s.services.domain.job.repository import JobRepository
from lang3s.services.domain.topic.schemas import Task
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from lang3s.core import config
from lang3s.core.extra.typing import ShutdownEvent
from lang3s.core.formatters import format_duration
from lang3s.core.logger import get_logger
from lang3s.core.parallel import (
    Event,
    MultiprocessingManager,
    QueueSource,
)
from lang3s.core.parallel.core import JobCompleteEvent
from lang3s.core.redis import RedisClient
from lang3s.core.schema import File, Job, JobMessage, JobStatus, JobUpdateRequest
from lang3s.nlp.ontology import get_ontology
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
    """
    Represents the result state of a worker's processing tasks.

    This class is a dataclass that encapsulates information about the number of
    completed and failed tasks, the currently active job ID (if any), and whether
    the most recent job has been completed.
    """

    completed: int = field(default=0)
    failed: int = field(default=0)
    time_taken: float = field(default=0.0)

    @property
    def processed(self):
        return self.completed + self.failed

    def __iadd__(self, other):
        if isinstance(other, WorkerResult):
            self.completed += other.completed
            self.failed += other.failed
            self.time_taken += other.time_taken
            return self
        return NotImplemented


def ontology_listener():
    logger = get_local_logger()
    while True:
        try:
            with RedisClient() as client:
                p = client.subscribe("")
                for message in p.listen():
                    if message["type"] == "message":
                        if message["data"] == "update":
                            logger.info("🛜 Updating ontology")
                            get_ontology(refresh=True)
                            get_ner_model().refresh()
        except Exception as e:
            logger.error(f"Redis link dropped: {e}")
            time.sleep(5)


pipeline: Pipeline | None = None


def init_annotation_worker():
    global pipeline
    logger = get_local_logger()
    pid = os.getpid()
    logger.info(f"👷🏻 Worker {pid} Started.")
    if pipeline is None:
        logger.info(f"🛜 Initializing NLP Pipeline (WORKER {pid})")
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
        logger.info(f"✅ NLP Pipeline Initialized (WORKER {pid})")
    thread = Thread(target=ontology_listener, daemon=True)
    thread.start()


def send_annotations_to_analytics_dob(job_id: int, docs: list[Document]) -> None:
    with RedisClient() as redis_client:
        for doc in docs:
            payload: list[dict] = []
            for annotation in doc.text.annotations:
                payload.append(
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
                )
            redis_client.enqueue(
                config.analytics_update_queue_name,
                JobMessage(
                    job_id=job_id,
                    content={"payload": payload},
                ),
            )


# def send_to_claim_processor(docs: list[Document]) -> None:
#     logger = get_local_logger()
#     with RedisClient() as redis_client:
#         for doc in docs:
#             try:
#                 claims = DocumentClaimRequest.create(doc)
#                 redis_client.enqueue(
#                     CLAIM_EXTRACT_QUEUE_NAME,
#                     claims.model_dump(),
#                 )
#                 for sentence in doc.text.sentences:
#                     if "claims" in sentence.metadata_json:
#                         sentence.metadata_json.pop("claims")
#             except Exception as e:
#                 logger.error(e, exc_info=True)

#         logger.info(f"Sent {len(docs)} documents to the claims queue.")


async def save_docs_to_db(docs: list[Document], session: AsyncSession) -> None:
    logger = get_local_logger()
    start_time = time.perf_counter()
    for doc in docs:
        session.add(document_to_db(doc))
    await session.commit()
    logger.info(
        f"Wrote {len(docs)} documents to the database: "
        f"{format_duration(start_time, time.perf_counter())} "
        f"(WORKER {os.getpid()})"
    )


# def save_documents_to_disk(job_id, docs: list[Document]) -> None:
#     def _write_doc_to_disk(doc: Document, redis_client: RedisClient) -> None:
#         doc_id = filestore.write_document(doc)
#         redis_client.enqueue(
#             DUCKDB_QUEUE_NAME,
#             JobMessage(
#                 job_id=job_id,
#                 content={"doc_id": doc_id},
#             ),
#         )

#     with ThreadPoolExecutor(max_workers=20) as executor:
#         with RedisClient() as client:
#             executor.map(partial(_write_doc_to_disk, redis_client=client), docs)


def send_to_topic_model(docs: list[Document]) -> None:
    with RedisClient() as client:
        for doc in docs:
            current_batch = [s.embedding for s in doc.text.sentences if not s.is_stopword and s.embedding is not None]
            embeddings = np.stack(current_batch)
            with io.BytesIO() as buf:
                np.save(buf, embeddings)
                buf.seek(0)
                client.enqueue(
                    config.topic_model_queue_name,
                    Task(
                        method="add",
                        data=base64.b64encode(buf.read()).decode("utf-8"),
                        id=doc.id,
                    ),
                )


async def annotation_worker(event: Event[AnnotationTask]) -> Event[WorkerResult]:
    if not event.payload:
        return Event(payload=WorkerResult())

    pid = os.getpid()
    logger = get_local_logger()
    task = event.payload

    logger.info(f"Began processing {len(task.files)} files (WORKER {pid})")

    async with async_db_session() as session:
        global_start_time = time.perf_counter()
        job_repository: JobRepository | None = None
        job: Job | None = None

        try:
            job_repository = JobRepository(session)
            try:
                job = await job_repository.get(task.job_id)
            except NotFoundException:
                logger.error(f"Error getting Job: {task.job_id} (WORKER {pid})")
                return Event(payload=WorkerResult())

            tasks = job.metadata_json.get("tasks", None)
            if tasks:
                tasks = set(tasks)  # type: ignore

            global_start_time = time.perf_counter()
            if pipeline is None:
                logger.error(f"Pipeline is not initialized (WORKER {pid})")
                return Event(payload=WorkerResult())

            docs = list(
                pipeline(
                    task.files,
                    batch_size=len(task.files),
                    max_workers=1,
                    tasks=tasks,
                )
            )

            logger.info(
                f"Annotated {len(docs)} documents: "
                f"{format_duration(global_start_time, time.perf_counter())} "
                f"(WORKER {pid})"
            )

            await save_docs_to_db(docs, session)
            # send_to_claim_processor(docs)
            send_annotations_to_analytics_dob(job.id, docs)
            send_to_topic_model(docs)

            # Ensure memory gets cleaned up
            # for doc in docs or []:
            #     doc.detach()

            await job_repository.update(
                JobUpdateRequest(
                    id=job.id,
                    completed=len(task.files),
                ),
            )
            job.completed += len(task.files)

            await publish_event(
                event_type=EventType.JOB_UPDATE,
                user_id=job.user_id,
                payload=job.model_dump(mode="json"),
            )

            return Event(
                payload=WorkerResult(
                    completed=len(task.files),
                    failed=0,
                    time_taken=time.perf_counter() - global_start_time,
                )
            )
        except KeyboardInterrupt:
            print("KeyboardInterrupt at process_batch")
            return Event(payload=WorkerResult())
        except Exception as e:
            logger.info(
                f"❌ Exception {str(e)} {format_duration(global_start_time, time.perf_counter())} (WORKER {pid})"
            )
            import traceback

            traceback.print_exc(file=sys.stdout)
            if job_repository:
                await job_repository.update(
                    JobUpdateRequest(
                        id=job.id,
                        failed=len(task.files),
                    ),
                )

            if job:
                job.failed += len(task.files)
                await publish_event(
                    event_type=EventType.JOB_UPDATE,
                    user_id=job.user_id,
                    payload=job.model_dump(mode="json"),
                )

            return Event(payload=WorkerResult(failed=len(task.files)))


def poll_redis(
    shutdown_event: ShutdownEvent,
    queue: QueueSource[Event[AnnotationTask]],
    batch_size: int,
):
    try:
        while not shutdown_event.is_set():
            batch, completed_message = redis_get_message_batch(
                config.annotation_queue_name,
                batch_size=batch_size,
                batch_timeout=10,
                shutdown_event=shutdown_event,
            )
            if batch:
                job_id = batch[0].job_id
                task = AnnotationTask(
                    job_id=job_id,
                    files=[File.model_validate(msg.content) for msg in batch],
                )
                queue.put(Event(payload=task))

            if completed_message:
                queue.job_complete(completed_message.job_id)
                continue

            time.sleep(1)
    except KeyboardInterrupt:
        return


async def on_annotation_job_complete(event: JobCompleteEvent):
    logger = get_local_logger()

    async with async_db_session(autocommit=True) as session:
        job_repository = JobRepository(session)
        while True:
            job = await job_repository.get(event.job_id)
            if (job.completed + job.failed) >= job.total:
                break
            time.sleep(5)

        await job_repository.update(JobUpdateRequest(id=event.job_id, total=20))

    logger.info("Constructing Indexes")
    try:
        await create_indexes(
            TextAnnotationModel,
            [
                "idx_text_annotations_embedding_hnsw",
                "ix_text_annotations_sentence_non_stopword_hnsw",
            ],
        )
        logger.info("Indexes created")
    except Exception as e:
        logger.error(f"Index creation failed ({e})")
        traceback.print_exc(file=sys.stdout)

    logger.info("Sending JobComplete message to analytics and claims server")
    try:
        with RedisClient() as redis_client:
            redis_client.enqueue(
                config.analytics_update_queue_name,
                JobMessage(
                    job_id=event.job_id,
                    status=JobStatus.Completed,
                ),
            )
            # redis_client.enqueue(
            #     CLAIM_EXTRACT_QUEUE_NAME,
            #     DocumentClaimRequest(
            #         documentId="job:complete",
            #         sentences=[],
            #     ).model_dump(),
            # )
        logger.info("Sent JobComplete message to analytics and claims server")
    except Exception as e:
        logger.error(f"Failed to send JobComplete message to analytics server ({e})")
        traceback.print_exc(file=sys.stdout)

    logger.info("Finalizing Topics")
    try:
        with RedisClient() as redis_client:
            uid = shortuuid.uuid()
            redis_client.enqueue(
                config.topic_model_queue_name,
                Task(
                    method="finalize",
                    data=None,
                    id=uid,
                ),
            )
            p = redis_client.subscribe(config.topic_model_finished_channel)
            for msg in p.listen():
                if msg.get("type") == "message":
                    data = msg.get("data").decode("utf-8")
                    if data == uid:
                        break
        logger.info("Topics finalized")
    except Exception as e:
        logger.error(f"Topic finalization failed ({e})")
        traceback.print_exc(file=sys.stdout)

    # logger.info("Generating corpus summary")
    # try:
    #     await corpus_summarization()
    #     logger.info("Corpus summary generated")
    # except Exception as e:
    #     logger.error(f"Corpus summary failed ({e})")
    #     traceback.print_exc(file=sys.stdout)

    # logger.info("Probing metadata")
    # try:
    #     await probe_metadata()
    #     logger.info("Probe metadata completed")
    # except Exception as e:
    #     logger.error(f"Probing metadata failed ({e})")
    #     traceback.print_exc(file=sys.stdout)

    try:
        async with async_db_session() as session:
            repository = JobRepository(session)
            await repository.update(
                JobUpdateRequest(
                    id=event.job_id,
                    status=JobStatus.Completed,
                ),
            )
            job = await repository.get(event.job_id)
            await publish_event(
                event_type=EventType.JOB_UPDATE,
                user_id=job.user_id,
                payload=job.model_dump(mode="json"),
            )

    except Exception as e:
        logger.error(f"Updating Job Status failed ({e})")
        traceback.print_exc(file=sys.stdout)

    async with async_db_session(autocommit=True) as session:
        job_repository = JobRepository(session)
        await job_repository.update(
            JobUpdateRequest(
                id=event.job_id,
                completed=20,
                status=JobStatus.Completed,
            )
        )

    logger.info(f"🏁 Job completed {event.job_id}")


def main():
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
                docs_per_minute = running_total.processed / running_total.time_taken * 60
                logger.info(
                    f"💬 Processed {running_total.processed} documents "
                    f"(failed={running_total.failed}), "
                    f"{docs_per_minute:.2f} docs/minute)"
                )


if __name__ == "__main__":
    main()
