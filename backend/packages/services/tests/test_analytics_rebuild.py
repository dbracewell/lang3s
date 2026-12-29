"""Story 059-analytics-rebuild-from-postgres: admins rebuild the analytics snapshot from the annotations in Postgres.

Interface under test (agreed design), package ``lang3s.services.domain.analytics``:

- New module ``export`` (Postgres reads, takes an ``AsyncSession``):

  - ``async def document_id_batches(session, batch_size) -> AsyncIterator[list[str]]``: keyset pagination over
    ``DocumentModel.id`` ascending (``WHERE id > :last ORDER BY id LIMIT :batch_size``), at most ``batch_size`` ids
    per batch, never an empty batch.
  - ``def annotation_rows_query(document_ids) -> Select``: the snapshot columns of ``TextAnnotationModel`` for those
    documents, labelled exactly as ``ANNOTATION_SCHEMA.names``, with a self LEFT OUTER JOIN on the coref target
    (``coref.id = a.metadata ->> 'coref'``), ``content``/``normalized`` as ``COALESCE(coref.x, a.x)`` and the metadata
    as JSON text.
  - ``async def annotation_rows(session, document_ids) -> list[dict[str, str | None]]``: runs that query and returns
    row dicts keyed by ``ANNOTATION_SCHEMA.names``.

- New module ``rebuild``:

  - ``ANALYTICS_LOCK_KEY`` (str, shared with the annotation job publish) and ``LOCK_TIMEOUT`` (seconds).
  - ``AnnotationSource`` protocol (``document_id_batches``, ``annotation_rows``, ``document_count``) and
    ``PostgresAnnotationSource(session)`` built on ``export``.
  - ``async def rebuild_generation(root, source, batch_size, on_progress=None) -> str``: migrates a legacy root,
    writes ``gen-N+1/annotations/rebuild/<uuid>.parquet`` per non-empty batch, calls ``on_progress(n_docs)`` per
    batch, drops documents that have a batch file in ``_staging/*/``, switches ``CURRENT``, then deletes every
    generation except the new and the previous one. On failure the new generation is deleted, ``CURRENT`` and the
    other generations are left alone, and the exception propagates.
  - ``async def run_rebuild(job, lock, *, root, batch_size, session_factory, redis_client=None)``: the background
    body. Job Running with ``total``, ``completed`` per batch, then Completed (or Failed), a ``JOB_UPDATE`` event after
    every update, the lock extended per batch and always released.
  - ``start_rebuild(job, lock)`` schedules ``run_rebuild`` with ``config.analytics_data_dir`` and
    ``config.analytics_rebuild_batch_size`` in a background task. The route calls it as ``router.start_rebuild``.

- ``POST /analytics/rebuild`` (``analyticsRebuild``, 202, ``Job``): permission check, then a non-blocking lock
  acquire (409 ``ErrorDetail`` when held), then the job is created and announced, then ``start_rebuild(job, lock)``.
- ``apps.annotation.on_annotation_job_complete`` holds the same lock (``blocking_timeout=None``) around
  ``publish_job_snapshot``.

Postgres is replaced by an in-memory ``FakeSource`` built from fixture rows (the human-approved approach for AC3), or by
a fake ``AsyncSession`` that answers keyset queries. Redis, the job repository and events are mocked. Every analytics
data directory is a ``tmp_path``. No models, GPU or network are used.
"""

import asyncio
import contextlib
import importlib
import logging
import os
import re
from collections import Counter
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import ibis
import pyarrow as pa
import pyarrow.parquet as pq
import pytest
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.testclient import TestClient
from ibis.backends.duckdb import Backend as DuckDBBackend
from sqlalchemy.dialects import postgresql
from sqlalchemy.exc import OperationalError
from sqlalchemy.types import String

from lang3s.core import config
from lang3s.core.parallel.core import JobCompleteEvent
from lang3s.core.schema import Job, JobCreateRequest, JobStatus, JobType, JobUpdateRequest
from lang3s.services.apps import annotation as annotation_app
from lang3s.services.apps.main import app as main_app
from lang3s.services.apps.main import global_coded_exception_handler, validation_exception_handler
from lang3s.services.common.deps import get_redis_client
from lang3s.services.common.event import EventType
from lang3s.services.common.exceptions import CodedException
from lang3s.services.common.security import AuthedUser, require_auth
from lang3s.services.domain.analytics import generations, snapshots, sources
from lang3s.services.domain.analytics import router as analytics_router_module
from lang3s.services.domain.analytics.router import analytics_router
from lang3s.services.domain.analytics.runner import DuckDBRunner
from lang3s.services.domain.analytics.snapshots import ANNOTATION_SCHEMA
from lang3s.services.domain.job.router import get_jobs_repository

EXPORT_MODULE = "lang3s.services.domain.analytics.export"
REBUILD_MODULE = "lang3s.services.domain.analytics.rebuild"
URL = "/analytics/rebuild"

ADMIN = AuthedUser(user_id="admin-1", role="admin", permissions={"analytics": ["rebuild"], "job": ["create"]})

Row = dict[str, str | None]


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


# --------------------------------------------------------------------------------------------------------------------
# Module helpers: import the new modules inside each test, so every test fails on its own until they exist.
# --------------------------------------------------------------------------------------------------------------------
def _export() -> ModuleType:
    return importlib.import_module(EXPORT_MODULE)


def _rebuild() -> ModuleType:
    return importlib.import_module(REBUILD_MODULE)


# --------------------------------------------------------------------------------------------------------------------
# Fixture rows and an in-memory annotation source standing in for Postgres
# --------------------------------------------------------------------------------------------------------------------
def _row(
    annotation_id: str,
    document_id: str,
    type_: str,
    value: str,
    mapping: str | None = "m",
    *,
    sentence_id: str | None = None,
    content: str | None = None,
    normalized: str | None = None,
    metadata_json: str | None = "{}",
    source: str | None = None,
) -> Row:
    return {
        "annotation_id": annotation_id,
        "document_id": document_id,
        "sentence_id": sentence_id if sentence_id is not None else f"{document_id}-s0",
        "type": type_,
        "value": value,
        "mapping": mapping,
        "content": content if content is not None else f"content {annotation_id}",
        "normalized": normalized if normalized is not None else f"normalized {annotation_id}",
        "metadata_json": metadata_json,
        "source": source,
    }


def _doc_rows(document_id: str, spec: list[tuple[str, str, str | None, int]]) -> list[Row]:
    rows: list[Row] = []
    for type_, value, mapping, n in spec:
        for _ in range(n):
            rows.append(_row(f"{document_id}-a{len(rows)}", document_id, type_, value, mapping))
    return rows


# Documents saved before story 050: only in Postgres, never written to Parquet.
BEFORE_050: list[Row] = [
    *_doc_rows("b1", [("entity", "PERSON", "m1", 3), ("token", "the", "t", 2)]),
    *_doc_rows("b2", [("entity", "ORG", "m2", 1), ("entity", "PERSON", "m1", 1)]),
    *_doc_rows("b3", [("event", "MEET", "e1", 2)]),
]
# Documents saved after story 050: in Postgres and already published as Parquet in the current generation.
AFTER_050: list[Row] = [
    *_doc_rows("x1", [("entity", "PERSON", "m1", 2), ("token", "the", "t", 1)]),
    *_doc_rows("x2", [("entity", "GPE", "m3", 4)]),
]
POSTGRES_ROWS: list[Row] = [*BEFORE_050, *AFTER_050]


class SourceFailure(RuntimeError):
    pass


class FakeSource:
    """In-memory ``AnnotationSource`` over fixture rows, in document id order.

    ``extra_documents`` are documents with no annotations. ``fail_on_batch`` (1-based) makes ``annotation_rows`` raise
    on that batch; ``fail_iterating_after`` makes ``document_id_batches`` raise after yielding that many batches.
    ``before_rows`` runs before each ``annotation_rows`` call with the 1-based batch number.
    """

    def __init__(
        self,
        rows: list[Row],
        *,
        extra_documents: tuple[str, ...] = (),
        fail_on_batch: int | None = None,
        fail_iterating_after: int | None = None,
        before_rows: Callable[[int], None] | None = None,
    ) -> None:
        self.rows = [dict(r) for r in rows]
        self.document_ids = sorted({str(r["document_id"]) for r in rows} | set(extra_documents))
        self.fail_on_batch = fail_on_batch
        self.fail_iterating_after = fail_iterating_after
        self.before_rows = before_rows
        self.requested_batch_sizes: list[int] = []
        self.row_requests: list[list[str]] = []
        self.events: list[str] = []

    async def document_id_batches(self, batch_size: int) -> AsyncIterator[list[str]]:
        self.requested_batch_sizes.append(batch_size)
        for n, start in enumerate(range(0, len(self.document_ids), batch_size)):
            if self.fail_iterating_after is not None and n >= self.fail_iterating_after:
                raise SourceFailure("postgres went away while paging")
            yield self.document_ids[start : start + batch_size]

    async def annotation_rows(self, document_ids: list[str]) -> list[Row]:
        self.row_requests.append(list(document_ids))
        self.events.append("annotation_rows")
        batch = len(self.row_requests)
        if self.before_rows is not None:
            self.before_rows(batch)
        if self.fail_on_batch == batch:
            raise SourceFailure(f"postgres failed on batch {batch}")
        wanted = set(document_ids)
        return [dict(r) for r in self.rows if r["document_id"] in wanted]

    async def document_count(self) -> int:
        return len(self.document_ids)

    async def document_rows(self, document_ids: list[str]) -> list[Row]:
        """Story 076: one row per requested document, with its metadata as JSON text."""
        wanted = set(document_ids)
        return [{"document_id": d, "metadata_json": f'{{"doc": "{d}"}}'} for d in self.document_ids if d in wanted]

    async def sentence_rows(self, document_ids: list[str]) -> list[Row]:
        """Story 076: one row per distinct ``(document_id, sentence_id)`` of the requested documents' annotations."""
        wanted = set(document_ids)
        pairs = sorted(
            {(str(r["document_id"]), str(r["sentence_id"])) for r in self.rows if r["document_id"] in wanted}
        )
        return [{"document_id": d, "sentence_id": s, "metadata_json": "{}"} for d, s in pairs]

    async def sentence_topic_rows(self, document_ids: list[str]) -> list[Row]:
        """Story 078: no topic assignments."""
        return []


