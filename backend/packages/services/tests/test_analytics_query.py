"""Story 088-analytics-query-annotations-and-topics: simplified ``GET /analytics/query`` for annotations and topics.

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
from lang3s.services.domain.analytics.snapshots import ANNOTATION_SCHEMA, SENTENCE_TOPIC_SCHEMA
from lang3s.services.domain.metadata.models import DataType, MetadataSource
from lang3s.services.domain.metadata.router import get_metadata_repository
from lang3s.services.domain.ontology import schemas as ontology_schemas
from lang3s.services.domain.ontology.router import get_ontology_repository

USER = AuthedUser(user_id="user-1", role="user", permissions={})
QUERY_URL = "/analytics/query"
GEN = "gen-0001"

EMPTY_PAGE = {"items": [], "total": 0, "total_pages": 0, "next_cursor": None, "previous_cursor": None}

type OntologyRow = tuple[int, str, str, str | None]

ONTOLOGY: list[OntologyRow] = [
    (1, "ALL", "ALL", None),
    (2, "ALL.Entity", "Entity", None),
    (3, "ALL.Entity.Person", "Person", "entity:person"),
    (4, "ALL.Entity.Person.Politician", "Politician", "entity:politician"),
    (5, "ALL.Entity.Organization", "Organization", "entity:org"),
    (6, "ALL.Entity.Organization", "Organization", "entity:company"),
    (7, "ALL.Event", "Event", None),
    (8, "ALL.Event.Attack", "Attack", "event:attack"),
]
LEAF_OF: dict[str, str] = {mapping: name for _, _, name, mapping in ONTOLOGY if mapping is not None}

# (document_id, sentence_id, mapping, value, content, normalized)
# ``value`` and ``content`` differ intentionally from ``normalized`` so tests prove ``normalized`` is read.
AnnotationTuple = tuple[str, str, str | None, str | None, str, str | None]
ANNOTATIONS: list[AnnotationTuple] = [
    ("d1", "s0", "entity:person", "raw_val_0", "Obama", "BARACK OBAMA"),
    ("d1", "s0", "entity:person", "raw_val_1", "he", "BARACK OBAMA"),
    ("d1", "s1", "entity:politician", "raw_val_2", "Obama", "BARACK OBAMA"),
    ("d1", "s1", "entity:person", "raw_val_3", "Michelle", "MICHELLE OBAMA"),
    ("d2", "s0", "entity:org", "raw_val_4", "Acme", "ACME CORP"),
    ("d2", "s1", "entity:company", "raw_val_5", "Acme Co", "ACME CORP"),
    ("d2", "s1", "event:attack", "raw_val_6", "raid", "RAID"),
    # Null and empty normalized: counted in ontology_node, skipped in content displays.
    ("d3", "s0", "entity:person", "raw_val_7", "Anon", None),
    ("d3", "s0", "entity:politician", "raw_val_8", "Blank", ""),
    # Unmapped / null mapping / raw sentence rows: always excluded in every annotation display mode.
    ("d1", "s0", None, "Sentence", "full sentence", "FULL SENTENCE"),
    ("d1", "s0", "sentence:sentence", "Sentence", "full sentence", "FULL SENTENCE"),
    ("d3", "s0", "entity:unknown", "Other", "Paris", "PARIS"),
]

# (document_id, sentence_id, topic_id, topic_name)
TOPIC_ROWS: list[tuple[str, str, int, str]] = [
    ("d1", "s0", 1, "Politics"),
    ("d1", "s0", 2, "Sports"),
    ("d1", "s1", 3, "Politics"),  # different topic_id, same topic_name
    ("d2", "s0", 1, "Politics"),
    ("d2", "s0", 3, "Politics"),  # same sentence assigned to two topic_ids with the same topic_name
    ("d2", "s1", 2, "Sports"),
    ("d3", "s0", 2, "Sports"),  # same sentence_id "s0" as d1 and d2 -> distinct sentence
]


class FakeOntologyRepository:
    """Stands in for ``OntologyRepository``."""

    def __init__(self, rows: list[OntologyRow] = ONTOLOGY, events: list[str] | None = None) -> None:
        self._rows = [ontology_schemas.OntologyNodeMapping(*row) for row in rows]
        self.calls = 0
        self.received_paths: list[list[str] | None] = []
        self._events = events

    async def nodes_with_mappings(self, paths: list[str] | None = None) -> list[ontology_schemas.OntologyNodeMapping]:
        self.calls += 1
        self.received_paths.append(paths)
        if self._events is not None:
            self._events.append("nodes_with_mappings")
        if not paths:
            return list(self._rows)
        return [row for row in self._rows if any(row.path == p or row.path.startswith(f"{p}.") for p in paths)]


class FakeMetadataRepository:
    """Stands in for ``MetadataRepository``."""

    def __init__(self) -> None:
        self.calls: list[MetadataSource] = []

    async def types_by_source(self, source: MetadataSource) -> dict[str, DataType]:
        self.calls.append(source)
        return {}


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
                "value": value,
                "mapping": mapping,
                "content": content,
                "normalized": normalized,
                "metadata_json": "{}",
                "source": "test",
            }
            for i, (document_id, sentence_id, mapping, value, content, normalized) in enumerate(rows)
        ],
        schema=ANNOTATION_SCHEMA,
    )
    pq.write_table(table, job_dir / "part.parquet")
    return root


def _write_topics(root: Path, rows: list[tuple[str, str, int, str]] = TOPIC_ROWS) -> Path:
    gen_dir = root / GEN
    topics_dir = gen_dir / "topics-0001"
    topics_dir.mkdir(parents=True, exist_ok=True)
    generations.write_current(root, GEN)
    link = gen_dir / generations.TOPICS_DIR
    if not link.exists():
        link.symlink_to(topics_dir.name, target_is_directory=True)
    table = pa.Table.from_pylist(
        [
            {"document_id": d, "sentence_id": s, "topic_id": tid, "topic_name": name}
            for d, s, tid, name in rows
        ],
        schema=SENTENCE_TOPIC_SCHEMA,
    )
    pq.write_table(table, topics_dir / "part.parquet")
    return root


@pytest.fixture
def root(tmp_path: Path) -> Path:
    _write_annotations(tmp_path)
    _write_topics(tmp_path)
    return tmp_path


def _client(
    root: Path,
    ontology: FakeOntologyRepository | None = None,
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
    fake = ontology if ontology is not None else FakeOntologyRepository()
    app.dependency_overrides[get_ontology_repository] = lambda: fake
    fake_metadata = metadata if metadata is not None else FakeMetadataRepository()
    app.dependency_overrides[get_metadata_repository] = lambda: fake_metadata
    return TestClient(app, raise_server_exceptions=False)


def _get(
    root: Path,
    params: list[tuple[str, str]] | dict[str, Any],
    ontology: FakeOntologyRepository | None = None,
    metadata: FakeMetadataRepository | None = None,
) -> Any:
    return _client(root, ontology, metadata).get(QUERY_URL, params=params)


def _ok(
    root: Path,
    params: list[tuple[str, str]] | dict[str, Any],
    ontology: FakeOntologyRepository | None = None,
    metadata: FakeMetadataRepository | None = None,
) -> dict[str, Any]:
    response = _get(root, params, ontology, metadata)
    assert response.status_code == 200, response.text
    return response.json()


def _assert_validation_error(response: Any) -> str:
    assert response.status_code == 422, response.text
    body = response.json()
    assert body["code"] == 422
    assert body["reason"] == "validation_error"
    assert isinstance(body["detail"], str)
    assert "items" not in body
    return body["detail"]


def _unit_key(value: str, index: int, document_id: str, sentence_id: str) -> Any:
    return {
        "mention_count": f"a{index}",
        "sentence_count": (document_id, sentence_id),
        "document_count": document_id,
    }[value]


def _oracle_annotation(display: str, value: str) -> list[dict[str, Any]]:
    buckets: dict[str, set[Any]] = {}
    for i, (document_id, sentence_id, mapping, _, _, normalized) in enumerate(ANNOTATIONS):
        if mapping is None or mapping not in LEAF_OF:
            continue
        leaf = LEAF_OF[mapping]
        if display == "ontology_node":
            label = leaf
        elif not normalized:
            continue
        elif display == "normalized_content":
            label = normalized
        else:
            label = f"{leaf} :: {normalized}"
        buckets.setdefault(label, set()).add(_unit_key(value, i, document_id, sentence_id))
    ordered = sorted(((label, len(units)) for label, units in buckets.items()), key=lambda pair: (-pair[1], pair[0]))
    return [{"display": label, "value": count} for label, count in ordered]


def _oracle_topic(value: str) -> list[dict[str, Any]]:
    buckets: dict[str, set[Any]] = {}
    for document_id, sentence_id, _, topic_name in TOPIC_ROWS:
        unit = (document_id, sentence_id) if value == "sentence_count" else document_id
        buckets.setdefault(topic_name, set()).add(unit)
    ordered = sorted(((label, len(units)) for label, units in buckets.items()), key=lambda pair: (-pair[1], pair[0]))
    return [{"display": label, "value": count} for label, count in ordered]


# ====================================================================================================================
# AC1: OpenAPI, schema validation, and 422 ErrorDetail cases
# ====================================================================================================================
def test_ac1_openapi_registers_analytics_query():
    operation = main_app.openapi()["paths"][QUERY_URL]["get"]
    assert operation["operationId"] == "analyticsQuery"


@pytest.mark.parametrize(
    "params",
    [
        pytest.param([("value", "mention_count")], id="missing-category"),
        pytest.param([("category", "annotation")], id="missing-value"),
        pytest.param([("category", "node"), ("value", "mention_count")], id="legacy-category-node"),
        pytest.param([("category", "annotation"), ("value", "mention")], id="invalid-value"),
        pytest.param([("category", "annotation"), ("value", "metadata_value")], id="annotation-metadata_value"),
        pytest.param([("category", "topic"), ("value", "mention_count")], id="topic-mention_count"),
        pytest.param([("category", "topic"), ("value", "metadata_value")], id="topic-metadata_value"),
        pytest.param(
            [("category", "annotation"), ("display", "topic_name"), ("value", "mention_count")],
            id="annotation-topic_name",
        ),
        pytest.param(
            [("category", "annotation"), ("display", "metadata_value"), ("value", "mention_count")],
            id="annotation-metadata_value-display",
        ),
        pytest.param(
            [("category", "topic"), ("display", "ontology_node"), ("value", "sentence_count")],
            id="topic-ontology_node",
        ),
        pytest.param(
            [("category", "annotation"), ("value", "mention_count"), ("keys", "lang")],
            id="annotation-with-keys",
        ),
        pytest.param(
            [("category", "topic"), ("value", "sentence_count"), ("keys", "lang")],
            id="topic-with-keys",
        ),
        pytest.param(
            [("category", "annotation"), ("value", "mention_count"), ("aggregation", "mean")],
            id="annotation-with-aggregation",
        ),
        pytest.param(
            [("category", "topic"), ("value", "sentence_count"), ("aggregation", "sum")],
            id="topic-with-aggregation",
        ),
        pytest.param(
            [("category", "annotation"), ("value", "mention_count"), ("aggregation", "median")],
            id="invalid-aggregation",
        ),
        pytest.param(
            [
                ("category", "annotation"),
                ("value", "mention_count"),
                *[("nodes", f"ALL.N{i}") for i in range(26)],
            ],
            id="too-many-nodes",
        ),
        pytest.param(
            [("category", "topic"), ("value", "sentence_count"), ("nodes", "ALL.Entity")],
            id="topic-with-nodes",
        ),
        pytest.param(
            [("category", "document_metadata"), ("value", "document_count"), ("nodes", "ALL.Entity")],
            id="metadata-with-nodes",
        ),
        pytest.param(
            [("category", "annotation"), ("value", "mention_count"), ("nodes", "")],
            id="empty-node-path",
        ),
        pytest.param(
            [("category", "annotation"), ("value", "mention_count"), ("nodes", "ALL..Entity")],
            id="double-dot-node-path",
        ),
        pytest.param(
            [("category", "annotation"), ("value", "mention_count"), ("nodes", "bad path!")],
            id="invalid-chars-node-path",
        ),
        pytest.param(
            [("category", "annotation"), ("value", "mention_count"), ("nodes", "a" * 256)],
            id="too-long-node-path",
        ),
        pytest.param(
            [("category", "annotation"), ("value", "mention_count"), ("unit", "mention")],
            id="unknown-param-unit",
        ),
        pytest.param(
            [("category", "annotation"), ("value", "mention_count"), ("show", "node")],
            id="unknown-param-show",
        ),
        pytest.param(
            [("category", "annotation"), ("value", "mention_count"), ("foo", "bar")],
            id="unknown-param-foo",
        ),
        pytest.param(
            [("category", "annotation_metadata"), ("value", "metadata_value"), ("keys", "")],
            id="empty-key",
        ),
        pytest.param(
            [("category", "annotation_metadata"), ("value", "metadata_value"), ("keys", "k" * 256)],
            id="key-too-long",
        ),
        pytest.param(
            [
                ("category", "annotation_metadata"),
                ("value", "mention_count"),
                *[("keys", f"k{i}") for i in range(51)],
            ],
            id="too-many-keys",
        ),
        pytest.param([("category", "annotation"), ("value", "mention_count"), ("cursor", "0")], id="cursor-zero"),
        pytest.param([("category", "annotation"), ("value", "mention_count"), ("limit", "4")], id="limit-below-min"),
        pytest.param([("category", "annotation"), ("value", "mention_count"), ("limit", "101")], id="limit-above-max"),
    ],
)
def test_ac1_invalid_requests_return_422_without_querying(
    root: Path, params: list[tuple[str, str]], monkeypatch: pytest.MonkeyPatch
):
    runs: list[Any] = []
    real_run = DuckDBRunner.run

    async def spy_run(self: DuckDBRunner, fn: Any) -> Any:
        runs.append(fn)
        return await real_run(self, fn)

    monkeypatch.setattr(DuckDBRunner, "run", spy_run)
    ontology = FakeOntologyRepository()
    metadata = FakeMetadataRepository()
    _assert_validation_error(_get(root, params, ontology, metadata))
    assert ontology.calls == 0
    assert metadata.calls == []
    assert runs == []


# ====================================================================================================================
# AC2 & AC3: annotation category (leaf names, normalized content, no ancestor rollup, null/unmapped exclusion)
# ====================================================================================================================
@pytest.mark.parametrize("display", ["ontology_node", "ontology_node_content", "normalized_content"])
@pytest.mark.parametrize("value", ["mention_count", "sentence_count", "document_count"])
def test_ac2_ac3_annotation_all_combinations_match_oracle(root: Path, display: str, value: str):
    body = _ok(root, {"category": "annotation", "display": display, "value": value, "limit": 100})
    assert body["items"] == _oracle_annotation(display, value)
    assert body["total"] == len(body["items"])


@pytest.mark.parametrize("value", ["mention_count", "sentence_count", "document_count"])
def test_ac2_omitted_display_defaults_to_ontology_node(root: Path, value: str):
    default = _ok(root, {"category": "annotation", "value": value})
    explicit = _ok(root, {"category": "annotation", "display": "ontology_node", "value": value})
    assert default == explicit


def test_ac2_no_ancestor_rollup_and_multiple_mappings_merge_into_leaf(root: Path):
    body = _ok(root, {"category": "annotation", "value": "mention_count"})
    items = {item["display"]: item["value"] for item in body["items"]}
    # Politician has a2 and a8; Person has a0, a1, a3, a7 (Politician does NOT roll up to Person).
    # Organization receives both entity:org (a4) and entity:company (a5).
    assert items == {
        "Person": 4,
        "Organization": 2,
        "Politician": 2,
        "Attack": 1,
    }
    assert "ALL" not in items
    assert "Entity" not in items
    assert "Event" not in items


def test_ac3_content_displays_read_normalized_skip_null_empty_and_exclude_unmapped(root: Path):
    node_content = _ok(
        root,
        {"category": "annotation", "display": "ontology_node_content", "value": "mention_count"},
    )["items"]
    assert node_content == [
        {"display": "Organization :: ACME CORP", "value": 2},
        {"display": "Person :: BARACK OBAMA", "value": 2},
        {"display": "Attack :: RAID", "value": 1},
        {"display": "Person :: MICHELLE OBAMA", "value": 1},
        {"display": "Politician :: BARACK OBAMA", "value": 1},
    ]

    normalized = _ok(
        root,
        {"category": "annotation", "display": "normalized_content", "value": "mention_count"},
    )["items"]
    assert normalized == [
        {"display": "BARACK OBAMA", "value": 3},
        {"display": "ACME CORP", "value": 2},
        {"display": "MICHELLE OBAMA", "value": 1},
        {"display": "RAID", "value": 1},
    ]
    labels = {item["display"] for item in normalized}
    assert "FULL SENTENCE" not in labels
    assert "PARIS" not in labels
    assert "" not in labels


def test_ac2_ac3_empty_ontology_returns_empty_page(root: Path):
    for display in ("ontology_node", "ontology_node_content", "normalized_content"):
        body = _ok(
            root,
            {"category": "annotation", "display": display, "value": "mention_count"},
            FakeOntologyRepository(rows=[]),
        )
        assert body == EMPTY_PAGE


# ====================================================================================================================
# AC4: topic category
# ====================================================================================================================
@pytest.mark.parametrize("value", ["sentence_count", "document_count"])
def test_ac4_topic_counts_and_default_display(root: Path, value: str):
    ontology = FakeOntologyRepository()
    metadata = FakeMetadataRepository()
    explicit = _ok(root, {"category": "topic", "display": "topic_name", "value": value}, ontology, metadata)
    omitted = _ok(root, {"category": "topic", "value": value}, ontology, metadata)
    assert explicit == omitted
    assert explicit["items"] == _oracle_topic(value)
    assert ontology.calls == 0
    assert metadata.calls == []


def test_ac2_annotation_does_not_read_metadata_repository(root: Path):
    metadata = FakeMetadataRepository()
    _ok(root, {"category": "annotation", "value": "mention_count"}, metadata=metadata)
    assert metadata.calls == []


def test_ac4_topic_exact_counts_merge_same_topic_name(root: Path):
    by_sentence = _ok(root, {"category": "topic", "value": "sentence_count"})["items"]
    by_document = _ok(root, {"category": "topic", "value": "document_count"})["items"]
    # Politics: d1 s0, d1 s1, d2 s0 (3 sentences across 2 documents).
    # Sports: d1 s0, d2 s1, d3 s0 (3 sentences across 3 documents). Tie breaks alphabetically.
    assert by_sentence == [
        {"display": "Politics", "value": 3},
        {"display": "Sports", "value": 3},
    ]
    assert by_document == [
        {"display": "Sports", "value": 3},
        {"display": "Politics", "value": 2},
    ]


# ====================================================================================================================
# AC5: response shape, sorting, paging, DuckDBRunner order, empty snapshots, 401
# ====================================================================================================================
def test_ac5_sorting_ties_break_alphabetically_and_item_shape(tmp_path: Path):
    ontology_rows: list[OntologyRow] = [
        (1, "ALL", "ALL", None),
        (2, "ALL.Z", "Zebra", "entity:z"),
        (3, "ALL.A", "Alpha", "entity:a"),
        (4, "ALL.M", "Middle", "entity:m"),
    ]
    _write_annotations(
        tmp_path,
        [
            ("d1", "s0", "entity:z", "z", "z", "Z"),
            ("d1", "s0", "entity:a", "a", "a", "A"),
            ("d2", "s0", "entity:m", "m1", "m1", "M"),
            ("d2", "s0", "entity:m", "m2", "m2", "M"),
        ],
    )
    body = _ok(tmp_path, {"category": "annotation", "value": "mention_count"}, FakeOntologyRepository(ontology_rows))
    assert body["items"] == [
        {"display": "Middle", "value": 2},
        {"display": "Alpha", "value": 1},
        {"display": "Zebra", "value": 1},
    ]
    for item in body["items"]:
        assert set(item) == {"display", "value"}
        assert isinstance(item["value"], int)


def test_ac5_pagination_bounds_and_previous_cursor_clamping(tmp_path: Path):
    ontology_rows: list[OntologyRow] = [(i + 1, f"ALL.N{i:02d}", f"Node{i:02d}", f"e:{i}") for i in range(7)]
    rows: list[AnnotationTuple] = [("d1", "s0", f"e:{i}", "v", "c", f"N{i:02d}") for i in range(7)]
    _write_annotations(tmp_path, rows)
    ontology = FakeOntologyRepository(ontology_rows)

    page1 = _ok(tmp_path, {"category": "annotation", "value": "mention_count", "limit": 5, "cursor": 1}, ontology)
    page2 = _ok(tmp_path, {"category": "annotation", "value": "mention_count", "limit": 5, "cursor": 2}, ontology)
    page_past = _ok(tmp_path, {"category": "annotation", "value": "mention_count", "limit": 5, "cursor": 5}, ontology)

    assert (page1["total"], page1["total_pages"], page1["next_cursor"], page1["previous_cursor"]) == (7, 2, 2, None)
    assert len(page1["items"]) == 5
    assert (page2["total"], page2["total_pages"], page2["next_cursor"], page2["previous_cursor"]) == (7, 2, None, 1)
    assert len(page2["items"]) == 2
    assert (page_past["items"], page_past["next_cursor"], page_past["previous_cursor"]) == ([], None, 2)


def test_ac5_ontology_read_before_duckdb_runner(root: Path, monkeypatch: pytest.MonkeyPatch):
    events: list[str] = []
    real_run = DuckDBRunner.run

    async def spy_run(self: DuckDBRunner, fn: Any) -> Any:
        events.append("duckdb_run")
        return await real_run(self, fn)

    monkeypatch.setattr(DuckDBRunner, "run", spy_run)
    ontology = FakeOntologyRepository(events=events)
    _ok(root, {"category": "annotation", "value": "mention_count"}, ontology)
    assert events == ["nodes_with_mappings", "duckdb_run"]


@pytest.mark.parametrize(
    ("category", "value"),
    [
        ("annotation", "mention_count"),
        ("annotation", "sentence_count"),
        ("annotation", "document_count"),
        ("topic", "sentence_count"),
        ("topic", "document_count"),
    ],
)
def test_ac5_missing_snapshots_return_empty_page(tmp_path: Path, category: str, value: str):
    assert _ok(tmp_path, {"category": category, "value": value}) == EMPTY_PAGE


def test_ac5_unauthenticated_request_returns_401(root: Path):
    response = _client(root, authenticated=False).get(
        QUERY_URL, params={"category": "topic", "value": "sentence_count"}
    )
    assert response.status_code == 401


# ====================================================================================================================
# Direct unit tests for queries.py builders
# ====================================================================================================================
def test_queries_series_builders_reject_unknown_display_or_value():
    table = ibis.memtable(
        {
            "annotation_id": ["a1"],
            "document_id": ["d1"],
            "sentence_id": ["s0"],
            "mapping": ["m"],
            "normalized": ["N"],
            "topic_name": ["T"],
        }
    )
    with pytest.raises(ValueError, match="unknown annotation display"):
        queries.annotation_series(table, ONTOLOGY, "bad", "mention_count")
    with pytest.raises(ValueError, match="unknown annotation value"):
        queries.annotation_series(table, ONTOLOGY, "ontology_node", "bad")
    with pytest.raises(ValueError, match="unknown topic value"):
        queries.topic_series(table, "mention_count")


# ====================================================================================================================
# Ontology node subtree filtering on GET /analytics/query
# ====================================================================================================================
def test_annotation_nodes_filter_forwards_paths_and_limits_to_matching_subtrees(root: Path):
    ontology = FakeOntologyRepository()
    body = _ok(
        root,
        [("category", "annotation"), ("value", "mention_count"), ("nodes", "ALL.Entity.Person")],
        ontology,
    )
    assert ontology.received_paths == [["ALL.Entity.Person"]]
    assert body["items"] == [
        {"display": "Person", "value": 4},
        {"display": "Politician", "value": 2},
    ]


def test_annotation_multiple_nodes_filter_unions_matching_subtrees(root: Path):
    ontology = FakeOntologyRepository()
    body = _ok(
        root,
        [
            ("category", "annotation"),
            ("value", "mention_count"),
            ("nodes", "ALL.Entity.Organization"),
            ("nodes", "ALL.Event"),
        ],
        ontology,
    )
    assert ontology.received_paths == [["ALL.Entity.Organization", "ALL.Event"]]
    assert body["items"] == [
        {"display": "Organization", "value": 2},
        {"display": "Attack", "value": 1},
    ]


def test_annotation_omitted_nodes_passes_none_and_topic_skips_ontology(root: Path):
    ontology = FakeOntologyRepository()
    _ok(root, {"category": "annotation", "value": "mention_count"}, ontology)
    assert ontology.received_paths == [None]

    topic_ontology = FakeOntologyRepository()
    _ok(root, [("category", "topic"), ("value", "sentence_count")], topic_ontology)
    assert topic_ontology.calls == 0
    assert topic_ontology.received_paths == []


def test_annotation_accepts_hyphenated_node_paths(tmp_path: Path):
    ontology_rows: list[OntologyRow] = [
        (1, "ALL", "ALL", None),
        (2, "ALL.Entity.Pre-Med", "Pre-Med", "entity:pre-med"),
    ]
    _write_annotations(tmp_path, [("d1", "s0", "entity:pre-med", "Biology", "Biology", "BIOLOGY")])
    ontology = FakeOntologyRepository(ontology_rows)
    body = _ok(
        tmp_path,
        [("category", "annotation"), ("value", "mention_count"), ("nodes", "ALL.Entity.Pre-Med")],
        ontology,
    )
    assert ontology.received_paths == [["ALL.Entity.Pre-Med"]]
    assert body["items"] == [{"display": "Pre-Med", "value": 1}]
