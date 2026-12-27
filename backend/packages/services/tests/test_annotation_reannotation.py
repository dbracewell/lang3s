"""Story 061-annotation-worker-replace-mode: reannotation jobs replace a document's existing annotations.

Interface under test (agreed design):

- ``lang3s.core.schema.JobType.Reannotation`` with value ``"reannotation"``. Postgres stores enum member NAMES, so
  Alembic revision ``0004_add_reannotation_job_type`` (``down_revision = "0003_widen_document_id"``, the single head)
  emits ``ALTER TYPE job_type_enum ADD VALUE ... 'Reannotation'`` without dropping tables or deleting rows.
- ``lang3s.services.apps.annotation.replace_docs_in_db(docs, session) -> SaveResult``:

  1. The first ``Document`` per ID is kept; later in-batch duplicates go to ``failed``.
  2. A document whose ID is not in Postgres goes to ``failed``; nothing is inserted for it.
  3. For each existing document, in its own transaction (one ``commit`` per replaced document; nothing else is
     committed with it): its ``text_annotations`` rows are deleted, the pipeline's annotations (sentences, tokens,
     spans, with their embeddings) are inserted under the EXISTING ``texts`` row (stored text id, same document id),
     the text's ``embedding`` is replaced and ``documents.updated_at`` is set. The document's ID, title, metadata and
     ``created_at``, and the text's id, content, metadata and ``created_at`` are kept: the pipeline document's title
     and metadata never overwrite the stored ones. No ``DocumentModel`` or ``TextModel`` is added.
  4. If replacing one document fails (e.g. the flush or commit raises), only that document is rolled back and counted
     failed; the others are still replaced and committed.

- ``annotation_worker`` branches on ``job.type_``: a ``Reannotation`` job calls ``replace_docs_in_db`` (never
  ``save_docs_to_db``), never calls ``send_to_topic_model`` or enqueues anything on the topic-model queue, never calls
  ``write_batch_snapshot`` and records progress with ``JobUpdateRequest(id, completed, failed)``. ``Annotation`` jobs
  are unchanged.
- ``on_annotation_job_complete`` loads the job with ``JobRepository(session).get(event.job_id)``. For a
  ``Reannotation`` job it does not publish a snapshot and does not enqueue a topic ``FINALIZE``; it still recreates the
  indexes and marks the job Completed; then it creates an ``AnalyticsUpdate`` job owned by the reannotation job's
  ``user_id``, acquires the analytics lock (``ANALYTICS_LOCK_KEY``, ``timeout=LOCK_TIMEOUT``) WAITING while another
  rebuild holds it, and awaits ``run_rebuild(job, lock, root=config.analytics_data_dir, ...)`` (imported into
  ``lang3s.services.apps.annotation``). ``Annotation`` jobs never trigger a rebuild.
- ``recover_indexes_on_startup`` does not recreate the indexes while a ``Reannotation`` job is running (it asks
  ``JobRepository.get_running_count`` about both job types, one call per type or one call with several types).

Postgres is replaced by ``ReplaceSession``, an in-memory stand-in for ``AsyncSession`` holding stored
``DocumentModel`` rows. It accepts either style of implementation: Core statements (``select``/``delete``/``update``/
``insert``) or ORM changes (``session.add``, ``session.get``, mutating the stored objects or their ``annotations``
collection). Changes only become visible to the assertions once committed, and a rollback restores the stored
objects. Redis, the job repository, the pipeline and the rebuild are mocked. No models, GPU or network are used.
"""

import asyncio
import contextlib
import datetime
import io
import re
import sys
from collections import defaultdict
from collections.abc import AsyncIterator, Iterable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import alembic.context
import numpy as np
import pytest
from alembic.config import Config
from alembic.operations import Operations
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import Delete, Insert, Select, Update
from sqlalchemy.dialects import postgresql
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm.exc import StaleDataError
from sqlalchemy.sql import visitors
from sqlalchemy.sql.elements import BinaryExpression, BindParameter
from sqlalchemy.sql.functions import FunctionElement

from lang3s.core import config
from lang3s.core.parallel.core import Event, JobCompleteEvent
from lang3s.core.schema import File, Job, JobCreateRequest, JobStatus, JobType, JobUpdateRequest
from lang3s.nlp.schema import Document
from lang3s.services.apps import annotation as annotation_app
from lang3s.services.common.adapters import annotations_to_db, document_to_db
from lang3s.services.common.event import EventType
from lang3s.services.common.text_models import (
    ANNOTATION_HNSW_INDEXES,
    DocumentModel,
    TextAnnotationModel,
    TextModel,
)
from lang3s.services.db import import_models
from lang3s.services.domain.analytics.rebuild import ANALYTICS_LOCK_KEY, LOCK_TIMEOUT
from lang3s.services.domain.job.models import JobModel

import_models()

SERVICES_DIR = Path(__file__).resolve().parents[1]
ALEMBIC_INI = SERVICES_DIR / "alembic.ini"
NEW_REVISION = "0004_add_reannotation_job_type"
PREVIOUS_REVISION = "0003_widen_document_id"
INDEX_ARGS = (TextAnnotationModel, list(ANNOTATION_HNSW_INDEXES))

CREATED_AT = datetime.datetime(2026, 1, 2, 3, 4, 5, tzinfo=datetime.timezone.utc)
OLD_UPDATED_AT = datetime.datetime(2026, 2, 3, 4, 5, 6, tzinfo=datetime.timezone.utc)
STORED_TITLE = "Stored title"
STORED_METADATA = {"origin": "upload", "author": "someone"}
STORED_TEXT_METADATA = {"language": "en", "uploaded_by": "someone"}


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


# ====================================================================================================================
# Document fixtures
# ====================================================================================================================


def _emb(value: float) -> np.ndarray:
    return np.full(config.semantic_embedding_dimension, value, dtype=np.float32)


def _pipeline_doc(
    doc_id: str,
    *,
    seed: float,
    title: str = "Pipeline title",
    metadata: dict[str, Any] | None = None,
    n_tokens: int = 2,
    with_annotations: bool = True,
) -> Document:
    """A pipeline output document: one sentence, ``n_tokens`` tokens and one entity, each with an embedding."""
    words = [f"w{int(seed * 10)}x{i}" for i in range(n_tokens)]
    content = " ".join(words) + "."
    doc = Document.create_text_document(
        document_id=doc_id,
        document_title=title,
        document_metadata=dict(metadata if metadata is not None else {"pipeline": "metadata"}),
        text_content=content,
        text_metadata={"language": "en", "from": "pipeline"},
    )
    text = doc.text
    text.embedding = _emb(seed)
    if not with_annotations:
        return doc
    text.add_annotation(
        start=0,
        end=n_tokens,
        type_="sentence",
        value="sentence",
        content=content,
        source="test",
        sentence_index=0,
        embedding=_emb(seed + 0.01),
    )
    for i, word in enumerate(words):
        text.add_annotation(
            start=i,
            end=i + 1,
            type_="token",
            value="NOUN",
            content=word,
            source="test",
            sentence_index=0,
            embedding=_emb(seed + 0.02 + i / 1000),
        )
    text.add_annotation(
        start=0,
        end=1,
        type_="entity",
        value="PERSON",
        content=words[0],
        source="test",
        sentence_index=0,
        embedding=_emb(seed + 0.05),
    )
    return doc


@dataclass
class Stored:
    model: DocumentModel
    text_id: str
    annotation_ids: set[str]
    text_embedding: np.ndarray


def _stored(doc_id: str, *, seed: float = 0.1) -> Stored:
    """A document already in Postgres: stored title/metadata/created_at differ from what the pipeline returns."""
    old = _pipeline_doc(doc_id, seed=seed, title=STORED_TITLE, metadata=STORED_METADATA)
    model = document_to_db(old)
    model.created_at = CREATED_AT
    model.updated_at = OLD_UPDATED_AT
    model.text.created_at = CREATED_AT
    model.text.updated_at = OLD_UPDATED_AT
    model.text.metadata_json = dict(STORED_TEXT_METADATA)
    return Stored(
        model=model,
        text_id=model.text.id,
        annotation_ids={a.id for a in model.text.annotations},
        text_embedding=np.asarray(old.text.embedding),
    )


def _ann_ids(doc: Document) -> set[str]:
    return {a.id for a in doc.text.annotations}


def _ann_embeddings(doc: Document) -> dict[str, np.ndarray]:
    return {a.id: np.asarray(a.embedding, dtype=np.float32) for a in doc.text.annotations}


def _vec(value: Any) -> np.ndarray:
    if hasattr(value, "to_numpy"):
        value = value.to_numpy()
    return np.asarray(value, dtype=np.float32)


# ====================================================================================================================
# ReplaceSession: an in-memory AsyncSession over stored documents
# ====================================================================================================================


_FRESH_TIMESTAMP_FUNCTIONS = {
    "now",
    "current_timestamp",
    "statement_timestamp",
    "transaction_timestamp",
    "clock_timestamp",
    "localtimestamp",
}
_FRESH_TIMESTAMP_SQL = re.compile(
    r"^\s*(?:now\(\)|current_timestamp(?:\(\))?|statement_timestamp\(\)|transaction_timestamp\(\)"
    r"|clock_timestamp\(\)|localtimestamp)\s*$",
    re.IGNORECASE,
)

_COLUMN_NAMES = {"metadata_json": "metadata", "type_": "type"}


@dataclass(frozen=True)
class _SqlExpr:
    """An UPDATE column set to a SQL expression (for example ``now()``) rather than a bound value."""

    sql: str


def _is_fresh_timestamp(value: Any, old: datetime.datetime) -> bool:
    """Whether ``value`` sets a timestamp to "now": a ``now()``-like SQL expression or a datetime after ``old``."""
    if isinstance(value, _SqlExpr):
        return bool(_FRESH_TIMESTAMP_SQL.match(value.sql))
    if isinstance(value, FunctionElement):
        return str(getattr(value, "name", "")).lower() in _FRESH_TIMESTAMP_FUNCTIONS
    if isinstance(value, datetime.datetime):
        if value.tzinfo is None:
            value = value.replace(tzinfo=datetime.timezone.utc)
        return value > old
    return False


def _where_filters(clause: Any) -> dict[str, set[Any]]:
    """The ``table.column -> values`` filters of a WHERE clause (``col == :v`` and ``col IN (:vs)``)."""
    filters: dict[str, set[Any]] = defaultdict(set)
    if clause is None:
        return {}
    for element in visitors.iterate(clause):
        if not isinstance(element, BinaryExpression) or not isinstance(element.right, BindParameter):
            continue
        left = element.left
        table = getattr(getattr(left, "table", None), "name", None)
        name = getattr(left, "name", None)
        if not table or not name:
            continue
        value = element.right.effective_value
        values = value if isinstance(value, (list, tuple, set, frozenset)) else [value]
        filters[f"{table}.{name}"].update(v for v in values if isinstance(v, (str, int)))
    return dict(filters)


_DOC_FILTER_KEYS = {
    "documents.id": "doc",
    "texts.document_id": "doc",
    "text_annotations.document_id": "doc",
    "texts.id": "text",
    "text_annotations.owner_id": "text",
}
_ROW_FILTER_KEYS = {
    "text_annotations.id": "id",
    "text_annotations.owner_id": "owner_id",
    "text_annotations.document_id": "document_id",
}


def _split_top_level(text: str) -> list[str]:
    parts: list[str] = []
    depth, current = 0, ""
    for ch in text:
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
        if ch == "," and depth == 0:
            parts.append(current)
            current = ""
        else:
            current += ch
    if current.strip():
        parts.append(current)
    return parts


def _set_clause(sql: str, params: dict[str, Any]) -> dict[str, Any]:
    """The ``column -> value`` pairs of a compiled UPDATE's SET clause (bound values, or ``_SqlExpr``)."""
    match = re.search(r"\bSET\s+(.*?)(?:\s+WHERE\s+|\s+RETURNING\s+|$)", sql, re.S)
    if not match:
        return {}
    values: dict[str, Any] = {}
    for part in _split_top_level(match.group(1)):
        name, _, expr = part.partition("=")
        bind = re.search(r"%\((\w+)\)s", expr)
        values[name.strip().strip('"')] = (
            params[bind.group(1)] if bind and bind.group(1) in params else _SqlExpr(expr.strip())
        )
    return values


