"""Story 090-analytics-query-metadata-values: aggregate numeric and boolean metadata values.

Parquet files live in ``tmp_path``; ontology and metadata repositories are fakes. No models, GPU, network or database
are used.
"""

import json
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import ibis
import pyarrow as pa
import pyarrow.parquet as pq
import pytest
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.testclient import TestClient

from lang3s.services.apps.main import global_coded_exception_handler, validation_exception_handler
from lang3s.services.common.exceptions import CodedException
from lang3s.services.common.security import AuthedUser, require_auth
from lang3s.services.domain.analytics import generations, queries
from lang3s.services.domain.analytics.repository import AnalyticsRepository, get_analytics_repository
from lang3s.services.domain.analytics.router import analytics_router
from lang3s.services.domain.analytics.runner import DuckDBRunner
from lang3s.services.domain.analytics.snapshots import ANNOTATION_SCHEMA, DOCUMENT_SCHEMA, SENTENCE_SCHEMA
from lang3s.services.domain.metadata.models import DataType, MetadataSource
from lang3s.services.domain.metadata.router import get_metadata_repository
from lang3s.services.domain.ontology import schemas as ontology_schemas
from lang3s.services.domain.ontology.router import get_ontology_repository

USER = AuthedUser(user_id="user-1", role="user", permissions={})
QUERY_URL = "/analytics/query"
GEN = "gen-0001"

EMPTY_PAGE = {"items": [], "total": 0, "total_pages": 0, "next_cursor": None, "previous_cursor": None}

METADATA_CATEGORIES = ["annotation_metadata", "sentence_metadata", "document_metadata"]
SOURCE_OF = {
    "annotation_metadata": MetadataSource.annotation,
    "sentence_metadata": MetadataSource.sentence,
    "document_metadata": MetadataSource.document,
}

DEFAULT_REGISTRY: dict[MetadataSource, dict[str, DataType]] = {
    MetadataSource.annotation: {
        "score": DataType.float,
        "rank": DataType.int,
        "verified": DataType.boolean,
        "sentiment": DataType.string,
        "labels": DataType.string_array,
        "when": DataType.date,
    },
    MetadataSource.sentence: {
        "tokens": DataType.int,
        "prob": DataType.float,
        "flagged": DataType.boolean,
        "speaker": DataType.string,
    },
    MetadataSource.document: {
        "pages": DataType.int,
        "quality": DataType.float,
        "reviewed": DataType.boolean,
        "lang": DataType.string,
        "tags": DataType.string_array,
        "published": DataType.date,
    },
}

ANNOTATION_ROWS: list[tuple[str, str, dict[str, Any]]] = [
    ("d1", "s0", {"score": 0.9, "rank": 2, "verified": True, "sentiment": "pos"}),
    ("d1", "s0", {"score": 0.5, "rank": 2, "verified": False}),
    ("d1", "s1", {"score": -0.2, "rank": -1, "verified": True}),
    ("d2", "s0", {"score": "0.99", "rank": "not-an-int", "verified": "true"}),
    ("d3", "s0", {"score": None, "rank": [1, 2], "verified": {"ok": True}}),
]

SENTENCE_ROWS: list[tuple[str, str, dict[str, Any]]] = [
    ("d1", "s0", {"tokens": 10, "prob": 0.8, "flagged": True, "speaker": "alice"}),
    ("d1", "s1", {"tokens": 0, "prob": 0.2, "flagged": False, "speaker": "bob"}),
    ("d2", "s0", {"tokens": 5, "prob": 0.5, "flagged": False}),
    ("d3", "s0", {"tokens": "ten", "prob": None, "flagged": []}),
]

DOCUMENT_ROWS: list[tuple[str, dict[str, Any]]] = [
    ("d1", {"pages": 10, "quality": 0.8, "reviewed": True, "lang": "en"}),
    ("d2", {"pages": 4, "quality": 0.2, "reviewed": False, "lang": "fr"}),
    ("d3", {"pages": 0, "quality": -0.5, "reviewed": True, "lang": "de"}),
    ("d4", {"pages": 6, "quality": 0.5, "reviewed": True}),
    ("d5", {"pages": "99", "quality": None, "reviewed": "false"}),
]


