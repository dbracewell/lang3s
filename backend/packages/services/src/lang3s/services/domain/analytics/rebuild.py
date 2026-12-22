"""Rebuild the analytics snapshot from the annotations stored in Postgres.

A rebuild streams every document's annotations, document metadata and sentence metadata from Postgres, in batches of
documents, into a new generation ``gen-N+1``: per non-empty batch, one ``<gen>/annotations/rebuild/<uuid>.parquet``
annotation file, one ``rebuild/documents/<uuid>.parquet`` file and one ``rebuild/sentences/<uuid>.parquet`` file (see
``snapshots``). It then replaces ``CURRENT`` to point at it. Queries that started before the switch keep reading the
old generation, which is kept until the next rebuild; older generations are deleted. Documents whose annotation job is
still running (a batch file in ``_staging/``, including its ``documents/`` files) are left out of all three kinds of
file, so they are counted once when that job publishes. The sentence topics of every batch are written to the new
generation's ``topics`` directory (see ``snapshots.replace_topics_dir``) without that filter, since they are
corpus-wide rather than per job.

Rebuilds and annotation job publishes hold the same Redis lock (``ANALYTICS_LOCK_KEY``), so a publish never lands in
a generation that is being replaced.
"""

import asyncio
import shutil
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import AbstractAsyncContextManager
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

import pyarrow as pa
import pyarrow.parquet as pq

from lang3s.core import config, get_logger
from lang3s.core.schema import Job, JobStatus, JobUpdateRequest
from lang3s.services.common.db import async_db_session
from lang3s.services.common.event import EventType, publish_event
from lang3s.services.domain.job.repository import JobRepository

from . import export, generations, snapshots

logger = get_logger(__name__)

ANALYTICS_LOCK_KEY = "lang3s:analytics:snapshot-lock"
"""Redis key of the lock held by analytics rebuilds and annotation job publishes."""

LOCK_TIMEOUT = 300.0
"""Seconds the analytics lock lives unless extended. A rebuild extends it after every batch."""

REBUILD_JOB_NAME = "Analytics rebuild"
"""Name of the ``AnalyticsUpdate`` job that tracks a rebuild."""

REBUILD_DIR = "rebuild"
"""Directory under ``<gen>/annotations/`` that holds the files written by a rebuild."""

type Row = dict[str, str | None]


class AnnotationSource(Protocol):
    """Where a rebuild reads annotations, document metadata, sentence metadata and sentence topics from."""

    def document_id_batches(self, batch_size: int) -> AsyncIterator[list[str]]: ...

    async def annotation_rows(self, document_ids: list[str]) -> list[Row]: ...

    async def document_rows(self, document_ids: list[str]) -> list[Row]: ...

    async def sentence_rows(self, document_ids: list[str]) -> list[Row]: ...

    async def sentence_topic_rows(self, document_ids: list[str]) -> list[dict[str, Any]]: ...

    async def document_count(self) -> int: ...


@runtime_checkable
class KBAnnotationSource(Protocol):
    """Optional KB snapshot export methods implemented by sources that back Knowledge Base snapshots."""

    async def kb_mention_rows(self, document_ids: list[str]) -> list[dict[str, Any]]: ...

    def kb_entity_batches(self, batch_size: int) -> AsyncIterator[list[dict[str, Any]]]: ...


type SessionFactory = Callable[[], AbstractAsyncContextManager[Any]]