def _table_name(stmt: Any) -> str:
    return str(getattr(stmt.table, "name", stmt.table))


@dataclass
class _AnnRow:
    id: str
    owner_id: str | None
    document_id: str | None
    type_: str | None
    embedding: Any


class _Row(tuple):
    def __new__(cls, values: Iterable[Any], names: Iterable[str]) -> "_Row":
        row = super().__new__(cls, tuple(values))
        row._names = tuple(names)  # type: ignore[attr-defined]
        return row

    def __getattr__(self, name: str) -> Any:
        names: tuple[str, ...] = self.__dict__.get("_names", ())
        if name in names:
            return self[names.index(name)]
        raise AttributeError(name)

    def as_mapping(self) -> dict[str, Any]:
        return dict(zip(self.__dict__.get("_names", ()), self))

    @property
    def _mapping(self) -> dict[str, Any]:
        return self.as_mapping()

    def _tuple(self) -> tuple[Any, ...]:
        return tuple(self)

    @property
    def t(self) -> tuple[Any, ...]:
        return tuple(self)


class _Scalars:
    def __init__(self, values: list[Any]) -> None:
        self._values = values

    def all(self) -> list[Any]:
        return list(self._values)

    def first(self) -> Any:
        return self._values[0] if self._values else None

    def one(self) -> Any:
        assert len(self._values) == 1, self._values
        return self._values[0]

    def one_or_none(self) -> Any:
        assert len(self._values) <= 1, self._values
        return self._values[0] if self._values else None

    def unique(self, *_a: Any) -> "_Scalars":
        return self

    def __iter__(self) -> Any:
        return iter(list(self._values))


class _Result:
    def __init__(self, rows: list[_Row], rowcount: int = 0) -> None:
        self._rows = rows
        self.rowcount = rowcount

    def scalars(self, *_a: Any) -> _Scalars:
        return _Scalars([r[0] for r in self._rows])

    def all(self) -> list[_Row]:
        return list(self._rows)

    fetchall = all

    def first(self) -> Any:
        return self._rows[0] if self._rows else None

    def one(self) -> Any:
        assert len(self._rows) == 1, self._rows
        return self._rows[0]

    def one_or_none(self) -> Any:
        assert len(self._rows) <= 1, self._rows
        return self._rows[0] if self._rows else None

    def scalar(self) -> Any:
        return self._rows[0][0] if self._rows else None

    def scalar_one(self) -> Any:
        return self.one()[0]

    def scalar_one_or_none(self) -> Any:
        row = self.one_or_none()
        return None if row is None else row[0]

    def unique(self, *_a: Any) -> "_Result":
        return self

    def tuples(self) -> "_Result":
        return self

    def mappings(self) -> _Scalars:
        return _Scalars([r.as_mapping() for r in self._rows])

    def __iter__(self) -> Any:
        return iter(list(self._rows))


class _Transaction:
    """``session.begin()``: commit on success, roll back on error. Also awaitable."""

    def __init__(self, session: "ReplaceSession") -> None:
        self.session = session

    def __await__(self) -> Any:
        async def _self() -> "_Transaction":
            return self

        return _self().__await__()

    async def __aenter__(self) -> "_Transaction":
        return self

    async def __aexit__(self, exc_type: Any, exc: Any, tb: Any) -> bool:
        if exc is None:
            await self.session.commit()
        else:
            await self.session.rollback()
        return False

    async def commit(self) -> None:
        await self.session.commit()

    async def rollback(self) -> None:
        await self.session.rollback()


class _Savepoint:
    """``session.begin_nested()``: on error (or a failing flush on exit) only the savepoint's changes are undone."""

    def __init__(self, session: "ReplaceSession") -> None:
        self.session = session
        self.mark = len(session.events)
        self.snapshot = session.snapshot()

    def __await__(self) -> Any:
        async def _self() -> "_Savepoint":
            return self

        return _self().__await__()

    def _undo(self) -> None:
        self.session.events = self.session.events[: self.mark]
        self.session.restore(self.snapshot)

    async def __aenter__(self) -> "_Savepoint":
        return self

    async def __aexit__(self, exc_type: Any, exc: Any, tb: Any) -> bool:
        if exc is not None:
            self._undo()
            return False
        try:
            self.session.check_failures(self.session.events[self.mark :], self.snapshot)
        except Exception:
            self._undo()
            raise
        return False

    async def commit(self) -> None:
        await self.__aexit__(None, None, None)

    async def rollback(self) -> None:
        self._undo()


