"""Story 057-analytics-drop-job-id: analytics counts the corpus as one set of documents, not a set of jobs.

Interface under test (agreed design), package ``lang3s.services.domain.analytics``:

- ``schemas.AnnotationGroupBy`` is ``Literal["type", "mapping", "value"]``; ``schemas.AnnotationFilter`` has only
  ``type``; ``schemas.AnnotationCountsQuery`` forbids extra fields, so ``job_id`` as a filter or a ``group_by`` value
  fails validation and ``GET /analytics/annotations/counts`` answers 422 with an ``ErrorDetail``.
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

from pathlib import Path
from typing import Any, get_args

import pyarrow as pa
import pyarrow.parquet as pq
import pytest
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.testclient import TestClient
from pydantic import ValidationError

from lang3s.nlp.schema import Document
from lang3s.services.apps.main import app as main_app
from lang3s.services.apps.main import global_coded_exception_handler, validation_exception_handler
from lang3s.services.common.exceptions import CodedException
from lang3s.services.common.security import AuthedUser, require_auth
from lang3s.services.domain.analytics import schemas, snapshots
from lang3s.services.domain.analytics.repository import AnalyticsRepository, get_analytics_repository
from lang3s.services.domain.analytics.router import analytics_router
from lang3s.services.domain.analytics.snapshots import ANNOTATION_SCHEMA
from lang3s.services.domain.ontology.router import get_ontology_repository


class _NoMappingsOntologyRepository:
    """Stands in for the ontology repository the counts route injects (story 064); there are no mappings."""

    async def mapping_nodes(self) -> list[tuple[str, int, str]]:
        return []


USER = AuthedUser(user_id="user-1", role="user", permissions={})
URL = "/analytics/annotations/counts"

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


def _assert_error_detail_422(response: Any) -> None:
    assert response.status_code == 422, response.text
    body = response.json()
    assert body["code"] == 422
    assert body["reason"] == "validation_error"
    assert isinstance(body["detail"], str)
    assert "rows" not in body


def _openapi_operation() -> dict[str, Any]:
    return main_app.openapi()["paths"][URL]["get"]


@pytest.fixture
def root(tmp_path: Path) -> Path:
    _write_parquet(tmp_path / "annotations" / "job-1" / "part.parquet", 1, JOB_1)
    _write_parquet(tmp_path / "annotations" / "job-2" / "part.parquet", 2, JOB_2)
    return tmp_path


# --------------------------------------------------------------------------------------------------------------------
# AC1 / AC5: job_id is neither a group_by value nor a filter -> 422 with ErrorDetail
# --------------------------------------------------------------------------------------------------------------------
def test_ac1_group_by_values_are_type_mapping_value_and_source():
    # Story 060 added ``source`` and story 064 added ``node``; ``job_id`` is still not a group_by value.
    assert set(get_args(schemas.AnnotationGroupBy.__value__)) == {"type", "mapping", "value", "source", "node"}


def test_ac1_annotation_filter_has_no_job_id():
    # Story 065 added the ``node`` filter.
    assert set(schemas.AnnotationFilter.model_fields) == {"type", "node"}
    assert "job_id" not in schemas.AnnotationCountsQuery.model_fields


@pytest.mark.parametrize(
    "kwargs",
    [
        {"group_by": ["job_id"]},
        {"group_by": ["type", "job_id"]},
        {"group_by": ["type"], "job_id": 3},
        {"group_by": ["type"], "type": "entity", "job_id": 1},
    ],
)
def test_ac1_schema_rejects_job_id(kwargs: dict[str, Any]):
    with pytest.raises(ValidationError):
        schemas.AnnotationCountsQuery(**kwargs)


@pytest.mark.parametrize(
    "params",
    [
        [("group_by", "type"), ("job_id", "3")],
        [("group_by", "type"), ("type", "entity"), ("job_id", "1")],
        [("group_by", "job_id")],
        [("group_by", "type"), ("group_by", "job_id")],
        [("group_by", "job_id"), ("group_by", "value")],
    ],
)
def test_ac1_ac5_route_rejects_job_id_with_error_detail(root: Path, params: list[tuple[str, str]]):
    _assert_error_detail_422(_client(root).get(URL, params=params))


# AnnotationCountsQuery forbids extra fields, so the route rejects any unknown query parameter (an empty job_id
# or an arbitrary name), not only the job_id values above.
@pytest.mark.parametrize(
    "params",
    [
        [("group_by", "type"), ("job_id", "")],
        [("group_by", "type"), ("foo", "bar")],
    ],
)
def test_ac1_ac5_route_rejects_any_unknown_query_param_with_error_detail(root: Path, params: list[tuple[str, str]]):
    _assert_error_detail_422(_client(root).get(URL, params=params))


def test_ac1_route_still_accepts_the_remaining_params(root: Path):
    response = _client(root).get(URL, params=[("group_by", "type"), ("type", "entity"), ("limit", "5")])
    assert response.status_code == 200, response.text
    assert response.json() == {
        "rows": [{"type": "entity", "mention_count": 6, "sentence_count": 6, "document_count": 4}]
    }


def test_ac1_openapi_parameters_have_no_job_id():
    operation = _openapi_operation()
    assert operation["operationId"] == "analyticsAnnotationCounts"
    assert [p["name"] for p in operation["parameters"]] == ["group_by", "type", "node", "limit", "node_depth"]


def test_ac1_openapi_group_by_enum_has_no_job_id():
    spec = main_app.openapi()
    (group_by,) = [p for p in _openapi_operation()["parameters"] if p["name"] == "group_by"]
    ref = group_by["schema"]["items"]["$ref"]
    enum = spec["components"]["schemas"][ref.rsplit("/", 1)[-1]]["enum"]
    assert sorted(enum) == ["mapping", "node", "source", "type", "value"]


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
    response = _client(root).get(URL, params={"group_by": "type"})
    assert response.status_code == 200, response.text
    assert response.json() == {
        "rows": [
            {"type": "entity", "mention_count": 6, "sentence_count": 6, "document_count": 4},
            {"type": "token", "mention_count": 3, "sentence_count": 3, "document_count": 3},
        ]
    }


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

    response = _client(tmp_path).get(URL, params={"group_by": "type"})

    assert response.status_code == 200, response.text
    assert response.json() == {
        "rows": [
            {"type": "entity", "mention_count": 6, "sentence_count": 6, "document_count": 4},
            {"type": "token", "mention_count": 3, "sentence_count": 3, "document_count": 3},
        ]
    }


def test_ac3_mixed_layout_route_rejects_job_id_group_by(tmp_path: Path):
    # Even with a legacy job_id=N directory on disk, job_id is never exposed as a grouping column.
    _write_parquet(tmp_path / "annotations" / "job_id=42" / "part.parquet", 42, JOB_1)
    _write_parquet(tmp_path / "annotations" / "job-43" / "part.parquet", 43, JOB_2)

    _assert_error_detail_422(_client(tmp_path).get(URL, params={"group_by": "job_id"}))
