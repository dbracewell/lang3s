import argparse
import asyncio
import base64
import contextlib
import io
import json
import os
import signal
import time
import uuid
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from functools import partial
from pathlib import Path
from threading import Thread
from typing import Any

import numpy as np
from pydantic import BaseModel, ValidationError
from redis.exceptions import RedisError
from sqlalchemy import delete, func, select, update
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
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
    WorkerDiedError,
)
from lang3s.core.parallel.core import JobCompleteEvent
from lang3s.core.redis import RedisAsyncClient, RedisClient
from lang3s.core.schema import File, Job, JobCreateRequest, JobStatus, JobType, JobUpdateRequest
from lang3s.nlp.ontology import get_ontology, register_ontology_provider
from lang3s.nlp.pipeline.core import build_pipeline
from lang3s.nlp.pipeline.coref.pipeline_step import coref_pipeline_step
from lang3s.nlp.pipeline.event import event_extraction_step
from lang3s.nlp.pipeline.heavy_tagger import heavy_tagger_step
from lang3s.nlp.pipeline.keyword import keyphrase_extraction_step
from lang3s.nlp.pipeline.ner import get_ner_model, ner_pipeline_step
from lang3s.nlp.pipeline.typedefs import Pipeline
from lang3s.nlp.schema import Document
from lang3s.services.apps.annotation_control import ServiceLock, StopSignal, stop_children_when_needed
from lang3s.services.common.adapters import annotations_to_db, document_to_db
from lang3s.services.common.db import async_db_session, create_indexes, drop_indexes, session_manager
from lang3s.services.common.event import EventType, publish_event
from lang3s.services.common.exceptions import BadDataException, NotFoundException
from lang3s.services.common.text_models import (
    ANNOTATION_HNSW_INDEXES,
    DocumentModel,
    TextAnnotationModel,
    TextModel,
)
from lang3s.services.domain.analytics import export as analytics_export
from lang3s.services.domain.analytics import generations, snapshots
from lang3s.services.domain.analytics.rebuild import (
    ANALYTICS_LOCK_KEY,
    LOCK_TIMEOUT,
    REBUILD_JOB_NAME,
    PostgresAnnotationSource,
    run_rebuild,
)
from lang3s.services.domain.analytics.snapshots import publish_job_snapshot, write_batch_snapshot
from lang3s.services.domain.job.queue import AnnotationQueue, ClaimedBatch
from lang3s.services.domain.job.repository import JobRepository
from lang3s.services.domain.kb.rebuild import (
    KB_LOCK_KEY,
    load_documents_by_ids,
    record_job_document_ids,
    resolve_job_documents,
)
from lang3s.services.domain.kb.repository import KBRepository
from lang3s.services.domain.ontology.repository import db_ontology_provider
from lang3s.services.domain.topic.schemas import Task, TaskMethod


def get_local_logger():
    return get_logger("ANNOTATION_WORKER")


class AnnotationTask(BaseModel):
    job_id: int
    files: list[File]
    batch_id: str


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


@dataclass
class SaveResult:
    """Outcome of saving a batch of documents.

    Attributes:
        saved: Documents written to the database, in input order.
        failed: Documents rejected because their ID is duplicated in the batch or already exists, in input order.
    """

    saved: list[Document] = field(default_factory=list)
    failed: list[Document] = field(default_factory=list)


_MAX_LOGGED_IDS = 10


async def _save_one_by_one(candidates: list[tuple[int, Document]], session: AsyncSession) -> set[int]:
    rejected: set[int] = set()
    for idx, doc in candidates:
        try:
            async with session.begin_nested():
                session.add(document_to_db(doc))
                await session.flush()
        except IntegrityError:
            rejected.add(idx)
    return rejected


def _format_rejected_ids(docs: list[Document]) -> str:
    """Escape IDs with ``repr`` so they can't forge log lines, and cap how many are listed."""
    shown = ", ".join(repr(doc.id) for doc in docs[:_MAX_LOGGED_IDS])
    extra = len(docs) - _MAX_LOGGED_IDS
    return f"{shown} (+{extra} more)" if extra > 0 else shown


async def save_docs_to_db(docs: list[Document], session: AsyncSession) -> SaveResult:
    """Save documents, rejecting in-batch duplicates and IDs that already exist without failing the rest.

    The caller commits, so that the documents are stored together with the job's counts. A rollback in here undoes
    everything that was in the session before.
    """
    logger = get_local_logger()
    start_time = time.perf_counter()
    rejected: set[int] = set()
    seen: set[str] = set()
    candidates: list[tuple[int, Document]] = []
    for idx, doc in enumerate(docs):
        if doc.id in seen:
            rejected.add(idx)
        else:
            seen.add(doc.id)
            candidates.append((idx, doc))

    if candidates:
        candidate_ids = [doc.id for _, doc in candidates]
        result = await session.execute(select(DocumentModel.id).where(DocumentModel.id.in_(candidate_ids)))
        existing = set(result.scalars().all())
        rejected.update(idx for idx, doc in candidates if doc.id in existing)
        candidates = [(idx, doc) for idx, doc in candidates if doc.id not in existing]

    if candidates:
        try:
            for _, doc in candidates:
                session.add(document_to_db(doc))
            await session.flush()
        except IntegrityError as exc:
            _log_error(logger, f"Bulk document insert conflicted; retrying one by one (WORKER {os.getpid()})", exc)
            await session.rollback()
            rejected.update(await _save_one_by_one(candidates, session))

    save_result = SaveResult(
        saved=[doc for idx, doc in enumerate(docs) if idx not in rejected],
        failed=[doc for idx, doc in enumerate(docs) if idx in rejected],
    )
    if save_result.failed:
        logger.warning(
            "Rejected %d documents with duplicate or existing IDs: %s (WORKER %d)",
            len(save_result.failed),
            _format_rejected_ids(save_result.failed),
            os.getpid(),
        )
    logger.info(
        "Wrote %d documents to the database: %s (WORKER %d)",
        len(save_result.saved),
        format_duration(start_time, time.perf_counter()),
        os.getpid(),
    )
    return save_result