class PostgresAnnotationSource:
    """``AnnotationSource`` over the Postgres tables.

    Every query runs in its own short-lived session from ``session_factory``, so a long rebuild never holds one
    connection or transaction open, and only one session is open at a time.
    """

    def __init__(self, session_factory: SessionFactory) -> None:
        self._session_factory = session_factory

    async def document_id_batches(self, batch_size: int) -> AsyncIterator[list[str]]:
        last: str | None = None
        while True:
            async with self._session_factory() as session:
                ids = await export.document_id_page(session, batch_size, after=last)
            if not ids:
                return
            yield ids
            if len(ids) < batch_size:
                return
            last = ids[-1]

    async def annotation_rows(self, document_ids: list[str]) -> list[Row]:
        async with self._session_factory() as session:
            return await export.annotation_rows(session, document_ids)

    async def document_rows(self, document_ids: list[str]) -> list[Row]:
        async with self._session_factory() as session:
            return await export.document_rows(session, document_ids)

    async def sentence_rows(self, document_ids: list[str]) -> list[Row]:
        async with self._session_factory() as session:
            return await export.sentence_rows(session, document_ids)

    async def sentence_topic_rows(self, document_ids: list[str]) -> list[dict[str, Any]]:
        async with self._session_factory() as session:
            return await export.sentence_topic_rows(session, document_ids)

    async def kb_mention_rows(self, document_ids: list[str]) -> list[dict[str, Any]]:
        async with self._session_factory() as session:
            return await export.kb_mention_rows(session, document_ids)

    async def kb_entity_batches(self, batch_size: int) -> AsyncIterator[list[dict[str, Any]]]:
        last: int | None = None
        while True:
            async with self._session_factory() as session:
                ids = await export.kb_entity_id_page(session, batch_size, after=last)
            if not ids:
                return
            async with self._session_factory() as session:
                rows = await export.kb_entity_rows(session, ids)
            if rows:
                yield rows
            if len(ids) < batch_size:
                return
            last = ids[-1]

    async def document_count(self) -> int:
        async with self._session_factory() as session:
            return await export.document_count(session)


def _prepare_root(root: Path) -> str | None:
    """Create ``root``, migrate a legacy root into ``gen-0001``, and return the current generation (``None`` if empty).

    Raises:
        ValueError: If ``CURRENT`` is invalid or names a missing generation directory.
    """
    root.mkdir(parents=True, exist_ok=True)
    if not (root / generations.CURRENT_FILE).exists():
        if not (root / "annotations").is_dir():
            return None
        snapshots.migrate_legacy_root(root)
    annotations_dir = generations.current_annotations_dir(root)
    if annotations_dir is None:
        raise ValueError(f"analytics {generations.CURRENT_FILE} in {root} does not name a generation")
    return annotations_dir.parent.name


def _staged_document_ids(root: Path) -> set[str]:
    """Return the ids of the documents that have a batch file in ``<root>/_staging/*/`` or its ``documents/``."""
    ids: set[str] = set()
    staging = root / "_staging"
    paths = [*staging.glob("*/*.parquet"), *staging.glob(f"*/{generations.DOCUMENTS_DIR}/*.parquet")]
    for path in paths:
        if path.name.startswith("."):
            continue
        try:
            column = pq.read_table(path, columns=["document_id"]).column("document_id")
        except FileNotFoundError:
            continue
        ids.update(str(v) for v in column.to_pylist() if v is not None)
    return ids


type WrittenFile = tuple[Path, set[str], pa.Schema]
"""A file written by a rebuild, the ids of the documents it holds, and its schema."""


def _write_rows(directory: Path, rows: list[Row], excluded: set[str], schema: pa.Schema) -> WrittenFile | None:
    kept = [row for row in rows if row["document_id"] not in excluded]
    if not kept:
        return None
    table = pa.Table.from_pylist(kept, schema=schema)
    path = snapshots.write_annotation_file(directory, table)
    return path, {str(row["document_id"]) for row in kept}, schema


def _write_batch(
    rebuild_dir: Path, batch: list[tuple[list[Row], str, pa.Schema]], excluded: set[str]
) -> list[WrittenFile]:
    """Write each ``(rows, subdirectory, schema)`` of a batch below ``rebuild_dir`` and return the files written."""
    written: list[WrittenFile] = []
    for rows, subdir, schema in batch:
        file = _write_rows(rebuild_dir / subdir, rows, excluded, schema)
        if file is not None:
            written.append(file)
    return written


