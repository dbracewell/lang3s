"""Story 076-analytics-snapshot-documents-sentences: analytics snapshots include document and sentence metadata.

Interface under test (human-approved design), package ``lang3s.services.domain.analytics``:

- ``snapshots.DOCUMENT_SCHEMA`` (``document_id``, ``metadata_json``) and ``snapshots.SENTENCE_SCHEMA``
  (``document_id``, ``sentence_id``, ``metadata_json``), every column ``pa.string()``, ``metadata_json`` being
  ``json.dumps`` of the metadata dict as in ``ANNOTATION_SCHEMA``.
- ``snapshots.write_batch_snapshot(root, job_id, docs)`` keeps writing the annotation file to
  ``_staging/job_id=N/<uuid>.parquet`` and also writes ``_staging/job_id=N/documents/<uuid>.parquet`` (one row per
  document, from ``Document.metadata_json``) and ``_staging/job_id=N/sentences/<uuid>.parquet`` (one row per sentence
  annotation of ``doc.text.sentences``; ``sentence_id`` is the sentence annotation's id and the metadata is that
  annotation's ``metadata_json``). A document with no sentences yields a document row and no sentence rows.
- ``snapshots.publish_job_snapshot`` keeps its single ``os.rename`` of the staging dir to ``<gen>/annotations/job-N/``,
  so documents and sentences land in ``job-N/documents/`` and ``job-N/sentences/`` together with the annotations. It
  publishes when any staged Parquet file exists (nested ones included); with no staged files it returns ``None``.
- ``export.document_rows(session, document_ids)`` (from ``DocumentModel.metadata_json``, keys
  ``DOCUMENT_SCHEMA.names``) and ``export.sentence_rows(session, document_ids)`` (``text_annotations`` rows of type
  ``sentence``, ``sentence_id`` = annotation id, keys ``SENTENCE_SCHEMA.names``). ``AnnotationSource`` and
  ``PostgresAnnotationSource`` gain ``document_rows(document_ids)`` and ``sentence_rows(document_ids)``.
- ``rebuild.rebuild_generation`` writes, per batch, ``<gen>/annotations/rebuild/documents/<uuid>.parquet`` and
  ``.../sentences/<uuid>.parquet`` next to the annotation files, leaving out documents staged by running jobs (staged
  before or during the rebuild), before ``CURRENT`` is switched.
- ``sources.documents(con, root)`` and ``sources.sentences(con, root)`` read ``<current annotations dir>/*/documents/
  *.parquet`` (resp. ``sentences``) or return ``None`` when there are no files or ``CURRENT`` is invalid.
  ``sources.annotations`` is unchanged.

Postgres is replaced by an in-memory fake source or a fake ``AsyncSession``. Every data directory is a ``tmp_path``.
No models, GPU, network or database are used.
"""

import importlib
import json
import os
import re
import shutil
import uuid
from collections.abc import AsyncIterator, Iterator
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from pathlib import Path
from types import ModuleType
from typing import Any

import ibis
import pyarrow as pa
import pyarrow.parquet as pq
import pytest
from sqlalchemy.dialects import postgresql
from sqlalchemy.types import String, Text

from lang3s.nlp.schema import Document
from lang3s.services.domain.analytics import generations, schemas, snapshots, sources
from lang3s.services.domain.analytics.repository import AnalyticsRepository
from lang3s.services.domain.analytics.snapshots import ANNOTATION_SCHEMA

EXPORT_MODULE = "lang3s.services.domain.analytics.export"
REBUILD_MODULE = "lang3s.services.domain.analytics.rebuild"

DOCUMENT_COLUMNS = ["document_id", "metadata_json"]
SENTENCE_COLUMNS = ["document_id", "sentence_id", "metadata_json"]

Row = dict[str, str | None]


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture
def con() -> Iterator[Any]:
    backend = ibis.duckdb.connect()
    yield backend
    backend.disconnect()


def _export() -> ModuleType:
    return importlib.import_module(EXPORT_MODULE)


def _rebuild() -> ModuleType:
    return importlib.import_module(REBUILD_MODULE)


# --------------------------------------------------------------------------------------------------------------------
# Documents built by hand
# --------------------------------------------------------------------------------------------------------------------
def _doc(doc_id: str, metadata: dict[str, Any] | None = None) -> Document:
    """A two-sentence document with tokens and entities; each sentence annotation carries its own metadata."""
    doc = Document.create_text_document(
        document_id=doc_id,
        document_title=doc_id,
        document_metadata=metadata if metadata is not None else {"source": f"feed-{doc_id}", "year": 2024},
        text_content="Alice met Bob. She smiled.",
    )
    text = doc.text
    text.add_annotation(
        start=0,
        end=4,
        type_="sentence",
        value="sentence",
        content="Alice met Bob.",
        source="t",
        sentence_index=0,
        metadata_json={"speaker": "narrator", "index": 0},
    )
    text.add_annotation(
        start=4,
        end=7,
        type_="sentence",
        value="sentence",
        content="She smiled.",
        source="t",
        sentence_index=1,
        metadata_json={"speaker": "alice", "index": 1},
    )
    for i, (tok, sent) in enumerate(
        [("Alice", 0), ("met", 0), ("Bob", 0), (".", 0), ("She", 1), ("smiled", 1), (".", 1)]
    ):
        text.add_annotation(start=i, end=i + 1, type_="token", value=tok, content=tok, source="t", sentence_index=sent)
    text.add_annotation(start=0, end=1, type_="entity", value="PERSON", content="Alice", source="t", sentence_index=0)
    text.add_annotation(start=2, end=3, type_="entity", value="PERSON", content="Bob", source="t", sentence_index=0)
    text.add_annotation(start=4, end=5, type_="entity", value="PERSON", content="She", source="t", sentence_index=1)
    return doc


def _empty_doc(doc_id: str, metadata: dict[str, Any] | None = None) -> Document:
    """A document with no annotations at all, so no sentences."""
    return Document.create_text_document(
        document_id=doc_id,
        document_title=doc_id,
        document_metadata=metadata if metadata is not None else {"lang": "fr"},
        text_content="",
    )


def _staging(root: Path, job_id: int) -> Path:
    return root / "_staging" / f"job_id={job_id}"


def _published(root: Path, job_id: int, gen: str = "gen-0001") -> Path:
    return root / gen / "annotations" / f"job-{job_id}"


def _files(directory: Path) -> list[Path]:
    return sorted(p for p in directory.glob("*.parquet") if not p.name.startswith(".")) if directory.is_dir() else []


