"""Story 051-analytics-annotation-counts-api: chart-ready annotation counts from published Parquet snapshots.

Interface under test (agreed design), package ``lang3s.services.domain.analytics``:

- ``schemas.AnnotationCountsQuery``: ``group_by`` (1 to 3 distinct values of ``type``, ``mapping``, ``value``), an
  optional ``type`` filter, ``limit`` (1 to 1000, default 100). Story 057 dropped ``job_id`` as a group-by value and
  as a filter: the corpus is counted as one set of documents.
  ``schemas.AnnotationCountsResponse``: ``rows: list[dict[str, str | int | None]]``.
- ``repository.AnalyticsRepository(root)``: ``await annotation_counts(query)`` reads ``root/annotations/*/*.parquet``
  (no Hive partitioning) with Ibis + DuckDB in a worker thread. Rows have one key per ``group_by`` column, in
  requested order, plus ``mention_count``, ``sentence_count`` and ``document_count``; sorted by ``mention_count``
  desc, then the group-by columns ascending (nulls last); then ``limit``. No published files -> ``rows == []``.
  ``repository.get_analytics_repository()`` builds one from ``config.analytics_data_dir``.
- ``router.analytics_router``: ``GET /analytics/annotations/counts`` (operation id ``analyticsAnnotationCounts``),
  authenticated, no permission check.

Fixture data (``annotations/job-N/part.parquet``; tuples are ``(type, value, mapping)`` x count)::

    job 1: (entity, PERSON, m1) x3, (entity, ORG, None) x2, (token, the, None) x1               -> 6 rows
    job 2: (entity, PERSON, m1) x1, (entity, LOC, m2) x2, (token, the, None) x2, (token, a, None) x1 -> 6 rows
    job 3: (entity, ORG, None) x1, (token, the, None) x1, (event, None, None) x1                -> 3 rows
    _staging/job_id=99: (entity, PERSON, m1) x10  (unpublished: must never be counted)

Row ``i`` of job ``N`` sits in sentence ``jN-s{i}`` of document ``jN-d{i % 2}``, so every row is its own sentence
(``sentence_count == mention_count``) and a run of two or more rows of one job spans both of its documents.

No models, GPU, network or database are used.
"""

import asyncio
import threading
from pathlib import Path
from typing import Any

import pyarrow as pa
import pyarrow.parquet as pq
import pytest
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.testclient import TestClient
from pydantic import ValidationError

from lang3s.core.config import config
from lang3s.services.apps.main import app as main_app
from lang3s.services.apps.main import global_coded_exception_handler, validation_exception_handler
from lang3s.services.common.exceptions import CodedException
from lang3s.services.common.security import AuthedUser, require_auth
from lang3s.services.domain.analytics import repository as analytics_repository_module
from lang3s.services.domain.analytics.repository import AnalyticsRepository, get_analytics_repository
from lang3s.services.domain.analytics.router import analytics_router
from lang3s.services.domain.analytics.schemas import AnnotationCountsQuery, AnnotationCountsResponse
from lang3s.services.domain.analytics.snapshots import ANNOTATION_SCHEMA
from lang3s.services.domain.ontology.router import get_ontology_repository


class _NoMappingsOntologyRepository:
    """Stands in for the ontology repository the counts route injects (story 064); there are no mappings."""

    async def mapping_nodes(self) -> list[tuple[str, int, str]]:
        return []


USER = AuthedUser(user_id="user-1", role="user", permissions={})
URL = "/analytics/annotations/counts"

Spec = list[tuple[str | None, str | None, str | None, int]]

JOBS: dict[int, Spec] = {
    1: [("entity", "PERSON", "m1", 3), ("entity", "ORG", None, 2), ("token", "the", None, 1)],
    2: [("entity", "PERSON", "m1", 1), ("entity", "LOC", "m2", 2), ("token", "the", None, 2), ("token", "a", None, 1)],
    3: [("entity", "ORG", None, 1), ("token", "the", None, 1), ("event", None, None, 1)],
}
STAGING: dict[int, Spec] = {99: [("entity", "PERSON", "m1", 10)]}


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