async def _replace_one(doc: Document, text_id: str, session: AsyncSession) -> None:
    """Replace one stored document's annotations and text embedding, and touch its ``updated_at``."""
    # Decrement/prune KB entities before deleting annotations so ON DELETE CASCADE does not hide affected rows.
    await KBRepository(session).remove_documents([doc.id], commit=False)
    await session.execute(delete(TextAnnotationModel).where(TextAnnotationModel.owner_id == text_id))
    for model in annotations_to_db(doc.text):
        model.owner_id = text_id
        model.document_id = doc.id
        session.add(model)
    await session.flush()
    await session.execute(update(TextModel).where(TextModel.id == text_id).values(embedding=doc.text.embedding))
    result = await session.execute(
        update(DocumentModel).where(DocumentModel.id == doc.id).values(updated_at=func.now())
    )
    if getattr(result, "rowcount", 0) == 0:
        raise LookupError("Document was deleted while it was being replaced")
    await session.commit()


async def replace_docs_in_db(docs: list[Document], session: AsyncSession) -> SaveResult:
    """Replace the annotations of existing documents, committing each document on its own.

    In-batch duplicates (after the first) and IDs that are not stored are failed and nothing is written for them. A
    document whose replacement fails is rolled back, keeps its previous annotations and is failed; the rest continue.
    The stored document and text rows (ID, title, content, metadata, ``created_at``) are kept.
    """
    logger = get_local_logger()
    start_time = time.perf_counter()
    rejected: set[int] = set()
    seen: set[str] = set()
    candidates: list[tuple[int, Document]] = []
    for idx, doc in enumerate(docs):
        if doc.id in seen:
            rejected.add(idx)
        else:
            seen.add(doc.id)
            candidates.append((idx, doc))

    text_ids: dict[str, str] = {}
    if candidates:
        candidate_ids = [doc.id for _, doc in candidates]
        result = await session.execute(
            select(TextModel.document_id, TextModel.id).where(TextModel.document_id.in_(candidate_ids))
        )
        text_ids = {document_id: text_id for document_id, text_id in result.all()}

    for idx, doc in candidates:
        text_id = text_ids.get(doc.id)
        if text_id is None:
            rejected.add(idx)
            continue
        try:
            await _replace_one(doc, text_id, session)
        except Exception as exc:
            _log_error(logger, f"Replacing document {doc.id!r} failed (WORKER {os.getpid()})", exc)
            await session.rollback()
            rejected.add(idx)

    save_result = SaveResult(
        saved=[doc for idx, doc in enumerate(docs) if idx not in rejected],
        failed=[doc for idx, doc in enumerate(docs) if idx in rejected],
    )
    if save_result.failed:
        logger.warning(
            "Failed to replace %d documents (duplicate, unknown or failing IDs): %s (WORKER %d)",
            len(save_result.failed),
            _format_rejected_ids(save_result.failed),
            os.getpid(),
        )
    logger.info(
        "Replaced %d documents in the database: %s (WORKER %d)",
        len(save_result.saved),
        format_duration(start_time, time.perf_counter()),
        os.getpid(),
    )
    return save_result


def _topic_tasks(docs: list[Document]) -> list[Task]:
    """The tasks that add the documents' sentences to the topic model."""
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
    return tasks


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


_MAX_ATTEMPTS = 3
"""How often a batch is processed when the service crashes each time. After that, its documents count as failed."""


def _with_annotation_queue[T](use: Callable[[AnnotationQueue], T]) -> T:
    with RedisClient() as client:
        return use(AnnotationQueue(client, config.annotation_queue_name))


async def _start_batch(logger: Any, batch_id: str) -> int:
    """Count an attempt to process the batch. Without Redis, assume that it is the first."""
    try:
        return await asyncio.to_thread(_with_annotation_queue, lambda queue: queue.start(batch_id))
    except Exception as exc:
        _log_error(logger, f"Failed to count the attempt to process batch {batch_id}", exc)
        return 1


async def _finish_batch(logger: Any, batch_id: str, topic_tasks: list[Task] | None = None) -> None:
    """Take the batch out of the queue and send its topic tasks in the same step.

    If that fails, the batch stays in progress and is looked at again after a restart.
    """
    then_enqueue = (config.topic_model_queue_name, topic_tasks) if topic_tasks else None
    try:
        await asyncio.to_thread(_with_annotation_queue, lambda queue: queue.finish(batch_id, then_enqueue))
    except Exception as exc:
        _log_error(logger, f"Failed to finish batch {batch_id} and send its documents to the topic model", exc)