# --------------------------------------------------------------------------------------------------------------------
# Analytics data directory helpers
# --------------------------------------------------------------------------------------------------------------------
def _write_rows(path: Path, rows: list[Row]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    pq.write_table(pa.Table.from_pylist(rows, schema=ANNOTATION_SCHEMA), path)


def _make_generation(root: Path, name: str, rows: list[Row], job_id: int = 1) -> None:
    _write_rows(root / name / "annotations" / f"job-{job_id}" / "part-0.parquet", rows)


def _generation_root(tmp_path: Path, names: list[str], current: str, rows: list[Row] | None = None) -> Path:
    """A root with the given generations (each holding ``rows``, default ``AFTER_050``) and ``CURRENT``."""
    root = tmp_path / "analytics"
    for name in names:
        _make_generation(root, name, AFTER_050 if rows is None else rows)
    generations.write_current(root, current)
    return root


def _stage(root: Path, job_id: int, rows: list[Row], name: str = "batch-0") -> Path:
    path = root / "_staging" / f"job_id={job_id}" / f"{name}.parquet"
    _write_rows(path, rows)
    return path


def _generation_dirs(root: Path) -> list[str]:
    return sorted(p.name for p in root.iterdir() if p.is_dir() and re.fullmatch(r"gen-[0-9]{4,}", p.name))


def _parquet_files(directory: Path) -> list[Path]:
    return sorted(p for p in directory.rglob("*.parquet") if not p.name.startswith("."))


def _annotation_files(directory: Path) -> list[Path]:
    """The annotation files under ``directory``, without the story 076 ``documents/`` and ``sentences/`` files."""
    return [p for p in _parquet_files(directory) if p.parent.name not in ("documents", "sentences")]


def _rows_in(directory: Path) -> list[Row]:
    rows: list[Row] = []
    for path in _annotation_files(directory):
        rows.extend(pq.read_table(path).to_pylist())
    return rows


def _row_key(row: Row) -> tuple[str | None, ...]:
    return tuple(row[name] for name in ANNOTATION_SCHEMA.names)


async def _counts(root: Path, group_by: list[str], *, type: str | None = None) -> list[tuple[Any, ...]]:
    """Count the rows ``sources.annotations`` reads from ``root`` (the current generation) like ``_expected_counts``.

    Story 081 removed ``AnalyticsRepository.annotation_counts``; the table is read through the shared ``DuckDBRunner``.
    ``type`` keeps only the rows of that type.
    """

    def read(con: DuckDBBackend) -> list[Row]:
        table = sources.annotations(con, root)
        return [] if table is None else table.to_pyarrow().to_pylist()

    rows = await DuckDBRunner().run(read)
    return _expected_counts([row for row in rows if type is None or row["type"] == type], group_by)


def _expected_counts(rows: list[Row], group_by: list[str]) -> list[tuple[Any, ...]]:
    """Count ``rows`` per ``group_by`` group as Postgres would.

    Each tuple holds the group values, the rows, the distinct ``(document_id, sentence_id)`` pairs and the distinct
    documents.
    """
    mentions: Counter[tuple[Any, ...]] = Counter()
    sentences: dict[tuple[Any, ...], set[tuple[Any, Any]]] = {}
    documents: dict[tuple[Any, ...], set[Any]] = {}
    for row in rows:
        key = tuple(row[c] for c in group_by)
        mentions[key] += 1
        sentences.setdefault(key, set()).add((row["document_id"], row["sentence_id"]))
        documents.setdefault(key, set()).add(row["document_id"])
    return sorted((*key, n, len(sentences[key]), len(documents[key])) for key, n in mentions.items())


async def _rebuild_generation(
    root: Path,
    source: FakeSource,
    batch_size: int = 2,
    on_progress: Callable[[int], Awaitable[None]] | None = None,
) -> str:
    return await _rebuild().rebuild_generation(root, source, batch_size, on_progress=on_progress)


# ====================================================================================================================
# AC2: streams Postgres in batches of at most analytics_rebuild_batch_size documents into gen-N+1, then switches
# ====================================================================================================================
@pytest.mark.anyio
async def test_ac2_rebuild_writes_next_generation_and_switches_current(tmp_path: Path):
    root = _generation_root(tmp_path, ["gen-0001"], "gen-0001")

    name = await _rebuild_generation(root, FakeSource(POSTGRES_ROWS))

    assert name == "gen-0002"
    assert generations.read_current(root) == "gen-0002"
    assert generations.current_annotations_dir(root) == root / "gen-0002" / "annotations"


@pytest.mark.anyio
async def test_ac2_rebuild_writes_every_postgres_row_exactly_once(tmp_path: Path):
    root = _generation_root(tmp_path, ["gen-0001"], "gen-0001")

    name = await _rebuild_generation(root, FakeSource(POSTGRES_ROWS))

    written = _rows_in(root / name / "annotations")
    assert sorted(map(_row_key, written)) == sorted(map(_row_key, POSTGRES_ROWS))


@pytest.mark.anyio
async def test_ac2_rebuild_files_live_under_annotations_rebuild_with_the_snapshot_schema(tmp_path: Path):
    root = _generation_root(tmp_path, ["gen-0001"], "gen-0001")

    name = await _rebuild_generation(root, FakeSource(POSTGRES_ROWS), batch_size=2)

    rebuild_dir = root / name / "annotations" / "rebuild"
    files = _annotation_files(rebuild_dir)
    assert files, "expected Parquet files under <gen>/annotations/rebuild/"
    assert _annotation_files(root / name / "annotations") == files
    for path in files:
        schema = pq.read_schema(path)
        assert [(f.name, f.type) for f in schema] == [(f.name, f.type) for f in ANNOTATION_SCHEMA]


@pytest.mark.anyio
async def test_ac2_rebuild_leaves_no_temporary_files(tmp_path: Path):
    root = _generation_root(tmp_path, ["gen-0001"], "gen-0001")

    name = await _rebuild_generation(root, FakeSource(POSTGRES_ROWS))

    leftovers = [p for p in (root / name).rglob("*") if p.is_file() and not p.name.endswith(".parquet")]
    assert leftovers == []
    assert [p for p in (root / name).rglob(".*")] == []


@pytest.mark.anyio
@pytest.mark.parametrize("batch_size", [1, 2, 3, 500])
async def test_ac2_rebuild_reads_batches_of_at_most_batch_size_documents(tmp_path: Path, batch_size: int):
    root = _generation_root(tmp_path, ["gen-0001"], "gen-0001")
    source = FakeSource(POSTGRES_ROWS)

    await _rebuild_generation(root, source, batch_size=batch_size)

    assert source.requested_batch_sizes == [batch_size]
    assert source.row_requests, "annotation_rows was never called"
    assert all(1 <= len(batch) <= batch_size for batch in source.row_requests)
    requested = [doc for batch in source.row_requests for doc in batch]
    assert sorted(requested) == source.document_ids
    assert len(requested) == len(set(requested))


@pytest.mark.anyio
async def test_ac2_rebuild_writes_one_file_per_non_empty_batch(tmp_path: Path):
    root = _generation_root(tmp_path, ["gen-0001"], "gen-0001")
    # Documents in id order: b1 b2 b3 x1 x2 z1 z2. Batches of 2: [b1 b2] [b3 x1] [x2 z1] [z2] -> the last one is empty.
    source = FakeSource(POSTGRES_ROWS, extra_documents=("z1", "z2"))

    name = await _rebuild_generation(root, source, batch_size=2)

    assert len(source.row_requests) == 4
    assert len(_annotation_files(root / name / "annotations" / "rebuild")) == 3


@pytest.mark.anyio
async def test_ac2_rebuild_reports_progress_per_batch_in_documents(tmp_path: Path):
    root = _generation_root(tmp_path, ["gen-0001"], "gen-0001")
    source = FakeSource(POSTGRES_ROWS, extra_documents=("z1",))  # 6 documents
    progress: list[int] = []

    async def on_progress(n: int) -> None:
        progress.append(n)

    await _rebuild_generation(root, source, batch_size=4, on_progress=on_progress)

    assert progress == [4, 2]


@pytest.mark.anyio
async def test_ac2_rebuild_keeps_null_and_coref_values(tmp_path: Path):
    root = _generation_root(tmp_path, ["gen-0001"], "gen-0001")
    rows = [
        _row(
            "n1",
            "d1",
            "entity",
            "PERSON",
            None,
            content="Alice",
            normalized="alice",
            metadata_json='{"coref": "n0"}',
            source="ner@m-1",
        ),
        _row("n2", "d1", "token", "the", "t", metadata_json=None),
    ]

    name = await _rebuild_generation(root, FakeSource(rows))

    written = {r["annotation_id"]: r for r in _rows_in(root / name / "annotations")}
    assert written["n1"] == rows[0]
    assert written["n2"] == rows[1]


@pytest.mark.anyio
async def test_ac2_counts_after_rebuild_read_the_new_generation(tmp_path: Path):
    root = _generation_root(tmp_path, ["gen-0001"], "gen-0001")
    assert await _counts(root, ["type"]) == _expected_counts(AFTER_050, ["type"])

    await _rebuild_generation(root, FakeSource(POSTGRES_ROWS))

    assert await _counts(root, ["type"]) == _expected_counts(POSTGRES_ROWS, ["type"])


@pytest.mark.anyio
async def test_ac2_query_started_before_the_switch_finishes_on_the_old_generation(tmp_path: Path):
    root = _generation_root(tmp_path, ["gen-0001"], "gen-0001")
    con = ibis.duckdb.connect()
    old = sources.annotations(con, root)
    assert old is not None
    before = old.count().to_pyarrow().as_py()
    assert before == len(AFTER_050)

    await _rebuild_generation(root, FakeSource(POSTGRES_ROWS))

    assert generations.read_current(root) == "gen-0002"
    assert old.count().to_pyarrow().as_py() == before
    assert (root / "gen-0001" / "annotations").is_dir()


@pytest.mark.parametrize(
    ("existing", "current", "expected"),
    [
        (["gen-0001"], "gen-0001", "gen-0002"),
        (["gen-0001", "gen-0002", "gen-0003"], "gen-0003", "gen-0004"),
        # A leftover generation newer than CURRENT is never reused.
        (["gen-0001", "gen-0002", "gen-0003"], "gen-0002", "gen-0004"),
        (["gen-0009"], "gen-0009", "gen-0010"),
        (["gen-0099"], "gen-0099", "gen-0100"),
        (["gen-9999"], "gen-9999", "gen-10000"),
        # Generation numbers compare numerically, not by directory listing order.
        (["gen-0002", "gen-0011"], "gen-0011", "gen-0012"),
    ],
)
@pytest.mark.anyio
async def test_ac2_next_generation_name(tmp_path: Path, existing: list[str], current: str, expected: str):
    root = _generation_root(tmp_path, existing, current)

    name = await _rebuild_generation(root, FakeSource(POSTGRES_ROWS))

    assert name == expected
    assert generations.read_current(root) == expected
    assert (root / expected / "annotations").is_dir()


@pytest.mark.anyio
async def test_ac2_non_generation_directories_are_ignored_and_kept(tmp_path: Path):
    root = _generation_root(tmp_path, ["gen-0001"], "gen-0001")
    (root / "gen-0050.bak").mkdir()
    (root / "notes").mkdir()
    (root / "_staging").mkdir()

    name = await _rebuild_generation(root, FakeSource(POSTGRES_ROWS))

    assert name == "gen-0002"
    assert (root / "gen-0050.bak").is_dir()
    assert (root / "notes").is_dir()
    assert (root / "_staging").is_dir()


@pytest.mark.anyio
async def test_ac2_legacy_root_is_migrated_to_gen_0001_before_rebuilding(tmp_path: Path):
    root = tmp_path / "analytics"
    _write_rows(root / "annotations" / "job_id=1" / "part-0.parquet", AFTER_050)

    name = await _rebuild_generation(root, FakeSource(POSTGRES_ROWS))

    assert name == "gen-0002"
    assert generations.read_current(root) == "gen-0002"
    assert not (root / "annotations").exists()
    assert sorted(map(_row_key, _rows_in(root / "gen-0001" / "annotations"))) == sorted(map(_row_key, AFTER_050))
    assert await _counts(root, ["type"]) == _expected_counts(POSTGRES_ROWS, ["type"])


@pytest.mark.anyio
async def test_ac2_empty_root_rebuilds_into_gen_0001(tmp_path: Path):
    root = tmp_path / "analytics"

    name = await _rebuild_generation(root, FakeSource(POSTGRES_ROWS))

    assert name == "gen-0001"
    assert generations.read_current(root) == "gen-0001"
    assert await _counts(root, ["type"]) == _expected_counts(POSTGRES_ROWS, ["type"])


@pytest.mark.anyio
async def test_ac2_empty_postgres_switches_to_an_empty_generation(tmp_path: Path):
    root = _generation_root(tmp_path, ["gen-0001"], "gen-0001")

    name = await _rebuild_generation(root, FakeSource([]))

    assert name == "gen-0002"
    assert generations.read_current(root) == "gen-0002"
    assert (root / "gen-0002").is_dir()
    assert _parquet_files(root / "gen-0002") == []
    assert await _counts(root, ["type"]) == []


# ====================================================================================================================
# AC3: after a rebuild, counts match a count of the same annotations taken directly from Postgres
# ====================================================================================================================
@pytest.mark.parametrize(
    "group_by",
    [["type"], ["value"], ["mapping"], ["type", "value"], ["type", "value", "mapping"]],
)
@pytest.mark.anyio
async def test_ac3_counts_match_postgres_for_documents_saved_before_and_after_050(tmp_path: Path, group_by: list[str]):
    # Postgres holds every document; only the after-050 ones were also published as Parquet.
    root = _generation_root(tmp_path, ["gen-0001"], "gen-0001", rows=AFTER_050)

    await _rebuild_generation(root, FakeSource(POSTGRES_ROWS), batch_size=2)

    assert await _counts(root, group_by) == _expected_counts(POSTGRES_ROWS, group_by)


@pytest.mark.anyio
async def test_ac3_after_050_documents_are_not_double_counted(tmp_path: Path):
    root = _generation_root(tmp_path, ["gen-0001"], "gen-0001", rows=AFTER_050)

    name = await _rebuild_generation(root, FakeSource(POSTGRES_ROWS))

    written = _rows_in(root / name / "annotations")
    ids = [r["annotation_id"] for r in written]
    assert len(ids) == len(set(ids)) == len(POSTGRES_ROWS)
    total = await _counts(root, ["type"])
    assert sum(mentions for _type, mentions, _sentences, _documents in total) == len(POSTGRES_ROWS)


@pytest.mark.anyio
async def test_ac3_type_filter_counts_match_postgres(tmp_path: Path):
    root = _generation_root(tmp_path, ["gen-0001"], "gen-0001", rows=AFTER_050)

    await _rebuild_generation(root, FakeSource(POSTGRES_ROWS))

    entities = [r for r in POSTGRES_ROWS if r["type"] == "entity"]
    assert await _counts(root, ["value"], type="entity") == _expected_counts(entities, ["value"])


@pytest.mark.anyio
async def test_ac3_annotations_deleted_from_postgres_disappear_after_rebuild(tmp_path: Path):
    # The published generation still has x2's annotations, but Postgres no longer does (e.g. after a reannotation).
    root = _generation_root(tmp_path, ["gen-0001"], "gen-0001", rows=AFTER_050)
    postgres = [r for r in POSTGRES_ROWS if r["document_id"] != "x2"]

    await _rebuild_generation(root, FakeSource(postgres))

    assert await _counts(root, ["value"]) == _expected_counts(postgres, ["value"])


# ====================================================================================================================
# AC4: documents whose job is still running (batch file in _staging/) are left out, then counted once on publish
# ====================================================================================================================
STAGED_DOC = _doc_rows("s1", [("entity", "PERSON", "m1", 2), ("entity", "LOC", "m4", 3)])


@pytest.mark.anyio
async def test_ac4_staged_document_is_not_in_the_rebuilt_generation(tmp_path: Path):
    root = _generation_root(tmp_path, ["gen-0001"], "gen-0001", rows=AFTER_050)
    _stage(root, 7, STAGED_DOC)

    name = await _rebuild_generation(root, FakeSource([*POSTGRES_ROWS, *STAGED_DOC]))

    written = _rows_in(root / name / "annotations")
    assert [r for r in written if r["document_id"] == "s1"] == []
    assert await _counts(root, ["value"]) == _expected_counts(POSTGRES_ROWS, ["value"])


@pytest.mark.anyio
async def test_ac4_staged_document_is_counted_exactly_once_after_its_job_publishes(tmp_path: Path):
    root = _generation_root(tmp_path, ["gen-0001"], "gen-0001", rows=AFTER_050)
    _stage(root, 7, STAGED_DOC)
    await _rebuild_generation(root, FakeSource([*POSTGRES_ROWS, *STAGED_DOC]))

    published = snapshots.publish_job_snapshot(root, 7)

    assert published == root / "gen-0002" / "annotations" / "job-7"
    everything = [*POSTGRES_ROWS, *STAGED_DOC]
    assert await _counts(root, ["value"]) == _expected_counts(everything, ["value"])
    assert await _counts(root, ["type", "value", "mapping"]) == _expected_counts(
        everything, ["type", "value", "mapping"]
    )


@pytest.mark.anyio
async def test_ac4_documents_staged_by_several_jobs_are_all_left_out(tmp_path: Path):
    root = _generation_root(tmp_path, ["gen-0001"], "gen-0001", rows=AFTER_050)
    other = _doc_rows("s2", [("token", "a", "t", 2)])
    _stage(root, 7, STAGED_DOC[:2], name="batch-0")
    _stage(root, 7, STAGED_DOC[2:], name="batch-1")
    _stage(root, 8, other)

    name = await _rebuild_generation(root, FakeSource([*POSTGRES_ROWS, *STAGED_DOC, *other]))

    staged_ids = {"s1", "s2"}
    assert [r for r in _rows_in(root / name / "annotations") if r["document_id"] in staged_ids] == []
    assert (root / "_staging" / "job_id=7").is_dir()
    assert (root / "_staging" / "job_id=8").is_dir()


@pytest.mark.anyio
async def test_ac4_only_the_staged_documents_are_left_out(tmp_path: Path):
    # The staged file names s1 only; every other document of the same batch must still be written.
    root = _generation_root(tmp_path, ["gen-0001"], "gen-0001", rows=AFTER_050)
    _stage(root, 7, STAGED_DOC)

    name = await _rebuild_generation(root, FakeSource([*POSTGRES_ROWS, *STAGED_DOC]), batch_size=500)

    written = _rows_in(root / name / "annotations")
    assert sorted(map(_row_key, written)) == sorted(map(_row_key, POSTGRES_ROWS))


@pytest.mark.anyio
async def test_ac4_document_staged_while_the_rebuild_streams_is_left_out(tmp_path: Path):
    # A job stages s1 while the rebuild is still reading Postgres (after s1's batch was already streamed).
    root = _generation_root(tmp_path, ["gen-0001"], "gen-0001", rows=AFTER_050)
    rows = [*POSTGRES_ROWS, *STAGED_DOC]

    # Documents in id order: b1 b2 b3 s1 x1 x2. With batches of one, s1 is batch 4; the job stages it during batch 6.
    def stage_late(batch: int) -> None:
        if batch == 6:
            _stage(root, 9, STAGED_DOC)

    name = await _rebuild_generation(root, FakeSource(rows, before_rows=stage_late), batch_size=1)

    assert [r for r in _rows_in(root / name / "annotations") if r["document_id"] == "s1"] == []


@pytest.mark.anyio
async def test_ac4_staging_temp_files_do_not_exclude_documents(tmp_path: Path):
    root = _generation_root(tmp_path, ["gen-0001"], "gen-0001", rows=AFTER_050)
    staging = root / "_staging" / "job_id=7"
    staging.mkdir(parents=True)
    tmp_file = staging / ".batch-0.parquet.tmp"
    pq.write_table(pa.Table.from_pylist(STAGED_DOC, schema=ANNOTATION_SCHEMA), tmp_file)

    name = await _rebuild_generation(root, FakeSource([*POSTGRES_ROWS, *STAGED_DOC]))

    written = _rows_in(root / name / "annotations")
    assert len([r for r in written if r["document_id"] == "s1"]) == len(STAGED_DOC)


# ====================================================================================================================
# AC6: after a switch only the new and previous generations remain; a failed rebuild leaves everything as it was
# ====================================================================================================================
@pytest.mark.anyio
async def test_ac6_success_deletes_generations_older_than_the_previous_one(tmp_path: Path):
    root = _generation_root(tmp_path, ["gen-0001", "gen-0002", "gen-0003"], "gen-0003")

    name = await _rebuild_generation(root, FakeSource(POSTGRES_ROWS))

    assert name == "gen-0004"
    assert _generation_dirs(root) == ["gen-0003", "gen-0004"]
    assert sorted(map(_row_key, _rows_in(root / "gen-0003"))) == sorted(map(_row_key, AFTER_050))


@pytest.mark.anyio
async def test_ac6_success_deletes_leftover_generations_but_keeps_the_previous_current(tmp_path: Path):
    root = _generation_root(tmp_path, ["gen-0001", "gen-0002", "gen-0003"], "gen-0002")

    name = await _rebuild_generation(root, FakeSource(POSTGRES_ROWS))

    assert name == "gen-0004"
    assert _generation_dirs(root) == ["gen-0002", "gen-0004"]


@pytest.mark.anyio
async def test_ac6_success_keeps_staging(tmp_path: Path):
    root = _generation_root(tmp_path, ["gen-0001", "gen-0002"], "gen-0002")
    staged = _stage(root, 7, STAGED_DOC)

    await _rebuild_generation(root, FakeSource(POSTGRES_ROWS))

    assert staged.is_file()


def _snapshot_tree(root: Path) -> dict[str, bytes]:
    return {str(p.relative_to(root)): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()}


async def _assert_failed_rebuild_left_root_alone(root: Path, source: FakeSource, before: dict[str, bytes]) -> None:
    with pytest.raises(SourceFailure):
        await _rebuild_generation(root, source, batch_size=2)
    assert not (root / "gen-0004").exists()
    assert generations.read_current(root) == "gen-0003"
    assert _generation_dirs(root) == ["gen-0001", "gen-0002", "gen-0003"]
    assert _snapshot_tree(root) == before


@pytest.mark.anyio
async def test_ac6_failure_mid_stream_deletes_the_new_generation_and_keeps_current(tmp_path: Path):
    root = _generation_root(tmp_path, ["gen-0001", "gen-0002", "gen-0003"], "gen-0003")
    before = _snapshot_tree(root)

    await _assert_failed_rebuild_left_root_alone(root, FakeSource(POSTGRES_ROWS, fail_on_batch=2), before)


@pytest.mark.anyio
async def test_ac6_failure_while_paging_document_ids_deletes_the_new_generation(tmp_path: Path):
    root = _generation_root(tmp_path, ["gen-0001", "gen-0002", "gen-0003"], "gen-0003")
    before = _snapshot_tree(root)

    await _assert_failed_rebuild_left_root_alone(root, FakeSource(POSTGRES_ROWS, fail_iterating_after=2), before)


@pytest.mark.anyio
async def test_ac6_failure_on_the_first_batch_deletes_the_new_generation(tmp_path: Path):
    root = _generation_root(tmp_path, ["gen-0001", "gen-0002", "gen-0003"], "gen-0003")
    before = _snapshot_tree(root)

    await _assert_failed_rebuild_left_root_alone(root, FakeSource(POSTGRES_ROWS, fail_on_batch=1), before)


@pytest.mark.anyio
async def test_ac6_failure_in_progress_callback_deletes_the_new_generation(tmp_path: Path):
    root = _generation_root(tmp_path, ["gen-0001", "gen-0002", "gen-0003"], "gen-0003")
    before = _snapshot_tree(root)

    async def on_progress(_n: int) -> None:
        raise SourceFailure("job update failed")

    with pytest.raises(SourceFailure):
        await _rebuild_generation(root, FakeSource(POSTGRES_ROWS), on_progress=on_progress)
    assert not (root / "gen-0004").exists()
    assert generations.read_current(root) == "gen-0003"
    assert _snapshot_tree(root) == before


@pytest.mark.anyio
async def test_ac6_failure_switching_current_deletes_the_new_generation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    root = _generation_root(tmp_path, ["gen-0001", "gen-0002", "gen-0003"], "gen-0003")
    before = _snapshot_tree(root)

    def failing_write_current(_root: Path, _name: str) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(generations, "write_current", failing_write_current)

    with pytest.raises(OSError, match="disk full"):
        await _rebuild_generation(root, FakeSource(POSTGRES_ROWS))
    assert not (root / "gen-0004").exists()
    assert generations.read_current(root) == "gen-0003"
    assert _generation_dirs(root) == ["gen-0001", "gen-0002", "gen-0003"]
    assert _snapshot_tree(root) == before


@pytest.mark.anyio
async def test_ac6_counts_after_a_failed_rebuild_are_unchanged(tmp_path: Path):
    root = _generation_root(tmp_path, ["gen-0001"], "gen-0001", rows=AFTER_050)
    before = await _counts(root, ["type", "value"])

    with pytest.raises(SourceFailure):
        await _rebuild_generation(root, FakeSource(POSTGRES_ROWS, fail_on_batch=2))

    assert await _counts(root, ["type", "value"]) == before


# ====================================================================================================================
# AC1 / AC6: run_rebuild, the background body: job progress events, Failed on error, the lock always released
# ====================================================================================================================
def _job(**overrides: Any) -> Job:
    values: dict[str, Any] = {
        "id": 31,
        "name": "Analytics rebuild",
        "status": JobStatus.Waiting,
        "type_": JobType.AnalyticsUpdate,
        "user_id": "admin-1",
        "total": 0,
        "completed": 0,
        "failed": 0,
        "created_at": "2026-12-01T12:00:00+00:00",
    }
    values.update(overrides)
    return Job.model_validate(values)


def _fake_lock(acquired: bool = True) -> MagicMock:
    lock = MagicMock(name="lock")
    lock.acquire = AsyncMock(return_value=acquired)
    lock.release = AsyncMock(return_value=None)
    lock.extend = AsyncMock(return_value=True)
    lock.reacquire = AsyncMock(return_value=True)
    return lock


class SessionFactory:
    """Fake ``session_factory``: every call opens a new, distinguishable session, recorded in ``events``."""

    def __init__(self, events: list[str]) -> None:
        self.events = events
        self.sessions: list[SimpleNamespace] = []
        self.open: set[str] = set()

    def __call__(self) -> AbstractAsyncContextManager[SimpleNamespace]:
        return self._session()

    @asynccontextmanager
    async def _session(self) -> AsyncIterator[SimpleNamespace]:
        session = SimpleNamespace(name=f"session-{len(self.sessions) + 1}")
        self.sessions.append(session)
        self.open.add(session.name)
        self.events.append(f"open:{session.name}")
        try:
            yield session
        finally:
            self.open.discard(session.name)
            self.events.append(f"close:{session.name}")


class JobHarness:
    """Mocked ``JobRepository`` instances that apply updates like the real one, plus a recorded ``publish_event``.

    Every repository remembers the session it was built on. ``fail_update`` and ``fail_publish`` may return an exception
    to raise for a given update (and the session its repository holds) or published payload.
    """

    def __init__(self, job: Job, events: list[str]) -> None:
        self.job = job
        self.events = events
        self.updates: list[JobUpdateRequest] = []
        self.update_sessions: list[Any] = []
        self.attempts: list[tuple[JobUpdateRequest, Any]] = []
        self.returned: list[Job] = []
        self.publish_event = AsyncMock(side_effect=self._publish, return_value=1)
        self.repository_sessions: list[Any] = []
        self.source_args: list[Any] = []
        self.fail_update: Callable[[JobUpdateRequest, Any], BaseException | None] = lambda _r, _s: None
        self.fail_publish: Callable[[dict[str, Any]], BaseException | None] = lambda _p: None

    async def _update(self, request: JobUpdateRequest, session: Any) -> Job:
        self.attempts.append((request, session))
        error = self.fail_update(request, session)
        if error is not None:
            self.events.append(f"update-failed:{request.status}:{getattr(session, 'name', session)}")
            raise error
        self.events.append(f"update:{request.status}")
        self.updates.append(request)
        self.update_sessions.append(session)
        data = self.job.model_dump()
        data["total"] += request.total
        data["completed"] += request.completed
        data["failed"] += request.failed
        if request.status is not None:
            data["status"] = request.status
        self.job = Job.model_validate(data)
        self.returned.append(self.job)
        return self.job

    async def _publish(self, *_args: Any, **kwargs: Any) -> int:
        error = self.fail_publish(kwargs.get("payload", {}))
        if error is not None:
            self.events.append("publish-failed")
            raise error
        self.events.append("publish")
        return 1

    def repository_factory(self, session: Any) -> MagicMock:
        self.repository_sessions.append(session)
        repository = MagicMock(name="JobRepository()")

        async def update(request: JobUpdateRequest) -> Job:
            return await self._update(request, session)

        repository.update = AsyncMock(side_effect=update)
        return repository


def _install_run_rebuild_fakes(
    monkeypatch: pytest.MonkeyPatch, source: FakeSource, job: Job
) -> tuple[ModuleType, JobHarness, SessionFactory]:
    rebuild = _rebuild()
    harness = JobHarness(job, source.events)
    sessions = SessionFactory(source.events)

    def source_factory(arg: Any) -> FakeSource:
        harness.source_args.append(arg)
        return source

    monkeypatch.setattr(rebuild, "PostgresAnnotationSource", source_factory)
    monkeypatch.setattr(rebuild, "JobRepository", harness.repository_factory)
    monkeypatch.setattr(rebuild, "publish_event", harness.publish_event)
    return rebuild, harness, sessions


@pytest.mark.anyio
async def test_ac1_run_rebuild_marks_job_running_with_total_then_completed(tmp_path: Path, monkeypatch):
    root = _generation_root(tmp_path, ["gen-0001"], "gen-0001")
    source = FakeSource(POSTGRES_ROWS, extra_documents=("z1",))  # 6 documents -> batches 2, 2, 2
    rebuild, harness, session_factory = _install_run_rebuild_fakes(monkeypatch, source, _job())
    lock = _fake_lock()

    await rebuild.run_rebuild(_job(), lock, root=root, batch_size=2, session_factory=session_factory)

    first, last = harness.updates[0], harness.updates[-1]
    assert first.id == 31 and first.status == JobStatus.Running and first.total == 6
    assert last.status == JobStatus.Completed
    progress = [u for u in harness.updates if u.completed > 0]
    assert [u.completed for u in progress] == [2, 2, 2]
    assert all(u.id == 31 and u.failed == 0 for u in harness.updates)
    assert harness.job.status == JobStatus.Completed
    assert harness.job.completed == harness.job.total == 6
    # Story 059 D1: the source gets the session factory, not one session held for the whole rebuild.
    assert harness.source_args and all(a is session_factory for a in harness.source_args)
    assert harness.repository_sessions
    assert all(s in session_factory.sessions for s in harness.repository_sessions)
    assert session_factory.open == set()
    assert generations.read_current(root) == "gen-0002"


@pytest.mark.anyio
async def test_ac1_run_rebuild_sets_running_before_reading_annotations(tmp_path: Path, monkeypatch):
    root = _generation_root(tmp_path, ["gen-0001"], "gen-0001")
    source = FakeSource(POSTGRES_ROWS)
    rebuild, _harness, session_factory = _install_run_rebuild_fakes(monkeypatch, source, _job())

    await rebuild.run_rebuild(_job(), _fake_lock(), root=root, batch_size=2, session_factory=session_factory)

    assert source.events.index(f"update:{JobStatus.Running}") < source.events.index("annotation_rows")
    job_events = [e for e in source.events if not e.startswith(("open:", "close:"))]
    assert job_events[-2:] == [f"update:{JobStatus.Completed}", "publish"]


@pytest.mark.anyio
async def test_ac1_run_rebuild_publishes_a_job_update_event_after_every_update(tmp_path: Path, monkeypatch):
    root = _generation_root(tmp_path, ["gen-0001"], "gen-0001")
    source = FakeSource(POSTGRES_ROWS)
    rebuild, harness, session_factory = _install_run_rebuild_fakes(monkeypatch, source, _job())

    await rebuild.run_rebuild(_job(), _fake_lock(), root=root, batch_size=2, session_factory=session_factory)

    calls = harness.publish_event.await_args_list
    assert len(calls) == len(harness.updates) >= 3
    for call, job in zip(calls, harness.returned, strict=True):
        assert call.kwargs["event_type"] == EventType.JOB_UPDATE
        assert call.kwargs["user_id"] == "admin-1"
        assert call.kwargs["payload"] == job.model_dump(mode="json")
    # Every update is immediately followed by its event.
    kinds = [e.split(":")[0] for e in source.events if e.startswith("update:") or e == "publish"]
    assert kinds == ["update", "publish"] * len(harness.updates)


@pytest.mark.anyio
async def test_ac5_run_rebuild_extends_the_lock_per_batch_and_releases_it(tmp_path: Path, monkeypatch):
    root = _generation_root(tmp_path, ["gen-0001"], "gen-0001")
    source = FakeSource(POSTGRES_ROWS)  # 5 documents -> 3 batches of 2
    rebuild, _harness, session_factory = _install_run_rebuild_fakes(monkeypatch, source, _job())
    lock = _fake_lock()

    await rebuild.run_rebuild(_job(), lock, root=root, batch_size=2, session_factory=session_factory)

    assert lock.extend.await_count + lock.reacquire.await_count >= 3
    for call in lock.extend.await_args_list:
        timeout = call.args[0] if call.args else call.kwargs.get("additional_time")
        assert timeout == rebuild.LOCK_TIMEOUT
        assert call.kwargs.get("replace_ttl") is True
    lock.release.assert_awaited_once()
    lock.acquire.assert_not_awaited()


@pytest.mark.anyio
async def test_ac6_run_rebuild_failure_marks_job_failed_cleans_up_and_releases_the_lock(tmp_path: Path, monkeypatch):
    root = _generation_root(tmp_path, ["gen-0001", "gen-0002", "gen-0003"], "gen-0003")
    before = _snapshot_tree(root)
    source = FakeSource(POSTGRES_ROWS, fail_on_batch=2)
    rebuild, harness, session_factory = _install_run_rebuild_fakes(monkeypatch, source, _job())
    lock = _fake_lock()

    # A background task may log and swallow the error or re-raise it; either way the job ends Failed.
    with contextlib.suppress(SourceFailure):
        await rebuild.run_rebuild(_job(), lock, root=root, batch_size=2, session_factory=session_factory)

    assert harness.updates[-1].status == JobStatus.Failed
    assert JobStatus.Completed not in [u.status for u in harness.updates]
    assert harness.job.status == JobStatus.Failed
    last_event = harness.publish_event.await_args_list[-1]
    assert last_event.kwargs["event_type"] == EventType.JOB_UPDATE
    assert last_event.kwargs["payload"]["status"] == JobStatus.Failed.value
    lock.release.assert_awaited_once()
    assert not (root / "gen-0004").exists()
    assert generations.read_current(root) == "gen-0003"
    assert _snapshot_tree(root) == before


@pytest.mark.anyio
async def test_ac6_run_rebuild_releases_the_lock_even_if_the_job_updates_fail(tmp_path: Path, monkeypatch):
    root = _generation_root(tmp_path, ["gen-0001"], "gen-0001")
    source = FakeSource(POSTGRES_ROWS)
    rebuild, harness, session_factory = _install_run_rebuild_fakes(monkeypatch, source, _job())
    harness.fail_update = lambda _r, _s: SourceFailure("database down")
    lock = _fake_lock()

    with contextlib.suppress(SourceFailure):
        await rebuild.run_rebuild(_job(), lock, root=root, batch_size=2, session_factory=session_factory)

    lock.release.assert_awaited_once()
    assert generations.read_current(root) == "gen-0001"


@pytest.mark.anyio
async def test_ac1_start_rebuild_runs_run_rebuild_in_the_background_with_the_settings(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    rebuild = _rebuild()
    monkeypatch.setattr(config, "root_dir", tmp_path)
    monkeypatch.setattr(config, "analytics_rebuild_batch_size", 7)
    started = asyncio.Event()
    calls: list[tuple[tuple[Any, ...], dict[str, Any]]] = []

    async def fake_run_rebuild(*args: Any, **kwargs: Any) -> None:
        calls.append((args, kwargs))
        started.set()

    monkeypatch.setattr(rebuild, "run_rebuild", fake_run_rebuild)
    job, lock = _job(), _fake_lock()

    rebuild.start_rebuild(job, lock)
    assert calls == []  # scheduled, not awaited inline
    await asyncio.wait_for(started.wait(), timeout=5)

    (args, kwargs), *_ = calls
    assert len(calls) == 1
    assert (args[0] if args else kwargs["job"]) == job
    assert (args[1] if len(args) > 1 else kwargs["lock"]) is lock
    assert kwargs["root"] == tmp_path / "analytics"
    assert kwargs["batch_size"] == 7
    assert callable(kwargs["session_factory"])


# ====================================================================================================================
# AC5: the rebuild lock is shared with the annotation job publish
# ====================================================================================================================
def test_ac5_lock_key_and_timeout_constants():
    rebuild = _rebuild()
    assert isinstance(rebuild.ANALYTICS_LOCK_KEY, str) and rebuild.ANALYTICS_LOCK_KEY.strip()
    assert isinstance(rebuild.LOCK_TIMEOUT, (int, float)) and rebuild.LOCK_TIMEOUT > 0


class _PublishLockRedis:
    """Fake ``RedisAsyncClient`` for ``on_annotation_job_complete``: records the lock and the topic finalize calls."""

    order: list[str] = []
    lock_calls: list[tuple[tuple[Any, ...], dict[str, Any]]] = []

    async def __aenter__(self) -> "_PublishLockRedis":
        return self

    async def __aexit__(self, *_exc: object) -> bool:
        return False

    def lock(self, *args: Any, **kwargs: Any) -> Any:
        _PublishLockRedis.lock_calls.append((args, kwargs))
        order = _PublishLockRedis.order

        class _Lock:
            async def acquire(self, *_a: Any, **_kw: Any) -> bool:
                order.append("acquire")
                return True

            async def release(self) -> None:
                order.append("release")

            async def __aenter__(self) -> "_Lock":
                await self.acquire()
                return self

            async def __aexit__(self, *_exc: object) -> bool:
                await self.release()
                return False

        return _Lock()

    async def enqueue(self, queue_name: str, item: Any) -> int:
        return 1

    async def subscribe(self, channel: str) -> Any:
        class _PubSub:
            async def get_message(self, **_kw: Any) -> None:
                return None

            async def unsubscribe(self, *_a: Any) -> None:
                return None

            async def aclose(self) -> None:
                return None

        return _PubSub()


def _patch_publish(monkeypatch: pytest.MonkeyPatch, publish: Callable[..., Any], tmp_path: Path) -> None:
    _PublishLockRedis.order = []
    _PublishLockRedis.lock_calls = []
    monkeypatch.setattr(config, "root_dir", tmp_path)
    monkeypatch.setattr(config, "topic_model_finalize_timeout", 0.0)
    monkeypatch.setattr(annotation_app, "RedisAsyncClient", _PublishLockRedis)
    monkeypatch.setattr(annotation_app.uuid, "uuid4", lambda: SimpleNamespace(hex="fixed-uid-059"))
    monkeypatch.setattr(annotation_app, "create_indexes", AsyncMock())
    monkeypatch.setattr(annotation_app, "publish_job_snapshot", MagicMock(side_effect=publish))
    # Story 078 also takes the lock to write the topics after finalization; these tests cover the job publish only.
    monkeypatch.setattr(annotation_app, "_publish_topics_snapshot", AsyncMock(), raising=False)

    @asynccontextmanager
    async def fake_db_ctx(*_a: Any, **_kw: Any) -> AsyncIterator[AsyncMock]:
        yield AsyncMock()

    monkeypatch.setattr(annotation_app, "async_db_session", fake_db_ctx)
    repo = AsyncMock()
    repo.update.return_value = _job(id=44, type_=JobType.Annotation, status=JobStatus.Completed)
    monkeypatch.setattr(annotation_app, "JobRepository", lambda _s: repo)
    monkeypatch.setattr(annotation_app, "publish_event", AsyncMock(return_value=1))


def _assert_publish_used_the_rebuild_lock() -> None:
    rebuild = _rebuild()
    assert len(_PublishLockRedis.lock_calls) == 1
    args, kwargs = _PublishLockRedis.lock_calls[0]
    name = args[0] if args else kwargs["name"]
    assert name == rebuild.ANALYTICS_LOCK_KEY
    assert kwargs["timeout"] == rebuild.LOCK_TIMEOUT
    assert kwargs.get("blocking_timeout") is None


@pytest.mark.usefixtures("fake_redis")
@pytest.mark.anyio
async def test_ac5_job_publish_holds_the_rebuild_lock(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    _patch_publish(monkeypatch, lambda *_a: _PublishLockRedis.order.append("publish"), tmp_path)

    await annotation_app.on_annotation_job_complete(JobCompleteEvent(job_id=44))

    _assert_publish_used_the_rebuild_lock()
    assert _PublishLockRedis.order == ["acquire", "publish", "release"]
    publish = annotation_app.publish_job_snapshot
    assert isinstance(publish, MagicMock)
    publish.assert_called_once_with(tmp_path / "analytics", 44)


@pytest.mark.usefixtures("fake_redis")
@pytest.mark.anyio
async def test_ac5_job_publish_releases_the_lock_when_publishing_fails(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    def failing_publish(*_a: Any) -> None:
        _PublishLockRedis.order.append("publish")
        raise OSError("disk full")

    _patch_publish(monkeypatch, failing_publish, tmp_path)

    await annotation_app.on_annotation_job_complete(JobCompleteEvent(job_id=44))

    _assert_publish_used_the_rebuild_lock()
    assert _PublishLockRedis.order == ["acquire", "publish", "release"]


# ====================================================================================================================
# AC1 / AC5 / AC7: POST /analytics/rebuild
# ====================================================================================================================
class RouteHarness:
    def __init__(self, monkeypatch: pytest.MonkeyPatch, *, acquired: bool = True) -> None:
        self.job = _job()
        self.lock = _fake_lock(acquired)
        self.redis = MagicMock(name="redis")
        self.redis.lock = MagicMock(return_value=self.lock)
        self.redis.publish_message = AsyncMock(return_value=1)
        self.repo = MagicMock(name="JobRepository")
        self.repo.create = AsyncMock(return_value=self.job)
        self.repo.update = AsyncMock(return_value=self.job)
        self.start_rebuild = MagicMock(name="start_rebuild")
        monkeypatch.setattr(analytics_router_module, "start_rebuild", self.start_rebuild, raising=False)

    def client(self, user: AuthedUser | None = ADMIN) -> TestClient:
        app = FastAPI()

        @app.exception_handler(CodedException)
        async def _coded(request: Request, exc: CodedException):
            return await global_coded_exception_handler(request, exc)

        app.add_exception_handler(RequestValidationError, validation_exception_handler)  # type: ignore[arg-type]
        app.include_router(analytics_router)
        if user is not None:
            app.dependency_overrides[require_auth] = lambda: user
        app.dependency_overrides[get_jobs_repository] = lambda: self.repo
        app.dependency_overrides[get_redis_client] = lambda: self.redis
        return TestClient(app, raise_server_exceptions=False)


@pytest.fixture
def route(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> RouteHarness:
    monkeypatch.setattr(config, "root_dir", tmp_path)
    return RouteHarness(monkeypatch)


def test_ac1_rebuild_returns_202_with_the_new_analytics_update_job(route: RouteHarness):
    response = route.client().post(URL)

    assert response.status_code == 202, response.text
    body = response.json()
    assert body == route.job.model_dump(mode="json")
    assert body["type_"] == "analyticsupdate"


def test_ac1_rebuild_creates_an_analytics_update_job_for_the_caller(route: RouteHarness):
    route.client().post(URL)

    route.repo.create.assert_awaited_once()
    request, user_id = route.repo.create.await_args.args  # pyright: ignore[reportOptionalMemberAccess]
    assert isinstance(request, JobCreateRequest)
    assert request.type_ == JobType.AnalyticsUpdate
    assert request.name == "Analytics rebuild"
    assert user_id == "admin-1"


def test_ac1_rebuild_publishes_a_job_update_event_for_the_new_job(route: RouteHarness):
    route.client().post(URL)

    route.redis.publish_message.assert_awaited_once_with(
        config.events_channel,
        {"type": EventType.JOB_UPDATE.value, "userId": "admin-1", "payload": route.job.model_dump(mode="json")},
    )


def test_ac1_rebuild_starts_the_background_rebuild_once_with_the_job_and_held_lock(route: RouteHarness):
    response = route.client().post(URL)

    assert response.status_code == 202, response.text
    route.start_rebuild.assert_called_once()
    call = route.start_rebuild.call_args
    assert (call.args[0] if call.args else call.kwargs["job"]) == route.job
    assert (call.args[1] if len(call.args) > 1 else call.kwargs["lock"]) is route.lock
    # The background task owns the lock now; the route must not release it.
    route.lock.release.assert_not_awaited()


def test_ac5_rebuild_takes_the_shared_lock_without_blocking(route: RouteHarness):
    rebuild = _rebuild()

    route.client().post(URL)

    route.redis.lock.assert_called_once_with(
        rebuild.ANALYTICS_LOCK_KEY, timeout=rebuild.LOCK_TIMEOUT, blocking_timeout=0
    )
    route.lock.acquire.assert_awaited_once_with(blocking=False)


def test_ac5_lock_is_acquired_before_the_job_is_created(route: RouteHarness):
    order: list[str] = []
    route.lock.acquire.side_effect = lambda *a, **kw: order.append("acquire") or True
    route.repo.create.side_effect = lambda *a, **kw: order.append("create") or route.job

    route.client().post(URL)

    assert order == ["acquire", "create"]


def test_ac5_second_rebuild_while_one_runs_returns_409_error_detail(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    monkeypatch.setattr(config, "root_dir", tmp_path)
    held = RouteHarness(monkeypatch, acquired=False)

    response = held.client().post(URL)

    assert response.status_code == 409, response.text
    body = response.json()
    assert body["code"] == 409
    assert isinstance(body["detail"], str) and body["detail"]
    assert "id" not in body
    held.repo.create.assert_not_awaited()
    held.start_rebuild.assert_not_called()
    held.redis.publish_message.assert_not_awaited()
    held.lock.release.assert_not_awaited()


def test_ac5_lock_is_released_when_creating_the_job_fails(route: RouteHarness):
    route.repo.create.side_effect = RuntimeError("database down")

    response = route.client().post(URL)

    assert response.status_code == 500
    route.lock.release.assert_awaited_once()
    route.start_rebuild.assert_not_called()


@pytest.mark.parametrize(
    "user",
    [
        AuthedUser(user_id="u1", role="user", permissions={}),
        AuthedUser(user_id="u2", role="analyst", permissions={"project": ["create", "share", "update", "delete"]}),
        AuthedUser(
            user_id="u3",
            role="modeller",
            permissions={"job": ["list", "get", "delete", "create"], "metadata": ["edit"], "ontology": ["edit"]},
        ),
        AuthedUser(user_id="u4", role="dataLoader", permissions={"job": ["list", "get", "delete", "create"]}),
        # The role name alone grants nothing: the JWT claim is what is checked.
        AuthedUser(user_id="u5", role="admin", permissions={"job": ["list", "get", "delete", "create"]}),
        AuthedUser(user_id="u6", role="user", permissions={"analytics": ["read"]}),
    ],
    ids=["user", "analyst", "modeller", "dataLoader", "admin-without-claim", "other-analytics-claim"],
)
def test_ac7_user_without_analytics_rebuild_gets_403(route: RouteHarness, user: AuthedUser):
    response = route.client(user).post(URL)

    assert response.status_code == 403, response.text
    assert response.json()["code"] == 403
    route.redis.lock.assert_not_called()
    route.lock.acquire.assert_not_awaited()
    route.repo.create.assert_not_awaited()
    route.start_rebuild.assert_not_called()


def test_ac7_user_with_analytics_rebuild_claim_may_rebuild(route: RouteHarness):
    user = AuthedUser(user_id="admin-1", role="admin", permissions={"analytics": ["rebuild"]})

    response = route.client(user).post(URL)

    assert response.status_code == 202, response.text


def test_ac7_request_without_jwt_gets_401(route: RouteHarness):
    response = route.client(user=None).post(URL)

    assert response.status_code == 401
    assert response.json()["code"] == 401
    route.redis.lock.assert_not_called()
    route.repo.create.assert_not_awaited()
    route.start_rebuild.assert_not_called()


def test_ac7_request_with_invalid_jwt_gets_401(route: RouteHarness):
    response = route.client(user=None).post(URL, headers={"Authorization": "Bearer not-a-jwt"})

    assert response.status_code == 401
    route.repo.create.assert_not_awaited()


def test_ac1_rebuild_route_is_in_the_app_openapi():
    spec = main_app.openapi()
    assert URL in spec["paths"]
    operation = spec["paths"][URL]["post"]
    assert operation["operationId"] == "analyticsRebuild"
    responses = operation["responses"]
    assert "202" in responses
    assert responses["202"]["content"]["application/json"]["schema"]["$ref"].endswith("/Job")
    for code in ("401", "403", "409"):
        assert code in responses, f"missing {code} response"
        assert responses[code]["content"]["application/json"]["schema"]["$ref"].endswith("/ErrorDetail")


# ====================================================================================================================
# AC2 / AC3: the Postgres export (keyset batches and the annotation query) against a fake AsyncSession
# ====================================================================================================================
def _sql(stmt: Any) -> str:
    return " ".join(str(stmt.compile(dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True})).split())


class _Scalars:
    def __init__(self, values: list[Any]) -> None:
        self._values = values

    def all(self) -> list[Any]:
        return list(self._values)

    def __iter__(self):
        return iter(self._values)

    def first(self) -> Any:
        return self._values[0] if self._values else None

    def one(self) -> Any:
        return self._values[0]


class _Row(tuple):
    _mapping: dict[str, Any]

    def __new__(cls, mapping: dict[str, Any]) -> "_Row":
        row = super().__new__(cls, tuple(mapping.values()))
        row._mapping = dict(mapping)
        return row

    def _asdict(self) -> dict[str, Any]:
        return dict(self._mapping)


class _Result:
    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self._rows = rows

    def scalars(self) -> _Scalars:
        return _Scalars([next(iter(r.values())) for r in self._rows])

    def mappings(self) -> _Scalars:
        return _Scalars([dict(r) for r in self._rows])

    def all(self) -> list[_Row]:
        return [_Row(r) for r in self._rows]

    def fetchall(self) -> list[_Row]:
        return self.all()

    def __iter__(self):
        return iter(self.all())

    def scalar(self) -> Any:
        return next(iter(self._rows[0].values())) if self._rows else None

    def scalar_one(self) -> Any:
        return self.scalar()


class KeysetSession:
    """Fake ``AsyncSession`` answering ``SELECT documents.id ... WHERE documents.id > :last ORDER BY id LIMIT n``."""

    def __init__(self, document_ids: list[str], annotation_rows: list[Row] | None = None) -> None:
        self.document_ids = sorted(document_ids)
        self.annotation_rows = annotation_rows or []
        self.statements: list[str] = []
        self.closed = False

    def _answer(self, stmt: Any) -> list[dict[str, Any]]:
        assert not self.closed, "statement run on a closed session"
        sql = _sql(stmt)
        self.statements.append(sql)
        if "FROM text_annotations" in sql:
            # Answer like Postgres: only the rows of the documents bound in the statement's IN clause.
            in_clause = re.search(r"\.document_id IN \(((?:'(?:[^']|'')*'(?:, )?)*)\)", sql)
            if in_clause is None:
                return [dict(r) for r in self.annotation_rows]
            wanted = {v.replace("''", "'") for v in re.findall(r"'((?:[^']|'')*)'", in_clause.group(1))}
            return [dict(r) for r in self.annotation_rows if r["document_id"] in wanted]
        if "count(" in sql.lower():
            return [{"count": len(self.document_ids)}]
        after = re.search(r"documents\.id > '([^']*)'", sql)
        limit = re.search(r"LIMIT (\d+)", sql)
        assert limit is not None, f"keyset query without LIMIT: {sql}"
        ids = [i for i in self.document_ids if after is None or i > after.group(1)]
        return [{"id": i} for i in ids[: int(limit.group(1))]]

    async def execute(self, stmt: Any, *_a: Any, **_kw: Any) -> _Result:
        return _Result(self._answer(stmt))

    async def scalars(self, stmt: Any, *_a: Any, **_kw: Any) -> _Scalars:
        return _Result(self._answer(stmt)).scalars()

    async def scalar(self, stmt: Any, *_a: Any, **_kw: Any) -> Any:
        return _Result(self._answer(stmt)).scalar()

    async def stream(self, stmt: Any, *_a: Any, **_kw: Any) -> Any:
        raise AssertionError("use keyset pagination, not a server-side cursor")


async def _collect(batches: AsyncIterator[list[str]]) -> list[list[str]]:
    return [batch async for batch in batches]


@pytest.mark.parametrize(
    ("ids", "batch_size", "expected"),
    [
        (["a", "b", "c", "d", "e"], 2, [["a", "b"], ["c", "d"], ["e"]]),
        (["a", "b", "c", "d"], 2, [["a", "b"], ["c", "d"]]),
        (["d", "a", "c", "b"], 3, [["a", "b", "c"], ["d"]]),
        (["a", "b"], 500, [["a", "b"]]),
        (["a", "b", "c"], 1, [["a"], ["b"], ["c"]]),
        ([], 2, []),
    ],
)
@pytest.mark.anyio
async def test_ac2_document_id_batches_pages_by_keyset(ids: list[str], batch_size: int, expected: list[list[str]]):
    session = KeysetSession(ids)

    batches = await _collect(_export().document_id_batches(session, batch_size))

    assert batches == expected


@pytest.mark.anyio
async def test_ac2_document_id_batches_uses_keyset_where_order_by_and_limit():
    session = KeysetSession(["a", "b", "c", "d", "e"])

    await _collect(_export().document_id_batches(session, 2))

    first, *rest = session.statements
    assert "FROM documents" in first
    assert "documents.id >" not in first
    assert re.search(r"ORDER BY documents\.id( ASC)? LIMIT 2\b", first), first
    assert "OFFSET" not in " ".join(session.statements)
    assert re.search(r"WHERE documents\.id > 'b'", rest[0]), rest[0]
    assert re.search(r"WHERE documents\.id > 'd'", rest[1]), rest[1]
    for sql in rest:
        assert re.search(r"ORDER BY documents\.id( ASC)? LIMIT 2\b", sql), sql


def _coref_join(sql: str) -> tuple[str, str]:
    """Return ``(coref_alias, annotation_alias)`` from the self LEFT OUTER JOIN on the coref target."""
    join = r"LEFT OUTER JOIN text_annotations AS (?P<coref>\w+) ON "
    target = r"\(?(?P<base>\w+)\.metadata ->> 'coref'\)?"
    patterns = [join + r"(?P=coref)\.id = " + target, join + target + r" = (?P=coref)\.id"]
    for pattern in patterns:
        match = re.search(pattern, sql)
        if match:
            return match.group("coref"), match.group("base")
    raise AssertionError(f"no LEFT OUTER JOIN on the coref target in: {sql}")


def test_ac3_annotation_rows_query_selects_the_snapshot_columns_in_order():
    stmt = _export().annotation_rows_query(["d1", "d2"])

    assert list(stmt.selected_columns.keys()) == ANNOTATION_SCHEMA.names
    for name, column in stmt.selected_columns.items():
        assert isinstance(column.type, String), f"{name} is not selected as text"


def test_ac3_annotation_rows_query_resolves_coref_with_a_left_outer_self_join():
    sql = _sql(_export().annotation_rows_query(["d1", "d2"]))

    coref, base = _coref_join(sql)
    assert coref != base
    assert re.search(rf"coalesce\({coref}\.content, {base}\.content\) AS content", sql), sql
    assert re.search(rf"coalesce\({coref}\.normalized, {base}\.normalized\) AS normalized", sql), sql
    assert re.search(rf"{base}\.id AS annotation_id", sql), sql
    assert re.search(rf"{base}\.document_id AS document_id", sql), sql
    assert re.search(rf"{base}\.type AS type", sql), sql
    assert re.search(rf"{base}\.metadata\b.* AS metadata_json", sql), sql


def test_ac3_annotation_rows_query_filters_to_the_batch_documents():
    sql = _sql(_export().annotation_rows_query(["d1", "d'2"]))

    _coref, base = _coref_join(sql)
    assert re.search(rf"WHERE {base}\.document_id IN \('d1', 'd''2'\)", sql), sql
    assert "OFFSET" not in sql and "LIMIT" not in sql


@pytest.mark.anyio
async def test_ac3_annotation_rows_returns_dicts_keyed_by_the_snapshot_columns():
    rows = [
        _row("a1", "d1", "entity", "PERSON", "m1", content="Alice", metadata_json='{"coref": "a0"}'),
        _row("a2", "d1", "token", "the", None, metadata_json=None),
    ]
    session = KeysetSession([], annotation_rows=rows)

    result = await _export().annotation_rows(session, ["d1"])

    assert result == rows
    assert all(list(r.keys()) == ANNOTATION_SCHEMA.names for r in result)
    assert len(session.statements) == 1
    _coref_join(session.statements[0])
    assert "IN ('d1')" in session.statements[0]


class KeysetSessionFactory:
    """Fake session factory over ``KeysetSession``s that fails if two sessions are ever open at once."""

    def __init__(self, document_ids: list[str], annotation_rows: list[Row]) -> None:
        self.document_ids = document_ids
        self.annotation_rows = annotation_rows
        self.sessions: list[KeysetSession] = []
        self.open = 0
        self.max_open = 0

    def __call__(self) -> AbstractAsyncContextManager[KeysetSession]:
        return self._session()

    @asynccontextmanager
    async def _session(self) -> AsyncIterator[KeysetSession]:
        session = KeysetSession(self.document_ids, annotation_rows=self.annotation_rows)
        self.sessions.append(session)
        self.open += 1
        self.max_open = max(self.max_open, self.open)
        assert self.open == 1, "a second session was opened while another was still open"
        try:
            yield session
        finally:
            self.open -= 1
            session.closed = True


@pytest.mark.anyio
async def test_ac2_d1_postgres_annotation_source_opens_a_short_lived_session_per_query():
    rebuild = _rebuild()
    rows = [*_doc_rows("d1", [("entity", "PERSON", "m1", 2)]), *_doc_rows("d3", [("token", "a", "t", 1)])]
    factory = KeysetSessionFactory(["d1", "d2", "d3"], rows)
    source = rebuild.PostgresAnnotationSource(factory)

    assert await source.document_count() == 3
    batches: list[list[str]] = []
    async for batch in source.document_id_batches(2):
        batches.append(batch)
        # The id query's session must already be closed here, or this opens a second session at once.
        assert await source.annotation_rows(batch) == [r for r in rows if r["document_id"] in batch]

    assert batches == [["d1", "d2"], ["d3"]]
    assert factory.max_open == 1
    assert factory.open == 0
    assert all(len(session.statements) == 1 for session in factory.sessions), "one statement per session"
    statements = [session.statements[0] for session in factory.sessions]
    assert sum("count(" in sql.lower() for sql in statements) == 1
    assert sum("FROM text_annotations" in sql for sql in statements) == 2
    assert sum("FROM documents" in sql and "count(" not in sql.lower() for sql in statements) >= 2


@pytest.mark.anyio
async def test_ac2_d1_postgres_annotation_source_closes_the_session_when_iteration_stops_early():
    rebuild = _rebuild()
    factory = KeysetSessionFactory(["d1", "d2", "d3", "d4"], [])
    source = rebuild.PostgresAnnotationSource(factory)

    batches = source.document_id_batches(2)
    assert await anext(batches) == ["d1", "d2"]
    await batches.aclose()  # type: ignore[attr-defined]

    assert factory.open == 0


# ====================================================================================================================
# Review triage (Phase 5): job updates after the switch, fresh session for Failed, late-staged documents, the route
# ====================================================================================================================
def _db_error() -> Exception:
    return OperationalError("UPDATE jobs", {}, Exception("connection reset"))


def _statuses(harness: JobHarness) -> list[JobStatus | None]:
    return [request.status for request, _session in harness.attempts]


@pytest.mark.parametrize("failing", ["update", "publish"])
@pytest.mark.anyio
async def test_mf1_failure_after_the_switch_never_marks_the_job_failed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, failing: str
):
    root = _generation_root(tmp_path, ["gen-0001"], "gen-0001")
    source = FakeSource(POSTGRES_ROWS)
    rebuild, harness, session_factory = _install_run_rebuild_fakes(monkeypatch, source, _job())
    if failing == "update":
        harness.fail_update = lambda r, _s: _db_error() if r.status == JobStatus.Completed else None
    else:
        harness.fail_publish = lambda p: SourceFailure("redis down") if p.get("status") == "completed" else None
    lock = _fake_lock()

    # Must not raise: the rebuild itself succeeded.
    await rebuild.run_rebuild(_job(), lock, root=root, batch_size=2, session_factory=session_factory)

    assert JobStatus.Completed in _statuses(harness)
    assert JobStatus.Failed not in _statuses(harness)
    assert generations.read_current(root) == "gen-0002"
    assert (root / "gen-0002" / "annotations").is_dir()
    lock.release.assert_awaited_once()


def _fail_first(predicate: Callable[[JobUpdateRequest], bool]) -> Callable[[JobUpdateRequest, Any], Exception | None]:
    failed: list[bool] = []

    def fail(request: JobUpdateRequest, _session: Any) -> Exception | None:
        if not failed and predicate(request):
            failed.append(True)
            return _db_error()
        return None

    return fail


@pytest.mark.parametrize(
    "predicate",
    [lambda r: r.status == JobStatus.Running, lambda r: r.completed > 0],
    ids=["running-update", "progress-update"],
)
@pytest.mark.anyio
async def test_mf2_failed_status_is_written_through_a_fresh_session(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, predicate: Callable[[JobUpdateRequest], bool]
):
    root = _generation_root(tmp_path, ["gen-0001"], "gen-0001")
    source = FakeSource(POSTGRES_ROWS)
    rebuild, harness, session_factory = _install_run_rebuild_fakes(monkeypatch, source, _job())
    harness.fail_update = _fail_first(predicate)
    lock = _fake_lock()

    with contextlib.suppress(Exception):
        await rebuild.run_rebuild(_job(), lock, root=root, batch_size=2, session_factory=session_factory)

    failing_session = next(s for r, s in harness.attempts if predicate(r))
    failed_writes = [(r, s) for r, s in harness.attempts if r.status == JobStatus.Failed]
    assert len(failed_writes) == 1, harness.attempts
    _request, failed_session = failed_writes[0]
    assert failed_session is not failing_session
    assert failed_session in session_factory.sessions
    events = source.events
    failure_at = next(i for i, e in enumerate(events) if e.startswith("update-failed:"))
    assert events.index(f"open:{failed_session.name}") > failure_at, "the Failed write must use a newly opened session"
    assert harness.job.status == JobStatus.Failed
    assert generations.read_current(root) == "gen-0001"
    assert not (root / "gen-0002").exists()
    lock.release.assert_awaited_once()
    assert session_factory.open == set()


class _RecordingParquet:
    """Stand-in for ``rebuild.pq`` that records every file read through it."""

    def __init__(self) -> None:
        self.reads: list[Path] = []

    def __getattr__(self, name: str) -> Any:
        return getattr(pq, name)

    def _record(self, source: Any) -> None:
        if isinstance(source, (str, Path)):
            self.reads.append(Path(source))

    def read_table(self, source: Any, *args: Any, **kwargs: Any) -> pa.Table:
        self._record(source)
        return pq.read_table(source, *args, **kwargs)

    def ParquetFile(self, source: Any, *args: Any, **kwargs: Any) -> pq.ParquetFile:  # noqa: N802
        self._record(source)
        return pq.ParquetFile(source, *args, **kwargs)

    def read_schema(self, source: Any, *args: Any, **kwargs: Any) -> pa.Schema:
        self._record(source)
        return pq.read_schema(source, *args, **kwargs)

    def read_metadata(self, source: Any, *args: Any, **kwargs: Any) -> Any:
        self._record(source)
        return pq.read_metadata(source, *args, **kwargs)


def _has_document(path: Path, document_id: str) -> bool:
    return document_id in pq.read_table(path).column("document_id").to_pylist()


def _file_state(directory: Path) -> dict[Path, tuple[int, int, bytes]]:
    return {p: (p.stat().st_ino, p.stat().st_mtime_ns, p.read_bytes()) for p in _parquet_files(directory)}


# Documents in id order: b1 b2 b3 s1 x1 x2. Batches of 2: [b1 b2] [b3 s1] [x1 x2]. s1 shares its file with b3.
LATE_ROWS = [*POSTGRES_ROWS, *STAGED_DOC]


async def _rebuild_with_late_staging(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> tuple[str, dict[Path, tuple[int, int, bytes]], set[Path], _RecordingParquet]:
    rebuild = _rebuild()
    recorder = _RecordingParquet()
    monkeypatch.setattr(rebuild, "pq", recorder)
    before_late: dict[Path, tuple[int, int, bytes]] = {}
    s1_files: set[Path] = set()
    batches_done: list[int] = []

    async def on_progress(_n: int) -> None:
        batches_done.append(_n)
        if len(batches_done) == 2:
            before_late.update(_file_state(root / "gen-0002" / "annotations"))
            s1_files.update(p for p in before_late if _has_document(p, "s1"))

    def stage_late(batch: int) -> None:
        if batch == 3:  # s1's batch (2) is already written; its job stages it now.
            _stage(root, 9, STAGED_DOC)

    name = await rebuild.rebuild_generation(
        root, FakeSource(LATE_ROWS, before_rows=stage_late), 2, on_progress=on_progress
    )
    return name, before_late, s1_files, recorder


@pytest.mark.anyio
async def test_mf3_late_staged_document_sharing_a_file_keeps_its_neighbours(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    root = _generation_root(tmp_path, ["gen-0001"], "gen-0001", rows=AFTER_050)

    name, _before, _s1_files, _recorder = await _rebuild_with_late_staging(root, monkeypatch)

    annotations = root / name / "annotations"
    written = _rows_in(annotations)
    assert sorted(map(_row_key, written)) == sorted(map(_row_key, POSTGRES_ROWS))
    for path in _parquet_files(annotations):
        assert "s1" not in pq.read_table(path).column("document_id").to_pylist(), path
    assert any(r["document_id"] == "b3" for r in written)
    assert await _counts(root, ["type", "value", "mapping"]) == _expected_counts(
        POSTGRES_ROWS, ["type", "value", "mapping"]
    )

    snapshots.publish_job_snapshot(root, 9)

    assert await _counts(root, ["type", "value", "mapping"]) == _expected_counts(
        LATE_ROWS, ["type", "value", "mapping"]
    )


@pytest.mark.anyio
async def test_mf3_files_without_late_staged_documents_are_not_reread_or_rewritten(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    root = _generation_root(tmp_path, ["gen-0001"], "gen-0001", rows=AFTER_050)

    name, before_late, s1_files, recorder = await _rebuild_with_late_staging(root, monkeypatch)

    # Story 076: s1's batch wrote one annotation file, one documents/ file and one sentences/ file.
    assert sorted(p.parent.name for p in s1_files) == sorted(["rebuild", "documents", "sentences"])
    untouched = set(before_late) - s1_files
    assert untouched, "expected a batch file without s1"
    after = _file_state(root / name / "annotations")
    for path in untouched:
        assert path in after, f"{path.name} was removed"
        assert after[path] == before_late[path], f"{path.name} was rewritten"
    generation = root / name
    reread = {p for p in recorder.reads if generation in p.parents} - s1_files
    assert reread == set(), f"files without late-staged documents were read again: {sorted(reread)}"


def test_mf4_lock_is_released_when_starting_the_background_rebuild_fails(route: RouteHarness):
    route.start_rebuild.side_effect = RuntimeError("no running loop")

    response = route.client().post(URL)

    assert response.status_code == 500
    route.lock.release.assert_awaited_once()


def test_d3_failed_job_event_still_starts_the_rebuild_and_keeps_the_lock(
    route: RouteHarness, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
):
    monkeypatch.setattr(analytics_router_module, "publish_event", AsyncMock(side_effect=RuntimeError("redis down")))

    with caplog.at_level(logging.WARNING):
        response = route.client().post(URL)

    assert response.status_code == 202, response.text
    assert response.json() == route.job.model_dump(mode="json")
    route.start_rebuild.assert_called_once()
    call = route.start_rebuild.call_args
    assert (call.args[0] if call.args else call.kwargs["job"]) == route.job
    assert (call.args[1] if len(call.args) > 1 else call.kwargs["lock"]) is route.lock
    route.lock.release.assert_not_awaited()
    assert [r for r in caplog.records if r.levelno >= logging.WARNING and r.name.startswith("lang3s.services")]


class LockNotOwnedError(Exception):
    """Stand-in for ``redis.exceptions.LockNotOwnedError`` (redis is not a dependency of the services package)."""


@pytest.mark.anyio
async def test_t2_losing_the_lock_mid_rebuild_fails_the_job_and_cleans_up(tmp_path: Path, monkeypatch):
    root = _generation_root(tmp_path, ["gen-0001", "gen-0002", "gen-0003"], "gen-0003")
    before = _snapshot_tree(root)
    source = FakeSource(POSTGRES_ROWS)
    rebuild, harness, session_factory = _install_run_rebuild_fakes(monkeypatch, source, _job())
    lock = _fake_lock()
    lock.extend.side_effect = LockNotOwnedError("Cannot extend a lock that's no longer owned")
    lock.reacquire.side_effect = LockNotOwnedError("Cannot reacquire a lock that's no longer owned")

    with contextlib.suppress(Exception):
        await rebuild.run_rebuild(_job(), lock, root=root, batch_size=2, session_factory=session_factory)

    assert not (root / "gen-0004").exists()
    assert generations.read_current(root) == "gen-0003"
    assert _snapshot_tree(root) == before
    assert harness.job.status == JobStatus.Failed
    assert JobStatus.Completed not in _statuses(harness)
    lock.release.assert_awaited()


def _tree(root: Path) -> dict[str, bytes | None]:
    return {str(p.relative_to(root)): (p.read_bytes() if p.is_file() else None) for p in sorted(root.rglob("*"))}


@pytest.mark.parametrize("current", ["../x", "garbage", "gen-0007"], ids=["outside", "invalid", "missing-dir"])
@pytest.mark.anyio
async def test_t5_invalid_current_raises_and_changes_nothing(tmp_path: Path, current: str):
    root = _generation_root(tmp_path, ["gen-0001", "gen-0002"], "gen-0002")
    (root / "CURRENT").write_text(f"{current}\n")
    _stage(root, 7, STAGED_DOC)
    before = _tree(root)

    with pytest.raises(ValueError):
        await _rebuild_generation(root, FakeSource(POSTGRES_ROWS))

    assert _tree(root) == before
    assert _generation_dirs(root) == ["gen-0001", "gen-0002"]


@pytest.mark.parametrize("current", ["../x", "gen-0007"], ids=["outside", "missing-dir"])
@pytest.mark.anyio
async def test_t5_invalid_current_fails_the_rebuild_job(tmp_path: Path, monkeypatch, current: str):
    root = _generation_root(tmp_path, ["gen-0001", "gen-0002"], "gen-0002")
    (root / "CURRENT").write_text(f"{current}\n")
    before = _tree(root)
    source = FakeSource(POSTGRES_ROWS)
    rebuild, harness, session_factory = _install_run_rebuild_fakes(monkeypatch, source, _job())
    lock = _fake_lock()

    with contextlib.suppress(Exception):
        await rebuild.run_rebuild(_job(), lock, root=root, batch_size=2, session_factory=session_factory)

    assert harness.job.status == JobStatus.Failed
    assert JobStatus.Completed not in _statuses(harness)
    assert _tree(root) == before
    lock.release.assert_awaited_once()


@pytest.mark.anyio
async def test_d4_failed_cleanup_is_logged_and_the_original_error_propagates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
):
    rebuild = _rebuild()
    root = _generation_root(tmp_path, ["gen-0001"], "gen-0001")
    calls: list[Path] = []

    def failing_rmtree(path: Any, *_args: Any, onexc: Any = None, onerror: Any = None, **_kwargs: Any) -> None:
        calls.append(Path(path))
        error = OSError(16, "Device or resource busy", str(path))
        if onexc is not None:
            onexc(os.rmdir, str(path), error)
            return
        if onerror is not None:
            onerror(os.rmdir, str(path), (OSError, error, None))
            return
        raise error

    monkeypatch.setattr(rebuild.shutil, "rmtree", failing_rmtree)

    with caplog.at_level(logging.ERROR), pytest.raises(SourceFailure, match="batch 2"):
        await _rebuild_generation(root, FakeSource(POSTGRES_ROWS, fail_on_batch=2))

    assert root / "gen-0002" in calls
    errors = [r for r in caplog.records if r.levelno >= logging.ERROR and r.name.startswith("lang3s.services")]
    assert errors, "the failed clean-up must be logged"
    assert generations.read_current(root) == "gen-0001"