class ReplaceSession:
    """In-memory stand-in for ``AsyncSession`` over stored documents.

    - ``fail_on`` maps a document ID to the exception a flush or commit raises while uncommitted changes touch it.
    - ``fail_on_delete`` maps a document ID to the exception ``execute`` raises for a DELETE that touches it.
    - ``vanished`` IDs were deleted concurrently after the lookup: SELECTs still return them, but UPDATE/DELETE
      statements on them affect no row (``rowcount == 0``), inserting annotations for them raises an FK
      ``IntegrityError`` on flush, and ORM changes to them raise ``StaleDataError`` on flush.

    WHERE clauses are matched column by column (``documents.id``, ``texts.id``, ``texts.document_id``,
    ``text_annotations.id/owner_id/document_id``), so a filter on the wrong column matches nothing. Committed effects
    are tracked in ``rows`` (the ``text_annotations`` table), the stored objects and the committed UPDATE values.
    ``commit_log`` holds, per commit that changed something, the document IDs it touched. ``forbidden`` collects writes
    that must never happen (new or deleted documents/texts, unfiltered DML, raw SQL, and so on).
    """

    def __init__(
        self,
        stored: Iterable[Stored] = (),
        *,
        fail_on: dict[str, Exception] | None = None,
        fail_on_delete: dict[str, Exception] | None = None,
        vanished: Iterable[str] = (),
    ) -> None:
        stored = list(stored)
        self.docs: dict[str, DocumentModel] = {s.model.id: s.model for s in stored}
        self.originals: dict[str, dict[str, Any]] = {}
        self.rows: dict[str, _AnnRow] = {}
        for s in stored:
            self.originals[s.model.id] = self._snap_doc(s.model)
            for a in s.model.text.annotations:
                self.rows[a.id] = _AnnRow(a.id, s.text_id, s.model.id, a.type_, a.embedding)
        self.fail_on = dict(fail_on or {})
        self.fail_on_delete = dict(fail_on_delete or {})
        self.vanished = set(vanished)
        self.events: list[tuple[Any, ...]] = []
        self.tx_snapshot = self.snapshot()
        self.commit_log: list[set[str]] = []
        self.doc_updates: dict[str, dict[str, Any]] = defaultdict(dict)
        self.text_updates: dict[str, dict[str, Any]] = defaultdict(dict)
        self.forbidden: list[str] = []
        self.commits = 0
        self.rollbacks = 0
        self.failures_raised: list[str] = []
        self.rowcounts: list[tuple[str, int]] = []

    # Snapshots -------------------------------------------------------------------------------------------------------
    @staticmethod
    def _snap_doc(model: DocumentModel) -> dict[str, Any]:
        text = model.text
        return {
            "id": model.id,
            "title": model.title,
            "metadata": dict(model.metadata_json or {}),
            "created_at": model.created_at,
            "updated_at": model.updated_at,
            "text_obj": text,
            "text_id": text.id,
            "text_document_id": text.document_id,
            "text_content": text.content,
            "text_metadata": dict(text.metadata_json or {}),
            "text_created_at": text.created_at,
            "text_embedding": text.embedding,
            "annotations": list(text.annotations),
        }

    def snapshot(self) -> dict[str, dict[str, Any]]:
        return {doc_id: self._snap_doc(m) for doc_id, m in self.docs.items()}

    def restore(self, snap: dict[str, dict[str, Any]]) -> None:
        for doc_id, s in snap.items():
            model = self.docs[doc_id]
            if model.text is not s["text_obj"]:
                model.text = s["text_obj"]
            model.title = s["title"]
            model.metadata_json = dict(s["metadata"])
            model.created_at = s["created_at"]
            model.updated_at = s["updated_at"]
            text = s["text_obj"]
            text.id = s["text_id"]
            text.document_id = s["text_document_id"]
            text.content = s["text_content"]
            text.metadata_json = dict(s["text_metadata"])
            text.created_at = s["text_created_at"]
            text.embedding = s["text_embedding"]
            if not _same_objects(text.annotations, s["annotations"]):
                text.annotations = list(s["annotations"])

    @staticmethod
    def _orm_changed(model: DocumentModel, s: dict[str, Any]) -> bool:
        text = model.text
        return (
            text is not s["text_obj"]
            or model.title != s["title"]
            or dict(model.metadata_json or {}) != s["metadata"]
            or model.created_at is not s["created_at"]
            or model.updated_at is not s["updated_at"]
            or text.id != s["text_id"]
            or text.content != s["text_content"]
            or dict(text.metadata_json or {}) != s["text_metadata"]
            or text.created_at is not s["text_created_at"]
            or text.embedding is not s["text_embedding"]
            or not _same_objects(text.annotations, s["annotations"])
        )

    # Filter matching -------------------------------------------------------------------------------------------------
    def _match_docs(self, filters: dict[str, set[Any]], snap: dict[str, dict[str, Any]]) -> set[str] | None:
        """Documents matching every known document/text filter, or ``None`` when no known filter is present."""
        known = [(key, values) for key, values in filters.items() if key in _DOC_FILTER_KEYS]
        if not known:
            return None
        return {
            doc_id
            for doc_id in self.docs
            if all(
                (doc_id if _DOC_FILTER_KEYS[key] == "doc" else snap[doc_id]["text_id"]) in values
                for key, values in known
            )
        }

    def _match_rows(self, filters: dict[str, set[Any]]) -> list[str] | None:
        """``text_annotations`` rows matching every known row filter, or ``None`` when none is present."""
        known = [(key, values) for key, values in filters.items() if key in _ROW_FILTER_KEYS]
        if not known:
            return None
        return [
            row_id
            for row_id, row in self.rows.items()
            if all(getattr(row, _ROW_FILTER_KEYS[key]) in values for key, values in known)
        ]

    def _doc_for_row(self, owner_id: Any, document_id: Any, snap: dict[str, dict[str, Any]]) -> set[str]:
        return {d for d in self.docs if d == document_id or snap[d]["text_id"] == owner_id} | (
            {document_id} if document_id is not None else set()
        )

    def _event_docs(self, event: tuple[Any, ...], snap: dict[str, dict[str, Any]]) -> set[str]:
        kind = event[0]
        if kind == "delete_stmt":
            filters = event[1]
            docs = self._match_docs(filters, snap) or set()
            matched = self._match_rows(filters) or []
            docs |= {self.rows[r].document_id for r in matched if self.rows[r].document_id is not None}  # type: ignore[misc]
            return docs
        if kind == "update":
            return self._match_docs(event[2], snap) or set()
        if kind in ("add", "delete_obj"):
            obj = event[1]
            owner = getattr(obj, "owner", None)
            owner_id = getattr(obj, "owner_id", None) or getattr(owner, "id", None)
            return self._doc_for_row(owner_id, getattr(obj, "document_id", None), snap)
        if kind == "insert":
            docs: set[str] = set()
            for row in event[1]:
                docs |= self._doc_for_row(row.owner_id, row.document_id, snap)
            return docs
        return set()

    def touched(self, events: list[tuple[Any, ...]], snap: dict[str, dict[str, Any]]) -> set[str]:
        touched: set[str] = set()
        for event in events:
            touched |= self._event_docs(event, snap)
        for doc_id, model in self.docs.items():
            if self._orm_changed(model, snap[doc_id]):
                touched.add(doc_id)
        return touched

    def check_failures(self, events: list[tuple[Any, ...]], snap: dict[str, dict[str, Any]]) -> None:
        for event in events:
            if event[0] in ("add", "insert"):
                for doc_id in sorted(self._event_docs(event, snap) & self.vanished):
                    self.failures_raised.append(doc_id)
                    raise IntegrityError(
                        "INSERT INTO text_annotations", {}, Exception("violates foreign key constraint")
                    )
        for doc_id in sorted(self.vanished):
            if doc_id in self.docs and self._orm_changed(self.docs[doc_id], snap[doc_id]):
                self.failures_raised.append(doc_id)
                raise StaleDataError("UPDATE statement on table 'documents' expected to update 1 row(s); 0 matched")
        for doc_id in sorted(self.touched(events, snap)):
            if doc_id in self.fail_on:
                self.failures_raised.append(doc_id)
                raise self.fail_on[doc_id]

    # Unit of work ----------------------------------------------------------------------------------------------------
    def add(self, obj: Any, *_a: Any, **_kw: Any) -> None:
        stored_texts = {id(m.text) for m in self.docs.values()} | {id(s["text_obj"]) for s in self.originals.values()}
        if isinstance(obj, DocumentModel):
            if not any(obj is m for m in self.docs.values()):
                self.forbidden.append(f"added a new DocumentModel {obj.id!r}")
            return
        if isinstance(obj, TextModel):
            if id(obj) not in stored_texts:
                self.forbidden.append(f"added a new TextModel for {obj.document_id!r}")
            return
        if isinstance(obj, TextAnnotationModel):
            owner = obj.owner
            if owner is not None and id(owner) not in stored_texts:
                self.forbidden.append(
                    f"annotation {obj.id!r} is linked to a new TextModel (adding it would cascade a texts INSERT)"
                )
            self.events.append(("add", obj))
            return
        self.forbidden.append(f"added unexpected object {type(obj).__name__}")

    def add_all(self, objs: Iterable[Any]) -> None:
        for obj in objs:
            self.add(obj)

    async def delete(self, obj: Any) -> None:
        if isinstance(obj, TextAnnotationModel):
            self.events.append(("delete_obj", obj))
        else:
            self.forbidden.append(f"deleted {type(obj).__name__}")

    async def merge(self, obj: Any, *_a: Any, **_kw: Any) -> Any:
        if isinstance(obj, (DocumentModel, TextModel)):
            self.forbidden.append(f"merged {type(obj).__name__}")
            return obj
        self.add(obj)
        return obj

    async def get(self, entity: Any, ident: Any, *_a: Any, **_kw: Any) -> Any:
        if entity is DocumentModel:
            return self.docs.get(ident)
        if entity is TextModel:
            return next((m.text for m in self.docs.values() if m.text.id == ident), None)
        return None

    async def refresh(self, *_a: Any, **_kw: Any) -> None:
        return None

    def expire(self, *_a: Any, **_kw: Any) -> None:
        return None

    def expire_all(self) -> None:
        return None

    def expunge(self, *_a: Any, **_kw: Any) -> None:
        return None

    def in_transaction(self) -> bool:
        return True

    @property
    def no_autoflush(self) -> Any:
        return contextlib.nullcontext()

    def begin(self) -> _Transaction:
        return _Transaction(self)

    def begin_nested(self) -> _Savepoint:
        return _Savepoint(self)

    async def flush(self, *_a: Any, **_kw: Any) -> None:
        self.check_failures(self.events, self.tx_snapshot)

    async def commit(self) -> None:
        self.check_failures(self.events, self.tx_snapshot)
        touched = self.touched(self.events, self.tx_snapshot)
        self._apply()
        if touched:
            self.commit_log.append(touched)
        self.commits += 1
        self.events = []
        self.tx_snapshot = self.snapshot()

    async def rollback(self) -> None:
        self.rollbacks += 1
        self.restore(self.tx_snapshot)
        self.events = []
        self.tx_snapshot = self.snapshot()

    async def close(self) -> None:
        return None

    def _apply(self) -> None:
        snap = self.tx_snapshot
        for event in self.events:
            kind = event[0]
            if kind == "delete_stmt":
                for row_id in self._match_rows(event[1]) or []:
                    if self.rows[row_id].document_id not in self.vanished:
                        del self.rows[row_id]
            elif kind == "delete_obj":
                self.rows.pop(event[1].id, None)
            elif kind == "add":
                obj = event[1]
                owner_id = obj.owner_id or (obj.owner.id if obj.owner is not None else None)
                self.rows[obj.id] = _AnnRow(obj.id, owner_id, obj.document_id, obj.type_, obj.embedding)
            elif kind == "insert":
                for row in event[1]:
                    self.rows[row.id] = row
            elif kind == "update":
                _, table, filters, values = event
                target = self.doc_updates if table == "documents" else self.text_updates
                for doc_id in (self._match_docs(filters, snap) or set()) - self.vanished:
                    target[doc_id].update(values)
        for doc_id, model in self.docs.items():
            s = snap[doc_id]
            if model.text is not s["text_obj"]:
                self.forbidden.append(f"replaced the stored TextModel of {doc_id!r}")
                continue
            before, now = s["annotations"], list(model.text.annotations)
            for ann in before:
                if not any(ann is other for other in now):
                    self.rows.pop(ann.id, None)
            for ann in now:
                if not any(ann is other for other in before):
                    self.rows[ann.id] = _AnnRow(
                        ann.id, model.text.id, ann.document_id or doc_id, ann.type_, ann.embedding
                    )

    # Statements ------------------------------------------------------------------------------------------------------
    async def execute(self, stmt: Any, params: Any = None, *_a: Any, **_kw: Any) -> _Result:
        if isinstance(stmt, Select):
            return _Result(self._select(stmt))
        if isinstance(stmt, Delete):
            return self._record_delete(stmt)
        if isinstance(stmt, Update):
            return _Result([], rowcount=self._record_update(stmt, params))
        if isinstance(stmt, Insert):
            self._record_insert(stmt, params)
            return _Result([], rowcount=1)
        self.forbidden.append(f"executed unsupported statement {type(stmt).__name__}: {stmt}")
        return _Result([])

    async def scalars(self, stmt: Any, *_a: Any, **_kw: Any) -> _Scalars:
        return (await self.execute(stmt)).scalars()

    async def scalar(self, stmt: Any, *_a: Any, **_kw: Any) -> Any:
        return (await self.execute(stmt)).scalar()

    def _select(self, stmt: Select[Any]) -> list[_Row]:
        descriptions = stmt.column_descriptions
        if any(
            getattr(d.get("entity"), "__tablename__", None) in ("text_annotations", "kb_entity_mentions", "kb_entities")
            for d in descriptions
        ):
            return []
        matched = self._match_docs(_where_filters(stmt.whereclause), self.snapshot())
        rows: list[_Row] = []
        for doc_id, model in self.docs.items():
            if matched is not None and doc_id not in matched:
                continue
            values: list[Any] = []
            for d in descriptions:
                expr, entity = d["expr"], d.get("entity")
                if expr is DocumentModel:
                    values.append(model)
                elif expr is TextModel:
                    values.append(model.text)
                else:
                    key = getattr(getattr(expr, "element", expr), "key", None) or d["name"]
                    source = model.text if entity is TextModel else model
                    values.append(getattr(source, key))
            rows.append(_Row(values, [d["name"] for d in descriptions]))
        return rows

    def _record_delete(self, stmt: Delete) -> _Result:
        table = _table_name(stmt)
        if table in ("kb_entity_mentions", "kb_entities"):
            return _Result([], rowcount=0)
        if table != "text_annotations":
            self.forbidden.append(f"DELETE FROM {table}")
            return _Result([])
        filters = _where_filters(stmt.whereclause)
        matched = self._match_rows(filters)
        if matched is None:
            self.forbidden.append("DELETE FROM text_annotations without an id/owner_id/document_id filter")
            return _Result([])
        event = ("delete_stmt", filters)
        for doc_id in sorted(self._event_docs(event, self.tx_snapshot)):
            if doc_id in self.fail_on_delete:
                self.failures_raised.append(doc_id)
                raise self.fail_on_delete[doc_id]
        self.events.append(event)
        rowcount = sum(1 for r in matched if self.rows[r].document_id not in self.vanished)
        self.rowcounts.append(("delete:text_annotations", rowcount))
        return _Result([], rowcount=rowcount)

    def _record_update(self, stmt: Update, params: Any) -> int:
        table = _table_name(stmt)
        if table not in ("documents", "texts"):
            self.forbidden.append(f"UPDATE {table}")
            return 0
        updates: list[tuple[dict[str, set[Any]], dict[str, Any]]] = []
        if isinstance(params, (list, tuple, dict)):
            for p in params if isinstance(params, (list, tuple)) else [params]:
                values = {_COLUMN_NAMES.get(k, k): v for k, v in p.items()}
                filters = dict(_where_filters(stmt.whereclause))
                if "id" in values:
                    filters[f"{table}.id"] = {values.pop("id")}
                values.setdefault("updated_at", _SqlExpr("now()"))  # the models' onupdate
                updates.append((filters, values))
        else:
            compiled = stmt.compile(dialect=postgresql.dialect())
            updates.append((_where_filters(stmt.whereclause), _set_clause(str(compiled), dict(compiled.params))))
        rowcount = 0
        for filters, values in updates:
            matched = self._match_docs(filters, self.tx_snapshot)
            if matched is None:
                self.forbidden.append(f"UPDATE {table} without an id/document_id filter")
                continue
            self.events.append(("update", table, filters, values))
            rowcount += len(matched - self.vanished)
        self.rowcounts.append((f"update:{table}", rowcount))
        return rowcount

    def _record_insert(self, stmt: Insert, params: Any) -> None:
        table = _table_name(stmt)
        if table != "text_annotations":
            self.forbidden.append(f"INSERT INTO {table}")
            return
        dicts: list[dict[str, Any]] = []
        if isinstance(params, (list, tuple)):
            dicts = [dict(p) for p in params]
        elif isinstance(params, dict):
            dicts = [dict(params)]
        else:
            raw = stmt.compile(dialect=postgresql.dialect()).params
            grouped: dict[int, dict[str, Any]] = defaultdict(dict)
            for key, value in raw.items():
                m = re.fullmatch(r"(.+)_m(\d+)", key)
                if m:
                    grouped[int(m.group(2))][m.group(1)] = value
                else:
                    grouped[0][key] = value
            dicts = [grouped[i] for i in sorted(grouped)]
        rows = [
            _AnnRow(
                str(d.get("id")),
                d.get("owner_id"),
                d.get("document_id"),
                d.get("type_", d.get("type")),
                d.get("embedding"),
            )
            for d in dicts
        ]
        self.events.append(("insert", rows))

    # Committed-state queries -----------------------------------------------------------------------------------------
    def rows_for(self, doc_id: str) -> list[_AnnRow]:
        text_id = self.originals[doc_id]["text_id"] if doc_id in self.originals else None
        return [r for r in self.rows.values() if r.document_id == doc_id or (text_id and r.owner_id == text_id)]

    def annotation_ids(self, doc_id: str) -> set[str]:
        return {r.id for r in self.rows_for(doc_id)}

    def text_embedding(self, doc_id: str) -> np.ndarray:
        if "embedding" in self.text_updates[doc_id]:
            return _vec(self.text_updates[doc_id]["embedding"])
        return _vec(self.docs[doc_id].text.embedding)

    def updated_at_set(self, doc_id: str) -> bool:
        """Whether a committed change set ``documents.updated_at`` to "now" (``now()`` or a newer datetime)."""
        old = self.originals[doc_id]["updated_at"]
        if "updated_at" in self.doc_updates[doc_id]:
            return _is_fresh_timestamp(self.doc_updates[doc_id]["updated_at"], old)
        current = self.docs[doc_id].updated_at
        return current is not old and _is_fresh_timestamp(current, old)

    def document_field(self, doc_id: str, column: str, attr: str) -> Any:
        if column in self.doc_updates[doc_id]:
            return self.doc_updates[doc_id][column]
        return getattr(self.docs[doc_id], attr)

    def text_field(self, doc_id: str, column: str, attr: str) -> Any:
        if column in self.text_updates[doc_id]:
            return self.text_updates[doc_id][column]
        return getattr(self.docs[doc_id].text, attr)

    def touched_ids_in_commits(self) -> set[str]:
        return set().union(*self.commit_log) if self.commit_log else set()


