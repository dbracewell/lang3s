"""Story 057-analytics-drop-job-id: analytics counts the corpus as one set of documents, not a set of jobs.

Interface under test (agreed design), package ``lang3s.services.domain.analytics``:

- Story 081 removed ``GET /analytics/annotations/counts`` (and with it this story's ``job_id`` validation checks): the
  counts here group the rows ``sources.annotations`` reads (see ``_counts``), and the route checks use
  ``GET /analytics/counts`` by ontology node (see ``ONTOLOGY``).
- ``snapshots.publish_job_snapshot(root, 42)`` moves ``_staging/job_id=42/`` (staging name unchanged) with one
  ``os.rename`` to ``annotations/job-42/`` and returns that path. Since story 058 that ``annotations/`` lives in the
  current snapshot generation (``<root>/gen-0001/`` for a root without ``CURRENT``; see
  ``test_analytics_generations.py``).
- ``sources.annotations`` reads ``annotations/*/*.parquet`` with ``hive_partitioning=False``: no ``job_id`` column,
  and snapshots published before this story under ``annotations/job_id=N/`` are still counted.
- Count rows hold the group columns then ``mention_count``, ``sentence_count`` and ``document_count``. Row ``i`` of a
  ``_write_parquet`` job ``N`` sits in sentence ``jN-s{i}`` of document ``jN-d{i % 2}``; each ``_doc`` document is
  one sentence.

No models, GPU, network or database are used.
"""

from collections import Counter
from pathlib import Path
from typing import Any

import pyarrow as pa
import pyarrow.parquet as pq
import pytest
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.testclient import TestClient
from ibis.backends.duckdb import Backend as DuckDBBackend

from lang3s.nlp.schema import Document
from lang3s.services.apps.main import global_coded_exception_handler, validation_exception_handler
from lang3s.services.common.exceptions import CodedException
from lang3s.services.common.security import AuthedUser, require_auth
from lang3s.services.domain.analytics import snapshots, sources
from lang3s.services.domain.analytics.repository import AnalyticsRepository, get_analytics_repository
from lang3s.services.domain.analytics.router import analytics_router
from lang3s.services.domain.analytics.runner import DuckDBRunner
from lang3s.services.domain.analytics.snapshots import ANNOTATION_SCHEMA
from lang3s.services.domain.metadata.router import get_metadata_repository
from lang3s.services.domain.ontology import schemas as ontology_schemas
from lang3s.services.domain.ontology.router import get_ontology_repository

# (node_id, path, name, mapping): the ``m1`` rows of every job count toward ``ALL.Person`` and ``ALL``.
ONTOLOGY: list[tuple[int, str, str, str | None]] = [(1, "ALL", "ALL", None), (2, "ALL.Person", "Person", "m1")]


class _OntologyRepository:
    """Stands in for the ontology repository the counts route injects."""

    async def nodes_with_mappings(self, paths: list[str] | None = None) -> list[ontology_schemas.OntologyNodeMapping]:
        return [ontology_schemas.OntologyNodeMapping(*row) for row in ONTOLOGY]


class _NoMetadataRepository:
    """Stands in for the metadata repository the counts route injects (story 077); no database is used."""

    async def exists(self, source: Any, name: str) -> bool:
        return False


USER = AuthedUser(user_id="user-1", role="user", permissions={})
URL = "/analytics/query"
COUNTS_PARAMS = {"category": "annotation", "value": "mention_count"}

Spec = list[tuple[str | None, str | None, str | None, int]]

JOB_1: Spec = [("entity", "PERSON", "m1", 3), ("token", "the", None, 1)]
JOB_2: Spec = [("entity", "PERSON", "m1", 1), ("entity", "ORG", None, 2), ("token", "the", None, 2)]


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


# --------------------------------------------------------------------------------------------------------------------
# Fixture helpers
# --------------------------------------------------------------------------------------------------------------------
def _write_parquet(path: Path, job_id: int, spec: Spec) -> None:
    columns: dict[str, list[Any]] = {name: [] for name in ANNOTATION_SCHEMA.names}
    i = 0
    for type_, value, mapping, n in spec:
        for _ in range(n):
            columns["annotation_id"].append(f"j{job_id}-a{i}")
            columns["document_id"].append(f"j{job_id}-d{i % 2}")
            columns["sentence_id"].append(f"j{job_id}-s{i}")
            columns["type"].append(type_)
            columns["value"].append(value)
            columns["mapping"].append(mapping)
            columns["content"].append(f"content {i}")
            columns["normalized"].append(f"normalized {i}")
            columns["metadata_json"].append("{}")
            columns["source"].append(None)
            i += 1
    path.parent.mkdir(parents=True, exist_ok=True)
    pq.write_table(pa.Table.from_pydict(columns, schema=ANNOTATION_SCHEMA), path)