def _rows(directory: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for path in _files(directory):
        rows.extend(pq.read_table(path).to_pylist())
    return rows


def _expected_document_rows(docs: list[Document]) -> list[dict[str, Any]]:
    return [{"document_id": d.id, "metadata_json": json.dumps(d.metadata_json)} for d in docs]


def _expected_sentence_rows(docs: list[Document]) -> list[dict[str, Any]]:
    return [
        {"document_id": d.id, "sentence_id": s.id, "metadata_json": json.dumps(s.metadata_json)}
        for d in docs
        for s in d.text.sentences
    ]


def _by(key: str, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return sorted(rows, key=lambda r: (r["document_id"], r.get(key) or ""))


def _table_rows(table: Any) -> list[dict[str, Any]]:
    return table.to_pyarrow().to_pylist()


# ====================================================================================================================
# AC1: DOCUMENT_SCHEMA and SENTENCE_SCHEMA
# ====================================================================================================================
def test_ac1_document_schema_has_document_id_and_metadata_json_strings():
    schema = snapshots.DOCUMENT_SCHEMA

    assert isinstance(schema, pa.Schema)
    assert schema.names == DOCUMENT_COLUMNS
    for field in schema:
        assert field.type == pa.string(), field.name


def test_ac1_sentence_schema_has_document_id_sentence_id_and_metadata_json_strings():
    schema = snapshots.SENTENCE_SCHEMA

    assert isinstance(schema, pa.Schema)
    assert schema.names == SENTENCE_COLUMNS
    for field in schema:
        assert field.type == pa.string(), field.name


def test_ac1_metadata_json_column_matches_the_annotation_schema_type():
    assert snapshots.DOCUMENT_SCHEMA.field("metadata_json").type == ANNOTATION_SCHEMA.field("metadata_json").type
    assert snapshots.SENTENCE_SCHEMA.field("metadata_json").type == ANNOTATION_SCHEMA.field("metadata_json").type


# ====================================================================================================================
# AC2: each annotation batch also stages one document row per document and one sentence row per sentence
# ====================================================================================================================
def test_ac2_batch_writes_one_uuid_named_documents_file_and_sentences_file_in_staging(tmp_path: Path):
    path = snapshots.write_batch_snapshot(tmp_path, 42, [_doc("d1"), _doc("d2")])

    assert path is not None
    assert Path(path).parent == _staging(tmp_path, 42)
    for sub, schema in (("documents", snapshots.DOCUMENT_SCHEMA), ("sentences", snapshots.SENTENCE_SCHEMA)):
        (file,) = _files(_staging(tmp_path, 42) / sub)
        uuid.UUID(file.stem)  # raises ValueError if the name is not a UUID
        assert [(f.name, f.type) for f in pq.read_schema(file)] == [(f.name, f.type) for f in schema], sub
    assert not (tmp_path / "gen-0001").exists()
    assert not list((tmp_path / "_staging").glob("*/*/.*"))


def test_ac2_batch_writes_one_document_row_per_document_with_its_metadata_as_json(tmp_path: Path):
    docs = [_doc("d1"), _doc("d2", {"source": "wire", "tags": ["a", "b"], "nested": {"k": 1}, "title": "Café"})]

    snapshots.write_batch_snapshot(tmp_path, 42, docs)

    rows = _rows(_staging(tmp_path, 42) / "documents")
    assert _by("document_id", rows) == _by("document_id", _expected_document_rows(docs))
    by_id = {r["document_id"]: json.loads(r["metadata_json"]) for r in rows}
    assert by_id["d2"] == {"source": "wire", "tags": ["a", "b"], "nested": {"k": 1}, "title": "Café"}


def test_ac2_document_without_metadata_stores_an_empty_json_object(tmp_path: Path):
    snapshots.write_batch_snapshot(tmp_path, 42, [_doc("d1", {})])

    (row,) = _rows(_staging(tmp_path, 42) / "documents")
    assert row["document_id"] == "d1"
    assert json.loads(row["metadata_json"]) == {}


def test_ac2_batch_writes_one_sentence_row_per_sentence_annotation(tmp_path: Path):
    docs = [_doc("d1"), _doc("d2")]

    snapshots.write_batch_snapshot(tmp_path, 42, docs)

    rows = _rows(_staging(tmp_path, 42) / "sentences")
    assert len(rows) == 4
    assert _by("sentence_id", rows) == _by("sentence_id", _expected_sentence_rows(docs))


def test_ac2_sentence_metadata_is_the_sentence_annotations_metadata(tmp_path: Path):
    doc = _doc("d1")
    first, second = doc.text.sentences

    snapshots.write_batch_snapshot(tmp_path, 42, [doc])

    rows = {r["sentence_id"]: r for r in _rows(_staging(tmp_path, 42) / "sentences")}
    assert json.loads(rows[first.id]["metadata_json"]) == {"speaker": "narrator", "index": 0}
    assert json.loads(rows[second.id]["metadata_json"]) == {"speaker": "alice", "index": 1}
    assert {r["document_id"] for r in rows.values()} == {"d1"}


def test_ac2_sentence_id_matches_the_sentence_id_of_the_annotations_in_that_sentence(tmp_path: Path):
    doc = _doc("d1")
    she = next(a for a in doc.text.annotations if a.type_ == "entity" and a.content == "She")

    annotation_file = snapshots.write_batch_snapshot(tmp_path, 42, [doc])

    assert annotation_file is not None
    annotations = pq.read_table(annotation_file).to_pylist()
    sentence_ids = {r["sentence_id"] for r in _rows(_staging(tmp_path, 42) / "sentences")}
    assert {(r["document_id"], r["sentence_id"]) for r in annotations} == {("d1", s) for s in sentence_ids}
    she_row = next(r for r in annotations if r["annotation_id"] == she.id)
    assert she_row["sentence_id"] == doc.text.sentences[1].id
    assert she_row["sentence_id"] in sentence_ids


def test_ac2_document_with_no_sentences_gets_a_document_row_and_no_sentence_rows(tmp_path: Path):
    docs = [_doc("d1"), _empty_doc("e1", {"lang": "fr"})]

    snapshots.write_batch_snapshot(tmp_path, 42, docs)

    documents = {r["document_id"]: r for r in _rows(_staging(tmp_path, 42) / "documents")}
    assert sorted(documents) == ["d1", "e1"]
    assert json.loads(documents["e1"]["metadata_json"]) == {"lang": "fr"}
    sentences = _rows(_staging(tmp_path, 42) / "sentences")
    assert [r for r in sentences if r["document_id"] == "e1"] == []
    assert len(sentences) == 2


def test_ac2_batch_of_only_documents_without_sentences_still_stages_their_document_rows(tmp_path: Path):
    snapshots.write_batch_snapshot(tmp_path, 42, [_empty_doc("e1"), _empty_doc("e2", {"lang": "de"})])

    documents = _rows(_staging(tmp_path, 42) / "documents")
    assert _by("document_id", documents) == _by(
        "document_id",
        [
            {"document_id": "e1", "metadata_json": json.dumps({"lang": "fr"})},
            {"document_id": "e2", "metadata_json": json.dumps({"lang": "de"})},
        ],
    )
    assert _rows(_staging(tmp_path, 42) / "sentences") == []
    assert _files(_staging(tmp_path, 42)) == []


def test_ac2_two_batches_write_distinct_documents_and_sentences_files(tmp_path: Path):
    snapshots.write_batch_snapshot(tmp_path, 42, [_doc("d1")])
    snapshots.write_batch_snapshot(tmp_path, 42, [_doc("d2")])

    assert len(_files(_staging(tmp_path, 42))) == 2
    assert len(_files(_staging(tmp_path, 42) / "documents")) == 2
    assert len(_files(_staging(tmp_path, 42) / "sentences")) == 2
    assert sorted(r["document_id"] for r in _rows(_staging(tmp_path, 42) / "documents")) == ["d1", "d2"]


def test_ac2_batches_of_different_jobs_stage_their_rows_in_their_own_job_dirs(tmp_path: Path):
    snapshots.write_batch_snapshot(tmp_path, 1, [_doc("d1")])
    snapshots.write_batch_snapshot(tmp_path, 2, [_doc("d2")])

    assert [r["document_id"] for r in _rows(_staging(tmp_path, 1) / "documents")] == ["d1"]
    assert [r["document_id"] for r in _rows(_staging(tmp_path, 2) / "documents")] == ["d2"]
    assert {r["document_id"] for r in _rows(_staging(tmp_path, 2) / "sentences")} == {"d2"}


def test_ac2_no_docs_still_writes_nothing(tmp_path: Path):
    assert snapshots.write_batch_snapshot(tmp_path, 42, []) is None
    assert not _staging(tmp_path, 42).exists()


# ====================================================================================================================
# AC3: publishing makes a job's annotations, documents and sentences visible together; no staged files -> nothing
# ====================================================================================================================
def test_ac3_publish_moves_documents_and_sentences_into_the_published_job_dir(tmp_path: Path):
    docs = [_doc("d1"), _doc("d2")]
    snapshots.write_batch_snapshot(tmp_path, 42, docs)

    dest = snapshots.publish_job_snapshot(tmp_path, 42)

    assert dest is not None and Path(dest) == _published(tmp_path, 42)
    assert _by("document_id", _rows(_published(tmp_path, 42) / "documents")) == _by(
        "document_id", _expected_document_rows(docs)
    )
    assert _by("sentence_id", _rows(_published(tmp_path, 42) / "sentences")) == _by(
        "sentence_id", _expected_sentence_rows(docs)
    )
    assert not _staging(tmp_path, 42).exists()


def test_ac3_publish_is_still_one_rename_of_the_whole_job_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    (tmp_path / "gen-0001").mkdir()
    generations.write_current(tmp_path, "gen-0001")
    snapshots.write_batch_snapshot(tmp_path, 42, [_doc("d1")])
    snapshots.write_batch_snapshot(tmp_path, 42, [_doc("d2")])
    calls: list[tuple[Path, Path]] = []
    real_rename = os.rename

    def recording_rename(src: Any, dst: Any, *args: Any, **kwargs: Any) -> None:
        calls.append((Path(src), Path(dst)))
        real_rename(src, dst, *args, **kwargs)

    monkeypatch.setattr(snapshots.os, "rename", recording_rename)

    snapshots.publish_job_snapshot(tmp_path, 42)

    assert calls == [(_staging(tmp_path, 42), _published(tmp_path, 42))]
    assert len(_files(_published(tmp_path, 42) / "documents")) == 2
    assert len(_files(_published(tmp_path, 42) / "sentences")) == 2


def test_ac3_reader_sees_no_documents_or_sentences_before_publish(tmp_path: Path, con: Any):
    snapshots.write_batch_snapshot(tmp_path, 42, [_doc("d1")])

    assert sources.annotations(con, tmp_path) is None
    assert sources.documents(con, tmp_path) is None
    assert sources.sentences(con, tmp_path) is None


def test_ac3_reader_that_sees_a_jobs_annotations_also_sees_its_documents_and_sentences(tmp_path: Path, con: Any):
    docs = [_doc("d1"), _doc("d2")]
    snapshots.write_batch_snapshot(tmp_path, 42, docs)
    snapshots.publish_job_snapshot(tmp_path, 42)

    annotations = sources.annotations(con, tmp_path)
    documents = sources.documents(con, tmp_path)
    sentences = sources.sentences(con, tmp_path)

    assert annotations is not None and documents is not None and sentences is not None
    annotation_rows = _table_rows(annotations)
    assert {r["document_id"] for r in _table_rows(documents)} == {r["document_id"] for r in annotation_rows}
    assert {(r["document_id"], r["sentence_id"]) for r in _table_rows(sentences)} == {
        (r["document_id"], r["sentence_id"]) for r in annotation_rows
    }
    assert _by("document_id", _table_rows(documents)) == _by("document_id", _expected_document_rows(docs))
    assert _by("sentence_id", _table_rows(sentences)) == _by("sentence_id", _expected_sentence_rows(docs))


def test_ac3_only_published_jobs_are_read_staged_jobs_are_not(tmp_path: Path, con: Any):
    snapshots.write_batch_snapshot(tmp_path, 1, [_doc("d1")])
    snapshots.write_batch_snapshot(tmp_path, 2, [_doc("d2")])
    snapshots.publish_job_snapshot(tmp_path, 1)

    documents = sources.documents(con, tmp_path)
    sentences = sources.sentences(con, tmp_path)

    assert documents is not None and sentences is not None
    assert [r["document_id"] for r in _table_rows(documents)] == ["d1"]
    assert {r["document_id"] for r in _table_rows(sentences)} == {"d1"}


def test_ac3_publish_with_nothing_staged_returns_none_and_creates_nothing(tmp_path: Path, con: Any):
    assert snapshots.publish_job_snapshot(tmp_path, 42) is None

    assert not _published(tmp_path, 42).exists()
    assert sources.documents(con, tmp_path) is None
    assert sources.sentences(con, tmp_path) is None


def test_ac3_staging_with_only_leftover_tmp_files_publishes_nothing(tmp_path: Path):
    for sub in ("documents", "sentences"):
        (_staging(tmp_path, 42) / sub).mkdir(parents=True)
        (_staging(tmp_path, 42) / sub / ".abc.parquet.tmp").write_bytes(b"partial")

    assert snapshots.publish_job_snapshot(tmp_path, 42) is None
    assert not _published(tmp_path, 42).exists()


def test_ac3_job_with_only_document_rows_is_published(tmp_path: Path, con: Any):
    snapshots.write_batch_snapshot(tmp_path, 42, [_empty_doc("e1")])

    dest = snapshots.publish_job_snapshot(tmp_path, 42)

    assert dest is not None and Path(dest) == _published(tmp_path, 42)
    documents = sources.documents(con, tmp_path)
    assert documents is not None
    assert [r["document_id"] for r in _table_rows(documents)] == ["e1"]
    assert sources.sentences(con, tmp_path) is None
    assert sources.annotations(con, tmp_path) is None


# ====================================================================================================================
# AC4: a rebuild writes document rows from documents.metadata and sentence rows from text_annotations of type sentence
# ====================================================================================================================
def _ann(annotation_id: str, document_id: str, sentence_id: str, type_: str = "entity", value: str = "PERSON") -> Row:
    return {
        "annotation_id": annotation_id,
        "document_id": document_id,
        "sentence_id": sentence_id,
        "type": type_,
        "value": value,
        "mapping": f"{type_}:{value.lower()}",
        "content": annotation_id,
        "normalized": annotation_id.upper(),
        "metadata_json": "{}",
        "source": "t",
    }


def _pg_doc(doc_id: str, n_sentences: int) -> tuple[Row, list[Row], list[Row]]:
    """The Postgres rows of one document: its document row, sentence rows and annotation rows."""
    document: Row = {"document_id": doc_id, "metadata_json": json.dumps({"source": f"feed-{doc_id}"})}
    sentences: list[Row] = []
    annotations: list[Row] = []
    for i in range(n_sentences):
        sentence_id = f"{doc_id}-s{i}"
        sentences.append({"document_id": doc_id, "sentence_id": sentence_id, "metadata_json": json.dumps({"index": i})})
        annotations.append(_ann(sentence_id, doc_id, sentence_id, "sentence", "sentence"))
        annotations.append(_ann(f"{doc_id}-e{i}", doc_id, sentence_id))
    return document, sentences, annotations


class FakePostgres:
    """In-memory ``AnnotationSource`` over document, sentence and annotation rows, in document id order."""

    def __init__(self, docs: list[tuple[Row, list[Row], list[Row]]], *, fail_documents_on_batch: int | None = None):
        self.documents = {str(d["document_id"]): d for d, _s, _a in docs}
        self.sentences = [dict(s) for _d, ss, _a in docs for s in ss]
        self.annotations = [dict(a) for _d, _s, aa in docs for a in aa]
        self.document_ids = sorted(self.documents)
        self.fail_documents_on_batch = fail_documents_on_batch
        self.annotation_requests: list[list[str]] = []
        self.document_requests: list[list[str]] = []
        self.sentence_requests: list[list[str]] = []
        self.before_rows: Any = None

    async def document_id_batches(self, batch_size: int) -> AsyncIterator[list[str]]:
        for start in range(0, len(self.document_ids), batch_size):
            yield self.document_ids[start : start + batch_size]

    async def annotation_rows(self, document_ids: list[str]) -> list[Row]:
        self.annotation_requests.append(list(document_ids))
        if self.before_rows is not None:
            self.before_rows(len(self.annotation_requests))
        return [dict(a) for a in self.annotations if a["document_id"] in set(document_ids)]

    async def document_rows(self, document_ids: list[str]) -> list[Row]:
        self.document_requests.append(list(document_ids))
        if self.fail_documents_on_batch == len(self.document_requests):
            raise RuntimeError("postgres failed reading documents")
        return [dict(self.documents[d]) for d in document_ids if d in self.documents]

    async def sentence_rows(self, document_ids: list[str]) -> list[Row]:
        self.sentence_requests.append(list(document_ids))
        return [dict(s) for s in self.sentences if s["document_id"] in set(document_ids)]

    async def sentence_topic_rows(self, document_ids: list[str]) -> list[Row]:
        """Story 078: no topic assignments."""
        return []

    async def document_count(self) -> int:
        return len(self.document_ids)


# Documents in id order: a1 a2 a3 n1 s1. n1 has no sentences; s1 is the one a running job stages.
PG_DOCS = [_pg_doc("a1", 2), _pg_doc("a2", 1), _pg_doc("a3", 3), _pg_doc("n1", 0), _pg_doc("s1", 2)]
ALL_DOCUMENT_ROWS = [d for d, _s, _a in PG_DOCS]
ALL_SENTENCE_ROWS = [s for _d, ss, _a in PG_DOCS for s in ss]


def _pg_root(tmp_path: Path) -> Path:
    """A root whose current generation gen-0001 was published before this story (annotation files only)."""
    root = tmp_path / "analytics"
    path = root / "gen-0001" / "annotations" / "job-1" / "part-0.parquet"
    path.parent.mkdir(parents=True)
    pq.write_table(pa.Table.from_pylist([_ann("old-1", "old", "old-s0")], schema=ANNOTATION_SCHEMA), path)
    generations.write_current(root, "gen-0001")
    return root


def _stage_annotations(root: Path, job_id: int, rows: list[Row]) -> None:
    path = _staging(root, job_id) / "batch-0.parquet"
    path.parent.mkdir(parents=True, exist_ok=True)
    pq.write_table(pa.Table.from_pylist(rows, schema=ANNOTATION_SCHEMA), path)


def _rebuild_dir(root: Path, name: str) -> Path:
    return root / name / "annotations" / "rebuild"


@pytest.mark.anyio
async def test_ac4_rebuild_writes_document_rows_from_postgres_documents(tmp_path: Path):
    root = _pg_root(tmp_path)

    name = await _rebuild().rebuild_generation(root, FakePostgres(PG_DOCS), 2)

    files = _files(_rebuild_dir(root, name) / "documents")
    assert files
    for path in files:
        schema = pq.read_schema(path)
        assert [(f.name, f.type) for f in schema] == [(f.name, f.type) for f in snapshots.DOCUMENT_SCHEMA]
    assert _by("document_id", _rows(_rebuild_dir(root, name) / "documents")) == _by("document_id", ALL_DOCUMENT_ROWS)


@pytest.mark.anyio
async def test_ac4_rebuild_writes_sentence_rows_from_sentence_annotations(tmp_path: Path):
    root = _pg_root(tmp_path)

    name = await _rebuild().rebuild_generation(root, FakePostgres(PG_DOCS), 2)

    files = _files(_rebuild_dir(root, name) / "sentences")
    assert files
    for path in files:
        schema = pq.read_schema(path)
        assert [(f.name, f.type) for f in schema] == [(f.name, f.type) for f in snapshots.SENTENCE_SCHEMA]
    assert _by("sentence_id", _rows(_rebuild_dir(root, name) / "sentences")) == _by("sentence_id", ALL_SENTENCE_ROWS)


@pytest.mark.anyio
async def test_ac4_rebuild_sentence_ids_match_the_annotations_sentence_ids(tmp_path: Path):
    root = _pg_root(tmp_path)

    name = await _rebuild().rebuild_generation(root, FakePostgres(PG_DOCS), 2)

    annotations = _rows(_rebuild_dir(root, name))
    sentences = _rows(_rebuild_dir(root, name) / "sentences")
    assert {(r["document_id"], r["sentence_id"]) for r in sentences} == {
        (r["document_id"], r["sentence_id"]) for r in annotations
    }


@pytest.mark.anyio
async def test_ac4_rebuild_reads_documents_and_sentences_in_the_same_batches_as_annotations(tmp_path: Path):
    root = _pg_root(tmp_path)
    source = FakePostgres(PG_DOCS)

    name = await _rebuild().rebuild_generation(root, source, 2)

    assert source.annotation_requests == [["a1", "a2"], ["a3", "n1"], ["s1"]]
    assert source.document_requests == source.annotation_requests
    assert source.sentence_requests == source.annotation_requests
    # One documents file per batch, and one sentences file per batch that has sentences.
    assert len(_files(_rebuild_dir(root, name) / "documents")) == 3
    assert len(_files(_rebuild_dir(root, name) / "sentences")) == 3
    for path in _files(_rebuild_dir(root, name) / "documents"):
        ids = set(pq.read_table(path).column("document_id").to_pylist())
        assert ids in ({"a1", "a2"}, {"a3", "n1"}, {"s1"}), ids


@pytest.mark.anyio
async def test_ac4_rebuild_document_with_no_sentences_has_a_document_row_and_no_sentence_rows(tmp_path: Path):
    root = _pg_root(tmp_path)

    name = await _rebuild().rebuild_generation(root, FakePostgres(PG_DOCS), 500)

    documents = {r["document_id"]: r for r in _rows(_rebuild_dir(root, name) / "documents")}
    assert json.loads(str(documents["n1"]["metadata_json"])) == {"source": "feed-n1"}
    assert [r for r in _rows(_rebuild_dir(root, name) / "sentences") if r["document_id"] == "n1"] == []


@pytest.mark.anyio
async def test_ac4_rebuild_leaves_out_documents_and_sentences_of_staged_documents(tmp_path: Path):
    root = _pg_root(tmp_path)
    _stage_annotations(root, 7, PG_DOCS[4][2])  # s1 is staged by a running job

    name = await _rebuild().rebuild_generation(root, FakePostgres(PG_DOCS), 2)

    documents = _rows(_rebuild_dir(root, name) / "documents")
    sentences = _rows(_rebuild_dir(root, name) / "sentences")
    assert sorted(r["document_id"] for r in documents) == ["a1", "a2", "a3", "n1"]
    assert [r for r in sentences if r["document_id"] == "s1"] == []
    assert _by("sentence_id", sentences) == _by(
        "sentence_id", [s for s in ALL_SENTENCE_ROWS if s["document_id"] != "s1"]
    )


@pytest.mark.anyio
async def test_ac4_rebuild_leaves_out_documents_staged_while_it_streams(tmp_path: Path):
    root = _pg_root(tmp_path)
    source = FakePostgres(PG_DOCS)

    # Batches of one: a1 a2 a3 n1 s1. a2's job stages it while batch 4 is read, after a2 was already written.
    def stage_late(batch: int) -> None:
        if batch == 4:
            _stage_annotations(root, 9, PG_DOCS[1][2])

    source.before_rows = stage_late

    name = await _rebuild().rebuild_generation(root, source, 1)

    for sub in ("documents", "sentences"):
        for path in _files(_rebuild_dir(root, name) / sub):
            assert "a2" not in pq.read_table(path).column("document_id").to_pylist(), (sub, path)
    assert sorted(r["document_id"] for r in _rows(_rebuild_dir(root, name) / "documents")) == ["a1", "a3", "n1", "s1"]
    assert {r["document_id"] for r in _rows(_rebuild_dir(root, name) / "sentences")} == {"a1", "a3", "s1"}


@pytest.mark.anyio
async def test_ac4_rebuild_writes_documents_and_sentences_before_switching_current(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    root = _pg_root(tmp_path)
    seen: list[tuple[int, int]] = []
    real_write_current = generations.write_current

    def recording_write_current(r: Path, name: str) -> None:
        seen.append((len(_rows(_rebuild_dir(r, name) / "documents")), len(_rows(_rebuild_dir(r, name) / "sentences"))))
        real_write_current(r, name)

    monkeypatch.setattr(generations, "write_current", recording_write_current)

    await _rebuild().rebuild_generation(root, FakePostgres(PG_DOCS), 2)

    assert seen == [(len(ALL_DOCUMENT_ROWS), len(ALL_SENTENCE_ROWS))]


@pytest.mark.anyio
async def test_ac4_failure_reading_documents_deletes_the_new_generation_and_keeps_current(tmp_path: Path):
    root = _pg_root(tmp_path)

    with pytest.raises(RuntimeError, match="reading documents"):
        await _rebuild().rebuild_generation(root, FakePostgres(PG_DOCS, fail_documents_on_batch=2), 2)

    assert generations.read_current(root) == "gen-0001"
    assert not (root / "gen-0002").exists()


@pytest.mark.anyio
async def test_ac4_rebuilt_documents_and_sentences_are_read_by_sources(tmp_path: Path, con: Any):
    root = _pg_root(tmp_path)

    await _rebuild().rebuild_generation(root, FakePostgres(PG_DOCS), 2)

    documents = sources.documents(con, root)
    sentences = sources.sentences(con, root)
    assert documents is not None and sentences is not None
    assert _by("document_id", _table_rows(documents)) == _by("document_id", ALL_DOCUMENT_ROWS)
    assert _by("sentence_id", _table_rows(sentences)) == _by("sentence_id", ALL_SENTENCE_ROWS)


# --------------------------------------------------------------------------------------------------------------------
# AC4: the Postgres export and PostgresAnnotationSource, against a fake AsyncSession
# --------------------------------------------------------------------------------------------------------------------
def _sql(stmt: Any) -> str:
    return " ".join(str(stmt.compile(dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True})).split())


class _Mapped:
    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self._rows = rows

    def all(self) -> list[dict[str, Any]]:
        return [dict(r) for r in self._rows]

    def __iter__(self):
        return iter(self.all())


class _ResultRow(tuple):
    _mapping: dict[str, Any]

    def __new__(cls, mapping: dict[str, Any]) -> "_ResultRow":
        row = super().__new__(cls, tuple(mapping.values()))
        row._mapping = dict(mapping)
        return row

    def __getattr__(self, name: str) -> Any:
        try:
            return self._mapping[name]
        except KeyError:
            raise AttributeError(name) from None

    def _asdict(self) -> dict[str, Any]:
        return dict(self._mapping)


class _Result:
    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self._rows = rows

    def mappings(self) -> _Mapped:
        return _Mapped(self._rows)

    def all(self) -> list[_ResultRow]:
        return [_ResultRow(r) for r in self._rows]

    def fetchall(self) -> list[_ResultRow]:
        return self.all()

    def __iter__(self):
        return iter(self.all())


class MetadataSession:
    """Fake ``AsyncSession`` answering the document and sentence metadata queries like Postgres would.

    ``documents`` maps a document id to its metadata dict, and ``sentences`` holds ``(annotation id, document id,
    metadata)`` for every sentence annotation. Each answer row is keyed by the statement's own column labels. A metadata
    column selected as text gets JSON text and one selected as JSON gets the dict, as asyncpg would return.
    """

    def __init__(
        self, documents: dict[str, dict[str, Any]], sentences: list[tuple[str, str, dict[str, Any]]] | None = None
    ) -> None:
        self.documents = documents
        self.sentences = sentences or []
        self.statements: list[str] = []

    def _answer(self, stmt: Any) -> list[dict[str, Any]]:
        sql = _sql(stmt)
        self.statements.append(sql)
        columns = list(stmt.selected_columns.items())

        def value(label: str, column: Any, record: dict[str, Any]) -> Any:
            if "metadata" in label:
                meta = record["metadata"]
                return json.dumps(meta) if isinstance(column.type, (String, Text)) else meta
            if label == "document_id":
                return record["document_id"]
            return record["id"]

        records: list[dict[str, Any]]
        if "FROM text_annotations" in sql:
            records = [{"id": i, "document_id": d, "metadata": m} for i, d, m in self.sentences]
        else:
            records = [{"id": d, "document_id": d, "metadata": m} for d, m in self.documents.items()]
        wanted = records_in_clause(sql)
        return [
            {label: value(label, column, r) for label, column in columns} for r in records if r["document_id"] in wanted
        ]

    async def execute(self, stmt: Any, *_a: Any, **_kw: Any) -> _Result:
        return _Result(self._answer(stmt))

    async def stream(self, stmt: Any, *_a: Any, **_kw: Any) -> Any:
        raise AssertionError("read one batch with execute, not a server-side cursor")


def records_in_clause(sql: str) -> set[str]:
    """The string literals of the statement's ``IN (...)`` clause."""
    match = re.search(r"\bIN \(((?:'(?:[^']|'')*'(?:, )?)*)\)", sql)
    assert match is not None, f"no IN clause on the batch documents: {sql}"
    return {v.replace("''", "'") for v in re.findall(r"'((?:[^']|'')*)'", match.group(1))}


@pytest.mark.anyio
async def test_ac4_export_document_rows_returns_document_metadata_as_json_text():
    session = MetadataSession({"d1": {"source": "wire", "year": 2024}, "d2": {}, "d3": {"x": 1}})

    rows = await _export().document_rows(session, ["d1", "d2"])

    assert sorted(r["document_id"] for r in rows) == ["d1", "d2"]
    assert all(list(r.keys()) == DOCUMENT_COLUMNS for r in rows)
    by_id = {r["document_id"]: r["metadata_json"] for r in rows}
    assert all(isinstance(v, str) for v in by_id.values())
    assert json.loads(by_id["d1"]) == {"source": "wire", "year": 2024}
    assert json.loads(by_id["d2"]) == {}


@pytest.mark.anyio
async def test_ac4_export_document_rows_queries_the_documents_table_for_the_batch():
    session = MetadataSession({"d1": {}})

    await _export().document_rows(session, ["d1", "d'2"])

    (sql,) = session.statements
    assert "FROM documents" in sql
    assert "text_annotations" not in sql
    assert "documents.metadata" in sql
    assert records_in_clause(sql) == {"d1", "d'2"}
    assert "LIMIT" not in sql and "OFFSET" not in sql


@pytest.mark.anyio
async def test_ac4_export_sentence_rows_returns_sentence_annotations_keyed_by_the_sentence_schema():
    session = MetadataSession(
        {},
        sentences=[
            ("s-1", "d1", {"speaker": "a"}),
            ("s-2", "d1", {}),
            ("s-3", "d2", {"speaker": "b"}),
            ("s-9", "d9", {}),
        ],
    )

    rows = await _export().sentence_rows(session, ["d1", "d2"])

    assert all(list(r.keys()) == SENTENCE_COLUMNS for r in rows)
    assert sorted((r["document_id"], r["sentence_id"]) for r in rows) == [("d1", "s-1"), ("d1", "s-2"), ("d2", "s-3")]
    by_id = {r["sentence_id"]: r["metadata_json"] for r in rows}
    assert all(isinstance(v, str) for v in by_id.values())
    assert json.loads(by_id["s-1"]) == {"speaker": "a"}
    assert json.loads(by_id["s-2"]) == {}


@pytest.mark.anyio
async def test_ac4_export_sentence_rows_selects_only_sentence_annotations_of_the_batch():
    session = MetadataSession({}, sentences=[])

    await _export().sentence_rows(session, ["d1", "d2"])

    (sql,) = session.statements
    assert "FROM text_annotations" in sql
    assert re.search(r"\btype = 'sentence'", sql), sql
    assert records_in_clause(sql) == {"d1", "d2"}
    assert "LIMIT" not in sql and "OFFSET" not in sql


class _SessionFactory:
    def __init__(self) -> None:
        self.opened = 0
        self.open = 0

    def __call__(self) -> AbstractAsyncContextManager[Any]:
        return self._session()

    @asynccontextmanager
    async def _session(self) -> AsyncIterator[Any]:
        self.opened += 1
        self.open += 1
        try:
            yield object()
        finally:
            self.open -= 1


@pytest.mark.anyio
async def test_ac4_postgres_annotation_source_reads_documents_and_sentences_in_short_lived_sessions(
    monkeypatch: pytest.MonkeyPatch,
):
    export = _export()
    factory = _SessionFactory()
    calls: list[tuple[str, list[str], int]] = []

    async def document_rows(session: Any, document_ids: list[str]) -> list[Row]:
        calls.append(("documents", list(document_ids), factory.open))
        return [{"document_id": d, "metadata_json": "{}"} for d in document_ids]

    async def sentence_rows(session: Any, document_ids: list[str]) -> list[Row]:
        calls.append(("sentences", list(document_ids), factory.open))
        return [{"document_id": d, "sentence_id": f"{d}-s0", "metadata_json": "{}"} for d in document_ids]

    monkeypatch.setattr(export, "document_rows", document_rows)
    monkeypatch.setattr(export, "sentence_rows", sentence_rows)
    source = _rebuild().PostgresAnnotationSource(factory)

    documents = await source.document_rows(["d1", "d2"])
    sentences = await source.sentence_rows(["d1"])

    assert documents == [{"document_id": "d1", "metadata_json": "{}"}, {"document_id": "d2", "metadata_json": "{}"}]
    assert sentences == [{"document_id": "d1", "sentence_id": "d1-s0", "metadata_json": "{}"}]
    assert calls == [("documents", ["d1", "d2"], 1), ("sentences", ["d1"], 1)]
    assert factory.opened == 2
    assert factory.open == 0


# ====================================================================================================================
# AC5: sources.documents / sources.sentences; generations from before this story; annotation reads unchanged
# ====================================================================================================================
def _pre_story_generation(root: Path) -> Path:
    """A current generation published before this story: ``<gen>/annotations/job-N/*.parquet`` only."""
    snapshots.write_batch_snapshot(root, 1, [_doc("old1"), _doc("old2")])
    staging = _staging(root, 1)
    for sub in ("documents", "sentences"):
        shutil.rmtree(staging / sub, ignore_errors=True)
    snapshots.publish_job_snapshot(root, 1)
    assert sorted(p.name for p in _published(root, 1).iterdir() if p.is_dir()) == []
    return root


def test_ac5_sources_return_none_for_an_empty_root(tmp_path: Path, con: Any):
    assert sources.documents(con, tmp_path) is None
    assert sources.sentences(con, tmp_path) is None
    assert sources.documents(con, tmp_path / "missing") is None
    assert sources.sentences(con, tmp_path / "missing") is None


def test_ac5_sources_return_none_for_a_generation_without_files(tmp_path: Path, con: Any):
    (tmp_path / "gen-0001" / "annotations" / "job-1" / "documents").mkdir(parents=True)
    (tmp_path / "gen-0001" / "annotations" / "job-1" / "sentences").mkdir(parents=True)
    generations.write_current(tmp_path, "gen-0001")

    assert sources.documents(con, tmp_path) is None
    assert sources.sentences(con, tmp_path) is None


@pytest.mark.parametrize("current", ["garbage", "gen-0009"])
def test_ac5_sources_return_none_when_current_is_invalid(tmp_path: Path, con: Any, current: str):
    snapshots.write_batch_snapshot(tmp_path, 1, [_doc("d1")])
    snapshots.publish_job_snapshot(tmp_path, 1)
    (tmp_path / "CURRENT").write_text(f"{current}\n")

    assert sources.documents(con, tmp_path) is None
    assert sources.sentences(con, tmp_path) is None


def test_ac5_sources_read_only_the_current_generation(tmp_path: Path, con: Any):
    snapshots.write_batch_snapshot(tmp_path, 1, [_doc("d1")])
    snapshots.publish_job_snapshot(tmp_path, 1)
    shutil.copytree(tmp_path / "gen-0001", tmp_path / "gen-0002")
    snapshots.write_batch_snapshot(tmp_path, 2, [_doc("d2")])
    generations.write_current(tmp_path, "gen-0002")
    snapshots.publish_job_snapshot(tmp_path, 2)
    generations.write_current(tmp_path, "gen-0001")

    documents = sources.documents(con, tmp_path)
    sentences = sources.sentences(con, tmp_path)

    assert documents is not None and sentences is not None
    assert [r["document_id"] for r in _table_rows(documents)] == ["d1"]
    assert {r["document_id"] for r in _table_rows(sentences)} == {"d1"}


def test_ac5_sources_return_ibis_tables_with_the_schema_columns(tmp_path: Path, con: Any):
    snapshots.write_batch_snapshot(tmp_path, 1, [_doc("d1")])
    snapshots.publish_job_snapshot(tmp_path, 1)

    documents = sources.documents(con, tmp_path)
    sentences = sources.sentences(con, tmp_path)

    assert isinstance(documents, ibis.expr.types.Table)
    assert isinstance(sentences, ibis.expr.types.Table)
    assert list(documents.columns) == DOCUMENT_COLUMNS
    assert list(sentences.columns) == SENTENCE_COLUMNS


def test_ac5_sources_combine_every_published_job_and_the_rebuild_dir(tmp_path: Path, con: Any):
    snapshots.write_batch_snapshot(tmp_path, 1, [_doc("d1")])
    snapshots.write_batch_snapshot(tmp_path, 2, [_doc("d2"), _empty_doc("e2")])
    snapshots.publish_job_snapshot(tmp_path, 1)
    snapshots.publish_job_snapshot(tmp_path, 2)
    rebuild_documents = tmp_path / "gen-0001" / "annotations" / "rebuild" / "documents" / "part.parquet"
    rebuild_documents.parent.mkdir(parents=True)
    pq.write_table(
        pa.Table.from_pylist([{"document_id": "r1", "metadata_json": "{}"}], schema=snapshots.DOCUMENT_SCHEMA),
        rebuild_documents,
    )

    documents = sources.documents(con, tmp_path)
    sentences = sources.sentences(con, tmp_path)

    assert documents is not None and sentences is not None
    assert sorted(r["document_id"] for r in _table_rows(documents)) == ["d1", "d2", "e2", "r1"]
    assert len(_table_rows(sentences)) == 4


def test_ac5_sources_read_a_root_without_current_like_annotations_does(tmp_path: Path, con: Any):
    """A root from before generations reads ``<root>/annotations/``, as ``sources.annotations`` does."""
    job = tmp_path / "annotations" / "job-3"
    (job / "documents").mkdir(parents=True)
    (job / "sentences").mkdir(parents=True)
    pq.write_table(
        pa.Table.from_pylist([{"document_id": "d1", "metadata_json": "{}"}], schema=snapshots.DOCUMENT_SCHEMA),
        job / "documents" / "part.parquet",
    )
    pq.write_table(
        pa.Table.from_pylist(
            [{"document_id": "d1", "sentence_id": "s1", "metadata_json": "{}"}], schema=snapshots.SENTENCE_SCHEMA
        ),
        job / "sentences" / "part.parquet",
    )

    documents = sources.documents(con, tmp_path)
    sentences = sources.sentences(con, tmp_path)

    assert documents is not None and sentences is not None
    assert _table_rows(documents) == [{"document_id": "d1", "metadata_json": "{}"}]
    assert _table_rows(sentences) == [{"document_id": "d1", "sentence_id": "s1", "metadata_json": "{}"}]


def test_ac5_pre_story_generation_reads_none_for_documents_and_sentences(tmp_path: Path, con: Any):
    root = _pre_story_generation(tmp_path)

    assert sources.documents(con, root) is None
    assert sources.sentences(con, root) is None
    annotations = sources.annotations(con, root)
    assert annotations is not None
    assert len(_table_rows(annotations)) == 2 * len(_doc("x").text.annotations)


@pytest.mark.anyio
async def test_ac5_pre_story_generation_reads_documents_and_sentences_after_the_next_rebuild(tmp_path: Path, con: Any):
    root = _pre_story_generation(tmp_path / "analytics")
    assert sources.documents(con, root) is None

    await _rebuild().rebuild_generation(root, FakePostgres(PG_DOCS), 2)

    documents = sources.documents(con, root)
    sentences = sources.sentences(con, root)
    assert documents is not None and sentences is not None
    assert len(_table_rows(documents)) == len(ALL_DOCUMENT_ROWS)
    assert len(_table_rows(sentences)) == len(ALL_SENTENCE_ROWS)


def test_ac5_annotation_reads_are_unchanged_by_the_document_and_sentence_files(tmp_path: Path, con: Any):
    docs = [_doc("d1"), _doc("d2"), _empty_doc("e1")]
    snapshots.write_batch_snapshot(tmp_path, 1, docs)
    snapshots.publish_job_snapshot(tmp_path, 1)

    annotations = sources.annotations(con, tmp_path)

    assert annotations is not None
    assert list(annotations.columns) == ANNOTATION_SCHEMA.names
    assert len(_table_rows(annotations)) == sum(len(d.text.annotations) for d in docs) == 2 * 12
    assert {r["document_id"] for r in _table_rows(annotations.select("document_id"))} == {"d1", "d2"}


# --------------------------------------------------------------------------------------------------------------------
# AC5 / AC6: existing annotation counts and co-occurrence responses are unchanged
# --------------------------------------------------------------------------------------------------------------------
ONTOLOGY = [
    (1, "ALL", "ALL", None),
    (2, "ALL.Entity", "Entity", None),
    (3, "ALL.Entity.Person", "Person", "entity:person"),
    (4, "ALL.Sentence", "Sentence", "sentence:sentence"),
]


def _twin_roots(tmp_path: Path) -> tuple[Path, Path]:
    """A root published by the snapshot writer, and a copy of it holding only its annotation files."""
    full = tmp_path / "full"
    snapshots.write_batch_snapshot(full, 1, [_doc("d1"), _doc("d2")])
    snapshots.write_batch_snapshot(full, 1, [_doc("d3", {}), _empty_doc("e1")])
    snapshots.write_batch_snapshot(full, 2, [_doc("d4")])
    snapshots.publish_job_snapshot(full, 1)
    snapshots.publish_job_snapshot(full, 2)
    plain = tmp_path / "plain"
    for path in (full / "gen-0001" / "annotations").glob("*/*.parquet"):
        target = plain / path.relative_to(full)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, target)
    generations.write_current(plain, "gen-0001")
    # Guard: the twin roots differ by the document and sentence files, or this comparison proves nothing.
    assert list((full / "gen-0001" / "annotations").glob("*/documents/*.parquet"))
    assert list((full / "gen-0001" / "annotations").glob("*/sentences/*.parquet"))
    return full, plain


@pytest.mark.anyio
@pytest.mark.parametrize("group_by", [["type"], ["type", "value"], ["mapping"]])
async def test_ac6_annotation_counts_are_unchanged(tmp_path: Path, group_by: list[str]):
    full, plain = _twin_roots(tmp_path)
    query = schemas.AnnotationCountsQuery(group_by=group_by, limit=1000)  # pyright: ignore[reportArgumentType]

    got = await AnalyticsRepository(full).annotation_counts(query)
    expected = await AnalyticsRepository(plain).annotation_counts(query)

    assert expected.rows
    assert got == expected


@pytest.mark.anyio
async def test_ac6_annotation_cooccurrence_is_unchanged(tmp_path: Path):
    full, plain = _twin_roots(tmp_path)
    query = schemas.AnnotationCooccurrenceQuery(by="value")  # pyright: ignore[reportCallIssue]

    got = await AnalyticsRepository(full).annotation_cooccurrence(query)
    expected = await AnalyticsRepository(plain).annotation_cooccurrence(query)

    assert expected.rows
    assert got == expected


@pytest.mark.anyio
@pytest.mark.parametrize("unit", ["mention", "sentence", "document"])
async def test_ac6_node_counts_are_unchanged(tmp_path: Path, unit: str):
    full, plain = _twin_roots(tmp_path)
    query = schemas.CountsQuery(category="node", unit=unit)  # pyright: ignore[reportArgumentType]

    got = await AnalyticsRepository(full).counts(query, ONTOLOGY)
    expected = await AnalyticsRepository(plain).counts(query, ONTOLOGY)

    assert expected.items
    assert got == expected


@pytest.mark.anyio
@pytest.mark.parametrize("unit", ["mention", "sentence", "document"])
async def test_ac6_node_cooccurrence_is_unchanged(tmp_path: Path, unit: str):
    full, plain = _twin_roots(tmp_path)
    query = schemas.CooccurrenceQuery(
        row_category="node",
        col_category="node",
        unit=unit,  # pyright: ignore[reportArgumentType]
    )

    got = await AnalyticsRepository(full).cooccurrence(query, ONTOLOGY)
    expected = await AnalyticsRepository(plain).cooccurrence(query, ONTOLOGY)

    assert expected.cells
    assert got == expected


# ====================================================================================================================
# Review triage (Phase 5): batch atomicity, documents-only staging, late-staged documents sharing files
# ====================================================================================================================
def _batch_files(staging: Path) -> set[Path]:
    """Every ``.parquet`` and ``.tmp`` file under a job's staging directory, nested ones included."""
    return {p for p in staging.rglob("*") if p.is_file() and p.name.endswith((".parquet", ".tmp"))}


@pytest.mark.parametrize("failing", ["write_table", "replace"])
@pytest.mark.parametrize("nth", [2, 3])
def test_t1_failed_later_file_write_leaves_nothing_from_that_batch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, failing: str, nth: int
):
    snapshots.write_batch_snapshot(tmp_path, 42, [_doc("d0")])
    staging = _staging(tmp_path, 42)
    earlier = {p: p.read_bytes() for p in _batch_files(staging)}
    assert len(earlier) == 3
    real = snapshots.pq.write_table if failing == "write_table" else snapshots.os.replace
    calls = 0

    def fail_on_nth(*args: Any, **kwargs: Any) -> Any:
        nonlocal calls
        calls += 1
        if calls == nth:
            raise OSError("disk full")
        return real(*args, **kwargs)

    if failing == "write_table":
        monkeypatch.setattr(snapshots.pq, "write_table", fail_on_nth)
    else:
        monkeypatch.setattr(snapshots.os, "replace", fail_on_nth)

    with pytest.raises(OSError, match="disk full"):
        snapshots.write_batch_snapshot(tmp_path, 42, [_doc("d1"), _doc("d2")])

    assert calls == nth
    assert {p: p.read_bytes() for p in _batch_files(staging)} == earlier