def _same_objects(a: Iterable[Any], b: Iterable[Any]) -> bool:
    a, b = list(a), list(b)
    return len(a) == len(b) and all(x is y for x, y in zip(a, b))


async def _replace(docs: list[Document], session: ReplaceSession) -> Any:
    return await annotation_app.replace_docs_in_db(docs, session)  # type: ignore[arg-type]


def _assert_replaced(session: ReplaceSession, stored: Stored, new: Document) -> None:
    doc_id = stored.model.id
    rows = session.rows_for(doc_id)
    assert {r.id for r in rows} == _ann_ids(new), "stored annotations were not replaced by the pipeline's annotations"
    assert all(r.owner_id == stored.text_id for r in rows), "new annotations must hang off the existing texts row"
    assert all(r.document_id == doc_id for r in rows)
    expected = _ann_embeddings(new)
    for row in rows:
        np.testing.assert_allclose(_vec(row.embedding), expected[row.id], rtol=1e-3)
    np.testing.assert_allclose(session.text_embedding(doc_id), _vec(new.text.embedding), rtol=1e-3)
    assert session.updated_at_set(doc_id), "documents.updated_at was not set"


def _assert_kept_previous(session: ReplaceSession, stored: Stored) -> None:
    doc_id = stored.model.id
    assert session.annotation_ids(doc_id) == stored.annotation_ids
    assert all(r.owner_id == stored.text_id for r in session.rows_for(doc_id))
    np.testing.assert_allclose(session.text_embedding(doc_id), _vec(stored.text_embedding), rtol=1e-3)
    assert not session.updated_at_set(doc_id)


def _assert_identity_kept(session: ReplaceSession, stored: Stored) -> None:
    doc_id = stored.model.id
    model = session.docs[doc_id]
    assert model.id == doc_id
    assert session.document_field(doc_id, "id", "id") == doc_id
    assert session.document_field(doc_id, "title", "title") == STORED_TITLE
    assert dict(session.document_field(doc_id, "metadata", "metadata_json")) == STORED_METADATA
    assert session.document_field(doc_id, "created_at", "created_at") == CREATED_AT
    assert model.text is session.originals[doc_id]["text_obj"]
    assert session.text_field(doc_id, "id", "id") == stored.text_id
    assert session.text_field(doc_id, "document_id", "document_id") == doc_id
    assert session.text_field(doc_id, "content", "content") == session.originals[doc_id]["text_content"]
    assert dict(session.text_field(doc_id, "metadata", "metadata_json")) == STORED_TEXT_METADATA
    assert session.text_field(doc_id, "created_at", "created_at") == CREATED_AT


# ====================================================================================================================
# AC1: JobType.Reannotation and its migration; annotation jobs still reject existing IDs
# ====================================================================================================================


def test_ac1_job_type_has_reannotation_value():
    assert JobType.Reannotation == "reannotation"
    assert JobType("reannotation") is JobType.Reannotation
    assert JobType.Annotation == "annotation"


def test_ac1_job_model_enum_accepts_reannotation():
    enums = JobModel.__table__.c.type.type.enums  # type: ignore[attr-defined]
    assert "Reannotation" in enums
    assert "Annotation" in enums


def test_ac1_job_create_request_accepts_reannotation():
    request = JobCreateRequest.model_validate({"name": "Reannotate", "type_": "reannotation"})
    assert request.type_ is JobType.Reannotation


def _script() -> ScriptDirectory:
    return ScriptDirectory.from_config(Config(str(ALEMBIC_INI)))


def test_ac1_reannotation_revision_is_single_head_after_0003():
    script = _script()
    # Story 062 adds a later revision, so 0004 is no longer the head: it must still be in the single linear history.
    heads = script.get_heads()
    assert len(heads) == 1, heads
    assert NEW_REVISION in {r.revision for r in script.walk_revisions()}
    rev = script.get_revision(NEW_REVISION)
    assert rev is not None
    assert rev.down_revision == PREVIOUS_REVISION


def _offline_sql(monkeypatch: pytest.MonkeyPatch, direction: str) -> str:
    script = _script()
    assert NEW_REVISION in {r.revision for r in script.walk_revisions()}, f"revision {NEW_REVISION} missing"
    rev = script.get_revision(NEW_REVISION)
    assert rev is not None
    monkeypatch.setattr(alembic.context, "is_offline_mode", lambda: True)
    buf = io.StringIO()
    ctx = MigrationContext.configure(
        dialect_name="postgresql",
        opts={"as_sql": True, "output_buffer": buf, "literal_binds": True},
    )
    with Operations.context(ctx):
        getattr(rev.module, direction)()
    return buf.getvalue()


def test_ac1_reannotation_upgrade_adds_enum_value_and_keeps_rows(monkeypatch: pytest.MonkeyPatch):
    sql = _offline_sql(monkeypatch, "upgrade")
    pattern = re.compile(
        r"ALTER\s+TYPE\s+\"?job_type_enum\"?\s+ADD\s+VALUE\s+(?:IF\s+NOT\s+EXISTS\s+)?'Reannotation'", re.IGNORECASE
    )
    assert pattern.search(sql), sql
    assert "'reannotation'" not in sql, "Postgres stores JobType member names, not values"
    assert not re.search(r"\bDROP\s+(?:TABLE|TYPE)\b", sql, re.IGNORECASE), sql
    assert not re.search(r"\bDELETE\s+FROM\b", sql, re.IGNORECASE), sql
    assert not re.search(r"\bTRUNCATE\b", sql, re.IGNORECASE), sql


def test_ac1_reannotation_revision_defines_downgrade():
    rev = _script().get_revision(NEW_REVISION)
    assert rev is not None
    assert callable(getattr(rev.module, "downgrade", None))


# ====================================================================================================================
# AC2: replace_docs_in_db replaces annotations of existing documents, one transaction per document
# ====================================================================================================================


@pytest.mark.anyio
async def test_ac2_replace_swaps_annotations_under_the_existing_text_row():
    stored = _stored("doc-a", seed=0.1)
    new = _pipeline_doc("doc-a", seed=0.6)
    new_ids = _ann_ids(new)
    assert new_ids.isdisjoint(stored.annotation_ids)
    session = ReplaceSession([stored])

    result = await _replace([new], session)

    assert result.saved == [new]
    assert result.failed == []
    _assert_replaced(session, stored, new)
    types = {r.type_ for r in session.rows_for("doc-a")}
    assert {"sentence", "token", "entity"} <= types
    assert session.forbidden == []


@pytest.mark.anyio
async def test_ac2_replace_returns_a_save_result():
    stored = _stored("doc-a")
    session = ReplaceSession([stored])

    result = await _replace([_pipeline_doc("doc-a", seed=0.7)], session)

    assert isinstance(result, annotation_app.SaveResult)


@pytest.mark.anyio
async def test_ac2_replace_keeps_id_title_metadata_text_and_created_at_and_sets_updated_at():
    stored = _stored("doc-a")
    new = _pipeline_doc("doc-a", seed=0.6, title="A different pipeline title", metadata={"pipeline": "overwrites?"})
    session = ReplaceSession([stored])

    await _replace([new], session)

    _assert_identity_kept(session, stored)
    assert session.updated_at_set("doc-a")


@pytest.mark.anyio
async def test_ac2_replace_creates_no_document_or_text_rows():
    stored = _stored("doc-a")
    session = ReplaceSession([stored])

    await _replace([_pipeline_doc("doc-a", seed=0.6)], session)

    assert session.forbidden == []


@pytest.mark.anyio
async def test_ac2_replace_commits_each_document_in_its_own_transaction():
    stored = [_stored("doc-a", seed=0.1), _stored("doc-b", seed=0.2), _stored("doc-c", seed=0.3)]
    new = [_pipeline_doc("doc-a", seed=0.6), _pipeline_doc("doc-b", seed=0.7), _pipeline_doc("doc-c", seed=0.8)]
    session = ReplaceSession(stored)

    result = await _replace(new, session)

    assert result.saved == new
    assert result.failed == []
    assert session.commit_log, "nothing was committed"
    assert all(len(touched) == 1 for touched in session.commit_log), session.commit_log
    assert session.touched_ids_in_commits() == {"doc-a", "doc-b", "doc-c"}
    for s, d in zip(stored, new):
        _assert_replaced(session, s, d)
        _assert_identity_kept(session, s)


@pytest.mark.anyio
async def test_ac2_replace_with_no_pipeline_annotations_clears_the_stored_ones():
    stored = _stored("doc-a")
    new = _pipeline_doc("doc-a", seed=0.6, with_annotations=False)
    session = ReplaceSession([stored])

    result = await _replace([new], session)

    assert result.saved == [new]
    assert session.annotation_ids("doc-a") == set()
    np.testing.assert_allclose(session.text_embedding("doc-a"), _vec(new.text.embedding), rtol=1e-3)
    assert session.updated_at_set("doc-a")


@pytest.mark.anyio
async def test_ac2_replace_rejects_later_in_batch_duplicates():
    stored = _stored("doc-a")
    first, second = _pipeline_doc("doc-a", seed=0.6), _pipeline_doc("doc-a", seed=0.9)
    session = ReplaceSession([stored])

    result = await _replace([first, second], session)

    assert result.saved == [first]
    assert len(result.failed) == 1 and result.failed[0] is second
    _assert_replaced(session, stored, first)


@pytest.mark.anyio
async def test_ac2_replace_of_empty_batch_returns_empty_result():
    session = ReplaceSession([_stored("doc-a")])

    result = await _replace([], session)

    assert result.saved == []
    assert result.failed == []
    assert session.commit_log == []


# ====================================================================================================================
# AC3: a failing document keeps its previous annotations; the rest of the batch is still replaced
# ====================================================================================================================


def _flush_error(kind: str) -> Exception:
    if kind == "integrity":
        return IntegrityError("INSERT INTO text_annotations", {}, Exception("violates foreign key constraint"))
    return OperationalError("UPDATE texts", {}, Exception("canceling statement due to statement timeout"))


@pytest.mark.anyio
@pytest.mark.parametrize("failing", ["doc-a", "doc-b", "doc-c"])
@pytest.mark.parametrize("kind", ["integrity", "operational"])
async def test_ac3_failed_document_keeps_previous_annotations_and_others_are_replaced(failing: str, kind: str):
    stored = {d: _stored(d, seed=s) for d, s in (("doc-a", 0.1), ("doc-b", 0.2), ("doc-c", 0.3))}
    new = {d: _pipeline_doc(d, seed=s) for d, s in (("doc-a", 0.6), ("doc-b", 0.7), ("doc-c", 0.8))}
    session = ReplaceSession(stored.values(), fail_on={failing: _flush_error(kind)})
    batch = list(new.values())

    result = await _replace(batch, session)

    assert session.failures_raised, "the failing document's flush/commit was never reached"
    assert [d.id for d in result.failed] == [failing]
    assert result.failed[0] is new[failing]
    assert [d.id for d in result.saved] == [d for d in new if d != failing]
    assert session.rollbacks >= 1
    _assert_kept_previous(session, stored[failing])
    _assert_identity_kept(session, stored[failing])
    for doc_id in new:
        if doc_id != failing:
            _assert_replaced(session, stored[doc_id], new[doc_id])
    assert failing not in session.touched_ids_in_commits()
    assert all(len(touched) == 1 for touched in session.commit_log), session.commit_log
    assert session.forbidden == []


