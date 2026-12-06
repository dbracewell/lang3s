"""Story 060-annotation-source-model-version: analytics snapshots carry each annotation's ``source``.

Interface under test (agreed design), package ``lang3s.services.domain.analytics``:

- ``snapshots.ANNOTATION_SCHEMA`` gains ``pa.field("source", pa.string())`` and ``write_batch_snapshot`` writes each
  annotation's ``source``.
- ``export.annotation_rows_query`` selects ``a.source AS source`` and ``export.annotation_rows`` returns it, so a
  rebuild from Postgres writes the column too.
- ``schemas.AnnotationGroupBy`` gains ``"source"``: ``GET /analytics/annotations/counts?group_by=source`` counts per
  source, and the OpenAPI ``group_by`` enum lists it. Count rows hold the group columns then ``mention_count``,
  ``sentence_count`` and ``document_count``; row ``i`` of a ``_rows(prefix, ...)`` fixture sits in sentence
  ``prefix-s{i}`` of document ``prefix-d{i % 2}``.
- Parquet files written before this story have no ``source`` column. They are read as ``null`` for it: a generation
  mixing old and new files counts every row (old rows group under ``source: null``), and a corpus of only old files
  can still be grouped by ``source``.
- Annotations already stored keep their old ``source``: the adapters round-trip a legacy ``"ner"`` value unchanged,
  and a snapshot writes a legacy value as is.

Every analytics data directory is a ``tmp_path``. Postgres is replaced by fake sessions and an in-memory source. No
models, GPU or network are used.
"""

import json
import re
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import duckdb
import ibis
import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq
import pytest
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.testclient import TestClient
from pgvector import HalfVector
from pydantic import ValidationError
from sqlalchemy.dialects import postgresql

from lang3s.nlp.schema import Document
from lang3s.services.apps.main import app as main_app
from lang3s.services.apps.main import global_coded_exception_handler, validation_exception_handler
from lang3s.services.common.adapters import db_to_document, document_to_db
from lang3s.services.common.exceptions import CodedException
from lang3s.services.common.security import AuthedUser, require_auth
from lang3s.services.domain.analytics import export, generations, rebuild, schemas, snapshots, sources
from lang3s.services.domain.analytics.repository import AnalyticsRepository, get_analytics_repository
from lang3s.services.domain.analytics.router import analytics_router
from lang3s.services.domain.ontology.router import get_ontology_repository


class _NoMappingsOntologyRepository:
    """Stands in for the ontology repository the counts route injects (story 064); there are no mappings."""

    async def mapping_nodes(self) -> list[tuple[str, int, str]]:
        return []


USER = AuthedUser(user_id="user-1", role="user", permissions={})
URL = "/analytics/annotations/counts"

LEGACY_FIELDS = [
    "annotation_id",
    "document_id",
    "sentence_id",
    "type",
    "value",
    "mapping",
    "content",
    "normalized",
    "metadata_json",
]
LEGACY_SCHEMA = pa.schema([pa.field(name, pa.string()) for name in LEGACY_FIELDS])
"""The snapshot columns written before this story (no ``source``)."""

NEW_SCHEMA = pa.schema([*LEGACY_SCHEMA, pa.field("source", pa.string())])
"""The snapshot columns written by this story, independent of the production constant."""

Row = dict[str, str | None]


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


# --------------------------------------------------------------------------------------------------------------------
# Fixture helpers
# --------------------------------------------------------------------------------------------------------------------
def _rows(prefix: str, spec: list[tuple[str, str, str | None, int]]) -> list[Row]:
    """Rows from ``(type, value, source, n)`` entries; ``source`` is dropped when written with ``LEGACY_SCHEMA``."""
    rows: list[Row] = []
    i = 0
    for type_, value, source, n in spec:
        for _ in range(n):
            rows.append(
                {
                    "annotation_id": f"{prefix}-a{i}",
                    "document_id": f"{prefix}-d{i % 2}",
                    "sentence_id": f"{prefix}-s{i}",
                    "type": type_,
                    "value": value,
                    "mapping": None,
                    "content": f"content {i}",
                    "normalized": f"normalized {i}",
                    "metadata_json": "{}",
                    "source": source,
                }
            )
            i += 1
    return rows


def _write(path: Path, rows: list[Row], schema: pa.Schema) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    pq.write_table(pa.Table.from_pylist(rows, schema=schema), path)