def _drop_documents(written: list[WrittenFile], excluded: set[str]) -> list[WrittenFile]:
    """Remove the rows of ``excluded`` documents from the files that hold them, deleting files left empty.

    Only the files whose recorded document ids include an excluded one are read and rewritten.

    Returns:
        The written files after the change.
    """
    result: list[WrittenFile] = []
    for path, document_ids, schema in written:
        if document_ids.isdisjoint(excluded):
            result.append((path, document_ids, schema))
            continue
        rewritten = _write_rows(path.parent, pq.read_table(path).to_pylist(), excluded, schema)
        path.unlink()
        if rewritten is not None:
            result.append(rewritten)
    return result


def _delete_partial_generation(generation: Path) -> None:
    def log_error(_function: Callable[..., Any], path: str, exc: BaseException) -> None:
        logger.error("Failed to delete %s of a failed analytics rebuild: %s", path, exc)

    try:
        shutil.rmtree(generation, onexc=log_error)
    except OSError:
        logger.exception("Failed to delete the partial analytics generation %s", generation.name)


def _delete_generations(root: Path, keep: set[str]) -> None:
    for name in generations.list_generations(root):
        if name not in keep:
            try:
                shutil.rmtree(root / name)
            except OSError:
                logger.exception("Failed to delete old analytics generation %s", name)


async def rebuild_generation(
    root: Path,
    source: AnnotationSource,
    batch_size: int,
    on_progress: Callable[[int], Awaitable[None]] | None = None,
) -> str:
    """Write every annotation, document, sentence and sentence topic of ``source`` to a new generation, switch
    ``CURRENT`` to it and return its name.

    The sentence topics are written to a ``topics-<uuid>/`` directory of the new generation, which its ``topics`` link
    names before ``CURRENT`` is switched (see ``snapshots.replace_topics_dir``). They are not filtered for staged
    documents.

    Args:
        root: The analytics data directory. A root without ``CURRENT`` is migrated into ``gen-0001`` first.
        source: Where the annotations, documents and sentences are read from.
        batch_size: The most documents read (and written to one file of each kind) per batch.
        on_progress: Awaited with the number of documents of each batch once it is written.

    Raises:
        Exception: Whatever reading, writing or switching raised. The new generation is deleted first, and ``CURRENT``
            and the other generations are left as they were.
    """
    previous = await asyncio.to_thread(_prepare_root, root)
    name = await asyncio.to_thread(generations.next_generation_name, root)
    generation = root / name
    rebuild_dir = generation / "annotations" / REBUILD_DIR
    try:
        await asyncio.to_thread(rebuild_dir.mkdir, parents=True)
        # Not hidden: a rebuilt generation holds no hidden entries.
        topics_dir = await asyncio.to_thread(snapshots.new_topics_dir, generation, hidden=False)
        kb_source: KBAnnotationSource | None = source if isinstance(source, KBAnnotationSource) else None
        kb_mentions_dir = (
            await asyncio.to_thread(snapshots.new_kb_mentions_dir, generation, hidden=False)
            if kb_source is not None
            else None
        )
        kb_entities_dir = (
            await asyncio.to_thread(snapshots.new_kb_entities_dir, generation, hidden=False)
            if kb_source is not None
            else None
        )
        staged = await asyncio.to_thread(_staged_document_ids, root)
        written: list[WrittenFile] = []
        async for document_ids in source.document_id_batches(batch_size):
            batch = [
                (await source.annotation_rows(document_ids), "", snapshots.ANNOTATION_SCHEMA),
                (await source.document_rows(document_ids), generations.DOCUMENTS_DIR, snapshots.DOCUMENT_SCHEMA),
                (await source.sentence_rows(document_ids), generations.SENTENCES_DIR, snapshots.SENTENCE_SCHEMA),
            ]
            written.extend(await asyncio.to_thread(_write_batch, rebuild_dir, batch, staged))
            topic_rows = await source.sentence_topic_rows(document_ids)
            await asyncio.to_thread(snapshots.write_topic_rows, topics_dir, topic_rows)
            if kb_source is not None and kb_mentions_dir is not None:
                kb_rows = await kb_source.kb_mention_rows(document_ids)
                if kb_rows:
                    await asyncio.to_thread(snapshots.write_kb_mention_rows, kb_mentions_dir / REBUILD_DIR, kb_rows)
            if on_progress is not None:
                await on_progress(len(document_ids))
        if kb_source is not None and kb_entities_dir is not None:
            async for entity_rows in kb_source.kb_entity_batches(batch_size):
                await asyncio.to_thread(snapshots.write_kb_entity_rows, kb_entities_dir, entity_rows)
        # Jobs may have staged more documents while the rebuild was streaming.
        late = await asyncio.to_thread(_staged_document_ids, root) - staged
        if late:
            written = await asyncio.to_thread(_drop_documents, written, late)
        await asyncio.to_thread(snapshots.link_topics_dir, generation, topics_dir)
        if kb_mentions_dir is not None:
            await asyncio.to_thread(snapshots.link_kb_mentions_dir, generation, kb_mentions_dir)
        if kb_entities_dir is not None:
            await asyncio.to_thread(snapshots.link_kb_entities_dir, generation, kb_entities_dir)
        await asyncio.to_thread(generations.write_current, root, name)
    except BaseException:
        await asyncio.shield(asyncio.to_thread(_delete_partial_generation, generation))
        raise
    keep = {name} if previous is None else {name, previous}
    await asyncio.to_thread(_delete_generations, root, keep)
    return name