@pytest.mark.anyio
async def test_t2_document_staged_only_through_a_documents_file_is_left_out_of_the_rebuild(tmp_path: Path, con: Any):
    root = _pg_root(tmp_path)
    snapshots.write_batch_snapshot(root, 7, [_empty_doc("n1")])  # n1 has no annotations, so only a documents/ file
    assert _files(_staging(root, 7)) == []

    name = await _rebuild().rebuild_generation(root, FakePostgres(PG_DOCS), 2)

    assert sorted(r["document_id"] for r in _rows(_rebuild_dir(root, name) / "documents")) == ["a1", "a2", "a3", "s1"]
    documents = sources.documents(con, root)
    assert documents is not None
    assert sorted(r["document_id"] for r in _table_rows(documents)) == ["a1", "a2", "a3", "s1"]


@pytest.mark.anyio
async def test_t2_document_staged_only_through_a_documents_file_while_streaming_is_left_out(tmp_path: Path, con: Any):
    root = _pg_root(tmp_path)
    source = FakePostgres(PG_DOCS)

    # Batches of one: a1 a2 a3 n1 s1. n1's job stages it (documents/ file only) while s1 is read, after n1 was written.
    def stage_late(batch: int) -> None:
        if batch == 5:
            snapshots.write_batch_snapshot(root, 9, [_empty_doc("n1")])

    source.before_rows = stage_late

    name = await _rebuild().rebuild_generation(root, source, 1)

    for path in _files(_rebuild_dir(root, name) / "documents"):
        assert "n1" not in pq.read_table(path).column("document_id").to_pylist(), path
    documents = sources.documents(con, root)
    assert documents is not None
    assert sorted(r["document_id"] for r in _table_rows(documents)) == ["a1", "a2", "a3", "s1"]


