"""Tests for ``GET /analytics/entity_counts``, ``AnalyticsRepository.entity_counts``, ``queries.entity_counts``,
and ``queries.with_nodes_and_leaves``.

Parquet files live in ``tmp_path``; the ontology repository is a fake. No models, GPU, network or database are used.
"""

from pathlib import Path
from typing import Any

import ibis
import pyarrow as pa
import pyarrow.parquet as pq
import pytest
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.testclient import TestClient

from lang3s.services.apps.main import app as main_app
from lang3s.services.apps.main import global_coded_exception_handler, validation_exception_handler
from lang3s.services.common.exceptions import CodedException
from lang3s.services.common.security import AuthedUser, require_auth
from lang3s.services.domain.analytics import generations, queries
from lang3s.services.domain.analytics.repository import AnalyticsRepository, get_analytics_repository
from lang3s.services.domain.analytics.router import analytics_router
from lang3s.services.domain.analytics.runner import DuckDBRunner
from lang3s.services.domain.analytics.snapshots import ANNOTATION_SCHEMA
from lang3s.services.domain.ontology import schemas as ontology_schemas
from lang3s.services.domain.ontology.router import get_ontology_repository

USER = AuthedUser(user_id="user-1", role="user", permissions={})
ENTITY_COUNTS_URL = "/analytics/entity_counts"
GEN = "gen-0001"
EMPTY_PAGE = {"items": [], "total": 0, "total_pages": 0, "next_cursor": None, "previous_cursor": None}

type OntologyRow = tuple[int, str, str, str | None]

ONTOLOGY: list[OntologyRow] = [
    (1, "ALL", "ALL", None),
    (2, "ALL.Entity", "Entity", None),
    (3, "ALL.Entity.Person", "Person", "entity:person"),
    (4, "ALL.Entity.Organization", "Organization", "entity:org"),
    (5, "ALL.State", "State", None),
    (6, "ALL.State.Emotion", "Emotion", "state:emotion"),
]

# (document_id, sentence_id, mapping, content)
# Each entity has strictly distinct order across the four metrics:
# - ("Person", "Alice"):      mention=6, sentence=2, document=1, mentions_per_document=6.0
# - ("Organization", "Acme"): mention=4, sentence=4, document=2, mentions_per_document=2.0
# - ("Emotion", "joy"):       mention=3, sentence=3, document=3, mentions_per_document=1.0
# Plus unmapped / null mapping rows that must be excluded.
AnnotationTuple = tuple[str, str, str | None, str]
ANNOTATIONS: list[AnnotationTuple] = [
    # Alice: 6 mentions, 2 sentences (d1-s1, d1-s2), 1 document (d1) -> mpd = 6.0
    ("d1", "d1-s1", "entity:person", "Alice"),
    ("d1", "d1-s1", "entity:person", "Alice"),
    ("d1", "d1-s1", "entity:person", "Alice"),
    ("d1", "d1-s2", "entity:person", "Alice"),
    ("d1", "d1-s2", "entity:person", "Alice"),
    ("d1", "d1-s2", "entity:person", "Alice"),
    # Acme: 4 mentions, 4 sentences, 2 documents (d1, d2) -> mpd = 2.0
    ("d1", "d1-s1", "entity:org", "Acme"),
    ("d1", "d1-s2", "entity:org", "Acme"),
    ("d2", "d2-s1", "entity:org", "Acme"),
    ("d2", "d2-s2", "entity:org", "Acme"),
    # joy: 3 mentions, 3 sentences, 3 documents (d1, d2, d3) -> mpd = 1.0
    ("d1", "d1-s1", "state:emotion", "joy"),
    ("d2", "d2-s1", "state:emotion", "joy"),
    ("d3", "d3-s1", "state:emotion", "joy"),
    # Excluded rows (null mapping or mapping absent from ontology)
    ("d1", "d1-s1", None, "unmapped-null"),
    ("d1", "d1-s1", "entity:unknown", "unmapped-other"),
]


class FakeOntologyRepository:
    """Stands in for ``OntologyRepository`` with subtree path filtering."""

    def __init__(self, rows: list[OntologyRow] = ONTOLOGY) -> None:
        self._rows = [ontology_schemas.OntologyNodeMapping(*row) for row in rows]
        self.calls = 0
        self.received_paths: list[list[str] | None] = []

    async def nodes_with_mappings(self, paths: list[str] | None = None) -> list[ontology_schemas.OntologyNodeMapping]:
        self.calls += 1
        self.received_paths.append(paths)
        if not paths:
            return list(self._rows)
        return [row for row in self._rows if any(row.path == p or row.path.startswith(f"{p}.") for p in paths)]