class FakeOntologyRepository:
    async def nodes_with_mappings(self, paths: list[str] | None = None) -> list[ontology_schemas.OntologyNodeMapping]:
        return []


class FakeMetadataRepository:
    def __init__(
        self,
        registry: dict[MetadataSource, dict[str, DataType]] | None = None,
        events: list[str] | None = None,
    ) -> None:
        self._registry = DEFAULT_REGISTRY if registry is None else registry
        self.calls: list[MetadataSource] = []
        self._events = events

    async def types_by_source(self, source: MetadataSource) -> dict[str, DataType]:
        self.calls.append(source)
        if self._events is not None:
            self._events.append(f"types:{source.value}")
        return dict(self._registry.get(source, {}))


def _write_job(
    root: Path,
    job_name: str,
    annotations: Sequence[tuple[str, str, dict[str, Any]]] | None,
    sentences: Sequence[tuple[str, str, dict[str, Any]]] | None,
    documents: Sequence[tuple[str, dict[str, Any]]] | None,
) -> Path:
    job_dir = root / GEN / "annotations" / job_name
    job_dir.mkdir(parents=True, exist_ok=True)
    generations.write_current(root, GEN)
    if annotations is not None:
        table = pa.Table.from_pylist(
            [
                {
                    "annotation_id": f"a{i}",
                    "document_id": d,
                    "sentence_id": s,
                    "type": "entity",
                    "value": "Entity",
                    "mapping": "entity:person",
                    "content": "x",
                    "normalized": "X",
                    "metadata_json": json.dumps(meta),
                    "source": "test",
                }
                for i, (d, s, meta) in enumerate(annotations)
            ],
            schema=ANNOTATION_SCHEMA,
        )
        pq.write_table(table, job_dir / "part.parquet")
    if sentences is not None:
        sent_dir = job_dir / generations.SENTENCES_DIR
        sent_dir.mkdir(parents=True, exist_ok=True)
        table = pa.Table.from_pylist(
            [{"document_id": d, "sentence_id": s, "metadata_json": json.dumps(meta)} for d, s, meta in sentences],
            schema=SENTENCE_SCHEMA,
        )
        pq.write_table(table, sent_dir / "part.parquet")
    if documents is not None:
        doc_dir = job_dir / generations.DOCUMENTS_DIR
        doc_dir.mkdir(parents=True, exist_ok=True)
        table = pa.Table.from_pylist(
            [{"document_id": d, "metadata_json": json.dumps(meta)} for d, meta in documents],
            schema=DOCUMENT_SCHEMA,
        )
        pq.write_table(table, doc_dir / "part.parquet")
    return root


@pytest.fixture
def root(tmp_path: Path) -> Path:
    return _write_job(tmp_path, "job-1", ANNOTATION_ROWS, SENTENCE_ROWS, DOCUMENT_ROWS)


def _client(
    root: Path,
    metadata: FakeMetadataRepository | None = None,
    *,
    authenticated: bool = True,
) -> TestClient:
    app = FastAPI()

    @app.exception_handler(CodedException)
    async def _coded(request: Request, exc: CodedException):
        return await global_coded_exception_handler(request, exc)

    app.add_exception_handler(RequestValidationError, validation_exception_handler)  # type: ignore[arg-type]
    app.include_router(analytics_router)
    if authenticated:
        app.dependency_overrides[require_auth] = lambda: USER
    repository = AnalyticsRepository(root)
    app.dependency_overrides[get_analytics_repository] = lambda: repository
    fake_meta = metadata if metadata is not None else FakeMetadataRepository()
    app.dependency_overrides[get_metadata_repository] = lambda: fake_meta
    app.dependency_overrides[get_ontology_repository] = lambda: FakeOntologyRepository()
    return TestClient(app, raise_server_exceptions=False)