async def _publish_job(logger: Any, job: Job) -> None:
    try:
        await publish_event(
            event_type=EventType.JOB_UPDATE,
            user_id=job.user_id,
            payload=job.model_dump(mode="json"),
        )
    except Exception as exc:
        _log_error(logger, f"Failed to publish job update event for job {job.id} (WORKER {os.getpid()})", exc)


async def _fail_batch(logger: Any, repository: JobRepository, task: AnnotationTask) -> WorkerResult:
    """Count all documents of the batch as failed and finish it.

    If the count cannot be stored, the batch stays in progress and is processed again after a restart.
    """
    failed = len(task.files)
    try:
        job = await repository.record_batch(task.job_id, task.batch_id, saved_ids=[], completed=0, failed=failed)
    except NotFoundException:
        logger.info("Job %s was deleted; dropping its batch (WORKER %d)", task.job_id, os.getpid())
        await _finish_batch(logger, task.batch_id)
        return WorkerResult()
    except Exception as exc:
        _log_error(logger, f"Failed to record batch failure for job {task.job_id} (WORKER {os.getpid()})", exc)
        return WorkerResult(failed=failed)
    await _publish_job(logger, job)
    await _finish_batch(logger, task.batch_id)
    return WorkerResult(failed=failed)


async def _pass_on_saved_docs(logger: Any, job: Job, batch_id: str, saved_ids: list[str], docs: list[Document]) -> None:
    """Do what follows once a batch is saved: KB, analytics, topics. Then finish the batch.

    Safe to repeat until the batch is finished. Errors are logged and never turn saved documents into failures.
    """
    pid = os.getpid()
    if saved_ids:
        try:
            await record_job_document_ids(job.id, saved_ids)
        except Exception as exc:
            _log_error(logger, f"Failed to record KB document IDs for job {job.id} (WORKER {pid})", exc)
    topic_tasks: list[Task] = []
    # Reannotation jobs leave topics alone and refresh analytics with a rebuild once the job completes.
    if docs and job.type_ != JobType.Reannotation:
        try:
            await asyncio.to_thread(write_batch_snapshot, config.analytics_data_dir, job.id, docs, batch_id=batch_id)
        except Exception as exc:
            _log_error(logger, f"Failed to write analytics snapshot for job {job.id} (WORKER {pid})", exc)
        try:
            topic_tasks = _topic_tasks(docs)
        except Exception as exc:
            _log_error(logger, f"Failed to prepare documents for the topic model for job {job.id} (WORKER {pid})", exc)
    await _finish_batch(logger, batch_id, topic_tasks)


async def _repeat_after_save(logger: Any, session: AsyncSession, job: Job, batch_id: str, saved_ids: list[str]) -> None:
    """Continue a batch that a previous run of the service saved, but did not finish."""
    logger.info("Batch %s of job %s is saved already; repeating only what follows", batch_id, job.id)
    try:
        docs = await load_documents_by_ids(session, saved_ids) if job.type_ != JobType.Reannotation else []
    except Exception as exc:
        _log_error(logger, f"Failed to load the documents of saved batch {batch_id}", exc)
        return
    await _pass_on_saved_docs(logger, job, batch_id, saved_ids, docs)


async def annotation_worker(event: Event[AnnotationTask]) -> Event[WorkerResult]:
    """Annotate, save and pass on one batch.

    The documents, the job's counts and the record of the batch are committed together, so a batch that is repeated
    after a restart is either processed from the start or only passed on. An interrupted batch stays in the queue.

    For reannotation, only the counts and the record are committed together. The documents are replaced and committed
    one by one before that, which is harmless to repeat.
    """
    if not event.payload or not event.payload.files:
        return Event(payload=WorkerResult())

    pid = os.getpid()
    logger = get_local_logger()
    task = event.payload

    logger.info("Began processing %d files (WORKER %d)", len(task.files), pid)
    attempt = await _start_batch(logger, task.batch_id)

    async with async_db_session() as session:
        global_start_time = time.perf_counter()
        repository = JobRepository(session)
        try:
            job = await repository.get(task.job_id)
            saved_ids = await repository.saved_batch_ids(task.batch_id)
        except NotFoundException:
            logger.error("Error getting Job: %s (WORKER %d)", task.job_id, pid)
            await _finish_batch(logger, task.batch_id)
            return Event(payload=WorkerResult())
        except Exception as exc:
            # The batch stays in progress, because nothing can be recorded without the database.
            _log_error(logger, f"Loading job {task.job_id} failed (WORKER {pid})", exc)
            return Event(payload=WorkerResult(failed=len(task.files)))

        if job.status.is_completed():
            logger.info("Skipping batch for %s job %s (WORKER %d)", job.status.value, task.job_id, pid)
            await _finish_batch(logger, task.batch_id)
            return Event(payload=WorkerResult())

        if saved_ids is not None:
            await _repeat_after_save(logger, session, job, task.batch_id, saved_ids)
            return Event(payload=WorkerResult())

        if attempt > _MAX_ATTEMPTS:
            logger.error(
                "The service crashed %d times on batch %s of job %s; counting its %d documents as failed",
                attempt - 1,
                task.batch_id,
                task.job_id,
                len(task.files),
            )
            return Event(payload=await _fail_batch(logger, repository, task))

        raw_tasks = job.metadata_json.get("tasks")
        tasks: set[str] | None = {str(t) for t in raw_tasks} if isinstance(raw_tasks, (list, tuple, set)) else None

        try:
            docs = await asyncio.to_thread(_run_pipeline, task.files, tasks)

            logger.info(
                "Annotated %d documents: %s (WORKER %d)",
                len(docs),
                format_duration(global_start_time, time.perf_counter()),
                pid,
            )

            if job.type_ == JobType.Reannotation:
                save_result = await replace_docs_in_db(docs, session)
            else:
                save_result = await save_docs_to_db(docs, session)
            saved_ids = [doc.id for doc in save_result.saved]
            failed = len(save_result.failed)
            completed = len(task.files) - failed
            updated_job = await repository.record_batch(
                task.job_id, task.batch_id, saved_ids=saved_ids, completed=completed, failed=failed
            )
        except Exception as exc:
            await session.rollback()
            if not isinstance(exc, NotFoundException):  # The job was deleted meanwhile, which is not an error.
                _log_error(logger, f"Annotation batch failed (WORKER {pid})", exc)
            result = await _fail_batch(logger, repository, task)
            result.time_taken = time.perf_counter() - global_start_time
            return Event(payload=result)

        # The documents are committed from here on: later errors never turn saved files into failures.
        await _pass_on_saved_docs(logger, job, task.batch_id, saved_ids, save_result.saved)
        await _publish_job(logger, updated_job)

        for doc in docs:
            doc.detach()

        return Event(
            payload=WorkerResult(
                completed=completed,
                failed=failed,
                time_taken=time.perf_counter() - global_start_time,
            )
        )