# --------------------------------------------------------------------------------------------------------------------
# Fixture helpers
# --------------------------------------------------------------------------------------------------------------------
def _write_parquet(path: Path, job_id: int, spec: Spec) -> None:
    """Write one Parquet file with the snapshot schema (it has no ``job_id`` column)."""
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


def _populate(root: Path, jobs: dict[int, Spec] = JOBS, staging: dict[int, Spec] = STAGING) -> Path:
    for job_id, spec in jobs.items():
        _write_parquet(root / "annotations" / f"job-{job_id}" / "part.parquet", job_id, spec)
    for job_id, spec in staging.items():
        _write_parquet(root / "_staging" / f"job_id={job_id}" / "part.parquet", job_id, spec)
    return root


@pytest.fixture
def root(tmp_path: Path) -> Path:
    return _populate(tmp_path)


def _query(**kwargs: Any) -> AnnotationCountsQuery:
    return AnnotationCountsQuery(**kwargs)


async def _counts(root: Path, **kwargs: Any) -> list[dict[str, Any]]:
    response = await AnalyticsRepository(root).annotation_counts(_query(**kwargs))
    assert isinstance(response, AnnotationCountsResponse)
    return response.rows


def _client(root: Path, *, authed: bool = True) -> TestClient:
    app = FastAPI()

    @app.exception_handler(CodedException)
    async def _coded(request: Request, exc: CodedException):
        return await global_coded_exception_handler(request, exc)

    app.add_exception_handler(RequestValidationError, validation_exception_handler)  # type: ignore[arg-type]
    app.include_router(analytics_router)
    if authed:
        app.dependency_overrides[require_auth] = lambda: USER
    app.dependency_overrides[get_analytics_repository] = lambda: AnalyticsRepository(root)
    app.dependency_overrides[get_ontology_repository] = _NoMappingsOntologyRepository
    return TestClient(app, raise_server_exceptions=False)


def _assert_validation_error(response: Any) -> None:
    assert response.status_code == 422, response.text
    body = response.json()
    assert body["code"] == 422
    assert body["reason"] == "validation_error"
    assert isinstance(body["detail"], str)


# --------------------------------------------------------------------------------------------------------------------
# AC1: repository built from config (the lazy-import checks live in test_analytics_lazy_import.py)
# --------------------------------------------------------------------------------------------------------------------
@pytest.mark.anyio
async def test_ac1_get_analytics_repository_reads_config_analytics_data_dir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    # Story 073: analytics_data_dir is computed as root_dir / "analytics", so point root_dir at tmp_path.
    root = _populate(tmp_path / "analytics")
    monkeypatch.setattr(config, "root_dir", tmp_path)
    assert config.analytics_data_dir == root
    repo = get_analytics_repository()
    assert isinstance(repo, AnalyticsRepository)
    response = await repo.annotation_counts(_query(group_by=["type"]))
    assert response.rows == [
        {"type": "entity", "mention_count": 9, "sentence_count": 9, "document_count": 5},
        {"type": "token", "mention_count": 5, "sentence_count": 5, "document_count": 4},
        {"type": "event", "mention_count": 1, "sentence_count": 1, "document_count": 1},
    ]


# --------------------------------------------------------------------------------------------------------------------
# AC2 / AC7: counts, filters, sort order and limit (repository)
# --------------------------------------------------------------------------------------------------------------------
@pytest.mark.anyio
async def test_ac2_counts_grouped_by_type(root: Path):
    assert await _counts(root, group_by=["type"]) == [
        {"type": "entity", "mention_count": 9, "sentence_count": 9, "document_count": 5},
        {"type": "token", "mention_count": 5, "sentence_count": 5, "document_count": 4},
        {"type": "event", "mention_count": 1, "sentence_count": 1, "document_count": 1},
    ]