def _get(root: Path, params: list[tuple[str, str]], metadata: FakeMetadataRepository | None = None) -> Any:
    return _client(root, metadata).get(QUERY_URL, params=params)


def _ok(root: Path, params: list[tuple[str, str]], metadata: FakeMetadataRepository | None = None) -> dict[str, Any]:
    response = _get(root, params, metadata)
    assert response.status_code == 200, response.text
    return response.json()


def _params(
    category: str,
    keys: Sequence[str] | None = None,
    display: str | None = None,
    aggregation: str | None = None,
    *extra: tuple[str, str],
) -> list[tuple[str, str]]:
    params: list[tuple[str, str]] = [("category", category), ("value", "metadata_value")]
    if display is not None:
        params.append(("display", display))
    if aggregation is not None:
        params.append(("aggregation", aggregation))
    for k in keys or ():
        params.append(("keys", k))
    return [*params, *extra]


def _assert_validation_error(response: Any) -> None:
    assert response.status_code == 422, response.text
    body = response.json()
    assert body["code"] == 422
    assert isinstance(body["detail"], str)
    assert "items" not in body


def _assert_not_found(response: Any) -> None:
    assert response.status_code == 404, response.text
    body = response.json()
    assert body["code"] == 404
    assert isinstance(body["detail"], str)
    assert "items" not in body


def _json_numeric(raw: Any) -> tuple[str, float] | None:
    if isinstance(raw, bool):
        return ("true" if raw else "false", 1.0 if raw else 0.0)
    if isinstance(raw, (int, float)):
        return (str(raw), float(raw))
    return None


def _oracle_values(
    category: str, keys: Sequence[str], display: str, aggregation: str
) -> list[tuple[str, float]]:
    raw_rows = (
        [meta for _, _, meta in ANNOTATION_ROWS]
        if category == "annotation_metadata"
        else [meta for _, _, meta in SENTENCE_ROWS]
        if category == "sentence_metadata"
        else [meta for _, meta in DOCUMENT_ROWS]
    )
    buckets: dict[str, list[float]] = {}
    for key in dict.fromkeys(keys):
        for meta in raw_rows:
            if key not in meta:
                continue
            parsed = _json_numeric(meta[key])
            if parsed is None:
                continue
            val_str, num = parsed
            if display == "metadata_name":
                label = key
            elif display == "metadata_value":
                label = val_str
            else:
                label = f"{key} :: {val_str}"
            buckets.setdefault(label, []).append(num)
    aggregated = [
        (label, sum(vals) / len(vals) if aggregation == "mean" else sum(vals))
        for label, vals in buckets.items()
    ]
    return sorted(aggregated, key=lambda p: (-p[1], p[0]))


def _assert_items_close(actual: list[dict[str, Any]], expected: list[tuple[str, float]]) -> None:
    assert [item["display"] for item in actual] == [label for label, _ in expected]
    for item, (_, exp_val) in zip(actual, expected, strict=True):
        assert isinstance(item["value"], (int, float))
        assert item["value"] == pytest.approx(exp_val)


# ====================================================================================================================
# AC1, AC3, AC4: int, float, boolean across all 3 categories, displays, mean/sum
# ====================================================================================================================
@pytest.mark.parametrize("category", METADATA_CATEGORIES)
@pytest.mark.parametrize("display", ["metadata_value", "metadata_name", "metadata_name_value"])
@pytest.mark.parametrize("aggregation", ["mean", "sum"])
def test_ac1_ac3_ac4_omitted_keys_match_oracle_across_all_categories(
    root: Path, category: str, display: str, aggregation: str
):
    eligible = [
        k
        for k, dtype in DEFAULT_REGISTRY[SOURCE_OF[category]].items()
        if dtype in (DataType.int, DataType.float, DataType.boolean)
    ]
    body = _ok(root, _params(category, None, display, aggregation, ("limit", "100")))
    _assert_items_close(body["items"], _oracle_values(category, eligible, display, aggregation))