async def _get_job(job_id: int) -> Job:
    async with async_db_session() as session:
        return await JobRepository(session).get(job_id)


async def _fail_idle_job(job_id: int) -> None:
    async with async_db_session() as session:
        updated_job = await JobRepository(session).update(JobUpdateRequest(id=job_id, status=JobStatus.Failed))
        await publish_event(
            event_type=EventType.JOB_UPDATE,
            user_id=updated_job.user_id,
            payload=updated_job.model_dump(mode="json"),
        )


async def _mark_running(job_id: int) -> None:
    """Set a Waiting job Running and publish the update; a job in any other status is left alone."""
    async with async_db_session() as session:
        repository = JobRepository(session)
        job = await repository.get(job_id)
        if job.status != JobStatus.Waiting:
            return
        updated_job = await repository.update(JobUpdateRequest(id=job_id, status=JobStatus.Running))
    await publish_event(
        event_type=EventType.JOB_UPDATE,
        user_id=updated_job.user_id,
        payload=updated_job.model_dump(mode="json"),
    )


@dataclass
class _JobTracker:
    """Poller-side state for annotation jobs whose HNSW indexes are dropped.

    Attributes:
        logger: Logger for job lifecycle messages.
        active_jobs: Jobs that have had batches dispatched and still hold the indexes dropped.
        last_batch_at: Monotonic time of the last dispatched batch for each active job.
        stopped_jobs: Cancelled, completed, deleted or timed-out jobs whose remaining batches are skipped.
    """

    logger: Any
    active_jobs: set[int] = field(default_factory=set)
    last_batch_at: dict[int, float] = field(default_factory=dict)
    stopped_jobs: set[int] = field(default_factory=set)

    def stop_reason(self, job_id: int) -> str | None:
        """Return why a job should stop (it ended or was deleted), or ``None`` to keep going (fail-open)."""
        try:
            job = run_sync(_get_job(job_id))
        except NotFoundException:
            return "deleted"
        except Exception as exc:
            _log_error(self.logger, f"Job lookup failed for job {job_id}", exc)
            return None
        return job.status.value if job.status.is_completed() else None

    def should_skip(self, job_id: int) -> bool:
        if job_id in self.stopped_jobs:
            return True
        reason = self.stop_reason(job_id)
        if reason is None:
            return False
        self.logger.info("Skipping remaining batches for %s job %s", reason, job_id)
        self.stop(job_id)
        return True

    def stop(self, job_id: int) -> None:
        self.stopped_jobs.add(job_id)
        self.release(job_id)

    def release(self, job_id: int) -> None:
        """Forget a job and recreate the indexes once no other job holds them dropped."""
        self.last_batch_at.pop(job_id, None)
        if job_id not in self.active_jobs:
            return
        self.active_jobs.discard(job_id)
        if self.active_jobs:
            return
        try:
            run_sync(create_indexes(TextAnnotationModel, list(ANNOTATION_HNSW_INDEXES)))
        except Exception as exc:
            _log_error(self.logger, f"Index creation failed after job {job_id} stopped", exc)

    def activate(self, job_id: int) -> None:
        if job_id not in self.active_jobs:
            try:
                run_sync(_mark_running(job_id))
            except Exception as exc:
                _log_error(self.logger, f"Marking job {job_id} running failed", exc)
            try:
                run_sync(drop_indexes(TextAnnotationModel, list(ANNOTATION_HNSW_INDEXES)))
            except Exception as exc:
                _log_error(self.logger, f"Index drop failed for job {job_id}", exc)
            self.active_jobs.add(job_id)

    def dispatched(self, job_id: int) -> None:
        """Start the idle clock once the batch has actually been handed to the workers."""
        self.last_batch_at[job_id] = time.monotonic()

    def check_active_jobs(self) -> None:
        """Release active jobs that were cancelled, failed or deleted, even when no more batches arrive for them."""
        for job_id in list(self.active_jobs):
            self.should_skip(job_id)

    def expire_idle_jobs(self) -> None:
        now = time.monotonic()
        timeout = config.annotation_job_idle_timeout
        for job_id in [j for j, seen in self.last_batch_at.items() if now - seen > timeout]:
            self.logger.warning(
                "Annotation job %s received no batch for %.0f seconds; marking it failed", job_id, timeout
            )
            try:
                run_sync(_fail_idle_job(job_id))
            except Exception as exc:
                _log_error(self.logger, f"Failed to mark idle job {job_id} as failed", exc)
            self.stop(job_id)


