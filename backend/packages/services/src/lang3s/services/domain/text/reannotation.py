"""Queue the stored documents of a reannotation job for the annotation worker.

A reannotation job is built from the title and text already stored in Postgres, so nothing is uploaded again. The
documents are read in keyset pages ordered by id, each in its own short-lived session, and every page is enqueued on
the annotation queue as one ``File`` message per document. A final ``Completed`` message tells the worker that the job
has no more documents.
"""

import asyncio
import datetime
from collections.abc import Callable
from contextlib import AbstractAsyncContextManager
from typing import Any

from lang3s.core import config, get_logger
from lang3s.core.redis import RedisAsyncClient
from lang3s.core.schema import File, Job, JobMessage, JobStatus, JobUpdateRequest
from lang3s.services.common.db import async_db_session
from lang3s.services.common.event import EventType, publish_event
from lang3s.services.domain.job.repository import JobRepository

from .repository import TextRepository

logger = get_logger(__name__)

REANNOTATION_PAGE_SIZE = 500
"""The most documents read from Postgres and enqueued at once."""

type SessionFactory = Callable[[], AbstractAsyncContextManager[Any]]


async def _enqueue_page(job: Job, rows: list[tuple[str, str, str]], redis_client: Any) -> None:
    messages = [
        JobMessage(
            job_id=job.id,
            content=File(content=content, doc_id=doc_id, metadata={"title": title}).model_dump(),
        )
        for doc_id, title, content in rows
    ]
    await redis_client.enqueue_many(config.annotation_queue_name, messages)


async def _read_page(
    session_factory: SessionFactory,
    *,
    after_id: str | None,
    limit: int,
    document_ids: list[str] | None,
    created_before: datetime.datetime | None,
) -> list[tuple[str, str, str]]:
    async with session_factory() as session:
        return await TextRepository(session).reannotation_documents(
            after_id=after_id,
            limit=limit,
            document_ids=document_ids,
            created_before=created_before,
        )


async def _enqueue_documents(
    job: Job,
    document_ids: list[str] | None,
    *,
    created_before: datetime.datetime | None,
    session_factory: SessionFactory,
    redis_client: Any,
    page_size: int,
) -> None:
    if document_ids is not None:
        # Each page reads one slice of the sorted ids, so no query carries the whole selection. A slice whose
        # documents were deleted since the request reads nothing and the next slice follows.
        ordered = sorted(document_ids)
        for start in range(0, len(ordered), page_size):
            rows = await _read_page(
                session_factory,
                after_id=None,
                limit=page_size,
                document_ids=ordered[start : start + page_size],
                created_before=None,
            )
            if rows:
                await _enqueue_page(job, rows, redis_client)
    else:
        after_id: str | None = None
        while True:
            rows = await _read_page(
                session_factory,
                after_id=after_id,
                limit=page_size,
                document_ids=None,
                created_before=created_before,
            )
            if not rows:
                break
            await _enqueue_page(job, rows, redis_client)
            if len(rows) < page_size:
                break
            after_id = rows[-1][0]
    await redis_client.enqueue(config.annotation_queue_name, JobMessage(job_id=job.id, status=JobStatus.Completed))


async def _mark_failed(job: Job, session_factory: SessionFactory, redis_client: Any) -> None:
    """Best effort: mark ``job`` Failed and publish the update. Failures are logged, never raised."""
    try:
        async with session_factory() as session:
            updated = await JobRepository(session).update(JobUpdateRequest(id=job.id, status=JobStatus.Failed))
    except Exception:
        logger.exception("Reannotation job %s could not be marked failed", job.id)
        return
    try:
        await publish_event(
            event_type=EventType.JOB_UPDATE,
            user_id=updated.user_id,
            payload=updated.model_dump(mode="json"),
            client=redis_client,
        )
    except Exception:
        logger.exception("Could not publish the event for failed reannotation job %s", job.id)


async def enqueue_reannotation(
    job: Job,
    document_ids: list[str] | None,
    *,
    requested_at: datetime.datetime,
    session_factory: SessionFactory,
    redis_client: Any = None,
    page_size: int = REANNOTATION_PAGE_SIZE,
) -> None:
    """Enqueue every selected document of ``job`` on the annotation queue, then the ``Completed`` marker.

    Args:
        job: The reannotation job.
        document_ids: The documents to reannotate, or ``None`` for every document created at or before
            ``requested_at``.
        requested_at: When the reannotation was requested.
        session_factory: Opens a new database session for each page.
        redis_client: The Redis client to enqueue on. A new client is opened when ``None``.
        page_size: The most documents read and enqueued at once.

    On failure the job is marked Failed and a ``JOB_UPDATE`` event is published. Errors are logged, not raised. On
    cancellation the job is also marked Failed, then the cancellation is re-raised.
    """
    created_before = requested_at if document_ids is None else None
    try:
        if redis_client is None:
            async with RedisAsyncClient() as client:
                await _enqueue_documents(
                    job,
                    document_ids,
                    created_before=created_before,
                    session_factory=session_factory,
                    redis_client=client,
                    page_size=page_size,
                )
        else:
            await _enqueue_documents(
                job,
                document_ids,
                created_before=created_before,
                session_factory=session_factory,
                redis_client=redis_client,
                page_size=page_size,
            )
    except asyncio.CancelledError:
        logger.error("Reannotation job %s was cancelled before all its documents were enqueued", job.id)
        await asyncio.shield(_mark_failed(job, session_factory, redis_client))
        raise
    except Exception:
        logger.exception("Reannotation job %s failed to enqueue its documents", job.id)
        await _mark_failed(job, session_factory, redis_client)


_background_tasks: set[asyncio.Task[None]] = set()


def start_reannotation(
    job: Job,
    document_ids: list[str] | None,
    requested_at: datetime.datetime,
) -> asyncio.Task[None]:
    """Run ``enqueue_reannotation`` for ``job`` in a background task."""
    task = asyncio.create_task(
        enqueue_reannotation(
            job,
            document_ids,
            requested_at=requested_at,
            session_factory=async_db_session,
        )
    )
    _background_tasks.add(task)
    task.add_done_callback(_background_tasks.discard)
    return task