@pytest.mark.anyio
async def test_ac3_every_document_failing_replaces_nothing():
    stored = [_stored("doc-a", seed=0.1), _stored("doc-b", seed=0.2)]
    errors: dict[str, Exception] = {"doc-a": _flush_error("integrity"), "doc-b": _flush_error("operational")}
    session = ReplaceSession(stored, fail_on=errors)
    batch = [_pipeline_doc("doc-a", seed=0.6), _pipeline_doc("doc-b", seed=0.7)]

    result = await _replace(batch, session)

    assert result.saved == []
    assert result.failed == batch
    for s in stored:
        _assert_kept_previous(session, s)


# ====================================================================================================================
# AC4: unknown IDs are counted failed and never created
# ====================================================================================================================


@pytest.mark.anyio
async def test_ac4_unknown_id_is_failed_and_not_created():
    stored = _stored("doc-a")
    known, ghost = _pipeline_doc("doc-a", seed=0.6), _pipeline_doc("ghost", seed=0.7)
    session = ReplaceSession([stored])

    result = await _replace([ghost, known], session)

    assert result.saved == [known]
    assert result.failed == [ghost]
    _assert_replaced(session, stored, known)
    assert [r for r in session.rows.values() if r.document_id == "ghost"] == []
    assert not (_ann_ids(ghost) & set(session.rows))
    assert "ghost" not in session.touched_ids_in_commits()
    assert session.forbidden == []


@pytest.mark.anyio
async def test_ac4_batch_of_only_unknown_ids_fails_all_and_writes_nothing():
    session = ReplaceSession([])
    batch = [_pipeline_doc("x", seed=0.6), _pipeline_doc("y", seed=0.7)]

    result = await _replace(batch, session)

    assert result.saved == []
    assert result.failed == batch
    assert session.rows == {}
    assert session.commit_log == []
    assert session.forbidden == []


# ====================================================================================================================
# AC2 / AC3 (review follow-ups): concurrent deletes, DELETE failures, mixed batches, annotation row ordering
# ====================================================================================================================


@pytest.mark.anyio
@pytest.mark.parametrize("with_annotations", [False, True], ids=["no-annotations", "with-annotations"])
async def test_ac3_document_deleted_concurrently_is_rolled_back_and_failed(with_annotations: bool):
    """The document vanished between the lookup and its turn: ``UPDATE documents`` matches no row, so it fails."""
    stored = {d: _stored(d, seed=s) for d, s in (("doc-a", 0.1), ("doc-b", 0.2), ("doc-c", 0.3))}
    new = {
        d: _pipeline_doc(d, seed=s, with_annotations=with_annotations)
        for d, s in (("doc-a", 0.6), ("doc-b", 0.7), ("doc-c", 0.8))
    }
    session = ReplaceSession(stored.values(), vanished={"doc-b"})

    result = await _replace(list(new.values()), session)

    assert [d.id for d in result.saved] == ["doc-a", "doc-c"]
    assert len(result.failed) == 1 and result.failed[0] is new["doc-b"]
    assert "doc-b" not in session.touched_ids_in_commits(), session.commit_log
    assert session.rollbacks >= 1
    assert all(len(touched) == 1 for touched in session.commit_log), session.commit_log
    for doc_id in ("doc-a", "doc-c"):
        assert session.annotation_ids(doc_id) == _ann_ids(new[doc_id])
        assert session.updated_at_set(doc_id)
    assert session.forbidden == []


@pytest.mark.anyio
@pytest.mark.parametrize("failing", ["doc-a", "doc-b", "doc-c"])
async def test_ac3_failure_on_the_delete_statement_fails_only_that_document(failing: str):
    stored = {d: _stored(d, seed=s) for d, s in (("doc-a", 0.1), ("doc-b", 0.2), ("doc-c", 0.3))}
    new = {d: _pipeline_doc(d, seed=s) for d, s in (("doc-a", 0.6), ("doc-b", 0.7), ("doc-c", 0.8))}
    error = OperationalError("DELETE FROM text_annotations", {}, Exception("deadlock detected"))
    session = ReplaceSession(stored.values(), fail_on_delete={failing: error})

    result = await _replace(list(new.values()), session)

    assert session.failures_raised == [failing], "the DELETE of the failing document was never executed"
    assert [d.id for d in result.failed] == [failing]
    assert [d.id for d in result.saved] == [d for d in new if d != failing]
    assert session.rollbacks >= 1
    _assert_kept_previous(session, stored[failing])
    _assert_identity_kept(session, stored[failing])
    for doc_id in new:
        if doc_id != failing:
            _assert_replaced(session, stored[doc_id], new[doc_id])
    assert failing not in session.touched_ids_in_commits()
    assert all(len(touched) == 1 for touched in session.commit_log), session.commit_log


@pytest.mark.anyio
async def test_ac2_ac3_ac4_mixed_batch_keeps_input_order_and_commits_each_document_alone():
    stored = {d: _stored(d, seed=s) for d, s in (("doc-a", 0.1), ("doc-b", 0.2), ("doc-c", 0.3))}
    a, b, ghost = _pipeline_doc("doc-a", seed=0.6), _pipeline_doc("doc-b", seed=0.7), _pipeline_doc("ghost", seed=0.75)
    c, a_again = _pipeline_doc("doc-c", seed=0.8), _pipeline_doc("doc-a", seed=0.9)
    ghost_again = _pipeline_doc("ghost", seed=0.95)
    batch = [a, b, ghost, c, a_again, ghost_again]
    session = ReplaceSession(stored.values(), fail_on={"doc-b": _flush_error("integrity")})

    result = await _replace(batch, session)

    assert len(result.saved) == 2 and result.saved[0] is a and result.saved[1] is c
    assert len(result.failed) == 4
    assert all(f is e for f, e in zip(result.failed, [b, ghost, a_again, ghost_again]))
    _assert_replaced(session, stored["doc-a"], a)
    _assert_replaced(session, stored["doc-c"], c)
    _assert_kept_previous(session, stored["doc-b"])
    for s in stored.values():
        _assert_identity_kept(session, s)
    assert [r for r in session.rows.values() if r.document_id == "ghost"] == []
    assert sorted(len(t) for t in session.commit_log) == [1, 1], session.commit_log
    assert session.touched_ids_in_commits() == {"doc-a", "doc-c"}
    assert session.forbidden == []


def _unordered_doc() -> Document:
    """Annotations added as token, entity, token, sentence, so the input order is not the insert order."""
    doc = Document.create_text_document(
        document_id="order", document_title="order", text_content="alpha beta.", text_metadata={}
    )
    text = doc.text
    text.add_annotation(start=0, end=1, type_="token", value="NOUN", content="alpha", source="t", sentence_index=0)
    text.add_annotation(start=0, end=2, type_="entity", value="ORG", content="alpha beta", source="t", sentence_index=0)
    text.add_annotation(start=1, end=2, type_="token", value="NOUN", content="beta", source="t", sentence_index=0)
    text.add_annotation(
        start=0, end=2, type_="sentence", value="sentence", content="alpha beta.", source="t", sentence_index=0
    )
    return doc


def test_ac2_annotations_to_db_orders_sentences_then_spans_then_tokens():
    doc = _unordered_doc()

    rows = annotations_to_db(doc.text)

    assert [r.type_ for r in rows] == ["sentence", "entity", "token", "token"]
    assert {r.id for r in rows} == _ann_ids(doc)
    assert all(isinstance(r, TextAnnotationModel) for r in rows)


def test_ac2_annotations_to_db_sets_sentence_id_on_non_sentence_rows():
    doc = _unordered_doc()
    sentence_id = doc.text.sentences[0].id

    rows = annotations_to_db(doc.text)

    assert [r.sentence_id for r in rows if r.type_ != "sentence"] == [sentence_id] * 3
    by_id = {a.id: a for a in doc.text.annotations}
    for row in rows:
        np.testing.assert_allclose(_vec(row.embedding), np.asarray(by_id[row.id].embedding, dtype=np.float32))


# ====================================================================================================================
# Worker: Reannotation jobs replace, send nothing to the topic model and write no staging files
# ====================================================================================================================


def _make_job(
    *,
    job_id: int = 30,
    user_id: str = "u-owner",
    type_: JobType = JobType.Annotation,
    status: JobStatus = JobStatus.Running,
) -> Job:
    now = datetime.datetime(2026, 12, 1, 12, 0, tzinfo=datetime.timezone.utc)
    return Job(
        id=job_id,
        name=f"Job {job_id}",
        status=status,
        type_=type_,
        user_id=user_id,
        total=10,
        completed=0,
        failed=0,
        metadata_json={},
        created_at=now,
        started_at=now,
    )


def _files(*doc_ids: str) -> list[File]:
    return [File(content=f"content {i}", doc_id=d) for i, d in enumerate(doc_ids)]


def _save_result(*, saved: list[Document], failed: list[Document]) -> Any:
    return SimpleNamespace(saved=saved, failed=failed)


class _LockState:
    def __init__(self, order: list[str], *, held: bool = False) -> None:
        self.order = order
        self.held = held
        self.owner: Any = None
        self.released = asyncio.Event()
        self.lock_calls: list[tuple[tuple[Any, ...], dict[str, Any]]] = []
        self.acquire_calls: list[tuple[Any, Any]] = []

    async def release_external(self) -> None:
        self.held = False
        self.owner = None
        self.order.append("external-release")
        self.released.set()


class _FakeLock:
    """Semantic fake of ``redis.asyncio.lock.Lock``: a blocking acquire waits until the holder releases."""

    def __init__(self, state: _LockState, kwargs: dict[str, Any]) -> None:
        self.state = state
        self.kwargs = kwargs

    async def acquire(self, blocking: Any = None, blocking_timeout: Any = None, token: Any = None) -> bool:
        state = self.state
        state.acquire_calls.append((blocking, blocking_timeout))
        if blocking is None:
            blocking = self.kwargs.get("blocking", True)
        if blocking_timeout is None:
            blocking_timeout = self.kwargs.get("blocking_timeout")
        while state.held:
            if not blocking or (blocking_timeout is not None and blocking_timeout <= 0):
                return False
            try:
                await asyncio.wait_for(state.released.wait(), timeout=blocking_timeout)
            except TimeoutError:
                return False
        state.held = True
        state.owner = self
        state.order.append("acquire")
        return True

    async def release(self) -> None:
        self.state.held = False
        self.state.owner = None
        self.state.order.append("release")
        self.state.released.set()

    async def extend(self, *_a: Any, **_kw: Any) -> bool:
        return True

    async def locked(self) -> bool:
        return self.state.held

    async def owned(self) -> bool:
        return self.state.held and self.state.owner is self

    async def __aenter__(self) -> "_FakeLock":
        if not await self.acquire():
            raise RuntimeError("lock not acquired")
        return self

    async def __aexit__(self, *_exc: object) -> bool:
        await self.release()
        return False


class _FakePubSub:
    async def get_message(self, **_kw: Any) -> None:
        return None

    async def unsubscribe(self, *_a: Any) -> None:
        return None

    async def aclose(self) -> None:
        return None


class _FakeRedis:
    """Fake ``RedisAsyncClient``: records every enqueue and hands out ``_FakeLock`` objects."""

    def __init__(self, lock_state: _LockState) -> None:
        self.lock_state = lock_state
        self.enqueued: list[tuple[str, Any]] = []

    async def __aenter__(self) -> "_FakeRedis":
        return self

    async def __aexit__(self, *_exc: object) -> bool:
        return False

    def lock(self, *args: Any, **kwargs: Any) -> _FakeLock:
        self.lock_state.lock_calls.append((args, kwargs))
        return _FakeLock(self.lock_state, kwargs)

    async def enqueue(self, queue_name: str, item: Any) -> int:
        self.enqueued.append((queue_name, item))
        return 1

    async def enqueue_many(self, queue_name: str, items: Iterable[Any]) -> int:
        items = list(items)
        self.enqueued.extend((queue_name, item) for item in items)
        return len(items)

    async def subscribe(self, _channel: str) -> _FakePubSub:
        return _FakePubSub()

    async def publish_message(self, *_a: Any, **_kw: Any) -> int:
        return 1

    def topic_tasks(self) -> list[Any]:
        return [item for queue, item in self.enqueued if queue == config.topic_model_queue_name]


