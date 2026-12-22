"""Incremental Knowledge Base resolution and full-corpus KB rebuild job."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Sequence
from contextlib import AbstractAsyncContextManager
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from lang3s.core import config, get_logger
from lang3s.core.redis import RedisAsyncClient
from lang3s.core.schema import Job, JobStatus, JobUpdateRequest
from lang3s.nlp.ontology import get_ontology
from lang3s.nlp.ontology.core import Ontology
from lang3s.nlp.pipeline.kb import (
    CrossDocResolver,
    DocEntityProfile,
    KBCandidate,
    extract_doc_entity_profiles,
    generate_blocking_keys_for_aliases,
)
from lang3s.nlp.schema import Document
from lang3s.services.common.adapters import db_to_document
from lang3s.services.common.db import async_db_session
from lang3s.services.common.event import EventType, publish_event
from lang3s.services.common.text_models import DocumentModel, TextModel
from lang3s.services.domain.analytics.export import document_count, document_id_page
from lang3s.services.domain.job.repository import JobRepository

from .repository import KBRepository

logger = get_logger(__name__)

KB_LOCK_KEY = "lang3s:kb:lock"
"""Redis key of the lock serializing incremental KB resolution and full KB rebuilds."""

KB_LOCK_TIMEOUT = 300.0
"""Seconds the KB lock lives unless extended. Extended after every batch."""

KB_REBUILD_JOB_NAME = "KB rebuild"
"""Name of the ``KBRebuild`` job that tracks a full KB rebuild."""

KB_JOB_DOCS_KEY_PREFIX = "lang3s:kb:job-docs:"
"""Redis set key prefix recording committed document IDs per annotation/reannotation job."""

KB_JOB_DOCS_TTL_SECONDS = 7 * 24 * 60 * 60
"""TTL (7 days) on per-job document-ID sets so crashed or cancelled jobs do not leak Redis keys."""

type SessionFactory = Callable[[], AbstractAsyncContextManager[Any]]
type RedisClientFactory = Callable[[], AbstractAsyncContextManager[Any]]


def _job_docs_key(job_id: int) -> str:
    return f"{KB_JOB_DOCS_KEY_PREFIX}{job_id}"


async def record_job_document_ids(
    job_id: int,
    document_ids: Sequence[str],
    *,
    redis_client: Any = None,
) -> None:
    """Record committed document IDs for an annotation or reannotation job with a safety TTL."""
    ids = [str(doc_id) for doc_id in document_ids if doc_id]
    if not ids:
        return
    key = _job_docs_key(job_id)
    if redis_client is not None:
        await redis_client.sadd(key, *ids)
        await redis_client.expire(key, KB_JOB_DOCS_TTL_SECONDS)
        return
    async with RedisAsyncClient() as client:
        await client.sadd(key, *ids)
        await client.expire(key, KB_JOB_DOCS_TTL_SECONDS)


async def read_job_document_ids(
    job_id: int,
    *,
    redis_client: Any = None,
) -> list[str]:
    """Read all recorded document IDs for ``job_id`` in sorted order without deleting the key."""
    key = _job_docs_key(job_id)
    if redis_client is not None:
        members = await redis_client.smembers(key)
        return sorted(members)
    async with RedisAsyncClient() as client:
        members = await client.smembers(key)
        return sorted(members)


async def clear_job_document_ids(
    job_id: int,
    *,
    redis_client: Any = None,
) -> None:
    """Delete the recorded document-ID set for ``job_id`` after KB resolution succeeds."""
    key = _job_docs_key(job_id)
    if redis_client is not None:
        await redis_client.delete(key)
        return
    async with RedisAsyncClient() as client:
        await client.delete(key)


async def load_documents_by_ids(session: AsyncSession, document_ids: Sequence[str]) -> list[Document]:
    """Load only the specified documents with their texts and annotations from Postgres."""
    ids = list(dict.fromkeys(document_ids))
    if not ids:
        return []
    stmt = (
        select(DocumentModel)
        .options(selectinload(DocumentModel.text).selectinload(TextModel.annotations))
        .where(DocumentModel.id.in_(ids))
        .order_by(DocumentModel.id)
    )
    models = (await session.scalars(stmt)).all()
    return [db_to_document(model) for model in models]


async def resolve_documents_batch(
    session: AsyncSession,
    document_ids: Sequence[str],
    *,
    ontology: Ontology | None = None,
) -> int:
    """Incrementally resolve only ``document_ids`` against the existing KB in ``session``."""
    docs = await load_documents_by_ids(session, document_ids)
    if not docs:
        return 0

    kb_repo = KBRepository(session)
    existing_mention_ids = await kb_repo.existing_mention_annotation_ids([doc.id for doc in docs])

    active_ontology = ontology if ontology is not None else get_ontology()
    profiles: list[DocEntityProfile] = []
    for doc in docs:
        for profile in extract_doc_entity_profiles(doc, active_ontology):
            if existing_mention_ids:
                unlinked_ids = [mid for mid in profile.mention_ids if mid not in existing_mention_ids]
                if not unlinked_ids:
                    continue
                if len(unlinked_ids) != len(profile.mention_ids):
                    profile = profile.model_copy(update={"mention_ids": unlinked_ids})
            profiles.append(profile)

    if not profiles:
        return len(docs)

    candidate_cache: dict[tuple[tuple[str, ...], tuple[float, ...]], list[KBCandidate]] = {}
    for profile in profiles:
        blocking_keys = generate_blocking_keys_for_aliases([profile.canonical_name, *profile.aliases])
        cache_key = (tuple(blocking_keys), tuple(profile.embedding))
        if cache_key not in candidate_cache:
            candidate_cache[cache_key] = await kb_repo.lookup_candidates(blocking_keys, profile.embedding)

    def _lookup(blocking_keys: Sequence[str], embedding: Sequence[float]) -> Sequence[KBCandidate]:
        return candidate_cache.get((tuple(blocking_keys), tuple(embedding)), ())

    resolver = CrossDocResolver(active_ontology)
    resolution = resolver.resolve(profiles, _lookup)
    await kb_repo.apply_resolution(resolution)
    return len(docs)


async def resolve_job_documents(
    job_id: int,
    *,
    reannotation: bool = False,
    batch_size: int | None = None,
    session_factory: SessionFactory = async_db_session,
    redis_client_factory: RedisClientFactory = RedisAsyncClient,
) -> int:
    """Resolve only the documents saved by ``job_id``, serialized by ``KB_LOCK_KEY``.

    For ``reannotation=True``, removes old ``kb_entity_mentions`` for those documents first
    (decrementing/pruning affected ``kb_entities``) and re-resolves only those documents.
    """
    effective_batch_size = batch_size if batch_size is not None else config.analytics_rebuild_batch_size
    async with redis_client_factory() as redis_client:
        doc_ids = await read_job_document_ids(job_id, redis_client=redis_client)
        if not doc_ids:
            return 0

        lock = redis_client.lock(KB_LOCK_KEY, timeout=KB_LOCK_TIMEOUT, blocking_timeout=None)
        await lock.acquire()
        try:
            if reannotation:
                for start in range(0, len(doc_ids), effective_batch_size):
                    chunk = doc_ids[start : start + effective_batch_size]
                    async with session_factory() as session:
                        await KBRepository(session).remove_documents(chunk)
                    await lock.extend(KB_LOCK_TIMEOUT, replace_ttl=True)

            ontology = get_ontology()
            resolved = 0
            for start in range(0, len(doc_ids), effective_batch_size):
                chunk = doc_ids[start : start + effective_batch_size]
                async with session_factory() as session:
                    resolved += await resolve_documents_batch(session, chunk, ontology=ontology)
                await lock.extend(KB_LOCK_TIMEOUT, replace_ttl=True)

            await clear_job_document_ids(job_id, redis_client=redis_client)
            return resolved
        finally:
            try:
                await lock.release()
            except Exception:
                logger.exception("Failed to release KB lock after job %s", job_id)


async def run_kb_rebuild(
    job: Job,
    lock: Any,
    *,
    batch_size: int,
    session_factory: SessionFactory,
    redis_client: Any = None,
) -> None:
    """Clear KB tables and re-resolve all stored documents in keyset-paged batches while holding ``lock``."""

    async def _update_job(request: JobUpdateRequest) -> None:
        async with session_factory() as session:
            updated = await JobRepository(session).update(request)
        await publish_event(
            event_type=EventType.JOB_UPDATE,
            user_id=updated.user_id,
            payload=updated.model_dump(mode="json"),
            client=redis_client,
        )

    try:
        try:
            async with session_factory() as session:
                total = await document_count(session)
            await _update_job(JobUpdateRequest(id=job.id, status=JobStatus.Running, total=total))

            async with session_factory() as session:
                await KBRepository(session).clear_all()

            ontology = get_ontology()
            last_id: str | None = None
            while True:
                async with session_factory() as session:
                    batch_ids = await document_id_page(session, batch_size, after=last_id)
                if not batch_ids:
                    break
                async with session_factory() as session:
                    await resolve_documents_batch(session, batch_ids, ontology=ontology)
                await _update_job(JobUpdateRequest(id=job.id, completed=len(batch_ids)))
                await lock.extend(KB_LOCK_TIMEOUT, replace_ttl=True)
                if len(batch_ids) < batch_size:
                    break
                last_id = batch_ids[-1]
        except Exception:
            logger.exception("KB rebuild job %s failed", job.id)
            try:
                await _update_job(JobUpdateRequest(id=job.id, status=JobStatus.Failed))
            except Exception:
                logger.exception("KB rebuild job %s could not be marked failed", job.id)
            return

        logger.info("KB rebuild job %s completed", job.id)
        try:
            await _update_job(JobUpdateRequest(id=job.id, status=JobStatus.Completed))
        except Exception:
            logger.exception("KB rebuild job %s completed but could not be marked completed", job.id)
    finally:
        try:
            await lock.release()
        except Exception:
            logger.exception("Failed to release KB lock after rebuild job %s", job.id)


_background_tasks: set[asyncio.Task[None]] = set()


def start_kb_rebuild(job: Job, lock: Any) -> asyncio.Task[None]:
    """Run ``run_kb_rebuild`` for ``job`` in a background task with the configured batch size."""
    task = asyncio.create_task(
        run_kb_rebuild(
            job,
            lock,
            batch_size=config.analytics_rebuild_batch_size,
            session_factory=async_db_session,
        )
    )
    _background_tasks.add(task)
    task.add_done_callback(_background_tasks.discard)
    return task