@pytest.mark.parametrize("category", METADATA_CATEGORIES)
def test_ac1_omitted_aggregation_defaults_to_mean(root: Path, category: str):
    default = _ok(root, _params(category, None, "metadata_name"))
    explicit = _ok(root, _params(category, None, "metadata_name", "mean"))
    assert default == explicit


def test_ac3_ac4_exact_int_float_boolean_mean_and_sum_and_non_numeric_skipping(root: Path):
    # Document pages: 10, 4, 0, 6 ("99" skipped) -> sum=20.0, mean=5.0
    # Document quality: 0.8, 0.2, -0.5, 0.5 (None skipped) -> sum=1.0, mean=0.25
    # Document reviewed: True, False, True, True ("false" skipped) -> sum=3.0, mean=0.75
    mean_body = _ok(root, _params("document_metadata", ["pages", "quality", "reviewed"], "metadata_name", "mean"))
    _assert_items_close(mean_body["items"], [("pages", 5.0), ("reviewed", 0.75), ("quality", 0.25)])

    sum_body = _ok(root, _params("document_metadata", ["pages", "quality", "reviewed"], "metadata_name", "sum"))
    _assert_items_close(sum_body["items"], [("pages", 20.0), ("reviewed", 3.0), ("quality", 1.0)])


def test_ac4_multi_key_preserves_duplicate_row_values_when_aggregating(tmp_path: Path):
    # Both k1 and k2 equal 10.0 on d1 and 2.0 on d2; sum for metadata_name_value vs metadata_value must NOT dedupe.
    _write_job(tmp_path, "job-1", None, None, [("d1", {"k1": 10, "k2": 10}), ("d2", {"k1": 2, "k2": 2})])
    meta = FakeMetadataRepository(registry={MetadataSource.document: {"k1": DataType.int, "k2": DataType.int}})
    by_val = _ok(tmp_path, _params("document_metadata", ["k1", "k2"], "metadata_value", "sum"), meta)
    _assert_items_close(by_val["items"], [("10", 20.0), ("2", 4.0)])


# ====================================================================================================================
# AC2: eligibility filtering (int/float/boolean only), 404 unknown keys, 422 ineligible types
# ====================================================================================================================
@pytest.mark.parametrize(
    ("category", "bad_key"),
    [
        ("annotation_metadata", "sentiment"),
        ("annotation_metadata", "labels"),
        ("annotation_metadata", "when"),
        ("sentence_metadata", "speaker"),
        ("document_metadata", "lang"),
        ("document_metadata", "tags"),
        ("document_metadata", "published"),
    ],
)
def test_ac2_ineligible_explicit_key_returns_422_and_skips_duckdb(
    root: Path, category: str, bad_key: str, monkeypatch: pytest.MonkeyPatch
):
    runs: list[Any] = []
    real_run = DuckDBRunner.run

    async def spy_run(self: DuckDBRunner, fn: Any) -> Any:
        runs.append(fn)
        return await real_run(self, fn)

    monkeypatch.setattr(DuckDBRunner, "run", spy_run)
    _assert_validation_error(_get(root, _params(category, [bad_key])))
    assert runs == []


def test_ac2_mixed_eligible_and_ineligible_or_unknown_keys(root: Path):
    # Eligible + string -> 422
    _assert_validation_error(_get(root, _params("document_metadata", ["pages", "lang"])))
    # Unknown + string -> 404 checked first
    _assert_not_found(_get(root, _params("document_metadata", ["missing", "lang"])))