def _generation(tmp_path: Path) -> Path:
    root = tmp_path / "analytics"
    (root / "gen-0001" / "annotations").mkdir(parents=True)
    generations.write_current(root, "gen-0001")
    return root


def _annotations_dir(root: Path) -> Path:
    return root / "gen-0001" / "annotations"


OLD_ROWS = _rows("old", [("entity", "PERSON", None, 3), ("token", "the", None, 1)])
NEW_ROWS = _rows(
    "new",
    [
        ("entity", "PERSON", "ner@knowledgator/gliner-bi-base-v2.0", 2),
        ("entity", "ORG", "ner@knowledgator/gliner-bi-base-v2.0", 1),
        ("token", "the", "core@en_core_web_trf-3.8.0", 2),
        ("event", "attack", "event@0.1.0", 1),
    ],
)


@pytest.fixture
def mixed_root(tmp_path: Path) -> Path:
    """One generation holding a job published before this story and a job published after it."""
    root = _generation(tmp_path)
    _write(_annotations_dir(root) / "job-1" / "part.parquet", OLD_ROWS, LEGACY_SCHEMA)
    _write(_annotations_dir(root) / "job-2" / "part.parquet", NEW_ROWS, NEW_SCHEMA)
    return root


@pytest.fixture
def old_only_root(tmp_path: Path) -> Path:
    root = _generation(tmp_path)
    _write(_annotations_dir(root) / "job-1" / "part.parquet", OLD_ROWS, LEGACY_SCHEMA)
    return root


async def _counts(root: Path, **kwargs: Any) -> list[dict[str, Any]]:
    response = await AnalyticsRepository(root).annotation_counts(schemas.AnnotationCountsQuery(**kwargs))
    return response.rows


def _client(root: Path) -> TestClient:
    app = FastAPI()

    @app.exception_handler(CodedException)
    async def _coded(request: Request, exc: CodedException):
        return await global_coded_exception_handler(request, exc)

    app.add_exception_handler(RequestValidationError, validation_exception_handler)  # type: ignore[arg-type]
    app.include_router(analytics_router)
    app.dependency_overrides[require_auth] = lambda: USER
    app.dependency_overrides[get_analytics_repository] = lambda: AnalyticsRepository(root)
    app.dependency_overrides[get_ontology_repository] = _NoMappingsOntologyRepository
    return TestClient(app, raise_server_exceptions=False)


def _doc(doc_id: str) -> Document:
    """A one-sentence document whose annotations come from several components (and one legacy source)."""
    doc = Document.create_text_document(document_id=doc_id, document_title=doc_id, text_content="Alice met Bob.")
    text = doc.text
    text.add_annotation(
        start=0,
        end=4,
        type_="sentence",
        value="sentence",
        content="Alice met Bob.",
        source="core@en_core_web_trf-3.8.0",
        sentence_index=0,
    )
    for i, tok in enumerate(["Alice", "met", "Bob", "."]):
        text.add_annotation(
            start=i,
            end=i + 1,
            type_="token",
            value=tok,
            content=tok,
            source="core@en_core_web_trf-3.8.0",
            sentence_index=0,
        )
    text.add_annotation(
        start=0,
        end=1,
        type_="entity",
        value="PERSON",
        content="Alice",
        source="ner@knowledgator/gliner-bi-base-v2.0",
        sentence_index=0,
    )
    text.add_annotation(start=2, end=3, type_="entity", value="PERSON", content="Bob", source="ner", sentence_index=0)
    return doc


# ====================================================================================================================
# AC4: the snapshot schema and write_batch_snapshot carry source
# ====================================================================================================================
def test_ac4_annotation_schema_has_a_string_source_column():
    field = snapshots.ANNOTATION_SCHEMA.field("source")
    assert field.type == pa.string()
    assert field.nullable


def test_ac4_annotation_schema_keeps_every_existing_column():
    names = snapshots.ANNOTATION_SCHEMA.names
    assert [n for n in names if n != "source"] == LEGACY_FIELDS
    assert names.count("source") == 1


def test_ac4_write_batch_snapshot_writes_each_annotation_source(tmp_path: Path):
    doc = _doc("d1")

    path = snapshots.write_batch_snapshot(tmp_path, 7, [doc])

    assert path is not None
    table = pq.read_table(path)
    assert "source" in table.column_names
    assert table.schema.field("source").type == pa.string()
    by_id = {row["annotation_id"]: row["source"] for row in table.to_pylist()}
    assert by_id == {a.id: a.source for a in doc.text.annotations}
    assert set(by_id.values()) == {"core@en_core_web_trf-3.8.0", "ner@knowledgator/gliner-bi-base-v2.0", "ner"}