def _doc(doc_id: str, entities: list[str]) -> Document:
    """A one-sentence document with one entity annotation per value in ``entities`` (plus its sentence)."""
    text_content = " ".join(entities) + "."
    doc = Document.create_text_document(document_id=doc_id, document_title=doc_id, text_content=text_content)
    text = doc.text
    text.add_annotation(
        start=0,
        end=len(entities),
        type_="sentence",
        value="sentence",
        content=text_content,
        source="t",
        sentence_index=0,
    )
    for i, value in enumerate(entities):
        text.add_annotation(
            start=i, end=i + 1, type_="entity", value=value, content=value, source="t", sentence_index=0
        )
    return doc


async def _counts(root: Path, *, group_by: list[str], type: str | None = None) -> list[dict[str, Any]]:
    """Count the annotation rows that ``sources.annotations`` reads from ``root``, per ``group_by`` group.

    The table is read once through the shared ``DuckDBRunner``. ``type`` keeps only the rows of that type. Each row
    holds the group columns then ``mention_count``, ``sentence_count`` (distinct ``document_id`` and ``sentence_id``
    pairs) and ``document_count``, sorted by ``mention_count`` descending, then the group columns ascending with nulls
    last.
    """

    def read(con: DuckDBBackend) -> list[dict[str, Any]]:
        table = sources.annotations(con, root)
        return [] if table is None else table.to_pyarrow().to_pylist()

    mentions: Counter[tuple[Any, ...]] = Counter()
    sentences: dict[tuple[Any, ...], set[tuple[Any, Any]]] = {}
    documents: dict[tuple[Any, ...], set[Any]] = {}
    for record in await DuckDBRunner().run(read):
        if type is not None and record["type"] != type:
            continue
        key = tuple(record[column] for column in group_by)
        mentions[key] += 1
        sentences.setdefault(key, set()).add((record["document_id"], record["sentence_id"]))
        documents.setdefault(key, set()).add(record["document_id"])
    ordered = sorted(mentions, key=lambda key: (-mentions[key], [(v is None, "" if v is None else v) for v in key]))
    return [
        {
            **dict(zip(group_by, key, strict=True)),
            "mention_count": mentions[key],
            "sentence_count": len(sentences[key]),
            "document_count": len(documents[key]),
        }
        for key in ordered
    ]


def _client(root: Path) -> TestClient:
    app = FastAPI()

    @app.exception_handler(CodedException)
    async def _coded(request: Request, exc: CodedException):
        return await global_coded_exception_handler(request, exc)

    app.add_exception_handler(RequestValidationError, validation_exception_handler)  # type: ignore[arg-type]
    app.include_router(analytics_router)
    app.dependency_overrides[require_auth] = lambda: USER
    app.dependency_overrides[get_analytics_repository] = lambda: AnalyticsRepository(root)
    app.dependency_overrides[get_ontology_repository] = _OntologyRepository
    app.dependency_overrides[get_metadata_repository] = _NoMetadataRepository
    return TestClient(app, raise_server_exceptions=False)


def _items(response: Any) -> list[tuple[str, int]]:
    """The ``(display, value)`` pairs of a 200 ``GET /analytics/query`` response."""
    assert response.status_code == 200, response.text
    return [(item["display"], item["value"]) for item in response.json()["items"]]


@pytest.fixture
def root(tmp_path: Path) -> Path:
    _write_parquet(tmp_path / "annotations" / "job-1" / "part.parquet", 1, JOB_1)
    _write_parquet(tmp_path / "annotations" / "job-2" / "part.parquet", 2, JOB_2)
    return tmp_path


