"""Stand-ins for Postgres and the NLP pipeline that let the annotation service run and be killed in tests.

- ``StandInDatabase`` holds the real SQLAlchemy models in a SQLite file, so it survives a killed process. Its sessions
  have the parts of ``AsyncSession`` that repositories use, and read committed data like Postgres does.
- ``annotated_document`` is what the stand-in pipeline makes of one file.
"""

import os
from collections.abc import AsyncIterator, Iterable, Iterator, Sequence
from contextlib import asynccontextmanager, contextmanager
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import numpy as np
import pytest
from redis_standin import FakeRedis, Fuse, SetAttr
from sqlalchemy import MetaData, create_engine, delete, event, select, update
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import Session, SessionTransaction
from sqlalchemy.pool import NullPool

from lang3s.core import config
from lang3s.core.parallel.core import Event
from lang3s.core.schema import File, Job, JobMessage, JobStatus, JobType
from lang3s.nlp.schema import Document
from lang3s.services.apps import annotation
from lang3s.services.common.adapters import document_to_db
from lang3s.services.common.base_model import Base
from lang3s.services.common.text_models import DocumentModel, TextAnnotationModel
from lang3s.services.db import import_models
from lang3s.services.domain.job.models import JobModel
from lang3s.services.domain.kb.rebuild import read_job_document_ids
from lang3s.services.domain.topic.schemas import Task, TaskMethod

import_models()

BATCHES_TABLE = "annotation_batches"
_TABLES = ("jobs", "documents", "texts", "text_annotations", "kb_entities", "kb_entity_mentions", BATCHES_TABLE)


@compiles(JSONB, "sqlite")
def _jsonb_on_sqlite(_element: Any, _compiler: Any, **_kw: Any) -> str:
    return "JSON"


def enqueue_job(client: Any, job_id: int, files: Sequence[File], *, complete: bool = True) -> None:
    """Put a job's messages in the annotation queue the way ``JobRepository.annotate`` does."""
    messages = [JobMessage(job_id=job_id, content=file.model_dump()) for file in files]
    if complete:
        messages.append(JobMessage(job_id=job_id, status=JobStatus.Completed))
    client.rpush(config.annotation_queue_name, *(message.model_dump_json() for message in messages))


# --------------------------------------------------------------------------------------------------------------------
# Database
# --------------------------------------------------------------------------------------------------------------------


class StandInSession:
    """The parts of ``AsyncSession`` that repositories use, over a synchronous SQLite session."""

    def __init__(self, session: Session, fuse: Fuse) -> None:
        self._session = session
        self._fuse = fuse

    async def execute(self, *args: Any, **kwargs: Any) -> Any:
        self._fuse.check()
        return self._session.execute(*args, **kwargs)

    async def scalars(self, *args: Any, **kwargs: Any) -> Any:
        self._fuse.check()
        return self._session.scalars(*args, **kwargs)

    async def scalar(self, *args: Any, **kwargs: Any) -> Any:
        self._fuse.check()
        return self._session.scalar(*args, **kwargs)

    async def get(self, *args: Any, **kwargs: Any) -> Any:
        self._fuse.check()
        return self._session.get(*args, **kwargs)

    async def refresh(self, *args: Any, **kwargs: Any) -> None:
        self._fuse.check()
        self._session.refresh(*args, **kwargs)

    async def merge(self, *args: Any, **kwargs: Any) -> Any:
        self._fuse.check()
        return self._session.merge(*args, **kwargs)

    async def delete(self, instance: object) -> None:
        self._session.delete(instance)

    def add(self, instance: object) -> None:
        self._session.add(instance)

    def add_all(self, instances: Iterable[object]) -> None:
        self._session.add_all(instances)

    async def flush(self) -> None:
        self._fuse.check()
        self._session.flush()

    async def commit(self) -> None:
        self._session.flush()
        if self._driver_connection().in_transaction:
            self._fuse.spend("commit")
        self._session.commit()

    async def rollback(self) -> None:
        self._session.rollback()

    def begin(self) -> Any:
        return self._transaction()

    @asynccontextmanager
    async def _transaction(self) -> AsyncIterator["StandInSession"]:
        try:
            yield self
        except BaseException:
            await self.rollback()
            raise
        await self.commit()

    @asynccontextmanager
    async def begin_nested(self) -> AsyncIterator[SessionTransaction]:
        # Without a surrounding transaction, SQLite would commit when the savepoint is released.
        if not self._driver_connection().in_transaction:
            self._driver_connection().execute("BEGIN")
        with self._session.begin_nested() as savepoint:
            yield savepoint

    def in_transaction(self) -> bool:
        return self._session.in_transaction()

    def _driver_connection(self) -> Any:
        return self._session.connection().connection.driver_connection