@pytest.mark.anyio
async def test_ac2_counts_grouped_by_type_and_value_with_ties_and_nulls(root: Path):
    # Ties on mention_count 4 and mention_count 1 break on type ascending.
    assert await _counts(root, group_by=["type", "value"]) == [
        {"type": "entity", "value": "PERSON", "mention_count": 4, "sentence_count": 4, "document_count": 3},
        {"type": "token", "value": "the", "mention_count": 4, "sentence_count": 4, "document_count": 4},
        {"type": "entity", "value": "ORG", "mention_count": 3, "sentence_count": 3, "document_count": 3},
        {"type": "entity", "value": "LOC", "mention_count": 2, "sentence_count": 2, "document_count": 2},
        {"type": "event", "value": None, "mention_count": 1, "sentence_count": 1, "document_count": 1},
        {"type": "token", "value": "a", "mention_count": 1, "sentence_count": 1, "document_count": 1},
    ]


@pytest.mark.anyio
async def test_ac2_counts_span_every_published_job_and_are_ints(root: Path):
    rows = await _counts(root, group_by=["type"])
    assert sum(row["mention_count"] for row in rows) == 15
    assert all(type(row["type"]) is str for row in rows)
    assert all(type(row[key]) is int for row in rows for key in ("mention_count", "sentence_count", "document_count"))


@pytest.mark.anyio
async def test_ac2_counts_grouped_by_mapping_include_null_group(root: Path):
    assert await _counts(root, group_by=["mapping"]) == [
        {"mapping": None, "mention_count": 9, "sentence_count": 9, "document_count": 6},
        {"mapping": "m1", "mention_count": 4, "sentence_count": 4, "document_count": 3},
        {"mapping": "m2", "mention_count": 2, "sentence_count": 2, "document_count": 2},
    ]


@pytest.mark.anyio
async def test_ac2_sort_ties_put_nulls_last(tmp_path: Path):
    _populate(tmp_path, jobs={3: JOBS[3]}, staging={})
    assert await _counts(tmp_path, group_by=["value"]) == [
        {"value": "ORG", "mention_count": 1, "sentence_count": 1, "document_count": 1},
        {"value": "the", "mention_count": 1, "sentence_count": 1, "document_count": 1},
        {"value": None, "mention_count": 1, "sentence_count": 1, "document_count": 1},
    ]


@pytest.mark.anyio
async def test_ac2_sort_ties_on_second_group_by_column_put_nulls_last(tmp_path: Path):
    # mention_count and the first group_by column (type) tie, so the second column (value) decides: non-null first.
    _populate(tmp_path, jobs={1: [("entity", None, None, 1), ("entity", "ORG", None, 1)]}, staging={})
    assert await _counts(tmp_path, group_by=["type", "value"]) == [
        {"type": "entity", "value": "ORG", "mention_count": 1, "sentence_count": 1, "document_count": 1},
        {"type": "entity", "value": None, "mention_count": 1, "sentence_count": 1, "document_count": 1},
    ]


@pytest.mark.anyio
async def test_ac2_sort_ties_on_second_group_by_column_are_ascending(tmp_path: Path):
    # mention_count and type tie; the non-null second column (value) breaks the tie ascending, with null still last.
    spec: Spec = [("entity", "PERSON", None, 1), ("entity", None, None, 1), ("entity", "LOC", None, 1)]
    _populate(tmp_path, jobs={1: spec}, staging={})
    assert await _counts(tmp_path, group_by=["type", "value"]) == [
        {"type": "entity", "value": "LOC", "mention_count": 1, "sentence_count": 1, "document_count": 1},
        {"type": "entity", "value": "PERSON", "mention_count": 1, "sentence_count": 1, "document_count": 1},
        {"type": "entity", "value": None, "mention_count": 1, "sentence_count": 1, "document_count": 1},
    ]