def _finish_in_queue(logger: Any, context: str, finish: Callable[[], None]) -> None:
    """Remove a batch or marker that needs no work. If that fails, a restart finds it again and repeats this."""
    try:
        finish()
    except Exception as exc:
        _log_error(logger, f"Removing {context} from the annotation queue failed", exc)


def _dispatch(
    logger: Any,
    tracker: _JobTracker,
    annotation_queue: AnnotationQueue,
    queue: QueueSource[AnnotationTask],
    batch: ClaimedBatch,
) -> None:
    """Hand a batch to the workers, followed by the job's completion if the batch is its last one.

    What needs no work is finished right here: batches without a valid file and all that belongs to a job that ended.
    """
    job_id = batch.job_id
    if batch.messages:
        files: list[File] = []
        if not tracker.should_skip(job_id):
            for msg in batch.messages:
                try:
                    files.append(File.model_validate(msg.content))
                except ValidationError:
                    logger.warning("Skipping invalid file payload for job_id=%s", job_id)
        if files:
            tracker.activate(job_id)
            queue.put(Event(payload=AnnotationTask(job_id=job_id, files=files, batch_id=batch.batch_id)))
            tracker.dispatched(job_id)
        else:
            _finish_in_queue(logger, f"batch {batch.batch_id}", lambda: annotation_queue.finish(batch.batch_id))

    if batch.completed:
        if tracker.should_skip(job_id):
            _finish_in_queue(logger, f"the end of job {job_id}", lambda: annotation_queue.finish_job(job_id))
        else:
            tracker.active_jobs.discard(job_id)
            tracker.last_batch_at.pop(job_id, None)
            queue.job_complete(job_id)


def poll_redis(
    shutdown_event: ShutdownEvent,
    queue: QueueSource[AnnotationTask],
    batch_size: int,
) -> None:
    """Hand the batches of the annotation queue to the workers, first those that the previous run did not finish."""
    logger = get_local_logger()
    tracker = _JobTracker(logger=logger)
    recovered: deque[ClaimedBatch] | None = None
    try:
        while not shutdown_event.is_set():
            try:
                with RedisClient() as client:
                    annotation_queue = AnnotationQueue(client, config.annotation_queue_name)
                    # Only once: later on, unfinished batches are those that the workers have.
                    if recovered is None:
                        recovered = deque(annotation_queue.recover())
                        if recovered:
                            logger.info("Continuing with %d unfinished batches", len(recovered))
                    while not shutdown_event.is_set():
                        if recovered:
                            batch = recovered.popleft()
                        else:
                            batch = annotation_queue.next_batch(
                                batch_size, batch_timeout=10, shutdown_event=shutdown_event
                            )
                        if batch is not None:
                            _dispatch(logger, tracker, annotation_queue, queue, batch)

                        tracker.check_active_jobs()
                        tracker.expire_idle_jobs()

                        if batch is None:
                            time.sleep(1)
            except KeyboardInterrupt:
                return
            except Exception as exc:
                _log_error(logger, "Redis poll error", exc)
                if not shutdown_event.is_set():
                    time.sleep(5)
    except KeyboardInterrupt:
        return


_LOCK_TOKEN_PREFIX = "annotation-service:"
"""Start of the tokens of the analytics and KB locks that this service takes."""


def _lock_token() -> str:
    return f"{_LOCK_TOKEN_PREFIX}{os.urandom(16).hex()}"


def _release_abandoned_locks(client: RedisClient) -> None:
    """Release the analytics and KB locks that a stopped annotation service left behind.

    They live for minutes, and the job that is continued now would wait for them.
    """
    for name in (ANALYTICS_LOCK_KEY, KB_LOCK_KEY):
        try:
            client.release_abandoned_lock(name, _LOCK_TOKEN_PREFIX)
        except RedisError as exc:
            get_logger("NLP").warning("Could not release the abandoned lock %s: %s", name, type(exc).__name__)


async def _get_completed_job(logger: Any, job_id: int) -> Job | None:
    try:
        async with async_db_session() as session:
            return await JobRepository(session).get(job_id)
    except Exception as exc:
        _log_error(logger, f"Loading completed job {job_id} failed", exc)
        return None


async def _publish_analytics_snapshot(logger: Any, job_id: int) -> None:
    logger.info("Publishing analytics snapshot")
    try:
        # Hold the lock that analytics rebuilds hold, so a publish never lands in a generation being replaced.
        async with RedisAsyncClient() as redis_client:
            lock = redis_client.lock(ANALYTICS_LOCK_KEY, timeout=LOCK_TIMEOUT, blocking_timeout=None)
            await lock.acquire(token=_lock_token())
            try:
                published = await asyncio.to_thread(publish_job_snapshot, config.analytics_data_dir, job_id)
            finally:
                await lock.release()
        if published is None:
            logger.info("No analytics snapshot to publish (job_id=%s)", job_id)
        else:
            logger.info("Published analytics snapshot (job_id=%s)", job_id)
    except Exception as exc:
        _log_error(logger, f"Failed to publish analytics snapshot (job_id={job_id})", exc)