# --------------------------------------------------------------------------------------------------------------------
# AC2: publish to annotations/job-N/ with one rename; read annotations/*/*.parquet without Hive partitioning
# --------------------------------------------------------------------------------------------------------------------
def test_ac2_publish_creates_job_dash_n_not_hive_partition(tmp_path: Path):
    staged = snapshots.write_batch_snapshot(tmp_path, 42, [_doc("d1", ["PERSON"])])
    assert staged is not None
    assert Path(staged).parent == tmp_path / "_staging" / "job_id=42"

    dest = snapshots.publish_job_snapshot(tmp_path, 42)

    # Story 058: with no CURRENT and nothing published, the first publish goes into generation gen-0001.
    published = tmp_path / "gen-0001" / "annotations"
    assert dest is not None
    assert Path(dest) == published / "job-42"
    assert (published / "job-42" / Path(staged).name).is_file()
    assert not (published / "job_id=42").exists()
    assert not (tmp_path / "_staging" / "job_id=42").exists()


def test_ac2_publish_is_one_directory_rename(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    # Story 058: a root that already has a valid CURRENT, so no legacy migration or first-generation setup happens.
    (tmp_path / "gen-0001").mkdir()
    (tmp_path / "CURRENT").write_text("gen-0001\n")
    snapshots.write_batch_snapshot(tmp_path, 42, [_doc("d1", ["PERSON"])])
    snapshots.write_batch_snapshot(tmp_path, 42, [_doc("d2", ["ORG"])])
    calls: list[tuple[Any, Any]] = []
    real_rename = snapshots.os.rename

    def recording_rename(src: Any, dst: Any, *args: Any, **kwargs: Any) -> None:
        calls.append((src, dst))
        real_rename(src, dst, *args, **kwargs)

    monkeypatch.setattr(snapshots.os, "rename", recording_rename)

    snapshots.publish_job_snapshot(tmp_path, 42)

    assert [(Path(src), Path(dst)) for src, dst in calls] == [
        (tmp_path / "_staging" / "job_id=42", tmp_path / "gen-0001" / "annotations" / "job-42")
    ]


def test_ac2_publish_onto_non_empty_job_dash_n_raises(tmp_path: Path):
    # Story 058: the conflicting job-42 lives in the current generation.
    existing = tmp_path / "gen-0001" / "annotations" / "job-42"
    _write_parquet(existing / "old.parquet", 42, [("entity", "X", None, 1)])
    (tmp_path / "CURRENT").write_text("gen-0001\n")
    snapshots.write_batch_snapshot(tmp_path, 42, [_doc("d1", ["PERSON"])])

    with pytest.raises(OSError):
        snapshots.publish_job_snapshot(tmp_path, 42)

    assert [p.name for p in existing.iterdir()] == ["old.parquet"]


def test_ac2_publish_with_nothing_staged_returns_none(tmp_path: Path):
    assert snapshots.publish_job_snapshot(tmp_path, 42) is None
    assert not (tmp_path / "annotations").exists() or list((tmp_path / "annotations").iterdir()) == []


@pytest.mark.anyio
async def test_ac2_ac5_staged_but_unpublished_job_is_not_counted(tmp_path: Path):
    snapshots.write_batch_snapshot(tmp_path, 1, [_doc("d1", ["PERSON", "PERSON"])])
    snapshots.publish_job_snapshot(tmp_path, 1)
    snapshots.write_batch_snapshot(tmp_path, 2, [_doc("d2", ["PERSON", "ORG", "ORG"])])

    assert await _counts(tmp_path, group_by=["type", "value"], type="entity") == [
        {"type": "entity", "value": "PERSON", "mention_count": 2, "sentence_count": 1, "document_count": 1},
    ]


# --------------------------------------------------------------------------------------------------------------------
# AC5: counts across files from two jobs are summed over the corpus
# --------------------------------------------------------------------------------------------------------------------
@pytest.mark.anyio
async def test_ac5_counts_sum_over_two_published_jobs_fixture(root: Path):
    assert await _counts(root, group_by=["type", "value"]) == [
        {"type": "entity", "value": "PERSON", "mention_count": 4, "sentence_count": 4, "document_count": 3},
        {"type": "token", "value": "the", "mention_count": 3, "sentence_count": 3, "document_count": 3},
        {"type": "entity", "value": "ORG", "mention_count": 2, "sentence_count": 2, "document_count": 2},
    ]


@pytest.mark.anyio
async def test_ac5_counts_sum_over_two_jobs_published_by_the_snapshot_writer(tmp_path: Path):
    snapshots.write_batch_snapshot(tmp_path, 1, [_doc("a1", ["PERSON", "ORG"])])
    snapshots.write_batch_snapshot(tmp_path, 1, [_doc("a2", ["PERSON"])])
    snapshots.write_batch_snapshot(tmp_path, 2, [_doc("b1", ["PERSON", "LOC"])])
    # Story 058: both jobs are published into the first generation, gen-0001.
    assert snapshots.publish_job_snapshot(tmp_path, 1) == tmp_path / "gen-0001" / "annotations" / "job-1"
    assert snapshots.publish_job_snapshot(tmp_path, 2) == tmp_path / "gen-0001" / "annotations" / "job-2"

    # Each written document is one sentence: a1 (PERSON, ORG), a2 (PERSON) and b1 (PERSON, LOC).
    assert await _counts(tmp_path, group_by=["value"], type="entity") == [
        {"value": "PERSON", "mention_count": 3, "sentence_count": 3, "document_count": 3},
        {"value": "LOC", "mention_count": 1, "sentence_count": 1, "document_count": 1},
        {"value": "ORG", "mention_count": 1, "sentence_count": 1, "document_count": 1},
    ]
    assert await _counts(tmp_path, group_by=["type"]) == [
        {"type": "entity", "mention_count": 5, "sentence_count": 3, "document_count": 3},
        {"type": "sentence", "mention_count": 3, "sentence_count": 3, "document_count": 3},
    ]


def test_ac5_route_counts_sum_over_two_jobs(root: Path):
    response = _client(root).get(URL, params=COUNTS_PARAMS)
    # m1 is 3 rows of job 1 and 1 row of job 2.
    assert _items(response) == [("Person", 4)]


# --------------------------------------------------------------------------------------------------------------------
# AC3 / AC5: snapshots published before this story (annotations/job_id=N/) are still counted, alone and mixed
# --------------------------------------------------------------------------------------------------------------------
@pytest.mark.anyio
async def test_ac3_legacy_job_id_dir_alone_is_counted(tmp_path: Path):
    _write_parquet(tmp_path / "annotations" / "job_id=42" / "part.parquet", 42, JOB_2)

    assert await _counts(tmp_path, group_by=["type"]) == [
        {"type": "entity", "mention_count": 3, "sentence_count": 3, "document_count": 2},
        {"type": "token", "mention_count": 2, "sentence_count": 2, "document_count": 2},
    ]


@pytest.mark.anyio
async def test_ac3_ac5_old_and_new_dir_names_are_counted_together(tmp_path: Path):
    _write_parquet(tmp_path / "annotations" / "job_id=42" / "part.parquet", 42, JOB_1)
    _write_parquet(tmp_path / "annotations" / "job-43" / "part.parquet", 43, JOB_2)

    assert await _counts(tmp_path, group_by=["type", "value"]) == [
        {"type": "entity", "value": "PERSON", "mention_count": 4, "sentence_count": 4, "document_count": 3},
        {"type": "token", "value": "the", "mention_count": 3, "sentence_count": 3, "document_count": 3},
        {"type": "entity", "value": "ORG", "mention_count": 2, "sentence_count": 2, "document_count": 2},
    ]


@pytest.mark.anyio
async def test_ac3_ac5_legacy_dir_and_newly_published_job_are_counted_together(tmp_path: Path):
    _write_parquet(tmp_path / "annotations" / "job_id=42" / "part.parquet", 42, [("entity", "PERSON", "m1", 2)])
    snapshots.write_batch_snapshot(tmp_path, 43, [_doc("d1", ["PERSON", "ORG"])])
    snapshots.publish_job_snapshot(tmp_path, 43)

    assert await _counts(tmp_path, group_by=["value"], type="entity") == [
        {"value": "PERSON", "mention_count": 3, "sentence_count": 3, "document_count": 3},
        {"value": "ORG", "mention_count": 1, "sentence_count": 1, "document_count": 1},
    ]
    # Story 058: the publish first migrated the legacy root annotations/ into gen-0001/.
    assert not (tmp_path / "annotations").exists()
    assert sorted(p.name for p in (tmp_path / "gen-0001" / "annotations").iterdir()) == ["job-43", "job_id=42"]


def test_ac3_ac5_route_counts_old_and_new_dir_names_together(tmp_path: Path):
    _write_parquet(tmp_path / "annotations" / "job_id=42" / "part.parquet", 42, JOB_1)
    _write_parquet(tmp_path / "annotations" / "job-43" / "part.parquet", 43, JOB_2)

    response = _client(tmp_path).get(URL, params=COUNTS_PARAMS)

    # m1 is 3 rows of the legacy job_id=42 directory and 1 row of job-43.
    assert _items(response) == [("Person", 4)]