class _WorkerHarness:
    def __init__(
        self,
        monkeypatch: pytest.MonkeyPatch,
        docs: list[Document],
        session: Any,
        *,
        job_type: JobType,
        patch_snapshot: bool = True,
        patch_topic: bool = True,
    ) -> None:
        self.docs = docs
        self.session = session
        self.snapshot = MagicMock(name="write_batch_snapshot")
        self.topic = AsyncMock(name="send_to_topic_model")
        self.publish = AsyncMock(name="publish_event", return_value=1)
        self.record_ids = AsyncMock(name="record_job_document_ids")
        self.logger = MagicMock(name="logger")
        self.redis = _FakeRedis(_LockState([]))
        self.repo = AsyncMock(name="JobRepository")
        self.repo.get.return_value = _make_job(job_id=30, user_id="u-owner", type_=job_type)
        self.updates: list[JobUpdateRequest] = []

        def record_update(req: JobUpdateRequest) -> Job:
            self.updates.append(req)
            job = _make_job(job_id=30, user_id="u-owner", type_=job_type)
            job.completed = req.completed
            job.failed = req.failed
            return job

        self.repo.update.side_effect = record_update

        def fake_pipeline(files: list[File], **_kw: Any) -> Any:
            yield list(docs)

        @asynccontextmanager
        async def fake_db_ctx(*_a: Any, **_kw: Any) -> AsyncIterator[Any]:
            yield session

        monkeypatch.setattr(annotation_app, "pipeline", fake_pipeline)
        monkeypatch.setattr(annotation_app, "async_db_session", fake_db_ctx)
        monkeypatch.setattr(annotation_app, "JobRepository", lambda _s: self.repo)
        if patch_snapshot:
            monkeypatch.setattr(annotation_app, "write_batch_snapshot", self.snapshot)
        if patch_topic:
            monkeypatch.setattr(annotation_app, "send_to_topic_model", self.topic)
        monkeypatch.setattr(annotation_app, "publish_event", self.publish)
        monkeypatch.setattr(annotation_app, "record_job_document_ids", self.record_ids)
        monkeypatch.setattr(annotation_app, "RedisAsyncClient", lambda *_a, **_kw: self.redis)
        monkeypatch.setattr(annotation_app, "get_local_logger", lambda: self.logger)

    async def run(self, files: list[File]) -> Any:
        return await annotation_app.annotation_worker(
            Event(payload=annotation_app.AnnotationTask(job_id=30, files=files))
        )

    def total_completed(self) -> int:
        return sum(u.completed for u in self.updates)

    def total_failed(self) -> int:
        return sum(u.failed for u in self.updates)


def _patch_savers(monkeypatch: pytest.MonkeyPatch, *, replace_result: Any) -> tuple[AsyncMock, AsyncMock]:
    save = AsyncMock(name="save_docs_to_db", return_value=replace_result)
    replace = AsyncMock(name="replace_docs_in_db", return_value=replace_result)
    monkeypatch.setattr(annotation_app, "save_docs_to_db", save)
    monkeypatch.setattr(annotation_app, "replace_docs_in_db", replace, raising=False)
    return save, replace


@pytest.mark.anyio
async def test_ac2_reannotation_worker_replaces_instead_of_saving(monkeypatch: pytest.MonkeyPatch):
    docs = [_pipeline_doc("a", seed=0.1), _pipeline_doc("b", seed=0.2)]
    session = AsyncMock(name="session")
    h = _WorkerHarness(monkeypatch, docs, session, job_type=JobType.Reannotation)
    save, replace = _patch_savers(monkeypatch, replace_result=_save_result(saved=list(docs), failed=[]))

    result = await h.run(_files("a", "b"))

    replace.assert_awaited_once()
    assert replace.await_args is not None
    assert list(replace.await_args.args[0]) == docs
    assert replace.await_args.args[1] is session
    save.assert_not_awaited()
    assert result.payload is not None
    assert (result.payload.completed, result.payload.failed) == (2, 0)


@pytest.mark.anyio
async def test_ac3_ac4_reannotation_worker_records_failed_documents_on_the_job(monkeypatch: pytest.MonkeyPatch):
    docs = [_pipeline_doc("a", seed=0.1), _pipeline_doc("ghost", seed=0.2), _pipeline_doc("c", seed=0.3)]
    session = AsyncMock(name="session")
    h = _WorkerHarness(monkeypatch, docs, session, job_type=JobType.Reannotation)
    _patch_savers(monkeypatch, replace_result=_save_result(saved=[docs[0]], failed=[docs[1], docs[2]]))

    result = await h.run(_files("a", "ghost", "c"))

    assert result.payload is not None
    assert (result.payload.completed, result.payload.failed) == (1, 2)
    assert (h.total_completed(), h.total_failed()) == (1, 2)
    assert [u.id for u in h.updates] == [30]
    assert h.updates[0].status is None
    session.rollback.assert_not_awaited()
    h.publish.assert_awaited()
    assert h.publish.await_args is not None
    assert h.publish.await_args.kwargs["user_id"] == "u-owner"


@pytest.mark.anyio
async def test_ac5_reannotation_worker_sends_nothing_to_the_topic_model(monkeypatch: pytest.MonkeyPatch):
    docs = [_pipeline_doc("a", seed=0.1), _pipeline_doc("b", seed=0.2)]
    h = _WorkerHarness(monkeypatch, docs, AsyncMock(name="session"), job_type=JobType.Reannotation)
    _patch_savers(monkeypatch, replace_result=_save_result(saved=list(docs), failed=[]))

    await h.run(_files("a", "b"))

    h.topic.assert_not_awaited()
    assert h.redis.topic_tasks() == []


@pytest.mark.anyio
async def test_ac5_reannotation_worker_sends_nothing_to_the_topic_model_even_unpatched(
    monkeypatch: pytest.MonkeyPatch,
):
    """With the real ``send_to_topic_model`` in place, no ADD task reaches the topic-model queue."""
    docs = [_pipeline_doc("a", seed=0.1), _pipeline_doc("b", seed=0.2)]
    h = _WorkerHarness(monkeypatch, docs, AsyncMock(name="session"), job_type=JobType.Reannotation, patch_topic=False)
    _patch_savers(monkeypatch, replace_result=_save_result(saved=list(docs), failed=[]))

    await h.run(_files("a", "b"))

    assert h.redis.topic_tasks() == []


@pytest.mark.anyio
async def test_ac6_reannotation_worker_writes_no_batch_snapshot(monkeypatch: pytest.MonkeyPatch):
    docs = [_pipeline_doc("a", seed=0.1)]
    h = _WorkerHarness(monkeypatch, docs, AsyncMock(name="session"), job_type=JobType.Reannotation)
    _patch_savers(monkeypatch, replace_result=_save_result(saved=list(docs), failed=[]))

    await h.run(_files("a"))

    h.snapshot.assert_not_called()