async def _finalize_topics(logger: Any, job_id: int) -> None:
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
                            job_id,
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
        _log_error(logger, f"Topic finalization failed (job_id={job_id})", exc)


async def _to_thread_to_completion[T](fn: Callable[..., T], *args: Any) -> T:
    """Run ``fn(*args)`` in a worker thread; when cancelled, wait for the thread to finish, then re-raise.

    So no thread is still writing to the analytics directory once the caller cleans up and releases the lock.
    """
    task = asyncio.ensure_future(asyncio.to_thread(fn, *args))
    try:
        return await asyncio.shield(task)
    except asyncio.CancelledError:
        with contextlib.suppress(Exception):
            await task
        raise


async def _replace_topics_from_postgres(root: Path, batch_size: int, lock: Any) -> Path | None:
    """Replace the current generation's topics with the sentence topics in Postgres (see ``replace_topics_dir``).

    The rows are read in batches of ``batch_size`` documents, each in its own short-lived session, and every batch is
    written in a worker thread to a new hidden topics directory, which is then swapped in with
    ``snapshots.swap_topics_dir``. ``lock`` (held) is extended after every batch. On any error or cancellation, the new
    directory is deleted before this returns, and the ``topics`` link is left as it was.

    Returns:
        The new directory, or ``None`` when there is no current generation (nothing is written).
    """
    generation = await _to_thread_to_completion(generations.current_generation_dir, root)
    if generation is None:
        return None
    source = PostgresAnnotationSource(async_db_session)
    target = await _to_thread_to_completion(snapshots.new_topics_dir, generation)
    try:
        async for document_ids in source.document_id_batches(batch_size):
            rows = await source.sentence_topic_rows(document_ids)
            await _to_thread_to_completion(snapshots.write_topic_rows, target, rows)
            await lock.extend(LOCK_TIMEOUT, replace_ttl=True)
        await _to_thread_to_completion(snapshots.swap_topics_dir, generation, target)
    except BaseException:
        await asyncio.shield(asyncio.to_thread(snapshots.discard_topics_dir, generation, target))
        raise
    return target


async def _publish_topics_snapshot(logger: Any, job_id: int) -> None:
    """Replace the analytics topics directory after topic finalization, holding the analytics lock.

    The lock is extended once per batch. Errors are logged, never raised, and leave the previous topics directory in
    place; a failure to release the lock is logged on its own and never hides the original error.
    """
    logger.info("Publishing analytics topics")
    try:
        # Hold the lock that analytics rebuilds hold, so the topics never land in a generation being replaced.
        async with RedisAsyncClient() as redis_client:
            lock = redis_client.lock(ANALYTICS_LOCK_KEY, timeout=LOCK_TIMEOUT, blocking_timeout=None)
            await lock.acquire(token=_lock_token())
            try:
                replaced = await _replace_topics_from_postgres(
                    config.analytics_data_dir, config.analytics_rebuild_batch_size, lock
                )
            finally:
                try:
                    await lock.release()
                except Exception as exc:
                    _log_error(logger, f"Failed to release the analytics lock after topics (job_id={job_id})", exc)
        if replaced is None:
            logger.info("No analytics generation to publish topics to (job_id=%s)", job_id)
        else:
            logger.info("Published analytics topics (job_id=%s)", job_id)
    except Exception as exc:
        _log_error(logger, f"Failed to publish analytics topics (job_id={job_id})", exc)


async def _rebuild_analytics(logger: Any, job: Job) -> None:
    """Run an analytics rebuild owned by ``job``'s user, waiting for a running rebuild to finish first."""
    logger.info("Rebuilding analytics after reannotation job %s", job.id)
    try:
        async with RedisAsyncClient() as redis_client:
            lock = redis_client.lock(ANALYTICS_LOCK_KEY, timeout=LOCK_TIMEOUT, blocking_timeout=None)
            await lock.acquire(token=_lock_token())
            # Until run_rebuild takes over the lock (it always releases it), any error or cancellation releases it.
            try:
                async with async_db_session() as session:
                    rebuild_job = await JobRepository(session).create(
                        JobCreateRequest(name=REBUILD_JOB_NAME, type_=JobType.AnalyticsUpdate), job.user_id
                    )
                try:
                    await publish_event(
                        event_type=EventType.JOB_UPDATE,
                        user_id=rebuild_job.user_id,
                        payload=rebuild_job.model_dump(mode="json"),
                        client=redis_client,
                    )
                except Exception as exc:
                    _log_error(logger, f"Failed to publish the event for analytics rebuild job {rebuild_job.id}", exc)
            except BaseException:
                await lock.release()
                raise
            await run_rebuild(
                rebuild_job,
                lock,
                root=config.analytics_data_dir,
                batch_size=config.analytics_rebuild_batch_size,
                session_factory=async_db_session,
                redis_client=redis_client,
            )
    except Exception as exc:
        _log_error(logger, f"Analytics rebuild after reannotation job {job.id} failed", exc)