@pytest.mark.anyio
async def test_ac2_sort_ties_follow_requested_group_by_order(root: Path):
    # The mention_count-1 tie is (event, None) vs (token, "a"): type-first puts event first, value-first puts "a" first
    # (nulls last).
    by_type_then_value = await _counts(root, group_by=["type", "value"])
    assert by_type_then_value == [
        {"type": "entity", "value": "PERSON", "mention_count": 4, "sentence_count": 4, "document_count": 3},
        {"type": "token", "value": "the", "mention_count": 4, "sentence_count": 4, "document_count": 4},
        {"type": "entity", "value": "ORG", "mention_count": 3, "sentence_count": 3, "document_count": 3},
        {"type": "entity", "value": "LOC", "mention_count": 2, "sentence_count": 2, "document_count": 2},
        {"type": "event", "value": None, "mention_count": 1, "sentence_count": 1, "document_count": 1},
        {"type": "token", "value": "a", "mention_count": 1, "sentence_count": 1, "document_count": 1},
    ]
    by_value_then_type = await _counts(root, group_by=["value", "type"])
    assert by_value_then_type == [
        {"value": "PERSON", "type": "entity", "mention_count": 4, "sentence_count": 4, "document_count": 3},
        {"value": "the", "type": "token", "mention_count": 4, "sentence_count": 4, "document_count": 4},
        {"value": "ORG", "type": "entity", "mention_count": 3, "sentence_count": 3, "document_count": 3},
        {"value": "LOC", "type": "entity", "mention_count": 2, "sentence_count": 2, "document_count": 2},
        {"value": "a", "type": "token", "mention_count": 1, "sentence_count": 1, "document_count": 1},
        {"value": None, "type": "event", "mention_count": 1, "sentence_count": 1, "document_count": 1},
    ]
    assert [list(row) for row in by_value_then_type] == [
        ["value", "type", "mention_count", "sentence_count", "document_count"]
    ] * 6


@pytest.mark.anyio
async def test_ac2_three_group_by_columns(root: Path):
    rows = await _counts(root, group_by=["type", "value", "mapping"], type="entity")
    assert rows == [
        {
            "type": "entity",
            "value": "PERSON",
            "mapping": "m1",
            "mention_count": 4,
            "sentence_count": 4,
            "document_count": 3,
        },
        {
            "type": "entity",
            "value": "ORG",
            "mapping": None,
            "mention_count": 3,
            "sentence_count": 3,
            "document_count": 3,
        },
        {
            "type": "entity",
            "value": "LOC",
            "mapping": "m2",
            "mention_count": 2,
            "sentence_count": 2,
            "document_count": 2,
        },
    ]


@pytest.mark.anyio
async def test_ac2_type_filter(root: Path):
    assert await _counts(root, group_by=["value"], type="entity") == [
        {"value": "PERSON", "mention_count": 4, "sentence_count": 4, "document_count": 3},
        {"value": "ORG", "mention_count": 3, "sentence_count": 3, "document_count": 3},
        {"value": "LOC", "mention_count": 2, "sentence_count": 2, "document_count": 2},
    ]


@pytest.mark.anyio
async def test_ac2_type_filter_with_two_group_by_columns(root: Path):
    assert await _counts(root, group_by=["value", "mapping"], type="token") == [
        {"value": "the", "mapping": None, "mention_count": 4, "sentence_count": 4, "document_count": 4},
        {"value": "a", "mapping": None, "mention_count": 1, "sentence_count": 1, "document_count": 1},
    ]


@pytest.mark.anyio
async def test_ac2_filters_matching_nothing_return_no_rows(root: Path):
    assert await _counts(root, group_by=["type"], type="nope") == []
    assert await _counts(root, group_by=["type", "value"], type="") == []