async def run_rebuild(
    job: Job,
    lock: Any,
    *,
    root: Path,
    batch_size: int,
    session_factory: SessionFactory,
    redis_client: Any = None,
) -> None:
    """Run a rebuild for ``job`` while holding ``lock`` (already acquired), and always release the lock.

    The job is set Running with the document count as ``total``, gains ``completed`` per batch, and ends Completed or
    Failed. Every job update uses a fresh session from ``session_factory`` and is followed by a ``JOB_UPDATE`` event.
    The lock is extended after every batch. Only a failure before or during the switch marks the job Failed; a failure
    to record Completed afterwards is logged. Errors are logged, not raised.
    """

    async def update(request: JobUpdateRequest) -> None:
        async with session_factory() as session:
            updated = await JobRepository(session).update(request)
        await publish_event(
            event_type=EventType.JOB_UPDATE,
            user_id=updated.user_id,
            payload=updated.model_dump(mode="json"),
            client=redis_client,
        )

    async def on_progress(n_documents: int) -> None:
        await update(JobUpdateRequest(id=job.id, completed=n_documents))
        await lock.extend(LOCK_TIMEOUT, replace_ttl=True)

    try:
        source = PostgresAnnotationSource(session_factory)
        try:
            total = await source.document_count()
            await update(JobUpdateRequest(id=job.id, status=JobStatus.Running, total=total))
            name = await rebuild_generation(root, source, batch_size, on_progress=on_progress)
        except Exception:
            logger.exception("Analytics rebuild job %s failed", job.id)
            try:
                await update(JobUpdateRequest(id=job.id, status=JobStatus.Failed))
            except Exception:
                logger.exception("Analytics rebuild job %s could not be marked failed", job.id)
            return
        logger.info("Analytics rebuild job %s switched to %s", job.id, name)
        try:
            await update(JobUpdateRequest(id=job.id, status=JobStatus.Completed))
        except Exception:
            logger.exception("Analytics rebuild job %s switched to %s but could not be marked completed", job.id, name)
    finally:
        try:
            await lock.release()
        except Exception:
            logger.exception("Failed to release the analytics lock after rebuild job %s", job.id)


_background_tasks: set[asyncio.Task[None]] = set()


def start_rebuild(job: Job, lock: Any) -> asyncio.Task[None]:
    """Run ``run_rebuild`` for ``job`` in a background task, with the configured data directory and batch size."""
    task = asyncio.create_task(
        run_rebuild(
            job,
            lock,
            root=config.analytics_data_dir,
            batch_size=config.analytics_rebuild_batch_size,
            session_factory=async_db_session,
        )
    )
    _background_tasks.add(task)
    task.add_done_callback(_background_tasks.discard)
    return task