# ====================================================================================================================
# AC4: rebuild from Postgres carries source
# ====================================================================================================================
def _sql(stmt: Any) -> str:
    return str(stmt.compile(dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}))


def test_ac4_annotation_rows_query_selects_the_annotation_source():
    stmt = export.annotation_rows_query(["d1"])

    assert "source" in stmt.selected_columns.keys()
    assert list(stmt.selected_columns.keys()) == snapshots.ANNOTATION_SCHEMA.names
    sql = _sql(stmt)
    # The annotation's own source, not the coref target's.
    match = re.search(r"(\w+)\.source AS source", sql)
    assert match, sql
    assert re.search(rf"{match.group(1)}\.document_id AS document_id", sql), sql


class _Mappings:
    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self._rows = rows

    def all(self) -> list[dict[str, Any]]:
        return self._rows


class _Result:
    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self._rows = rows

    def mappings(self) -> _Mappings:
        return _Mappings(self._rows)


class _RowsSession:
    """Fake ``AsyncSession`` that answers the annotation rows query with fixed rows."""

    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self.rows = rows

    async def execute(self, stmt: Any, *_a: Any, **_kw: Any) -> _Result:
        return _Result([dict(r) for r in self.rows])


@pytest.mark.anyio
async def test_ac4_annotation_rows_returns_the_source():
    rows = [
        {**_rows("pg", [("entity", "PERSON", "ner@knowledgator/gliner-bi-base-v2.0", 1)])[0]},
        {**_rows("pg2", [("entity", "ORG", "ner", 1)])[0]},
    ]

    result = await export.annotation_rows(_RowsSession(rows), ["pg-d0", "pg2-d0"])  # type: ignore[arg-type]

    assert [r["source"] for r in result] == ["ner@knowledgator/gliner-bi-base-v2.0", "ner"]


class _FakeSource:
    """In-memory ``AnnotationSource`` standing in for Postgres."""

    def __init__(self, rows: list[Row]) -> None:
        self.rows = rows
        self.document_ids = sorted({str(r["document_id"]) for r in rows})

    async def document_id_batches(self, batch_size: int) -> AsyncIterator[list[str]]:
        for start in range(0, len(self.document_ids), batch_size):
            yield self.document_ids[start : start + batch_size]

    async def annotation_rows(self, document_ids: list[str]) -> list[Row]:
        wanted = set(document_ids)
        return [dict(r) for r in self.rows if r["document_id"] in wanted]

    async def document_count(self) -> int:
        return len(self.document_ids)

    async def document_rows(self, document_ids: list[str]) -> list[Row]:
        return [{"document_id": d, "metadata_json": "{}"} for d in self.document_ids if d in set(document_ids)]

    async def sentence_rows(self, document_ids: list[str]) -> list[Row]:
        return []

    async def sentence_topic_rows(self, document_ids: list[str]) -> list[Row]:
        """Story 078: no topic assignments."""
        return []


@pytest.mark.anyio
async def test_ac4_rebuild_writes_the_source_column(tmp_path: Path):
    root = _generation(tmp_path)
    pg_rows = NEW_ROWS + _rows("legacy", [("entity", "PERSON", "ner", 2)])

    name = await rebuild.rebuild_generation(root, _FakeSource(pg_rows), 1)

    written: list[dict[str, Any]] = []
    # Story 076: the documents/ and sentences/ files of the rebuild have no source column.
    for path in sorted((root / name / "annotations").glob("*/*.parquet")):
        assert pq.read_schema(path).field("source").type == pa.string()
        written.extend(pq.read_table(path).to_pylist())
    assert sorted((r["annotation_id"], r["source"]) for r in written) == sorted(
        (r["annotation_id"], r["source"]) for r in pg_rows
    )


# ====================================================================================================================
# AC4: group_by=source
# ====================================================================================================================
def test_ac4_source_is_a_group_by_value():
    query = schemas.AnnotationCountsQuery(group_by=["source"])  # pyright: ignore[reportArgumentType]
    assert query.group_by == ["source"]


def test_ac4_group_by_still_rejects_unknown_columns():
    with pytest.raises(ValidationError):
        schemas.AnnotationCountsQuery(group_by=["sources"])  # pyright: ignore[reportArgumentType]