@pytest.mark.anyio
async def test_ac2_limit_keeps_top_rows_after_sorting(root: Path):
    assert await _counts(root, group_by=["type", "value"], limit=2) == [
        {"type": "entity", "value": "PERSON", "mention_count": 4, "sentence_count": 4, "document_count": 3},
        {"type": "token", "value": "the", "mention_count": 4, "sentence_count": 4, "document_count": 4},
    ]
    assert await _counts(root, group_by=["type"], limit=1) == [
        {"type": "entity", "mention_count": 9, "sentence_count": 9, "document_count": 5}
    ]


@pytest.mark.anyio
async def test_ac2_unpublished_staging_files_are_not_counted(root: Path):
    rows = await _counts(root, group_by=["type"])
    assert sum(row["mention_count"] for row in rows) == 15
    assert {"value": "PERSON", "mention_count": 4, "sentence_count": 4, "document_count": 3} in await _counts(
        root, group_by=["value"]
    )


@pytest.mark.anyio
async def test_ac2_multiple_files_per_job_are_all_counted(root: Path):
    _write_parquet(root / "annotations" / "job-3" / "extra.parquet", 3, [("event", "MEET", None, 2)])
    assert await _counts(root, group_by=["type"]) == [
        {"type": "entity", "mention_count": 9, "sentence_count": 9, "document_count": 5},
        {"type": "token", "mention_count": 5, "sentence_count": 5, "document_count": 4},
        {"type": "event", "mention_count": 3, "sentence_count": 3, "document_count": 2},
    ]


# --------------------------------------------------------------------------------------------------------------------
# AC3: user values are literals, never SQL
# --------------------------------------------------------------------------------------------------------------------
@pytest.mark.anyio
@pytest.mark.parametrize(
    "value",
    ["PERSON' OR '1'='1", "entity' OR 'a'='a", "entity'; DROP TABLE annotations; --", 'entity" OR "1"="1'],
)
async def test_ac3_type_filter_is_a_literal_not_sql(root: Path, value: str):
    assert await _counts(root, group_by=["type"], type=value) == []


@pytest.mark.anyio
async def test_ac3_type_filter_with_quote_matches_literally(tmp_path: Path):
    _populate(tmp_path, jobs={1: [("O'Brien", "x", None, 2), ("entity", "y", None, 1)]}, staging={})
    assert await _counts(tmp_path, group_by=["type"], type="O'Brien") == [
        {"type": "O'Brien", "mention_count": 2, "sentence_count": 2, "document_count": 2}
    ]


# --------------------------------------------------------------------------------------------------------------------
# AC3: query validation (schema)
# --------------------------------------------------------------------------------------------------------------------
def test_ac3_schema_defaults():
    query = AnnotationCountsQuery(group_by=["type"])
    assert query.group_by == ["type"]
    assert query.type is None
    assert query.limit == 100
    assert "job_id" not in AnnotationCountsQuery.model_fields


@pytest.mark.parametrize("limit", [1, 1000])
def test_ac3_schema_accepts_limit_bounds(limit: int):
    assert AnnotationCountsQuery(group_by=["type"], limit=limit).limit == limit


@pytest.mark.parametrize(
    "kwargs",
    [
        {"group_by": []},
        {"group_by": ["content"]},
        {"group_by": ["type; DROP TABLE x"]},
        {"group_by": ["type", "type"]},
        {"group_by": ["type", "value", "mapping", "job_id"]},
        {"group_by": ["job_id"]},
        {"group_by": ["type", "job_id"]},
        {"group_by": ["type"], "job_id": 3},
        {"group_by": ["type"], "limit": 0},
        {"group_by": ["type"], "limit": 1001},
        {"group_by": ["type"], "limit": -1},
    ],
)
def test_ac3_schema_rejects_invalid_queries(kwargs: dict[str, Any]):
    with pytest.raises(ValidationError):
        AnnotationCountsQuery(**kwargs)


