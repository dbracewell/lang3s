"""Story 089-analytics-query-metadata-counts: metadata category count queries grouped by display.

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
from lang3s.services.domain.metadata.repository import MetadataRepository
from lang3s.services.domain.metadata.router import get_metadata_repository
from lang3s.services.domain.ontology import schemas as ontology_schemas
from lang3s.services.domain.ontology.router import get_ontology_repository

USER = AuthedUser(user_id="user-1", role="user", permissions={})
QUERY_URL = "/analytics/query"
GEN = "gen-0001"

EMPTY_PAGE = {"items": [], "total": 0, "total_pages": 0, "next_cursor": None, "previous_cursor": None}

METADATA_CATEGORIES = ["annotation_metadata", "sentence_metadata", "document_metadata"]
ALLOWED_COUNT_VALUES: dict[str, list[str]] = {
    "annotation_metadata": ["mention_count", "sentence_count", "document_count"],
    "sentence_metadata": ["sentence_count", "document_count"],
    "document_metadata": ["document_count"],
}
METADATA_PAIRS = [(cat, val) for cat, vals in ALLOWED_COUNT_VALUES.items() for val in vals]
SOURCE_OF = {
    "annotation_metadata": MetadataSource.annotation,
    "sentence_metadata": MetadataSource.sentence,
    "document_metadata": MetadataSource.document,
}

SPECIAL_KEYS = ["a.b", "a/b", "a~b", 'a"b', "a b", "$[0]", "a/b~c.d"]

DEFAULT_REGISTRY: dict[MetadataSource, dict[str, DataType]] = {
    MetadataSource.annotation: {
        "sentiment": DataType.string,
        "conf": DataType.float,
        "labels": DataType.string_array,
        "flag": DataType.boolean,
        "shared": DataType.string,
    },
    MetadataSource.sentence: {
        "speaker": DataType.string,
        "topic": DataType.string,
        "shared": DataType.string,
    },
    MetadataSource.document: {
        "lang": DataType.string,
        "year": DataType.int,
        "tags": DataType.string_array,
        "reviewed": DataType.boolean,
        "shared": DataType.string,
        **{k: DataType.string for k in SPECIAL_KEYS},
    },
}

# (document_id, sentence_id, metadata)
ANNOTATION_ROWS: list[tuple[str, str, dict[str, Any]]] = [
    ("d1", "s0", {"sentiment": "pos", "conf": 0.9, "labels": ["a", "a", "b"], "flag": True, "shared": "x"}),
    ("d1", "s0", {"sentiment": "pos", "conf": 1, "labels": ["b", None, {"nested": 1}, ["sub"]], "shared": "y"}),
    ("d1", "s1", {"sentiment": "neg", "flag": False, "labels": []}),
    ("d2", "s0", {"sentiment": None, "conf": {"obj": True}, "labels": ["a"]}),
    ("d3", "s0", {"sentiment": "neg", "shared": "x"}),
]

SENTENCE_ROWS: list[tuple[str, str, dict[str, Any]]] = [
    ("d1", "s0", {"speaker": "alice", "topic": ["news", "politics"], "shared": "x"}),
    ("d1", "s1", {"speaker": "bob", "topic": "sports", "shared": "z"}),
    ("d2", "s0", {"speaker": "alice", "topic": None}),  # same sentence_id "s0" as d1 -> distinct sentence
    ("d3", "s0", {"speaker": {"id": 1}, "topic": []}),
]

DOCUMENT_ROWS: list[tuple[str, dict[str, Any]]] = [
    (
        "d1",
        {
            "lang": "en",
            "year": 2020,
            "tags": ["a", "b", "a"],
            "reviewed": True,
            "shared": "x",
            "a.b": "dot",
            "a/b": "slash",
            "a~b": "tilde",
            'a"b': "quote",
            "a b": "space",
            "$[0]": "dollar",
            "a/b~c.d": "combo",
        },
    ),
    ("d2", {"lang": "fr", "year": 2.5, "tags": ["b", "c"], "reviewed": False, "shared": "x", "a.b": "dot2"}),
    ("d3", {"lang": "en", "year": None, "tags": [1, True, None, {}], "shared": "z"}),
    ("d4", {"lang": {"nested": "en"}, "tags": []}),
]


class FakeOntologyRepository:
    def __init__(self) -> None:
        self.calls = 0

    async def nodes_with_mappings(self) -> list[ontology_schemas.OntologyNodeMapping]:
        self.calls += 1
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
    ontology: FakeOntologyRepository | None = None,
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
    fake_onto = ontology if ontology is not None else FakeOntologyRepository()
    app.dependency_overrides[get_ontology_repository] = lambda: fake_onto
    return TestClient(app, raise_server_exceptions=False)


def _get(
    root: Path,
    params: list[tuple[str, str]],
    metadata: FakeMetadataRepository | None = None,
    ontology: FakeOntologyRepository | None = None,
) -> Any:
    return _client(root, metadata, ontology).get(QUERY_URL, params=params)


def _ok(
    root: Path,
    params: list[tuple[str, str]],
    metadata: FakeMetadataRepository | None = None,
    ontology: FakeOntologyRepository | None = None,
) -> dict[str, Any]:
    response = _get(root, params, metadata, ontology)
    assert response.status_code == 200, response.text
    return response.json()


def _params(
    category: str,
    value: str,
    keys: Sequence[str] | None = None,
    display: str | None = None,
    *extra: tuple[str, str],
) -> list[tuple[str, str]]:
    params: list[tuple[str, str]] = [("category", category), ("value", value)]
    if display is not None:
        params.append(("display", display))
    for k in keys or ():
        params.append(("keys", k))
    return [*params, *extra]


def _assert_validation_error(response: Any) -> str:
    assert response.status_code == 422, response.text
    body = response.json()
    assert body["code"] == 422
    assert body["reason"] == "validation_error"
    assert isinstance(body["detail"], str)
    assert "items" not in body
    return body["detail"]


def _assert_not_found(response: Any) -> None:
    assert response.status_code == 404, response.text
    body = response.json()
    assert body["code"] == 404
    assert isinstance(body["detail"], str)
    assert "items" not in body


def _json_scalar_strings(raw: Any) -> list[str]:
    if raw is None or isinstance(raw, dict):
        return []
    if isinstance(raw, bool):
        return ["true" if raw else "false"]
    if isinstance(raw, (int, float)):
        return [str(raw)]
    if isinstance(raw, str):
        return [raw]
    if isinstance(raw, list):
        out: list[str] = []
        for elem in raw:
            if elem is None or isinstance(elem, (dict, list)):
                continue
            out.extend(_json_scalar_strings(elem))
        return out
    return []


def _oracle_metadata(category: str, keys: Sequence[str], display: str, value: str) -> list[dict[str, Any]]:
    buckets: dict[str, set[Any]] = {}
    if category == "annotation_metadata":
        rows: list[tuple[Any, dict[str, Any]]] = [
            (
                {"mention_count": f"a{i}", "sentence_count": (d, s), "document_count": d}[value],
                meta,
            )
            for i, (d, s, meta) in enumerate(ANNOTATION_ROWS)
        ]
    elif category == "sentence_metadata":
        rows = [
            ({"sentence_count": (d, s), "document_count": d}[value], meta) for d, s, meta in SENTENCE_ROWS
        ]
    else:
        rows = [(d, meta) for d, meta in DOCUMENT_ROWS]

    for unit_id, meta in rows:
        for key in dict.fromkeys(keys):
            if key not in meta:
                continue
            for val_str in _json_scalar_strings(meta[key]):
                if display == "metadata_name":
                    label = key
                elif display == "metadata_value":
                    label = val_str
                else:
                    label = f"{key} :: {val_str}"
                buckets.setdefault(label, set()).add(unit_id)
    ordered = sorted(((label, len(units)) for label, units in buckets.items()), key=lambda p: (-p[1], p[0]))
    return [{"display": label, "value": count} for label, count in ordered]


# ====================================================================================================================
# AC1: allowed category/value pairs and 422 cases
# ====================================================================================================================
@pytest.mark.parametrize(
    "params",
    [
        pytest.param([("category", "sentence_metadata"), ("value", "mention_count")], id="sentence-mention"),
        pytest.param([("category", "document_metadata"), ("value", "mention_count")], id="document-mention"),
        pytest.param([("category", "document_metadata"), ("value", "sentence_count")], id="document-sentence"),
        pytest.param(
            [("category", "annotation_metadata"), ("value", "metadata_value")], id="annotation-metadata_value"
        ),
        pytest.param([("category", "sentence_metadata"), ("value", "metadata_value")], id="sentence-metadata_value"),
        pytest.param(
            [("category", "document_metadata"), ("value", "metadata_value"), ("aggregation", "mean")],
            id="document-metadata_value-agg",
        ),
        pytest.param(
            [("category", "document_metadata"), ("display", "ontology_node"), ("value", "document_count")],
            id="bad-display",
        ),
    ],
)
def test_ac1_invalid_metadata_requests_return_422_without_reading_metadata_or_duckdb(
    root: Path, params: list[tuple[str, str]], monkeypatch: pytest.MonkeyPatch
):
    runs: list[Any] = []
    real_run = DuckDBRunner.run

    async def spy_run(self: DuckDBRunner, fn: Any) -> Any:
        runs.append(fn)
        return await real_run(self, fn)

    monkeypatch.setattr(DuckDBRunner, "run", spy_run)
    metadata = FakeMetadataRepository()
    _assert_validation_error(_get(root, params, metadata))
    assert metadata.calls == []
    assert runs == []


# ====================================================================================================================
# AC2: metadata key validation against MetadataRepository (404, dedup, omitted keys, empty registry, types_by_source)
# ====================================================================================================================
@pytest.mark.parametrize(("category", "value"), METADATA_PAIRS)
def test_ac2_unknown_key_returns_404_and_skips_duckdb(
    root: Path, category: str, value: str, monkeypatch: pytest.MonkeyPatch
):
    runs: list[Any] = []
    real_run = DuckDBRunner.run

    async def spy_run(self: DuckDBRunner, fn: Any) -> Any:
        runs.append(fn)
        return await real_run(self, fn)

    monkeypatch.setattr(DuckDBRunner, "run", spy_run)
    metadata = FakeMetadataRepository(registry={})
    _assert_not_found(_get(root, _params(category, value, ["missing"]), metadata))
    assert metadata.calls == [SOURCE_OF[category]]
    assert runs == []


def test_ac2_key_from_another_source_returns_404(root: Path):
    # "lang" is registered on document, not sentence.
    _assert_not_found(_get(root, _params("sentence_metadata", "sentence_count", ["lang"])))
    # If one key is valid and another is unknown, still 404.
    _assert_not_found(_get(root, _params("document_metadata", "document_count", ["lang", "nope"])))


def test_ac2_duplicate_keys_are_deduplicated(root: Path):
    single = _ok(root, _params("document_metadata", "document_count", ["lang"], "metadata_name_value"))
    dup = _ok(root, _params("document_metadata", "document_count", ["lang", "lang"], "metadata_name_value"))
    assert dup == single


def test_ac2_omitted_keys_queries_all_registered_keys_for_source(root: Path):
    # Restrict registry to two keys to verify exact all-keys behaviour.
    registry = {MetadataSource.document: {"lang": DataType.string, "year": DataType.int}}
    metadata = FakeMetadataRepository(registry=registry)
    omitted = _ok(root, _params("document_metadata", "document_count", None, "metadata_name_value"), metadata)
    explicit = _ok(
        root, _params("document_metadata", "document_count", ["lang", "year"], "metadata_name_value"), metadata
    )
    assert omitted == explicit
    assert omitted["items"] == _oracle_metadata(
        "document_metadata", ["lang", "year"], "metadata_name_value", "document_count"
    )


def test_ac2_omitted_keys_with_empty_registry_skips_duckdb(root: Path, monkeypatch: pytest.MonkeyPatch):
    runs: list[Any] = []
    real_run = DuckDBRunner.run

    async def spy_run(self: DuckDBRunner, fn: Any) -> Any:
        runs.append(fn)
        return await real_run(self, fn)

    monkeypatch.setattr(DuckDBRunner, "run", spy_run)
    metadata = FakeMetadataRepository(registry={})
    assert _ok(root, _params("document_metadata", "document_count"), metadata) == EMPTY_PAGE
    assert metadata.calls == [MetadataSource.document]
    assert runs == []


@pytest.mark.anyio
async def test_ac2_metadata_repository_types_by_source_reads_session():
    class FakeResult:
        def all(self) -> list[tuple[str, DataType]]:
            return [("conf", DataType.float), ("lang", DataType.string)]

    class FakeSession:
        def __init__(self) -> None:
            self.statements: list[Any] = []

        async def execute(self, stmt: Any) -> FakeResult:
            self.statements.append(stmt)
            return FakeResult()

    session = FakeSession()
    result = await MetadataRepository(session).types_by_source(MetadataSource.document)  # type: ignore[arg-type]
    assert result == {"conf": DataType.float, "lang": DataType.string}
    assert len(session.statements) == 1


# ====================================================================================================================
# AC3 & AC4: RFC 6901 special keys, JSON types, arrays/nulls/objects, display modes, multi-key grouping
# ====================================================================================================================
@pytest.mark.parametrize(("category", "value"), METADATA_PAIRS)
@pytest.mark.parametrize("display", ["metadata_value", "metadata_name", "metadata_name_value"])
def test_ac3_ac4_omitted_keys_match_oracle_across_all_categories_and_displays(
    root: Path, category: str, value: str, display: str
):
    keys = list(DEFAULT_REGISTRY[SOURCE_OF[category]])
    body = _ok(root, _params(category, value, None, display, ("limit", "100")))
    assert body["items"] == _oracle_metadata(category, keys, display, value)


@pytest.mark.parametrize(("category", "value"), METADATA_PAIRS)
def test_ac4_omitted_display_defaults_to_metadata_value(root: Path, category: str, value: str):
    default = _ok(root, _params(category, value, ["shared"]))
    explicit = _ok(root, _params(category, value, ["shared"], "metadata_value"))
    assert default == explicit


@pytest.mark.parametrize("key", SPECIAL_KEYS)
def test_ac3_rfc6901_special_character_keys_read_literally(root: Path, key: str):
    body = _ok(root, _params("document_metadata", "document_count", [key], "metadata_name_value"))
    expected = _oracle_metadata("document_metadata", [key], "metadata_name_value", "document_count")
    assert body["items"] == expected
    assert body["items"], f"expected non-empty result for special key {key!r}"


def test_ac3_array_unnesting_and_type_conversion(root: Path):
    # tags across d1..d4: d1=["a","b","a"], d2=["b","c"], d3=[1, True, None, {}], d4=[]
    body = _ok(root, _params("document_metadata", "document_count", ["tags"], "metadata_value"))
    assert body["items"] == [
        {"display": "b", "value": 2},
        {"display": "1", "value": 1},
        {"display": "a", "value": 1},
        {"display": "c", "value": 1},
        {"display": "true", "value": 1},
    ]


def test_ac4_metadata_name_groups_to_one_row_per_key(root: Path):
    body = _ok(root, _params("document_metadata", "document_count", ["lang", "year", "reviewed"], "metadata_name"))
    # lang: d1, d2, d3 (d4 has object -> skipped) -> 3
    # year: d1, d2 (d3 null, d4 missing -> skipped) -> 2
    # reviewed: d1, d2 -> 2
    assert body["items"] == [
        {"display": "lang", "value": 3},
        {"display": "reviewed", "value": 2},
        {"display": "year", "value": 2},
    ]


def test_ac4_metadata_value_merges_across_keys_without_double_counting_unit(root: Path):
    # In annotation_metadata: "labels" has "a" on a0, a3; "shared" has "x" on a0, a4.
    # Use document_metadata with tags (d1 has "a") and shared (d1 has "x", d2 has "x"):
    registry = {MetadataSource.document: {"k1": DataType.string, "k2": DataType.string}}
    tmp = root / "merge_test"
    _write_job(
        tmp,
        "job-1",
        None,
        None,
        [
            ("d1", {"k1": "same", "k2": "same"}),
            ("d2", {"k1": "same", "k2": "other"}),
        ],
    )
    meta = FakeMetadataRepository(registry=registry)
    by_val = _ok(tmp, _params("document_metadata", "document_count", ["k1", "k2"], "metadata_value"), meta)
    assert by_val["items"] == [
        {"display": "same", "value": 2},
        {"display": "other", "value": 1},
    ]
    by_name_val = _ok(tmp, _params("document_metadata", "document_count", ["k1", "k2"], "metadata_name_value"), meta)
    assert by_name_val["items"] == [
        {"display": "k1 :: same", "value": 2},
        {"display": "k2 :: other", "value": 1},
        {"display": "k2 :: same", "value": 1},
    ]


# ====================================================================================================================
# AC5: DuckDBRunner order, sorting, pagination, missing snapshots, 401
# ====================================================================================================================
def test_ac5_metadata_checked_before_duckdb_runner(root: Path, monkeypatch: pytest.MonkeyPatch):
    events: list[str] = []
    real_run = DuckDBRunner.run

    async def spy_run(self: DuckDBRunner, fn: Any) -> Any:
        events.append("duckdb_run")
        return await real_run(self, fn)

    monkeypatch.setattr(DuckDBRunner, "run", spy_run)
    metadata = FakeMetadataRepository(events=events)
    _ok(root, _params("sentence_metadata", "sentence_count", ["speaker"]), metadata)
    assert events == ["types:sentence", "duckdb_run"]


def test_ac5_pagination_and_previous_cursor_clamping(tmp_path: Path):
    docs = [(f"d{i}", {"tag": f"t{i:02d}"}) for i in range(7)]
    _write_job(tmp_path, "job-1", None, None, docs)
    metadata = FakeMetadataRepository(registry={MetadataSource.document: {"tag": DataType.string}})

    p1 = _ok(
        tmp_path,
        _params("document_metadata", "document_count", ["tag"], None, ("limit", "5"), ("cursor", "1")),
        metadata,
    )
    p2 = _ok(
        tmp_path,
        _params("document_metadata", "document_count", ["tag"], None, ("limit", "5"), ("cursor", "2")),
        metadata,
    )
    past = _ok(
        tmp_path,
        _params("document_metadata", "document_count", ["tag"], None, ("limit", "5"), ("cursor", "9")),
        metadata,
    )

    assert (p1["total"], p1["total_pages"], p1["next_cursor"], p1["previous_cursor"]) == (7, 2, 2, None)
    assert len(p1["items"]) == 5
    assert (p2["total"], p2["total_pages"], p2["next_cursor"], p2["previous_cursor"]) == (7, 2, None, 1)
    assert len(p2["items"]) == 2
    assert (past["items"], past["next_cursor"], past["previous_cursor"]) == ([], None, 2)


def test_ac5_missing_snapshots_return_empty_page(tmp_path: Path):
    # Annotations-only snapshot: sentence_metadata and document_metadata are empty.
    annotations_only = tmp_path / "ann_only"
    _write_job(annotations_only, "job-1", ANNOTATION_ROWS, None, None)
    assert _ok(annotations_only, _params("sentence_metadata", "sentence_count", ["speaker"])) == EMPTY_PAGE
    assert _ok(annotations_only, _params("document_metadata", "document_count", ["lang"])) == EMPTY_PAGE

    # Completely empty root: all three categories return empty.
    empty_root = tmp_path / "empty"
    for category, value in METADATA_PAIRS:
        assert _ok(empty_root, _params(category, value, ["shared"])) == EMPTY_PAGE


def test_ac5_unauthenticated_request_returns_401(root: Path):
    response = _client(root, authenticated=False).get(
        QUERY_URL, params=_params("document_metadata", "document_count", ["lang"])
    )
    assert response.status_code == 401


# ====================================================================================================================
# Direct unit tests for queries.metadata_count_series
# ====================================================================================================================
def test_queries_metadata_count_series_empty_keys_and_validation():
    table = ibis.memtable({"document_id": ["d1"], "metadata_json": ['{"lang": "en"}']})
    con = ibis.duckdb.connect()
    try:
        empty = queries.metadata_count_series(table, [], "metadata_value", "document_count")
        assert con.to_pyarrow(empty).to_pylist() == []
    finally:
        con.disconnect()

    with pytest.raises(ValueError, match="unknown metadata display"):
        queries.metadata_count_series(table, ["lang"], "bad", "document_count")
    with pytest.raises(ValueError, match="unknown metadata count value"):
        queries.metadata_count_series(table, ["lang"], "metadata_value", "metadata_value")