class StandInDatabase:
    """The job, document and KB tables in a SQLite file. Every instance on the same path sees the same rows."""

    def __init__(self, path: Path, fuse: Fuse | None = None) -> None:
        self.path = path
        self.fuse = fuse if fuse is not None else Fuse()
        self._engine = create_engine(
            f"sqlite:///{path}", poolclass=NullPool, connect_args={"check_same_thread": False, "timeout": 30}
        )

        @event.listens_for(self._engine, "connect")
        def _configure(connection: Any, _record: Any) -> None:
            connection.execute("PRAGMA foreign_keys=ON")
            connection.execute("PRAGMA synchronous=OFF")

    def create(self) -> "StandInDatabase":
        metadata = MetaData()
        for table in Base.metadata.tables.values():
            # The indexes are Postgres-only; without its WHERE clause, a partial unique index would be wrong.
            table.to_metadata(metadata).indexes.clear()
        with self._engine.connect() as connection:
            connection.exec_driver_sql("PRAGMA journal_mode=WAL")
        metadata.create_all(self._engine, tables=[metadata.tables[n] for n in _TABLES if n in metadata.tables])
        return self

    @asynccontextmanager
    async def session(self, autocommit: bool = False) -> AsyncIterator[Any]:
        """Replaces ``async_db_session``."""
        self.fuse.check()
        with Session(self._engine, expire_on_commit=False) as session:
            stand_in = StandInSession(session, self.fuse)
            yield stand_in
            if autocommit:
                await stand_in.commit()

    @contextmanager
    def _direct(self) -> Iterator[Session]:
        with Session(self._engine, expire_on_commit=False) as session, session.begin():
            yield session

    # What tests put in -----------------------------------------------------------------------------------------------
    def add_job(self, job_id: int, *, total: int = 0, **values: Any) -> None:
        columns: dict[str, Any] = {
            "id": job_id,
            "name": f"Job {job_id}",
            "type_": JobType.Annotation,
            "status": JobStatus.Running,
            "user_id": "owner-1",
            "total": total,
            "completed": 0,
            "failed": 0,
            "metadata_json": {},
            **values,
        }
        with self._direct() as session:
            session.add(JobModel(**columns))

    def set_job_status(self, job_id: int, status: JobStatus) -> None:
        with self._direct() as session:
            session.execute(update(JobModel).where(JobModel.id == job_id).values(status=status))

    def delete_job(self, job_id: int) -> None:
        with self._direct() as session:
            session.execute(delete(JobModel).where(JobModel.id == job_id))

    def add_documents(self, documents: Iterable[Document]) -> None:
        with self._direct() as session:
            session.add_all([document_to_db(document) for document in documents])

    def refuse_completed_documents(self) -> None:
        """Make every statement that raises a job's ``completed`` count fail."""
        with self._engine.begin() as connection:
            connection.exec_driver_sql(
                "CREATE TRIGGER refuse BEFORE UPDATE OF completed ON jobs WHEN NEW.completed > OLD.completed "
                "BEGIN SELECT RAISE(ABORT, 'refused'); END"
            )

    # What tests look at ---------------------------------------------------------------------------------------------
    def job(self, job_id: int) -> Job:
        with self._direct() as session:
            return Job.model_validate(session.get_one(JobModel, job_id))

    def document_ids(self) -> list[str]:
        with self._direct() as session:
            return list(session.scalars(select(DocumentModel.id).order_by(DocumentModel.id)))

    def annotations(self) -> list[tuple[str, str, str]]:
        """``(document ID, source, annotation ID)`` of every stored annotation, sorted."""
        columns = (TextAnnotationModel.document_id, TextAnnotationModel.source, TextAnnotationModel.id)
        with self._direct() as session:
            return sorted((d, s, a) for d, s, a in session.execute(select(*columns)))


# --------------------------------------------------------------------------------------------------------------------
# Documents
# --------------------------------------------------------------------------------------------------------------------


def _embedding(value: float) -> np.ndarray:
    return np.full(config.semantic_embedding_dimension, value, dtype=np.float32)


def files(*doc_ids: str) -> list[File]:
    return [File(content=f"Text of {doc_id}.", doc_id=doc_id) for doc_id in doc_ids]


def annotated_document(doc_id: str, *, content: str | None = None, source: str = "stand-in") -> Document:
    """A document with one sentence that has an embedding, so topics get one task for it, and one entity."""
    content = content if content is not None else f"Text of {doc_id}."
    doc = Document.create_text_document(document_id=doc_id, document_title=doc_id, text_content=content)
    doc.text.embedding = _embedding(0.5)
    span: dict[str, Any] = {"start": 0, "source": source, "sentence_index": 0, "embedding": _embedding(0.25)}
    doc.text.add_annotation(end=2, type_="sentence", value="sentence", content=content, **span)
    doc.text.add_annotation(end=1, type_="entity", value="PERSON", content=content.split()[0], **span)
    return doc