@pytest.mark.parametrize("job_id", [1, 2**31 - 1, 0, -1, 10**30])
def test_ac3_schema_rejects_any_job_id(job_id: int):
    # Story 057: job_id is no longer a filter, whatever its value.
    with pytest.raises(ValidationError):
        AnnotationCountsQuery(group_by=["type"], job_id=job_id)  # type: ignore[call-arg]


def test_ac3_schema_requires_group_by():
    with pytest.raises(ValidationError):
        AnnotationCountsQuery()  # type: ignore[call-arg]


# --------------------------------------------------------------------------------------------------------------------
# AC5: no published Parquet files -> no rows
# --------------------------------------------------------------------------------------------------------------------
@pytest.mark.anyio
async def test_ac5_missing_root_dir_returns_no_rows(tmp_path: Path):
    assert await _counts(tmp_path / "missing", group_by=["type"]) == []


@pytest.mark.anyio
async def test_ac5_missing_annotations_dir_returns_no_rows(tmp_path: Path):
    assert await _counts(tmp_path, group_by=["type"]) == []


@pytest.mark.anyio
async def test_ac5_annotations_dir_without_parquet_returns_no_rows(tmp_path: Path):
    job_dir = tmp_path / "annotations" / "job-1"
    job_dir.mkdir(parents=True)
    (job_dir / ".abc.parquet.tmp").write_bytes(b"partial")
    assert await _counts(tmp_path, group_by=["type", "value"]) == []


@pytest.mark.anyio
async def test_ac5_only_staged_files_returns_no_rows(tmp_path: Path):
    _populate(tmp_path, jobs={})
    assert await _counts(tmp_path, group_by=["type"]) == []


def test_ac5_route_returns_200_with_empty_rows_when_no_files(tmp_path: Path):
    response = _client(tmp_path / "missing").get(URL, params={"group_by": "type"})
    assert response.status_code == 200
    assert response.json() == {"rows": []}


# --------------------------------------------------------------------------------------------------------------------
# AC6: DuckDB runs off the event loop; concurrent requests stay correct
# --------------------------------------------------------------------------------------------------------------------
@pytest.mark.anyio
async def test_ac6_concurrent_queries_on_one_repository_return_correct_results(root: Path):
    repo = AnalyticsRepository(root)
    by_type, by_mapping, by_value = await asyncio.gather(
        repo.annotation_counts(_query(group_by=["type"])),
        repo.annotation_counts(_query(group_by=["mapping"])),
        repo.annotation_counts(_query(group_by=["value"], type="entity")),
    )
    assert by_type.rows == [
        {"type": "entity", "mention_count": 9, "sentence_count": 9, "document_count": 5},
        {"type": "token", "mention_count": 5, "sentence_count": 5, "document_count": 4},
        {"type": "event", "mention_count": 1, "sentence_count": 1, "document_count": 1},
    ]
    assert by_mapping.rows == [
        {"mapping": None, "mention_count": 9, "sentence_count": 9, "document_count": 6},
        {"mapping": "m1", "mention_count": 4, "sentence_count": 4, "document_count": 3},
        {"mapping": "m2", "mention_count": 2, "sentence_count": 2, "document_count": 2},
    ]
    assert by_value.rows == [
        {"value": "PERSON", "mention_count": 4, "sentence_count": 4, "document_count": 3},
        {"value": "ORG", "mention_count": 3, "sentence_count": 3, "document_count": 3},
        {"value": "LOC", "mention_count": 2, "sentence_count": 2, "document_count": 2},
    ]