def test_ac4_openapi_group_by_enum_lists_source():
    spec = main_app.openapi()
    operation = spec["paths"][URL]["get"]
    (group_by,) = [p for p in operation["parameters"] if p["name"] == "group_by"]
    ref = group_by["schema"]["items"]["$ref"]
    enum = spec["components"]["schemas"][ref.rsplit("/", 1)[-1]]["enum"]
    # Story 064 added ``node``.
    assert sorted(enum) == ["mapping", "node", "source", "type", "value"]


@pytest.mark.anyio
async def test_ac4_counts_group_by_source(tmp_path: Path):
    root = _generation(tmp_path)
    _write(_annotations_dir(root) / "job-2" / "part.parquet", NEW_ROWS, NEW_SCHEMA)

    rows = await _counts(root, group_by=["source"])

    assert rows == [
        {
            "source": "ner@knowledgator/gliner-bi-base-v2.0",
            "mention_count": 3,
            "sentence_count": 3,
            "document_count": 2,
        },
        {"source": "core@en_core_web_trf-3.8.0", "mention_count": 2, "sentence_count": 2, "document_count": 2},
        {"source": "event@0.1.0", "mention_count": 1, "sentence_count": 1, "document_count": 1},
    ]


@pytest.mark.anyio
async def test_ac4_counts_group_by_type_and_source_with_type_filter(tmp_path: Path):
    root = _generation(tmp_path)
    _write(_annotations_dir(root) / "job-2" / "part.parquet", NEW_ROWS, NEW_SCHEMA)

    rows = await _counts(root, group_by=["value", "source"], type="entity")

    assert rows == [
        {
            "value": "PERSON",
            "source": "ner@knowledgator/gliner-bi-base-v2.0",
            "mention_count": 2,
            "sentence_count": 2,
            "document_count": 2,
        },
        {
            "value": "ORG",
            "source": "ner@knowledgator/gliner-bi-base-v2.0",
            "mention_count": 1,
            "sentence_count": 1,
            "document_count": 1,
        },
    ]


def test_ac4_route_counts_group_by_source(tmp_path: Path):
    root = _generation(tmp_path)
    _write(_annotations_dir(root) / "job-2" / "part.parquet", NEW_ROWS, NEW_SCHEMA)

    response = _client(root).get(URL, params={"group_by": "source"})

    assert response.status_code == 200, response.text
    assert response.json()["rows"] == [
        {
            "source": "ner@knowledgator/gliner-bi-base-v2.0",
            "mention_count": 3,
            "sentence_count": 3,
            "document_count": 2,
        },
        {"source": "core@en_core_web_trf-3.8.0", "mention_count": 2, "sentence_count": 2, "document_count": 2},
        {"source": "event@0.1.0", "mention_count": 1, "sentence_count": 1, "document_count": 1},
    ]


# ====================================================================================================================
# AC4: files written before this story are read with a null source
# ====================================================================================================================
@pytest.mark.anyio
async def test_ac4_mixed_old_and_new_files_group_old_rows_under_null_source(mixed_root: Path):
    rows = await _counts(mixed_root, group_by=["source"])

    assert rows == [
        {"source": None, "mention_count": 4, "sentence_count": 4, "document_count": 2},
        {
            "source": "ner@knowledgator/gliner-bi-base-v2.0",
            "mention_count": 3,
            "sentence_count": 3,
            "document_count": 2,
        },
        {"source": "core@en_core_web_trf-3.8.0", "mention_count": 2, "sentence_count": 2, "document_count": 2},
        {"source": "event@0.1.0", "mention_count": 1, "sentence_count": 1, "document_count": 1},
    ]


@pytest.mark.anyio
async def test_ac4_mixed_old_and_new_files_are_all_counted_by_type(mixed_root: Path):
    rows = await _counts(mixed_root, group_by=["type"])

    assert rows == [
        {"type": "entity", "mention_count": 6, "sentence_count": 6, "document_count": 4},
        {"type": "token", "mention_count": 3, "sentence_count": 3, "document_count": 3},
        {"type": "event", "mention_count": 1, "sentence_count": 1, "document_count": 1},
    ]