_background_tasks: set[asyncio.Task[None]] = set()
"""Strong references to running background rebuild tasks, so they are not garbage collected mid-run."""


def _schedule_rebuild(logger: Any, job: Job) -> None:
    """Start the analytics rebuild in the background on the running loop and return at once.

    The job-complete handler runs inside the workers' barrier, which must not wait for the lock or the rebuild.
    The handler runs on the persistent ``run_sync`` loop, which outlives the call, so the task keeps running.
    """
    task = asyncio.get_running_loop().create_task(_rebuild_analytics(logger, job))
    _background_tasks.add(task)
    task.add_done_callback(_background_tasks.discard)


async def _resolve_kb(logger: Any, job_id: int, *, reannotation: bool) -> list[str]:
    """Incrementally resolve only the job's saved documents into the KB, isolating errors from job completion."""
    logger.info("Resolving Knowledge Base entities (job_id=%s, reannotation=%s)", job_id, reannotation)
    resolved_ids: list[str] = []
    try:
        await resolve_job_documents(
            job_id,
            reannotation=reannotation,
            session_factory=async_db_session,
            redis_client_factory=RedisAsyncClient,
            resolved_ids=resolved_ids,
            lock_token=_lock_token(),
        )
        logger.info("Knowledge Base resolution completed (job_id=%s)", job_id)
        return resolved_ids
    except Exception as exc:
        _log_error(logger, f"KB resolution failed (job_id={job_id})", exc)
        return []


async def _publish_kb_snapshot(logger: Any, job_id: int, doc_ids: list[str]) -> None:
    """Publish only ``job_id``'s KB mentions and atomically refresh ``kb/entities`` under ``ANALYTICS_LOCK_KEY``."""
    if not doc_ids:
        return
    logger.info("Publishing KB analytics snapshot (job_id=%s)", job_id)
    try:
        async with RedisAsyncClient() as redis_client:
            lock = redis_client.lock(ANALYTICS_LOCK_KEY, timeout=LOCK_TIMEOUT, blocking_timeout=None)
            await lock.acquire(token=_lock_token())
            try:
                generation = await _to_thread_to_completion(
                    generations.current_generation_dir, config.analytics_data_dir
                )
                if generation is None:
                    return
                batch_size = config.analytics_rebuild_batch_size
                for start in range(0, len(doc_ids), batch_size):
                    chunk = doc_ids[start : start + batch_size]
                    async with async_db_session() as session:
                        mention_rows = await analytics_export.kb_mention_rows(session, chunk)
                    if mention_rows:
                        await _to_thread_to_completion(
                            snapshots.write_kb_job_mentions,
                            config.analytics_data_dir,
                            job_id,
                            mention_rows,
                        )
                    await lock.extend(LOCK_TIMEOUT, replace_ttl=True)

                entities_target = await _to_thread_to_completion(snapshots.new_kb_entities_dir, generation)
                try:
                    last_id: int | None = None
                    while True:
                        async with async_db_session() as session:
                            ent_ids = await analytics_export.kb_entity_id_page(session, batch_size, after=last_id)
                        if not ent_ids:
                            break
                        async with async_db_session() as session:
                            ent_rows = await analytics_export.kb_entity_rows(session, ent_ids)
                        if ent_rows:
                            await _to_thread_to_completion(snapshots.write_kb_entity_rows, entities_target, ent_rows)
                        await lock.extend(LOCK_TIMEOUT, replace_ttl=True)
                        if len(ent_ids) < batch_size:
                            break
                        last_id = ent_ids[-1]
                    await _to_thread_to_completion(snapshots.swap_kb_entities_dir, generation, entities_target)
                except BaseException:
                    await asyncio.shield(
                        asyncio.to_thread(snapshots.discard_kb_entities_dir, generation, entities_target)
                    )
                    raise
            finally:
                try:
                    await lock.release()
                except Exception as exc:
                    _log_error(logger, f"Failed to release the analytics lock after KB snapshot (job_id={job_id})", exc)
        logger.info("Published KB analytics snapshot (job_id=%s)", job_id)
    except Exception as exc:
        _log_error(logger, f"Failed to publish KB analytics snapshot (job_id={job_id})", exc)


async def on_annotation_job_complete(event: JobCompleteEvent) -> None:
    logger = get_local_logger()
    job = await _get_completed_job(logger, event.job_id)

    logger.info("Constructing Indexes")
    try:
        await create_indexes(
            TextAnnotationModel,
            list(ANNOTATION_HNSW_INDEXES),
        )
        logger.info("Indexes created")
    except Exception as exc:
        _log_error(logger, f"Index creation failed for job {event.job_id}", exc)

    # Reannotation jobs leave topics alone and refresh analytics with a full rebuild instead of a snapshot. When the
    # job could not be loaded, publishing is harmless (a reannotation job has no snapshot) but FINALIZE is skipped.
    reannotation = job is not None and job.type_ == JobType.Reannotation
    resolved_kb_docs = await _resolve_kb(logger, event.job_id, reannotation=reannotation)
    if not reannotation:
        await _publish_analytics_snapshot(logger, event.job_id)
        if resolved_kb_docs:
            await _publish_kb_snapshot(logger, event.job_id, resolved_kb_docs)
    if job is not None and not reannotation:
        await _finalize_topics(logger, event.job_id)
        await _publish_topics_snapshot(logger, event.job_id)

    completed_job: Job | None = None
    try:
        async with async_db_session() as session:
            repository = JobRepository(session)
            updated_job = await repository.update(
                JobUpdateRequest(
                    id=event.job_id,
                    status=JobStatus.Completed,
                ),
            )
            completed_job = updated_job
        has_ended = True
    except Exception as exc:
        _log_error(logger, f"Updating Job Status failed (job_id={event.job_id})", exc)
        # Deleted or cancelled meanwhile.
        has_ended = isinstance(exc, (NotFoundException, BadDataException))

    if completed_job is not None:
        await _publish_job(logger, completed_job)
    # Otherwise the completion marker stays in the queue, so the next start of the service tries again.
    if has_ended:
        await _forget_job(logger, event.job_id)

    logger.info("Job completed %s", event.job_id)

    rebuild_for = job if job is not None else completed_job
    if rebuild_for is not None and rebuild_for.type_ == JobType.Reannotation:
        _schedule_rebuild(logger, rebuild_for)