@pytest.mark.anyio
async def test_ac6_duckdb_connects_off_the_event_loop_thread(root: Path, monkeypatch: pytest.MonkeyPatch):
    import duckdb

    real_connect = duckdb.connect
    connect_threads: list[int] = []

    def recording_connect(*args: Any, **kwargs: Any) -> Any:
        connect_threads.append(threading.get_ident())
        return real_connect(*args, **kwargs)

    monkeypatch.setattr(duckdb, "connect", recording_connect)
    loop_thread = threading.get_ident()

    rows = await _counts(root, group_by=["type"], limit=1)

    assert rows == [{"type": "entity", "mention_count": 9, "sentence_count": 9, "document_count": 5}]
    assert connect_threads, "the repository never opened a DuckDB connection"
    assert loop_thread not in connect_threads, "DuckDB was opened on the event loop thread"


@pytest.mark.anyio
async def test_ac6_query_runs_via_asyncio_to_thread(root: Path, monkeypatch: pytest.MonkeyPatch):
    real_to_thread = asyncio.to_thread
    calls: list[Any] = []

    async def recording_to_thread(func: Any, /, *args: Any, **kwargs: Any) -> Any:
        calls.append(func)
        return await real_to_thread(func, *args, **kwargs)

    monkeypatch.setattr(analytics_repository_module.asyncio, "to_thread", recording_to_thread)

    rows = await _counts(root, group_by=["type"], limit=1)

    assert rows == [{"type": "entity", "mention_count": 9, "sentence_count": 9, "document_count": 5}]
    assert calls, "annotation_counts did not hand the query to asyncio.to_thread"


# --------------------------------------------------------------------------------------------------------------------
# AC2 / AC7: the HTTP route
# --------------------------------------------------------------------------------------------------------------------
def test_ac2_route_returns_rows_json(root: Path):
    response = _client(root).get(URL, params={"group_by": "type"})
    assert response.status_code == 200, response.text
    assert response.json() == {
        "rows": [
            {"type": "entity", "mention_count": 9, "sentence_count": 9, "document_count": 5},
            {"type": "token", "mention_count": 5, "sentence_count": 5, "document_count": 4},
            {"type": "event", "mention_count": 1, "sentence_count": 1, "document_count": 1},
        ]
    }


def test_ac2_route_accepts_repeated_group_by_params(root: Path):
    response = _client(root).get(URL, params=[("group_by", "type"), ("group_by", "value"), ("limit", "3")])
    assert response.status_code == 200, response.text
    assert response.json() == {
        "rows": [
            {"type": "entity", "value": "PERSON", "mention_count": 4, "sentence_count": 4, "document_count": 3},
            {"type": "token", "value": "the", "mention_count": 4, "sentence_count": 4, "document_count": 4},
            {"type": "entity", "value": "ORG", "mention_count": 3, "sentence_count": 3, "document_count": 3},
        ]
    }


def test_ac2_route_count_values_are_json_ints(root: Path):
    response = _client(root).get(URL, params={"group_by": "mapping"})
    assert response.status_code == 200, response.text
    assert response.json() == {
        "rows": [
            {"mapping": None, "mention_count": 9, "sentence_count": 9, "document_count": 6},
            {"mapping": "m1", "mention_count": 4, "sentence_count": 4, "document_count": 3},
            {"mapping": "m2", "mention_count": 2, "sentence_count": 2, "document_count": 2},
        ]
    }


def test_ac2_route_applies_filters(root: Path):
    response = _client(root).get(URL, params={"group_by": "value", "type": "token"})
    assert response.status_code == 200, response.text
    assert response.json() == {
        "rows": [
            {"value": "the", "mention_count": 4, "sentence_count": 4, "document_count": 4},
            {"value": "a", "mention_count": 1, "sentence_count": 1, "document_count": 1},
        ]
    }


def _many_values_root(tmp_path: Path, n: int) -> Path:
    # n distinct values, value i appears (i % 3) + 1 times, so sorting is meaningful.
    spec: Spec = [("entity", f"v{i:04d}", None, (i % 3) + 1) for i in range(n)]
    return _populate(tmp_path, jobs={1: spec}, staging={})