def test_ac2_omitted_keys_with_only_ineligible_types_returns_empty_and_skips_duckdb(
    root: Path, monkeypatch: pytest.MonkeyPatch
):
    runs: list[Any] = []
    real_run = DuckDBRunner.run

    async def spy_run(self: DuckDBRunner, fn: Any) -> Any:
        runs.append(fn)
        return await real_run(self, fn)

    monkeypatch.setattr(DuckDBRunner, "run", spy_run)
    metadata = FakeMetadataRepository(
        registry={
            MetadataSource.document: {
                "lang": DataType.string,
                "tags": DataType.string_array,
                "published": DataType.date,
            }
        }
    )
    assert _ok(root, _params("document_metadata"), metadata) == EMPTY_PAGE
    assert metadata.calls == [MetadataSource.document]
    assert runs == []


# ====================================================================================================================
# AC5: sorting ties, pagination, DuckDBRunner order, missing snapshots, 401
# ====================================================================================================================
def test_ac5_sorting_ties_and_pagination(tmp_path: Path):
    docs = [(f"d{i}", {f"k{i}": 1.0}) for i in range(7)]
    _write_job(tmp_path, "job-1", None, None, docs)
    registry = {MetadataSource.document: {f"k{i}": DataType.float for i in range(7)}}
    meta = FakeMetadataRepository(registry=registry)

    p1 = _ok(
        tmp_path,
        _params("document_metadata", None, "metadata_name", "mean", ("limit", "5"), ("cursor", "1")),
        meta,
    )
    p2 = _ok(
        tmp_path,
        _params("document_metadata", None, "metadata_name", "mean", ("limit", "5"), ("cursor", "2")),
        meta,
    )
    past = _ok(
        tmp_path, _params("document_metadata", None, "metadata_name", "mean", ("limit", "5"), ("cursor", "8")), meta
    )

    assert [i["display"] for i in p1["items"]] == ["k0", "k1", "k2", "k3", "k4"]
    assert [i["display"] for i in p2["items"]] == ["k5", "k6"]
    assert (p1["total"], p1["total_pages"], p1["next_cursor"], p1["previous_cursor"]) == (7, 2, 2, None)
    assert (p2["total"], p2["total_pages"], p2["next_cursor"], p2["previous_cursor"]) == (7, 2, None, 1)
    assert (past["items"], past["next_cursor"], past["previous_cursor"]) == ([], None, 2)


def test_ac5_metadata_checked_before_duckdb_runner(root: Path, monkeypatch: pytest.MonkeyPatch):
    events: list[str] = []
    real_run = DuckDBRunner.run

    async def spy_run(self: DuckDBRunner, fn: Any) -> Any:
        events.append("duckdb_run")
        return await real_run(self, fn)

    monkeypatch.setattr(DuckDBRunner, "run", spy_run)
    metadata = FakeMetadataRepository(events=events)
    _ok(root, _params("annotation_metadata", ["score"], "metadata_name"), metadata)
    assert events == ["types:annotation", "duckdb_run"]


def test_ac5_missing_snapshots_return_empty_page(tmp_path: Path):
    for category, key in [
        ("annotation_metadata", "score"),
        ("sentence_metadata", "tokens"),
        ("document_metadata", "pages"),
    ]:
        assert _ok(tmp_path, _params(category, [key], "metadata_name")) == EMPTY_PAGE


def test_ac5_unauthenticated_request_returns_401(root: Path):
    response = _client(root, authenticated=False).get(QUERY_URL, params=_params("document_metadata", ["pages"]))
    assert response.status_code == 401


# ====================================================================================================================
# Direct unit tests for queries.metadata_value_series
# ====================================================================================================================
def test_queries_metadata_value_series_empty_keys_and_validation():
    table = ibis.memtable({"document_id": ["d1"], "metadata_json": ['{"pages": 5}']})
    con = ibis.duckdb.connect()
    try:
        empty = queries.metadata_value_series(table, [], "metadata_name", "mean")
        assert con.to_pyarrow(empty).to_pylist() == []
    finally:
        con.disconnect()

    with pytest.raises(ValueError, match="unknown metadata display"):
        queries.metadata_value_series(table, ["pages"], "bad", "mean")
    with pytest.raises(ValueError, match="unknown metadata aggregation"):
        queries.metadata_value_series(table, ["pages"], "metadata_name", "median")