@pytest.mark.anyio
async def test_t3_late_staged_document_sharing_documents_and_sentences_files_keeps_its_neighbour(
    tmp_path: Path, con: Any
):
    root = _pg_root(tmp_path)
    source = FakePostgres(PG_DOCS)

    # Batches of two: [a1 a2] [a3 n1] [s1]. a1's job stages it while s1 is read; a1 shares every file with a2.
    def stage_late(batch: int) -> None:
        if batch == 3:
            _stage_annotations(root, 9, PG_DOCS[0][2])

    source.before_rows = stage_late

    name = await _rebuild().rebuild_generation(root, source, 2)

    rebuild_dir = _rebuild_dir(root, name)
    for sub, schema in (
        ("", ANNOTATION_SCHEMA),
        ("documents", snapshots.DOCUMENT_SCHEMA),
        ("sentences", snapshots.SENTENCE_SCHEMA),
    ):
        for path in _files(rebuild_dir / sub):
            assert [(f.name, f.type) for f in pq.read_schema(path)] == [(f.name, f.type) for f in schema], path
            assert "a1" not in pq.read_table(path).column("document_id").to_pylist(), path
    documents = sources.documents(con, root)
    sentences = sources.sentences(con, root)
    assert documents is not None and sentences is not None
    assert list(documents.columns) == DOCUMENT_COLUMNS
    assert list(sentences.columns) == SENTENCE_COLUMNS
    assert _by("document_id", _table_rows(documents)) == _by(
        "document_id", [d for d in ALL_DOCUMENT_ROWS if d["document_id"] != "a1"]
    )
    assert _by("sentence_id", _table_rows(sentences)) == _by(
        "sentence_id", [s for s in ALL_SENTENCE_ROWS if s["document_id"] != "a1"]
    )
    assert [r for r in _table_rows(documents) if r["document_id"] == "a2"] == [PG_DOCS[1][0]]
    assert [r for r in _table_rows(sentences) if r["document_id"] == "a2"] == PG_DOCS[1][1]