def test_ac2_route_default_limit_is_100(tmp_path: Path):
    root = _many_values_root(tmp_path, 150)
    response = _client(root).get(URL, params={"group_by": "value"})
    assert response.status_code == 200, response.text
    rows = response.json()["rows"]
    assert len(rows) == 100
    assert rows[0] == {"value": "v0002", "mention_count": 3, "sentence_count": 3, "document_count": 2}
    assert [r["mention_count"] for r in rows] == sorted((r["mention_count"] for r in rows), reverse=True)


def test_ac2_route_accepts_limit_1000(tmp_path: Path):
    root = _many_values_root(tmp_path, 150)
    response = _client(root).get(URL, params={"group_by": "value", "limit": "1000"})
    assert response.status_code == 200, response.text
    assert len(response.json()["rows"]) == 150


def test_ac2_route_is_in_app_openapi_with_operation_id():
    spec = main_app.openapi()
    assert "/analytics/annotations/counts" in spec["paths"]
    operation = spec["paths"]["/analytics/annotations/counts"]["get"]
    assert operation["operationId"] == "analyticsAnnotationCounts"
    params = {p["name"] for p in operation.get("parameters", [])}
    # Story 065 added the ``node`` filter and story 066 added ``node_depth``.
    assert params == {"group_by", "type", "node", "limit", "node_depth"}


# --------------------------------------------------------------------------------------------------------------------
# AC3 / AC7: 422 with ErrorDetail
# --------------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize(
    "params",
    [
        [("group_by", "content")],
        [("group_by", "type; DROP TABLE x")],
        [("group_by", "type"), ("group_by", "type")],
        [],
        [("type", "entity")],
        [("group_by", "type"), ("group_by", "value"), ("group_by", "mapping"), ("group_by", "job_id")],
        [("group_by", "type"), ("limit", "0")],
        [("group_by", "type"), ("limit", "1001")],
        [("group_by", "type"), ("limit", "abc")],
        [("group_by", "type"), ("job_id", "abc")],
        [("group_by", "type"), ("limit", "-1")],
        [("group_by", "type"), ("job_id", "0")],
        [("group_by", "type"), ("job_id", "-1")],
        [("group_by", "type"), ("job_id", str(2**31))],
        [("group_by", "type"), ("job_id", str(10**30))],
        [("group_by", "type"), ("job_id", "3")],
        [("group_by", "job_id")],
        [("group_by", "type"), ("group_by", "job_id")],
    ],
)
def test_ac3_route_rejects_invalid_query_with_error_detail(root: Path, params: list[tuple[str, str]]):
    response = _client(root).get(URL, params=params)
    _assert_validation_error(response)


def test_ac3_route_injection_style_type_filter_returns_no_rows(root: Path):
    response = _client(root).get(URL, params={"group_by": "type", "type": "PERSON' OR '1'='1"})
    assert response.status_code == 200, response.text
    assert response.json() == {"rows": []}


# --------------------------------------------------------------------------------------------------------------------
# AC4 / AC7: authentication
# --------------------------------------------------------------------------------------------------------------------
def test_ac4_route_without_token_returns_401_error_detail(root: Path):
    response = _client(root, authed=False).get(URL, params={"group_by": "type"})
    assert response.status_code == 401
    body = response.json()
    assert body["code"] == 401
    assert "rows" not in body


def test_ac4_route_with_invalid_token_returns_401(root: Path):
    response = _client(root, authed=False).get(
        URL, params={"group_by": "type"}, headers={"Authorization": "Bearer not-a-jwt"}
    )
    assert response.status_code == 401
    assert response.json()["code"] == 401


def test_ac4_any_authenticated_user_may_call_without_permissions(root: Path):
    # USER has no permissions at all; the route must still answer.
    response = _client(root).get(URL, params={"group_by": "type", "limit": "1"})
    assert response.status_code == 200, response.text
    assert response.json() == {
        "rows": [{"type": "entity", "mention_count": 9, "sentence_count": 9, "document_count": 5}]
    }