@pytest.mark.anyio
async def test_ac6_reannotation_worker_creates_nothing_under_staging(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    root = tmp_path / "analytics"
    monkeypatch.setattr(config, "root_dir", tmp_path)
    assert config.analytics_data_dir == root
    docs = [_pipeline_doc("a", seed=0.1), _pipeline_doc("b", seed=0.2)]
    h = _WorkerHarness(
        monkeypatch, docs, AsyncMock(name="session"), job_type=JobType.Reannotation, patch_snapshot=False
    )
    _patch_savers(monkeypatch, replace_result=_save_result(saved=list(docs), failed=[]))

    await h.run(_files("a", "b"))

    assert not (root / "_staging").exists()
    assert not any(p.name == "_staging" for p in tmp_path.rglob("*"))


@pytest.mark.anyio
async def test_ac2_ac4_reannotation_worker_end_to_end_with_replace_session(monkeypatch: pytest.MonkeyPatch):
    """Real ``replace_docs_in_db`` against the in-memory session: the known doc is replaced, the unknown one fails."""
    stored = _stored("a", seed=0.1)
    new_a, ghost = _pipeline_doc("a", seed=0.6), _pipeline_doc("ghost", seed=0.7)
    expected_ids = _ann_ids(new_a)
    session = ReplaceSession([stored])
    h = _WorkerHarness(monkeypatch, [new_a, ghost], session, job_type=JobType.Reannotation)
    save = AsyncMock(name="save_docs_to_db")
    monkeypatch.setattr(annotation_app, "save_docs_to_db", save)

    result = await h.run(_files("a", "ghost"))

    assert result.payload is not None
    assert (result.payload.completed, result.payload.failed) == (1, 1)
    assert (h.total_completed(), h.total_failed()) == (1, 1)
    save.assert_not_awaited()
    assert session.annotation_ids("a") == expected_ids
    assert all(r.owner_id == stored.text_id for r in session.rows_for("a"))
    assert [r for r in session.rows.values() if r.document_id == "ghost"] == []
    assert session.forbidden == []
    _assert_identity_kept(session, stored)
    h.topic.assert_not_awaited()
    h.snapshot.assert_not_called()


@pytest.mark.anyio
async def test_ac1_annotation_worker_still_saves_and_rejects_existing_ids(monkeypatch: pytest.MonkeyPatch):
    """Regression: an annotation job keeps using ``save_docs_to_db`` (which rejects existing IDs) and its fan-out."""
    docs = [_pipeline_doc("a", seed=0.1), _pipeline_doc("old", seed=0.2)]
    session = AsyncMock(name="session")
    h = _WorkerHarness(monkeypatch, docs, session, job_type=JobType.Annotation)
    save = AsyncMock(name="save_docs_to_db", return_value=_save_result(saved=[docs[0]], failed=[docs[1]]))
    replace = AsyncMock(name="replace_docs_in_db")
    monkeypatch.setattr(annotation_app, "save_docs_to_db", save)
    monkeypatch.setattr(annotation_app, "replace_docs_in_db", replace, raising=False)

    result = await h.run(_files("a", "old"))

    save.assert_awaited_once()
    replace.assert_not_awaited()
    assert result.payload is not None
    assert (result.payload.completed, result.payload.failed) == (1, 1)
    h.snapshot.assert_called_once_with(config.analytics_data_dir, 30, [docs[0]])
    h.topic.assert_awaited_once_with([docs[0]])


@pytest.mark.anyio
async def test_ac2_reannotation_worker_failure_before_commit_fails_the_batch_without_topic_calls(
    monkeypatch: pytest.MonkeyPatch,
):
    docs = [_pipeline_doc("a", seed=0.1), _pipeline_doc("b", seed=0.2)]
    session = AsyncMock(name="session")
    h = _WorkerHarness(monkeypatch, docs, session, job_type=JobType.Reannotation)
    save = AsyncMock(name="save_docs_to_db")
    monkeypatch.setattr(annotation_app, "save_docs_to_db", save)
    monkeypatch.setattr(
        annotation_app, "replace_docs_in_db", AsyncMock(side_effect=RuntimeError("db down")), raising=False
    )

    result = await h.run(_files("a", "b"))

    assert result.payload is not None
    assert (result.payload.completed, result.payload.failed) == (0, 2)
    save.assert_not_awaited()
    h.topic.assert_not_awaited()
    h.snapshot.assert_not_called()
    assert h.redis.topic_tasks() == []


# ====================================================================================================================
# AC5 / AC6: completing a reannotation job triggers an analytics rebuild and no topic finalize
# ====================================================================================================================


class _CompleteHarness:
    """Drives ``on_annotation_job_complete`` with a fake Redis, job repository and ``run_rebuild``.

    The rebuild runs in background tasks the handler schedules. ``run`` records the tasks that existed before the
    handler ran, so ``drain`` can await exactly the tasks it created (and any they create), without depending on
    how the implementation keeps them.
    """

    def __init__(
        self,
        monkeypatch: pytest.MonkeyPatch,
        tmp_path: Path,
        *,
        job_type: JobType,
        lock_held: bool = False,
    ) -> None:
        self.order: list[str] = []
        self.lock_state = _LockState(self.order, held=lock_held)
        self.redis = _FakeRedis(self.lock_state)
        self.job: Job | None = _make_job(job_id=77, user_id="modeller-1", type_=job_type)
        self.completed_job_type = job_type
        self.rebuild_job = _make_job(
            job_id=78, user_id="modeller-1", type_=JobType.AnalyticsUpdate, status=JobStatus.Waiting
        )
        self.updates: list[JobUpdateRequest] = []
        self.creates: list[tuple[tuple[Any, ...], dict[str, Any]]] = []
        self.rebuild_calls: list[tuple[tuple[Any, ...], dict[str, Any]]] = []
        self.publish_calls: list[dict[str, Any]] = []
        self.root = tmp_path / "analytics"
        self.logger = MagicMock(name="logger")
        self.get_error: BaseException | None = None
        self.create_error: BaseException | None = None
        self.create_gate: asyncio.Event | None = None
        self.publish_error_for: set[int] = set()
        self.rebuild_error: BaseException | None = None
        self._tasks_before: set[asyncio.Task[Any]] = set()

        async def fake_get(job_id: int) -> Job | None:
            assert job_id == 77
            if self.get_error is not None:
                raise self.get_error
            return self.job

        async def fake_update(req: JobUpdateRequest) -> Job:
            self.updates.append(req)
            self.order.append(f"update:{req.id}:{req.status}")
            if req.id == 77:
                job = _make_job(job_id=77, user_id="modeller-1", type_=self.completed_job_type)
            else:
                job = self.rebuild_job
            return job.model_copy(update={"status": req.status or job.status})

        async def fake_create(*args: Any, **kwargs: Any) -> Job:
            self.creates.append((args, kwargs))
            self.order.append("create")
            if self.create_gate is not None:
                await self.create_gate.wait()
            if self.create_error is not None:
                raise self.create_error
            return self.rebuild_job

        self.repo = AsyncMock(name="JobRepository")
        self.repo.get.side_effect = fake_get
        self.repo.update.side_effect = fake_update
        self.repo.create.side_effect = fake_create

        async def fake_create_indexes(*_a: Any, **_kw: Any) -> None:
            self.order.append("indexes")

        async def fake_run_rebuild(*args: Any, **kwargs: Any) -> None:
            self.rebuild_calls.append((args, kwargs))
            self.order.append("rebuild")
            if self.rebuild_error is not None:
                raise self.rebuild_error
            lock = args[1] if len(args) > 1 else kwargs["lock"]
            await lock.release()

        async def fake_publish_event(**kwargs: Any) -> int:
            self.publish_calls.append(kwargs)
            payload = kwargs.get("payload") or {}
            self.order.append(f"publish:{payload.get('id')}")
            if payload.get("id") in self.publish_error_for:
                raise ConnectionError("redis publish failed")
            return 1

        @asynccontextmanager
        async def fake_db_ctx(*_a: Any, **_kw: Any) -> AsyncIterator[AsyncMock]:
            yield AsyncMock(name="session")

        self.create_indexes = AsyncMock(side_effect=fake_create_indexes)
        self.publish_snapshot = MagicMock(name="publish_job_snapshot", return_value=None)

        # Story 073: analytics_data_dir is root_dir / "analytics" (== self.root).
        monkeypatch.setattr(config, "root_dir", self.root.parent)
        monkeypatch.setattr(config, "topic_model_finalize_timeout", 0.0)
        monkeypatch.setattr(annotation_app, "RedisAsyncClient", lambda *_a, **_kw: self.redis)
        monkeypatch.setattr(annotation_app, "create_indexes", self.create_indexes)
        monkeypatch.setattr(annotation_app, "publish_job_snapshot", self.publish_snapshot)
        monkeypatch.setattr(annotation_app, "publish_event", fake_publish_event)
        monkeypatch.setattr(annotation_app, "async_db_session", fake_db_ctx)
        monkeypatch.setattr(annotation_app, "JobRepository", lambda _s: self.repo)
        monkeypatch.setattr(annotation_app, "run_rebuild", fake_run_rebuild, raising=False)
        monkeypatch.setattr(annotation_app, "get_local_logger", lambda: self.logger)

    async def run(self, timeout: float = 2.0) -> None:
        """Run the handler; it must return promptly (it never waits for the analytics lock or the rebuild)."""
        self._tasks_before = set(asyncio.all_tasks())
        await asyncio.wait_for(annotation_app.on_annotation_job_complete(JobCompleteEvent(job_id=77)), timeout=timeout)

    def new_tasks(self) -> list[asyncio.Task[Any]]:
        current = asyncio.current_task()
        return [t for t in asyncio.all_tasks() if t is not current and t not in self._tasks_before and not t.done()]

    async def drain(self, timeout: float = 5.0) -> list[BaseException]:
        """Await the background tasks the handler created; return what they raised (they should raise nothing)."""
        raised: list[BaseException] = []
        deadline = asyncio.get_running_loop().time() + timeout
        while pending := self.new_tasks():
            remaining = deadline - asyncio.get_running_loop().time()
            assert remaining > 0, f"background tasks did not finish: {pending}"
            results = await asyncio.wait_for(asyncio.gather(*pending, return_exceptions=True), timeout=remaining)
            raised.extend(r for r in results if isinstance(r, BaseException))
        return raised

    async def wait_for(self, marker: str, timeout: float = 2.0) -> None:
        deadline = asyncio.get_running_loop().time() + timeout
        while marker not in self.order:
            assert asyncio.get_running_loop().time() < deadline, f"{marker!r} never happened: {self.order}"
            await asyncio.sleep(0.001)

    def finalize_tasks(self) -> list[Any]:
        return [t for t in self.redis.topic_tasks() if getattr(t, "method", None) == "finalize" or "FINALIZE" in str(t)]

    def analytics_creates(self) -> list[tuple[Any, str]]:
        found: list[tuple[Any, str]] = []
        for args, kwargs in self.creates:
            request = args[0] if args else kwargs.get("create_request")
            user_id = args[1] if len(args) > 1 else kwargs.get("user_id")
            found.append((request, user_id))
        return found

    def rebuild_job_and_lock(self, index: int = 0) -> tuple[Any, Any, dict[str, Any]]:
        args, kwargs = self.rebuild_calls[index]
        job = args[0] if args else kwargs.get("job")
        lock = args[1] if len(args) > 1 else kwargs.get("lock")
        return job, lock, kwargs

    def errors_logged(self) -> bool:
        return self.logger.error.called or self.logger.exception.called


def _completed_update(h: _CompleteHarness) -> list[JobUpdateRequest]:
    return [u for u in h.updates if u.id == 77 and u.status == JobStatus.Completed]


def _held_by_a_services_module(tasks: list[asyncio.Task[Any]]) -> bool:
    """Whether a module-level container in ``lang3s.services`` keeps a strong reference to every task."""
    for name, module in list(sys.modules.items()):
        if not name.startswith("lang3s.services") or module is None:
            continue
        for value in list(vars(module).values()):
            if isinstance(value, (set, list, dict)) and tasks and all(t in value for t in tasks):
                return True
    return False


@pytest.mark.anyio
async def test_ac6_reannotation_completion_runs_an_analytics_rebuild(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    h = _CompleteHarness(monkeypatch, tmp_path, job_type=JobType.Reannotation)

    await h.run()
    assert await h.drain() == []

    assert len(h.rebuild_calls) == 1, "completing a reannotation job must start an analytics rebuild"
    job, lock, kwargs = h.rebuild_job_and_lock()
    assert job is h.rebuild_job
    assert isinstance(lock, _FakeLock)
    assert kwargs.get("root") == h.root
    assert callable(kwargs.get("session_factory"))

    creates = h.analytics_creates()
    assert len(creates) == 1
    request, user_id = creates[0]
    assert isinstance(request, JobCreateRequest)
    assert request.type_ is JobType.AnalyticsUpdate
    assert user_id == "modeller-1"

    assert any(
        (args[0] if args else kwargs.get("name")) == ANALYTICS_LOCK_KEY and kwargs.get("timeout") == LOCK_TIMEOUT
        for args, kwargs in h.lock_state.lock_calls
    ), h.lock_state.lock_calls
    assert not h.lock_state.held, "the analytics lock must be released after the rebuild"


@pytest.mark.anyio
async def test_ac6_rebuild_uses_the_background_tasks_own_redis_client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """The rebuild job is announced, and ``run_rebuild`` publishes, through the background task's Redis client."""
    h = _CompleteHarness(monkeypatch, tmp_path, job_type=JobType.Reannotation)

    await h.run()
    assert await h.drain() == []

    announced = [c for c in h.publish_calls if (c.get("payload") or {}).get("id") == 78]
    assert len(announced) == 1, h.publish_calls
    assert announced[0].get("event_type") == EventType.JOB_UPDATE
    assert announced[0].get("user_id") == "modeller-1"
    assert announced[0].get("client") is h.redis
    assert h.order.index("create") < h.order.index("publish:78") < h.order.index("rebuild"), h.order
    _, _, kwargs = h.rebuild_job_and_lock()
    assert kwargs.get("redis_client") is h.redis


@pytest.mark.anyio
async def test_ac6_reannotation_completion_recreates_indexes_and_marks_completed_before_rebuild(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    h = _CompleteHarness(monkeypatch, tmp_path, job_type=JobType.Reannotation)

    await h.run()
    await h.drain()

    h.create_indexes.assert_awaited_once_with(*INDEX_ARGS)
    assert len(_completed_update(h)) == 1
    assert "rebuild" in h.order
    assert h.order.index(f"update:77:{JobStatus.Completed}") < h.order.index("rebuild"), h.order
    assert h.order.index("indexes") < h.order.index("rebuild"), h.order


@pytest.mark.anyio
async def test_ac5_ac6_reannotation_completion_publishes_no_snapshot_and_no_topic_finalize(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    h = _CompleteHarness(monkeypatch, tmp_path, job_type=JobType.Reannotation)

    await h.run()
    await h.drain()

    h.publish_snapshot.assert_not_called()
    assert h.redis.topic_tasks() == [], "a reannotation job must send nothing to the topic model"
    assert len(h.rebuild_calls) == 1


@pytest.mark.anyio
async def test_ac6_reannotation_completion_returns_without_waiting_for_a_running_rebuild(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """Another rebuild holds the lock: the handler returns at once, and the new rebuild runs after the release."""
    h = _CompleteHarness(monkeypatch, tmp_path, job_type=JobType.Reannotation, lock_held=True)

    await h.run(timeout=1.0)

    assert len(_completed_update(h)) == 1, "the job is marked Completed before the handler returns"
    for _ in range(20):
        await asyncio.sleep(0)
    assert h.rebuild_calls == [], "the rebuild must not start while another rebuild holds the lock"
    pending = h.new_tasks()
    assert pending, "the rebuild must be scheduled as a background task"
    assert _held_by_a_services_module(pending), "background tasks need a strong module-level reference"

    await h.lock_state.release_external()
    assert await h.drain() == []

    assert len(h.rebuild_calls) == 1, "a new rebuild must run once the running one releases the lock"
    _, lock, _ = h.rebuild_job_and_lock()
    assert isinstance(lock, _FakeLock)
    assert h.order.index("external-release") < h.order.index("rebuild"), h.order
    assert all(blocking is not False for blocking, _ in h.lock_state.acquire_calls), h.lock_state.acquire_calls
    assert not h.lock_state.held


@pytest.mark.anyio
async def test_ac6_reannotation_completion_survives_redis_being_down(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    h = _CompleteHarness(monkeypatch, tmp_path, job_type=JobType.Reannotation)

    def broken_redis(*_a: Any, **_kw: Any) -> Any:
        raise ConnectionError("redis unavailable")

    monkeypatch.setattr(annotation_app, "RedisAsyncClient", broken_redis)

    await h.run()
    assert await h.drain() == []

    assert len(_completed_update(h)) == 1
    h.create_indexes.assert_awaited_once_with(*INDEX_ARGS)
    assert h.rebuild_calls == []
    assert h.errors_logged()


@pytest.mark.anyio
async def test_ac6_rebuild_job_creation_failure_releases_the_lock_and_is_logged(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    h = _CompleteHarness(monkeypatch, tmp_path, job_type=JobType.Reannotation)
    h.create_error = RuntimeError("jobs table unavailable")

    await h.run()
    assert await h.drain() == [], "background errors must be logged, not raised"

    assert "create" in h.order
    assert h.order.index("acquire") < h.order.index("create") < h.order.index("release"), h.order
    assert not h.lock_state.held, "the lock must be released when the rebuild job cannot be created"
    assert h.rebuild_calls == []
    assert h.errors_logged()


@pytest.mark.anyio
async def test_ac6_rebuild_announcement_failure_still_runs_the_rebuild(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    h = _CompleteHarness(monkeypatch, tmp_path, job_type=JobType.Reannotation)
    h.publish_error_for = {78}

    await h.run()
    assert await h.drain() == []

    assert "publish:78" in h.order
    assert len(h.rebuild_calls) == 1
    assert not h.lock_state.held
    assert h.errors_logged()


@pytest.mark.anyio
async def test_ac6_rebuild_failure_is_logged_not_raised(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    h = _CompleteHarness(monkeypatch, tmp_path, job_type=JobType.Reannotation)
    h.rebuild_error = RuntimeError("rebuild blew up")

    await h.run()
    assert await h.drain() == [], "background errors must be logged, not raised"

    assert len(h.rebuild_calls) == 1
    assert h.errors_logged()


@pytest.mark.anyio
async def test_ac6_cancelling_the_rebuild_before_it_starts_releases_the_lock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    h = _CompleteHarness(monkeypatch, tmp_path, job_type=JobType.Reannotation)
    h.create_gate = asyncio.Event()

    await h.run()
    await h.wait_for("create")
    assert h.lock_state.held, "the lock is held while the rebuild job is being created"
    pending = h.new_tasks()
    assert pending
    for task in pending:
        task.cancel()
    raised = await h.drain()

    assert all(isinstance(e, asyncio.CancelledError) for e in raised), raised
    assert not h.lock_state.held, "cancellation before run_rebuild must release the lock"
    assert h.rebuild_calls == []


@pytest.mark.anyio
async def test_ac6_annotation_completion_does_not_trigger_a_rebuild(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    h = _CompleteHarness(monkeypatch, tmp_path, job_type=JobType.Annotation)

    await h.run()
    await h.drain()

    assert h.rebuild_calls == []
    assert all(
        not (isinstance(req, JobCreateRequest) and req.type_ is JobType.AnalyticsUpdate)
        for req, _ in h.analytics_creates()
    )
    h.publish_snapshot.assert_called_once_with(h.root, 77)
    assert len(h.redis.topic_tasks()) == 1, "annotation jobs still finalize the topic model"
    assert len(_completed_update(h)) == 1


@pytest.mark.anyio
@pytest.mark.parametrize("lookup", ["raises", "none"])
async def test_ac6_job_lookup_failure_uses_the_completed_job_to_schedule_the_rebuild(
    lookup: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """The job type is unknown: publish the snapshot (a no-op here), skip FINALIZE, and rebuild for a reannotation."""
    h = _CompleteHarness(monkeypatch, tmp_path, job_type=JobType.Reannotation)
    if lookup == "raises":
        h.get_error = RuntimeError("db hiccup")
    else:
        h.job = None

    await h.run()
    assert await h.drain() == []

    h.publish_snapshot.assert_called_once_with(h.root, 77)
    assert h.redis.topic_tasks() == [], "an unknown job type must not finalize the topic model"
    assert len(_completed_update(h)) == 1
    assert len(h.rebuild_calls) == 1, "the job returned by the Completed update is a reannotation job"
    request, user_id = h.analytics_creates()[0]
    assert request.type_ is JobType.AnalyticsUpdate
    assert user_id == "modeller-1"


@pytest.mark.anyio
async def test_ac6_job_lookup_failure_for_an_annotation_job_publishes_without_finalize_or_rebuild(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    h = _CompleteHarness(monkeypatch, tmp_path, job_type=JobType.Annotation)
    h.get_error = RuntimeError("db hiccup")

    await h.run()
    assert await h.drain() == []

    h.publish_snapshot.assert_called_once_with(h.root, 77)
    assert h.redis.topic_tasks() == []
    assert len(_completed_update(h)) == 1
    assert h.rebuild_calls == []


# ====================================================================================================================
# Startup recovery treats a running reannotation job like a running annotation job
# ====================================================================================================================


def _patch_startup(monkeypatch: pytest.MonkeyPatch, running: dict[JobType, int]) -> tuple[list[JobType], AsyncMock]:
    asked: list[JobType] = []

    def _flatten(values: Iterable[Any]) -> list[JobType]:
        out: list[JobType] = []
        for value in values:
            if isinstance(value, JobType):
                out.append(value)
            elif isinstance(value, (list, tuple, set, frozenset)):
                out.extend(_flatten(value))
        return out

    async def get_running_count(*args: Any, **kwargs: Any) -> int:
        types = _flatten([*args, *kwargs.values()])
        asked.extend(types)
        return sum(running.get(t, 0) for t in types)

    repo = MagicMock(name="JobRepository")
    repo.get_running_count = get_running_count

    @asynccontextmanager
    async def fake_db_ctx(*_a: Any, **_kw: Any) -> AsyncIterator[AsyncMock]:
        yield AsyncMock()

    create_mock = AsyncMock(name="create_indexes")
    monkeypatch.setattr(annotation_app, "async_db_session", fake_db_ctx)
    monkeypatch.setattr(annotation_app, "JobRepository", lambda _s: repo)
    monkeypatch.setattr(annotation_app, "create_indexes", create_mock)
    return asked, create_mock


@pytest.mark.anyio
async def test_startup_leaves_indexes_while_a_reannotation_job_is_running(monkeypatch: pytest.MonkeyPatch):
    asked, create_mock = _patch_startup(monkeypatch, {JobType.Annotation: 0, JobType.Reannotation: 1})

    await annotation_app.recover_indexes_on_startup()

    assert JobType.Reannotation in asked
    create_mock.assert_not_awaited()


@pytest.mark.anyio
async def test_startup_leaves_indexes_while_an_annotation_job_is_running(monkeypatch: pytest.MonkeyPatch):
    asked, create_mock = _patch_startup(monkeypatch, {JobType.Annotation: 1, JobType.Reannotation: 0})

    await annotation_app.recover_indexes_on_startup()

    assert JobType.Annotation in asked
    create_mock.assert_not_awaited()


@pytest.mark.anyio
async def test_startup_recreates_indexes_when_neither_job_type_is_running(monkeypatch: pytest.MonkeyPatch):
    asked, create_mock = _patch_startup(monkeypatch, {JobType.Annotation: 0, JobType.Reannotation: 0})

    await annotation_app.recover_indexes_on_startup()

    assert {JobType.Annotation, JobType.Reannotation} <= set(asked)
    create_mock.assert_awaited_once_with(*INDEX_ARGS)


# ====================================================================================================================
# Story 062 phase 5: the poller marks a Waiting job Running when it first activates it.
#
# Pinned seam: ``annotation_app._mark_running(job_id)`` (a coroutine run with ``run_sync`` from
# ``_JobTracker.activate`` the first time a job is activated). It loads the job with ``JobRepository(session).get`` and,
# only when the job is Waiting, calls ``JobRepository(session).update(JobUpdateRequest(id=job_id,
# status=JobStatus.Running))`` and publishes a ``JOB_UPDATE`` event with ``publish_event``.
# ====================================================================================================================


def _tracker(monkeypatch: pytest.MonkeyPatch) -> tuple[Any, MagicMock, AsyncMock, AsyncMock]:
    logger = MagicMock(name="logger")
    mark_running = AsyncMock(name="_mark_running", return_value=None)
    drop = AsyncMock(name="drop_indexes", return_value=None)
    monkeypatch.setattr(annotation_app, "run_sync", lambda coro: asyncio.run(coro))
    monkeypatch.setattr(annotation_app, "drop_indexes", drop)
    monkeypatch.setattr(annotation_app, "_mark_running", mark_running, raising=False)
    return annotation_app._JobTracker(logger=logger), logger, mark_running, drop


def test_p5_first_activation_marks_the_job_running(monkeypatch: pytest.MonkeyPatch):
    tracker, _logger, mark_running, drop = _tracker(monkeypatch)

    tracker.activate(7)

    mark_running.assert_awaited_once_with(7)
    drop.assert_awaited_once()
    assert 7 in tracker.active_jobs


def test_p5_later_batches_of_an_active_job_do_not_mark_it_running_again(monkeypatch: pytest.MonkeyPatch):
    tracker, _logger, mark_running, _drop = _tracker(monkeypatch)

    tracker.activate(7)
    tracker.activate(7)
    tracker.activate(7)

    mark_running.assert_awaited_once_with(7)


def test_p5_each_newly_activated_job_is_marked_running(monkeypatch: pytest.MonkeyPatch):
    tracker, _logger, mark_running, _drop = _tracker(monkeypatch)

    tracker.activate(7)
    tracker.activate(8)

    assert [c.args[0] for c in mark_running.await_args_list] == [7, 8]


def test_p5_mark_running_failure_is_logged_and_activation_proceeds(monkeypatch: pytest.MonkeyPatch):
    tracker, logger, mark_running, drop = _tracker(monkeypatch)
    mark_running.side_effect = OperationalError("UPDATE jobs", {}, Exception("db down"))

    tracker.activate(7)  # does not raise

    assert 7 in tracker.active_jobs
    drop.assert_awaited_once()
    assert logger.error.called or logger.exception.called or logger.warning.called


def _mark_running_fakes(monkeypatch: pytest.MonkeyPatch, status: JobStatus) -> tuple[MagicMock, AsyncMock]:
    job = Job(
        id=7,
        name="Reannotation",
        status=status,
        type_=JobType.Reannotation,
        user_id="owner-1",
        total=3,
        completed=0,
        failed=0,
        created_at=CREATED_AT,
    )
    repo = MagicMock(name="JobRepository()")
    repo.get = AsyncMock(return_value=job)
    repo.update = AsyncMock(side_effect=lambda r: job.model_copy(update={"status": r.status or job.status}))
    publish = AsyncMock(return_value=1)

    @asynccontextmanager
    async def fake_db_ctx() -> AsyncIterator[Any]:
        yield SimpleNamespace(name="session")

    monkeypatch.setattr(annotation_app, "async_db_session", fake_db_ctx)
    monkeypatch.setattr(annotation_app, "JobRepository", lambda _s: repo)
    monkeypatch.setattr(annotation_app, "publish_event", publish)
    return repo, publish


@pytest.mark.anyio
async def test_p5_mark_running_sets_a_waiting_job_running_and_publishes_the_update(monkeypatch: pytest.MonkeyPatch):
    repo, publish = _mark_running_fakes(monkeypatch, JobStatus.Waiting)

    await annotation_app._mark_running(7)  # pyright: ignore[reportAttributeAccessIssue]

    repo.update.assert_awaited_once()
    request = repo.update.await_args.args[0]
    assert request.id == 7
    assert request.status == JobStatus.Running
    assert (request.total, request.completed, request.failed) == (0, 0, 0)
    publish.assert_awaited_once()
    kwargs = publish.await_args.kwargs
    assert kwargs["event_type"] == EventType.JOB_UPDATE
    assert kwargs["user_id"] == "owner-1"
    assert kwargs["payload"]["status"] == JobStatus.Running.value


@pytest.mark.anyio
@pytest.mark.parametrize("status", [JobStatus.Running, JobStatus.Cancelled, JobStatus.Completed])
async def test_p5_mark_running_leaves_a_job_that_is_not_waiting_alone(
    monkeypatch: pytest.MonkeyPatch, status: JobStatus
):
    repo, publish = _mark_running_fakes(monkeypatch, status)

    await annotation_app._mark_running(7)  # pyright: ignore[reportAttributeAccessIssue]

    assert not [c for c in repo.update.await_args_list if c.args[0].status == JobStatus.Running]
    publish.assert_not_awaited()