async def _forget_job(logger: Any, job_id: int) -> None:
    """Remove what is only needed to continue the job after a restart."""
    try:
        await asyncio.to_thread(_with_annotation_queue, lambda queue: queue.finish_job(job_id))
    except Exception as exc:
        _log_error(logger, f"Removing the end of job {job_id} from the annotation queue failed", exc)
    try:
        async with async_db_session() as session:
            await JobRepository(session).delete_batches(job_id)
    except Exception as exc:
        _log_error(logger, f"Deleting the batch records of job {job_id} failed", exc)


_INDEX_HOLDING_JOB_TYPES = (JobType.Annotation, JobType.Reannotation)
"""Job types whose running jobs keep the HNSW indexes dropped."""


async def recover_indexes_on_startup() -> None:
    """Recreate any missing HNSW index left dropped by a previous run when no (re)annotation job is running."""
    logger = get_local_logger()
    try:
        async with async_db_session() as session:
            repository = JobRepository(session)
            running = 0
            for job_type in _INDEX_HOLDING_JOB_TYPES:
                running += await repository.get_running_count(job_type)
        if running == 0:
            logger.info("No annotation or reannotation job running; ensuring HNSW indexes exist")
            await create_indexes(TextAnnotationModel, list(ANNOTATION_HNSW_INDEXES))
    except Exception as exc:
        _log_error(logger, "Startup index recovery failed", exc)


async def _prepare_for_fork() -> None:
    """Recover indexes, then dispose the shared engine so forked workers never inherit its connections."""
    await recover_indexes_on_startup()
    if session_manager.is_initialized:
        await session_manager.close()


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--num-workers",
        help="The number of worker processes to use",
        default=config.annotation_num_workers,
        type=int,
    )
    parser.add_argument(
        "--batch-size",
        help="The number of documents to process in each worker process",
        default=150,
        type=int,
    )
    args = parser.parse_args()
    stop = StopSignal()
    stop.install()
    with RedisClient(retry=False) as client:
        lock = ServiceLock(client, f"{config.annotation_queue_name}:lock")
        try:
            lock.acquire()
            _release_abandoned_locks(client)
            asyncio.run(_prepare_for_fork())
            stop.hold()
            _run_workers(args.num_workers, args.batch_size, stop, lock)
            if stop.requested and not lock.is_lost:
                _forget_attempts(client)
            is_lost = lock.is_lost
        finally:
            # All children are gone by now.
            lock.release()
    if is_lost:
        raise SystemExit(1)


def _forget_attempts(client: RedisClient) -> None:
    logger = get_logger("NLP")
    try:
        AnnotationQueue(client, config.annotation_queue_name).forget_attempts()
    except RedisError as exc:
        logger.warning("Could not reset the attempts of the interrupted batches: %s", type(exc).__name__)


def _ignore_interrupts() -> None:
    """Leave Ctrl-C to the main process, which stops its children.

    A terminal sends it to all of them, and it could make a running batch look failed.
    """
    signal.signal(signal.SIGINT, signal.SIG_IGN)


def _start_worker() -> None:
    _ignore_interrupts()
    init_annotation_worker()


def _start_polling(shutdown_event: ShutdownEvent, queue: QueueSource[AnnotationTask], batch_size: int) -> None:
    _ignore_interrupts()
    poll_redis(shutdown_event, queue, batch_size)


def _run_workers(num_workers: int, batch_size: int, stop: StopSignal, lock: ServiceLock) -> None:
    """Annotate until a stop is requested, the lock is lost or the workers end. No child is left on return."""
    if stop.requested or lock.is_lost:
        return
    logger = get_logger("NLP")
    with MultiprocessingManager(workers=num_workers) as manager, stop_children_when_needed(manager, stop, lock):
        q: QueueSource[AnnotationTask] = manager.create_queue(maxsize=num_workers)
        manager.submit(
            partial(_start_polling, batch_size=batch_size),
            queue=q,
        )
        running_total: WorkerResult = WorkerResult()
        r: Event[WorkerResult] | None = None
        try:
            for r in manager.imap(
                annotation_worker,
                q,
                init_worker=_start_worker,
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
        except WorkerDiedError:
            # If the signal went to the whole process group, the workers may be gone before they were told to stop.
            if not stop.requested:
                raise


if __name__ == "__main__":
    main()