def test_ac4_route_mixed_old_and_new_files_group_by_source(mixed_root: Path):
    response = _client(mixed_root).get(URL, params=[("group_by", "type"), ("group_by", "source")])

    assert response.status_code == 200, response.text
    assert response.json()["rows"] == [
        {
            "type": "entity",
            "source": "ner@knowledgator/gliner-bi-base-v2.0",
            "mention_count": 3,
            "sentence_count": 3,
            "document_count": 2,
        },
        {"type": "entity", "source": None, "mention_count": 3, "sentence_count": 3, "document_count": 2},
        {
            "type": "token",
            "source": "core@en_core_web_trf-3.8.0",
            "mention_count": 2,
            "sentence_count": 2,
            "document_count": 2,
        },
        {"type": "event", "source": "event@0.1.0", "mention_count": 1, "sentence_count": 1, "document_count": 1},
        {"type": "token", "source": None, "mention_count": 1, "sentence_count": 1, "document_count": 1},
    ]


@pytest.mark.anyio
async def test_ac4_only_old_files_group_by_source_is_all_null(old_only_root: Path):
    rows = await _counts(old_only_root, group_by=["source"])

    assert rows == [{"source": None, "mention_count": 4, "sentence_count": 4, "document_count": 2}]


@pytest.mark.anyio
async def test_ac4_only_old_files_still_count_by_type(old_only_root: Path):
    rows = await _counts(old_only_root, group_by=["type"])

    assert rows == [
        {"type": "entity", "mention_count": 3, "sentence_count": 3, "document_count": 2},
        {"type": "token", "mention_count": 1, "sentence_count": 1, "document_count": 1},
    ]


def test_ac4_sources_table_of_only_old_files_has_a_null_source_column(old_only_root: Path):
    con = ibis.duckdb.connect()
    try:
        table = sources.annotations(con, old_only_root)
        assert table is not None
        assert "source" in table.columns
        rows = table.select("annotation_id", "source").to_pyarrow().to_pylist()
        assert len(rows) == len(OLD_ROWS)
        assert {r["source"] for r in rows} == {None}
    finally:
        con.disconnect()


def test_ac4_sources_table_of_mixed_files_has_every_row(mixed_root: Path):
    con = ibis.duckdb.connect()
    try:
        table = sources.annotations(con, mixed_root)
        assert table is not None
        rows = table.select("annotation_id", "source").to_pyarrow().to_pylist()
        by_id = {r["annotation_id"]: r["source"] for r in rows}
        assert len(rows) == len(by_id) == len(OLD_ROWS) + len(NEW_ROWS)
        assert {by_id[r["annotation_id"]] for r in OLD_ROWS} == {None}
        assert {r["annotation_id"]: by_id[r["annotation_id"]] for r in NEW_ROWS} == {
            r["annotation_id"]: r["source"] for r in NEW_ROWS
        }
    finally:
        con.disconnect()


def test_ac4_legacy_fixture_file_really_has_no_source_column(old_only_root: Path):
    """Guard: the old-file fixture must not carry the column, or the null-source tests prove nothing."""
    (path,) = _annotations_dir(old_only_root).rglob("*.parquet")
    assert "source" not in pq.read_schema(path).names
    assert duckdb.sql(f"SELECT count(*) FROM read_parquet('{path}')").fetchall() == [(len(OLD_ROWS),)]


# ====================================================================================================================
# AC3: annotations already stored keep their old source; no migration rewrites them
# ====================================================================================================================
def test_ac3_adapters_round_trip_keeps_a_legacy_source_unchanged():
    doc = _doc("legacy-1")
    legacy_ids = {a.id for a in doc.text.annotations if a.source == "ner"}
    assert legacy_ids

    db_model = document_to_db(doc)
    assert {a.source for a in db_model.text.annotations if a.id in legacy_ids} == {"ner"}

    emb = HalfVector(np.zeros(128, dtype=np.float32))
    db_model.text.embedding = emb
    for a in db_model.text.annotations:
        a.embedding = emb
    restored = db_to_document(db_model)

    assert {a.id: a.source for a in restored.text.annotations} == {a.id: a.source for a in doc.text.annotations}


def test_ac3_snapshot_writes_a_legacy_source_as_is(tmp_path: Path):
    doc = _doc("legacy-2")

    path = snapshots.write_batch_snapshot(tmp_path, 8, [doc])

    assert path is not None
    rows = pq.read_table(path).to_pylist()
    legacy = [r for r in rows if r["content"] == "Bob" and r["type"] == "entity"]
    assert [r["source"] for r in legacy] == ["ner"]
    assert json.loads(legacy[0]["metadata_json"]) == {}