def _write_annotations(root: Path, rows: list[AnnotationTuple] = ANNOTATIONS) -> Path:
    job_dir = root / GEN / "annotations" / "job-1"
    job_dir.mkdir(parents=True, exist_ok=True)
    generations.write_current(root, GEN)
    table = pa.Table.from_pylist(
        [
            {
                "annotation_id": f"a{i}",
                "document_id": document_id,
                "sentence_id": sentence_id,
                "type": "entity",
                "value": "Entity",
                "mapping": mapping,
                "content": content,
                "normalized": content.upper(),
                "metadata_json": "{}",
                "source": "test",
            }
            for i, (document_id, sentence_id, mapping, content) in enumerate(rows)
        ],
        schema=ANNOTATION_SCHEMA,
    )
    pq.write_table(table, job_dir / "part.parquet")
    return root


@pytest.fixture
def root(tmp_path: Path) -> Path:
    return _write_annotations(tmp_path)


def _client(
    root: Path,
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
    fake = ontology if ontology is not None else FakeOntologyRepository()
    app.dependency_overrides[get_ontology_repository] = lambda: fake
    return TestClient(app, raise_server_exceptions=False)


def _assert_validation_error(response: Any) -> None:
    assert response.status_code == 422, response.text
    body = response.json()
    assert body["code"] == 422
    assert body["reason"] == "validation_error"
    assert isinstance(body["detail"], str)


# ====================================================================================================================
# OpenAPI, authentication, and 422 validation
# ====================================================================================================================
def test_openapi_registers_entity_counts():
    operation = main_app.openapi()["paths"][ENTITY_COUNTS_URL]["get"]
    assert operation["operationId"] == "entityCounts"


def test_unauthenticated_request_returns_401(root: Path):
    response = _client(root, authenticated=False).get(ENTITY_COUNTS_URL)
    assert response.status_code == 401


@pytest.mark.parametrize(
    "params",
    [
        pytest.param([("order_by", "invalid_metric")], id="invalid-order-by"),
        pytest.param([("unknown", "param")], id="unknown-param"),
        pytest.param([("cursor", "0")], id="cursor-zero"),
        pytest.param([("limit", "4")], id="limit-below-min"),
        pytest.param([("limit", "101")], id="limit-above-max"),
        pytest.param([("nodes", f"ALL.N{i}") for i in range(26)], id="too-many-nodes"),
        pytest.param([("nodes", "")], id="empty-node-path"),
        pytest.param([("nodes", "ALL..Entity")], id="double-dot-node-path"),
        pytest.param([("nodes", ".ALL")], id="leading-dot-node-path"),
        pytest.param([("nodes", "ALL.")], id="trailing-dot-node-path"),
        pytest.param([("nodes", "bad path!")], id="invalid-chars-node-path"),
        pytest.param([("nodes", "ALL.Entity*")], id="wildcard-node-path"),
        pytest.param([("nodes", "a" * 256)], id="too-long-node-path"),
    ],
)
def test_invalid_requests_return_422_without_querying(
    root: Path, params: list[tuple[str, str]], monkeypatch: pytest.MonkeyPatch
):
    runs: list[Any] = []
    real_run = DuckDBRunner.run

    async def spy_run(self: DuckDBRunner, fn: Any) -> Any:
        runs.append(fn)
        return await real_run(self, fn)

    monkeypatch.setattr(DuckDBRunner, "run", spy_run)
    ontology = FakeOntologyRepository()
    _assert_validation_error(_client(root, ontology).get(ENTITY_COUNTS_URL, params=params))
    assert ontology.calls == 0
    assert runs == []


# ====================================================================================================================
# Direct unit tests for queries.with_nodes_and_leaves and queries.entity_counts
# ====================================================================================================================
def test_queries_with_nodes_and_leaves_attaches_leaf_and_excludes_unmapped():
    table = ibis.memtable(
        {
            "annotation_id": ["a1", "a2", "a3"],
            "document_id": ["d1", "d1", "d1"],
            "sentence_id": ["s1", "s1", "s1"],
            "mapping": ["entity:person", None, "entity:unknown"],
            "content": ["Alice", "Nobody", "Unknown"],
        }
    )
    con = ibis.duckdb.connect()
    try:
        joined = queries.with_nodes_and_leaves(table, ONTOLOGY)
        rows = con.to_pyarrow(joined).to_pylist()
    finally:
        con.disconnect()

    assert len(rows) == 1
    assert rows[0]["content"] == "Alice"
    assert rows[0]["node"] == "entity:person"
    assert rows[0]["leaf"] == "Person"


@pytest.mark.parametrize(
    ("order_by", "expected_entities"),
    [
        ("mention_count", ["ALICE", "ACME", "JOY"]),
        ("sentence_count", ["ACME", "JOY", "ALICE"]),
        ("document_count", ["JOY", "ACME", "ALICE"]),
        ("mentions_per_document", ["ALICE", "ACME", "JOY"]),
    ],
)
def test_queries_entity_counts_computes_metrics_and_orders_descending(order_by: str, expected_entities: list[str]):
    table = ibis.memtable(
        {
            "annotation_id": [f"a{i}" for i in range(len(ANNOTATIONS))],
            "document_id": [r[0] for r in ANNOTATIONS],
            "sentence_id": [r[1] for r in ANNOTATIONS],
            "mapping": [r[2] for r in ANNOTATIONS],
            "content": [r[3] for r in ANNOTATIONS],
            "normalized": [r[3].upper() for r in ANNOTATIONS],
        }
    )
    con = ibis.duckdb.connect()
    try:
        joined = queries.with_nodes_and_leaves(table, ONTOLOGY)
        rows = con.to_pyarrow(queries.entity_counts(joined, order_by)).to_pylist()  # type: ignore[arg-type]
    finally:
        con.disconnect()

    assert [r["normalized"] for r in rows] == expected_entities


# ====================================================================================================================
# Route behavior: counts, sorting, node filtering, empty ontology, and pagination
# ====================================================================================================================
def test_entity_counts_default_order_and_item_shape(root: Path):
    response = _client(root).get(ENTITY_COUNTS_URL)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body == {
        "items": [
            {
                "entity": "ALICE",
                "entity_type": "Person",
                "mention_count": 6,
                "sentence_count": 2,
                "document_count": 1,
                "mentions_per_document": 6.0,
            },
            {
                "entity": "ACME",
                "entity_type": "Organization",
                "mention_count": 4,
                "sentence_count": 4,
                "document_count": 2,
                "mentions_per_document": 2.0,
            },
            {
                "entity": "JOY",
                "entity_type": "Emotion",
                "mention_count": 3,
                "sentence_count": 3,
                "document_count": 3,
                "mentions_per_document": 1.0,
            },
        ],
        "total": 3,
        "total_pages": 1,
        "next_cursor": None,
        "previous_cursor": None,
    }


@pytest.mark.parametrize(
    ("order_by", "expected_entities"),
    [
        ("mention_count", ["ALICE", "ACME", "JOY"]),
        ("sentence_count", ["ACME", "JOY", "ALICE"]),
        ("document_count", ["JOY", "ACME", "ALICE"]),
        ("mentions_per_document", ["ALICE", "ACME", "JOY"]),
    ],
)
def test_entity_counts_order_by_metrics(root: Path, order_by: str, expected_entities: list[str]):
    response = _client(root).get(ENTITY_COUNTS_URL, params={"order_by": order_by})
    assert response.status_code == 200, response.text
    assert [item["entity"] for item in response.json()["items"]] == expected_entities


def test_entity_counts_filters_by_nodes(root: Path):
    ontology = FakeOntologyRepository()
    response = _client(root, ontology).get(ENTITY_COUNTS_URL, params=[("nodes", "ALL.Entity")])
    assert response.status_code == 200, response.text
    assert ontology.received_paths == [["ALL.Entity"]]
    assert [item["entity"] for item in response.json()["items"]] == ["ALICE", "ACME"]


def test_entity_counts_empty_ontology_skips_duckdb_and_returns_empty_page(
    root: Path, monkeypatch: pytest.MonkeyPatch
):
    runs: list[Any] = []
    real_run = DuckDBRunner.run

    async def spy_run(self: DuckDBRunner, fn: Any) -> Any:
        runs.append(fn)
        return await real_run(self, fn)

    monkeypatch.setattr(DuckDBRunner, "run", spy_run)
    ontology = FakeOntologyRepository(rows=[])
    response = _client(root, ontology).get(ENTITY_COUNTS_URL)
    assert response.status_code == 200, response.text
    assert response.json() == EMPTY_PAGE
    assert runs == []


def test_entity_counts_pagination(tmp_path: Path):
    ontology_rows: list[OntologyRow] = [(1, "ALL", "ALL", None), (2, "ALL.Entity.Person", "Person", "entity:person")]
    rows: list[AnnotationTuple] = [
        ("d1", f"d1-s{i}", "entity:person", f"Entity{i:02d}") for i in range(7) for _ in range(7 - i)
    ]
    _write_annotations(tmp_path, rows)
    ontology = FakeOntologyRepository(ontology_rows)

    page1 = _client(tmp_path, ontology).get(ENTITY_COUNTS_URL, params={"limit": 5, "cursor": 1}).json()
    page2 = _client(tmp_path, ontology).get(ENTITY_COUNTS_URL, params={"limit": 5, "cursor": 2}).json()

    assert (page1["total"], page1["total_pages"], page1["next_cursor"], page1["previous_cursor"]) == (7, 2, 2, None)
    assert len(page1["items"]) == 5
    assert (page2["total"], page2["total_pages"], page2["next_cursor"], page2["previous_cursor"]) == (7, 2, None, 1)
    assert len(page2["items"]) == 2

    past = _client(tmp_path, ontology).get(ENTITY_COUNTS_URL, params={"limit": 5, "cursor": 5}).json()
    assert (past["items"], past["next_cursor"], past["previous_cursor"]) == ([], None, 2)


def test_entity_counts_accepts_hyphenated_nodes(tmp_path: Path):
    ontology_rows: list[OntologyRow] = [
        (1, "ALL", "ALL", None),
        (2, "ALL.Entity.Pre-Med", "Pre-Med", "entity:pre-med"),
    ]
    _write_annotations(tmp_path, [("d1", "s0", "entity:pre-med", "Biology")])
    ontology = FakeOntologyRepository(ontology_rows)

    response = _client(tmp_path, ontology).get(ENTITY_COUNTS_URL, params=[("nodes", "ALL.Entity.Pre-Med")])
    assert response.status_code == 200, response.text
    assert ontology.received_paths == [["ALL.Entity.Pre-Med"]]
    assert [item["entity"] for item in response.json()["items"]] == ["BIOLOGY"]


def test_entity_counts_missing_snapshots_returns_empty_page(tmp_path: Path):
    response = _client(tmp_path).get(ENTITY_COUNTS_URL, params={"cursor": 2})
    assert response.status_code == 200, response.text
    assert response.json() == EMPTY_PAGE


def test_entity_counts_counts_distinct_sentences_across_documents(tmp_path: Path):
    ontology_rows: list[OntologyRow] = [(1, "ALL", "ALL", None), (2, "ALL.Entity.Person", "Person", "entity:person")]
    # Same sentence_id "s0" in two different documents must count as 2 sentences.
    _write_annotations(
        tmp_path,
        [
            ("d1", "s0", "entity:person", "Alice"),
            ("d2", "s0", "entity:person", "Alice"),
        ],
    )
    response = _client(tmp_path, FakeOntologyRepository(ontology_rows)).get(ENTITY_COUNTS_URL)
    assert response.status_code == 200, response.text
    assert response.json()["items"] == [
        {
            "entity": "ALICE",
            "entity_type": "Person",
            "mention_count": 2,
            "sentence_count": 2,
            "document_count": 2,
            "mentions_per_document": 1.0,
        }
    ]


def test_entity_counts_tie_breaks_by_entity_then_entity_type(tmp_path: Path):
    ontology_rows: list[OntologyRow] = [
        (1, "ALL", "ALL", None),
        (2, "ALL.Entity.Zebra", "Zebra", "entity:z"),
        (3, "ALL.Entity.Alpha", "Alpha", "entity:a"),
    ]
    _write_annotations(
        tmp_path,
        [
            ("d1", "s0", "entity:z", "Beta"),
            ("d1", "s1", "entity:z", "Same"),
            ("d1", "s2", "entity:a", "Same"),
            ("d1", "s3", "entity:a", "Alpha"),
        ],
    )
    response = _client(tmp_path, FakeOntologyRepository(ontology_rows)).get(ENTITY_COUNTS_URL)
    assert response.status_code == 200, response.text
    assert [(i["entity"], i["entity_type"]) for i in response.json()["items"]] == [
        ("ALPHA", "Alpha"),
        ("BETA", "Zebra"),
        ("SAME", "Alpha"),
        ("SAME", "Zebra"),
    ]


def test_entity_counts_excludes_null_and_empty_content(tmp_path: Path):
    ontology_rows: list[OntologyRow] = [(1, "ALL", "ALL", None), (2, "ALL.Entity.Person", "Person", "entity:person")]
    job_dir = tmp_path / GEN / "annotations" / "job-1"
    job_dir.mkdir(parents=True, exist_ok=True)
    generations.write_current(tmp_path, GEN)
    table = pa.Table.from_pylist(
        [
            {
                "annotation_id": "a0",
                "document_id": "d1",
                "sentence_id": "s0",
                "type": "entity",
                "value": "Entity",
                "mapping": "entity:person",
                "content": None,
                "normalized": None,
                "metadata_json": "{}",
                "source": "test",
            },
            {
                "annotation_id": "a1",
                "document_id": "d1",
                "sentence_id": "s1",
                "type": "entity",
                "value": "Entity",
                "mapping": "entity:person",
                "content": "",
                "normalized": "",
                "metadata_json": "{}",
                "source": "test",
            },
            {
                "annotation_id": "a2",
                "document_id": "d1",
                "sentence_id": "s2",
                "type": "entity",
                "value": "Entity",
                "mapping": "entity:person",
                "content": "Alice",
                "normalized": "ALICE",
                "metadata_json": "{}",
                "source": "test",
            },
        ],
        schema=ANNOTATION_SCHEMA,
    )
    pq.write_table(table, job_dir / "part.parquet")

    response = _client(tmp_path, FakeOntologyRepository(ontology_rows)).get(ENTITY_COUNTS_URL)
    assert response.status_code == 200, response.text
    assert [item["entity"] for item in response.json()["items"]] == ["ALICE"]


def test_entity_counts_groups_by_normalized_across_surface_forms(tmp_path: Path):
    ontology_rows: list[OntologyRow] = [(1, "ALL", "ALL", None), (2, "ALL.Entity.Person", "Person", "entity:person")]
    _write_annotations(
        tmp_path,
        [
            ("d1", "s0", "entity:person", "Alice"),
            ("d1", "s0", "entity:person", "alice"),
            ("d2", "s1", "entity:person", "ALICE"),
        ],
    )
    response = _client(tmp_path, FakeOntologyRepository(ontology_rows)).get(ENTITY_COUNTS_URL)
    assert response.status_code == 200, response.text
    assert response.json()["items"] == [
        {
            "entity": "ALICE",
            "entity_type": "Person",
            "mention_count": 3,
            "sentence_count": 2,
            "document_count": 2,
            "mentions_per_document": 1.5,
        }
    ]


def test_entity_counts_excludes_null_and_empty_normalized_even_with_content(tmp_path: Path):
    ontology_rows: list[OntologyRow] = [(1, "ALL", "ALL", None), (2, "ALL.Entity.Person", "Person", "entity:person")]
    job_dir = tmp_path / GEN / "annotations" / "job-1"
    job_dir.mkdir(parents=True, exist_ok=True)
    generations.write_current(tmp_path, GEN)
    table = pa.Table.from_pylist(
        [
            {
                "annotation_id": "a0",
                "document_id": "d1",
                "sentence_id": "s0",
                "type": "entity",
                "value": "Entity",
                "mapping": "entity:person",
                "content": "Ghost",
                "normalized": None,
                "metadata_json": "{}",
                "source": "test",
            },
            {
                "annotation_id": "a1",
                "document_id": "d1",
                "sentence_id": "s1",
                "type": "entity",
                "value": "Entity",
                "mapping": "entity:person",
                "content": "Empty",
                "normalized": "",
                "metadata_json": "{}",
                "source": "test",
            },
            {
                "annotation_id": "a2",
                "document_id": "d1",
                "sentence_id": "s2",
                "type": "entity",
                "value": "Entity",
                "mapping": "entity:person",
                "content": "Alice",
                "normalized": "ALICE",
                "metadata_json": "{}",
                "source": "test",
            },
        ],
        schema=ANNOTATION_SCHEMA,
    )
    pq.write_table(table, job_dir / "part.parquet")

    response = _client(tmp_path, FakeOntologyRepository(ontology_rows)).get(ENTITY_COUNTS_URL)
    assert response.status_code == 200, response.text
    assert [item["entity"] for item in response.json()["items"]] == ["ALICE"]