def sent_topic_ids(client: Any) -> list[str]:
    """The document IDs of the ADD tasks in the topic queue, sorted."""
    tasks = [Task.model_validate_json(task) for task in client.lrange(config.topic_model_queue_name, 0, -1)]
    return sorted(task.id for task in tasks if task.method == TaskMethod.ADD)


# --------------------------------------------------------------------------------------------------------------------
# The service
# --------------------------------------------------------------------------------------------------------------------


class WorkerHarness:
    """Runs ``annotation_worker`` for one batch on a stand-in database and the test's fake Redis.

    The pipeline returns ``docs``. Snapshots, events and the record of KB document IDs are mocks.
    """

    def __init__(
        self,
        monkeypatch: pytest.MonkeyPatch,
        fake_redis: FakeRedis,
        tmp_path: Path,
        docs: Sequence[Document],
        *,
        job_id: int = 30,
        **job_columns: Any,
    ) -> None:
        self.job_id = job_id
        self.redis = fake_redis
        self.database = StandInDatabase(tmp_path / "database.sqlite").create()
        self.database.add_job(job_id, **{"total": 10, "user_id": "u-owner", **job_columns})
        self.pipeline_calls: list[dict[str, Any]] = []
        self.snapshot = MagicMock(name="write_batch_snapshot")
        self.publish = AsyncMock(name="publish_event", return_value=1)
        self.record_ids = AsyncMock(name="record_job_document_ids")
        self.logger = MagicMock(name="logger")

        def pipeline(files: list[File], **kwargs: Any) -> Iterator[list[Document]]:
            self.pipeline_calls.append({"files": files, **kwargs})
            yield from ([doc] for doc in docs)

        monkeypatch.setattr(annotation, "pipeline", pipeline)
        monkeypatch.setattr(annotation, "async_db_session", self.database.session)
        monkeypatch.setattr(annotation, "write_batch_snapshot", self.snapshot)
        monkeypatch.setattr(annotation, "publish_event", self.publish)
        monkeypatch.setattr(annotation, "record_job_document_ids", self.record_ids)
        monkeypatch.setattr(annotation, "get_local_logger", lambda: self.logger)

    async def run(self, files: list[File]) -> tuple[int, int]:
        """Return the completed and failed counts that the worker reports."""
        task = annotation.AnnotationTask(job_id=self.job_id, files=files, batch_id="batch-1")
        result = await annotation.annotation_worker(Event(payload=task))
        assert result.payload is not None
        return result.payload.completed, result.payload.failed

    def job_counts(self) -> tuple[int, int]:
        """The completed and failed counts of the stored job."""
        job = self.database.job(self.job_id)
        return job.completed, job.failed

    def topic_ids(self) -> list[str]:
        return sent_topic_ids(self.redis.client)

    def assert_snapshot_written(self, docs: list[Document]) -> None:
        """One snapshot was written for ``docs``, named by the batch ID."""
        self.snapshot.assert_called_once()
        args, kwargs = self.snapshot.call_args
        assert args[:3] == (config.analytics_data_dir, self.job_id, docs)
        assert "batch-1" in (*args, *kwargs.values())

    def error_logged(self) -> bool:
        return self.logger.error.called or self.logger.exception.called


def install_service_stand_ins(set_attribute: SetAttr, database: StandInDatabase, kb_document_ids: Path) -> None:
    """Replace what the annotation service cannot do without Postgres and models.

    Document IDs that reach the KB resolution are appended to the file ``kb_document_ids``.
    """

    async def no_index_change(*_args: Any) -> None:
        return None

    async def resolve_job_documents(job_id: int, **_kwargs: Any) -> int:
        ids = await read_job_document_ids(job_id)
        with kb_document_ids.open("a", encoding="utf-8") as log:
            log.writelines(f"{doc_id}\n" for doc_id in ids)
        return len(ids)

    async def no_topics_snapshot(*_args: Any) -> None:
        return None

    set_attribute(annotation, "async_db_session", database.session)
    set_attribute(annotation, "create_indexes", no_index_change)
    set_attribute(annotation, "drop_indexes", no_index_change)
    set_attribute(annotation, "resolve_job_documents", resolve_job_documents)
    set_attribute(annotation, "_publish_topics_snapshot", no_topics_snapshot)
    set_attribute(annotation, "_schedule_rebuild", lambda *_args: None)


def patch_file_effects(set_attribute: SetAttr, fuse: Fuse) -> None:
    """Make renames, the step that makes a snapshot file or directory visible, lasting effects of ``fuse``."""
    for name in ("replace", "rename"):
        original = getattr(os, name)

        def rename(source: Any, target: Any, *args: Any, _original: Any = original, **kwargs: Any) -> None:
            fuse.spend(f"file:{Path(target).name}")
            _original(source, target, *args, **kwargs)

        set_attribute(os, name, rename)
