"""Story 068-analytics-cooccurrence-api: how often pairs of annotation items appear in the same sentence.

Interface under test (agreed design), package ``lang3s.services.domain.analytics``:

- ``schemas.AnnotationCooccurrenceBy = Literal["type", "mapping", "value"]``.
- ``schemas.AnnotationCooccurrenceQuery(AnnotationFilter)``: ``by`` (required), ``top`` (1 to 200, default 50),
  ``min_count`` (at least 1, default 1), ``extra="forbid"``. It inherits the ``type`` and ``node`` filters and
  ``annotation_filter()``.
- ``schemas.AnnotationCooccurrenceRow(item_a: str, item_b: str, count: int)`` and
  ``schemas.AnnotationCooccurrenceResponse(rows: list[AnnotationCooccurrenceRow])``.
- ``queries.cooccurrence(table, by, top, min_count) -> ir.Table``: a pure Ibis builder (no I/O) whose output columns
  are exactly ``item_a``, ``item_b``, ``count``. Rows with a null ``by`` are ignored. A sentence is identified by
  (``document_id``, ``sentence_id``), and an item counts once per sentence. An item's frequency is the number of
  sentences it appears in; only the ``top`` most frequent items are paired, ties at the cutoff broken by item
  ascending. Each pair has ``item_a < item_b``; ``count`` is the number of sentences holding both; rows with
  ``count < min_count`` are dropped; rows are ordered by ``count`` desc, then ``item_a``, then ``item_b`` ascending.
- ``repository.AnalyticsRepository(root).annotation_cooccurrence(query, node_mappings=None)``: reads the annotations
  through ``sources.annotations(con, root, query.annotation_filter(), node_mappings)`` inside the shared
  ``DuckDBRunner`` (story 053 limits). No Parquet files -> ``rows == []``. Counts are Python ints.
- ``router.analytics_router``: ``GET /analytics/annotations/cooccurrence`` (operation id
  ``analyticsAnnotationCooccurrence``), authenticated, no permission check. With ``node`` set, the route awaits
  ``ontology.subtree_mappings(node)``: ``None`` -> 404 with an ``ErrorDetail``; otherwise the list is passed on as
  ``node_mappings``.

Fixture data (``annotations/job-1/part.parquet``; rows are ``(document_id, sentence_id, type, value, mapping)``)::

    d1/s1: (entity, Alice, entity:person), (entity, Bob, entity:person), (entity, Acme, entity:org),
           (entity, Alice, entity:person)                  <- Alice twice in one sentence
    d1/s2: (entity, Alice, entity:person), (entity, Acme, entity:org)
    d1/s3: (entity, Bob, entity:person), (entity, Acme, entity:org), (token, the, None)
    d2/s1: (entity, Alice, entity:person), (entity, Bob, entity:person)   <- same sentence_id as d1/s1
    d2/s2: (entity, Carol, entity:person), (event, None, None)            <- null value
    d2/s3: (entity, Paris, entity:loc)

By value, the sentences hold {Acme, Alice, Bob}, {Acme, Alice}, {Acme, Bob, the}, {Alice, Bob}, {Carol} and {Paris}.
Frequencies: Acme 3, Alice 3, Bob 3, Carol 1, Paris 1, the 1. Pairs::

    (Acme, Alice, 2), (Acme, Bob, 2), (Alice, Bob, 2), (Acme, the, 1), (Bob, the, 1)

By type: (entity, event, 1), (entity, token, 1). By mapping: (entity:org, entity:person, 3).

Parquet files live in ``tmp_path``; the ontology repository is a fake. No models, GPU, network or database are used.
"""

from pathlib import Path
from typing import Any, get_args

import ibis
import ibis.expr.types as ir
import pyarrow as pa
import pyarrow.parquet as pq
import pytest
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.testclient import TestClient
from pydantic import ValidationError

from lang3s.services.apps.main import app as main_app
from lang3s.services.apps.main import global_coded_exception_handler, validation_exception_handler
from lang3s.services.common.exceptions import CodedException, ErrorDetail
from lang3s.services.common.security import AuthedUser, require_auth
from lang3s.services.domain.analytics import queries, schemas
from lang3s.services.domain.analytics import sources as sources_module
from lang3s.services.domain.analytics.repository import AnalyticsRepository, get_analytics_repository
from lang3s.services.domain.analytics.router import analytics_router
from lang3s.services.domain.analytics.runner import DuckDBRunner
from lang3s.services.domain.analytics.snapshots import ANNOTATION_SCHEMA
from lang3s.services.domain.ontology.router import get_ontology_repository

USER = AuthedUser(user_id="user-1", role="user", permissions={})
URL = "/analytics/annotations/cooccurrence"

PERSON = "ALL.Entity.Person"
ONTOLOGY: dict[str, list[str]] = {
    "ALL": [],
    "ALL.Entity": [],
    PERSON: ["entity:person"],
    "ALL.Entity.Organization": ["entity:org"],
    "ALL.Entity.Location": ["entity:loc"],
}

Row = tuple[str, str, str | None, str | None, str | None]
"""``(document_id, sentence_id, type, value, mapping)``."""

ROWS: list[Row] = [
    ("d1", "s1", "entity", "Alice", "entity:person"),
    ("d1", "s1", "entity", "Bob", "entity:person"),
    ("d1", "s1", "entity", "Acme", "entity:org"),
    ("d1", "s1", "entity", "Alice", "entity:person"),
    ("d1", "s2", "entity", "Alice", "entity:person"),
    ("d1", "s2", "entity", "Acme", "entity:org"),
    ("d1", "s3", "entity", "Bob", "entity:person"),
    ("d1", "s3", "entity", "Acme", "entity:org"),
    ("d1", "s3", "token", "the", None),
    ("d2", "s1", "entity", "Alice", "entity:person"),
    ("d2", "s1", "entity", "Bob", "entity:person"),
    ("d2", "s2", "entity", "Carol", "entity:person"),
    ("d2", "s2", "event", None, None),
    ("d2", "s3", "entity", "Paris", "entity:loc"),
]

BY_VALUE = [
    {"item_a": "Acme", "item_b": "Alice", "count": 2},
    {"item_a": "Acme", "item_b": "Bob", "count": 2},
    {"item_a": "Alice", "item_b": "Bob", "count": 2},
    {"item_a": "Acme", "item_b": "the", "count": 1},
    {"item_a": "Bob", "item_b": "the", "count": 1},
]
BY_TYPE = [
    {"item_a": "entity", "item_b": "event", "count": 1},
    {"item_a": "entity", "item_b": "token", "count": 1},
]
BY_MAPPING = [{"item_a": "entity:org", "item_b": "entity:person", "count": 3}]

TABLE_SCHEMA = {
    "document_id": "string",
    "sentence_id": "string",
    "type": "string",
    "value": "string",
    "mapping": "string",
}


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


# --------------------------------------------------------------------------------------------------------------------
# Fixture helpers
# --------------------------------------------------------------------------------------------------------------------
def _write_parquet(path: Path, rows: list[Row]) -> None:
    """Write one Parquet file with the snapshot schema."""
    columns: dict[str, list[Any]] = {name: [] for name in ANNOTATION_SCHEMA.names}
    for i, (document_id, sentence_id, type_, value, mapping) in enumerate(rows):
        columns["annotation_id"].append(f"a{i}")
        columns["document_id"].append(document_id)
        columns["sentence_id"].append(sentence_id)
        columns["type"].append(type_)
        columns["value"].append(value)
        columns["mapping"].append(mapping)
        columns["content"].append(f"content {i}")
        columns["normalized"].append(f"normalized {i}")
        columns["metadata_json"].append("{}")
        columns["source"].append(None)
    path.parent.mkdir(parents=True, exist_ok=True)
    pq.write_table(pa.Table.from_pydict(columns, schema=ANNOTATION_SCHEMA), path)


def _populate(root: Path, rows: list[Row] = ROWS) -> Path:
    _write_parquet(root / "annotations" / "job-1" / "part.parquet", rows)
    return root


@pytest.fixture
def root(tmp_path: Path) -> Path:
    return _populate(tmp_path)


def _table(rows: list[Row]) -> ir.Table:
    columns: dict[str, list[Any]] = {name: [] for name in TABLE_SCHEMA}
    for document_id, sentence_id, type_, value, mapping in rows:
        columns["document_id"].append(document_id)
        columns["sentence_id"].append(sentence_id)
        columns["type"].append(type_)
        columns["value"].append(value)
        columns["mapping"].append(mapping)
    return ibis.memtable(columns, schema=ibis.schema(TABLE_SCHEMA))


def _build(rows: list[Row], by: str = "value", top: int = 50, min_count: int = 1) -> list[dict[str, Any]]:
    expr = queries.cooccurrence(_table(rows), by, top, min_count)
    return expr.to_pyarrow().to_pylist()


def _query(**kwargs: Any) -> Any:
    return schemas.AnnotationCooccurrenceQuery(**kwargs)


async def _rows(root: Path, node_mappings: list[str] | None = None, **kwargs: Any) -> list[dict[str, Any]]:
    response = await AnalyticsRepository(root).annotation_cooccurrence(_query(**kwargs), node_mappings=node_mappings)
    assert isinstance(response, schemas.AnnotationCooccurrenceResponse)
    return [row.model_dump() for row in response.rows]


class FakeOntologyRepository:
    """Stands in for ``OntologyRepository``: answers ``subtree_mappings`` from ``ONTOLOGY``."""

    def __init__(self) -> None:
        self.subtree_calls: list[str] = []

    async def subtree_mappings(self, path: str) -> list[str] | None:
        self.subtree_calls.append(path)
        if path not in ONTOLOGY:
            return None
        return [m for p, mappings in ONTOLOGY.items() if p == path or p.startswith(path + ".") for m in mappings]

    async def mapping_nodes(self) -> list[Any]:
        return []


class SpyAnalyticsRepository(AnalyticsRepository):
    """Records the ``node_mappings`` the route passes to ``annotation_cooccurrence``."""

    def __init__(self, root: Path) -> None:
        super().__init__(root)
        self.received: list[list[str] | None] = []

    async def annotation_cooccurrence(self, query: Any, node_mappings: Any = None) -> Any:
        self.received.append(None if node_mappings is None else list(node_mappings))
        return await super().annotation_cooccurrence(query, node_mappings=node_mappings)


def _client(
    root: Path,
    *,
    authed: bool = True,
    ontology: FakeOntologyRepository | None = None,
    analytics: AnalyticsRepository | None = None,
) -> TestClient:
    app = FastAPI()

    @app.exception_handler(CodedException)
    async def _coded(request: Request, exc: CodedException):
        return await global_coded_exception_handler(request, exc)

    app.add_exception_handler(RequestValidationError, validation_exception_handler)  # type: ignore[arg-type]
    app.include_router(analytics_router)
    if authed:
        app.dependency_overrides[require_auth] = lambda: USER
    repo = analytics if analytics is not None else AnalyticsRepository(root)
    app.dependency_overrides[get_analytics_repository] = lambda: repo
    fake = ontology if ontology is not None else FakeOntologyRepository()
    app.dependency_overrides[get_ontology_repository] = lambda: fake
    return TestClient(app, raise_server_exceptions=False)


def _assert_validation_error(response: Any) -> None:
    assert response.status_code == 422, response.text
    body = response.json()
    assert body["code"] == 422
    assert body["reason"] == "validation_error"
    assert isinstance(body["detail"], str)


def _assert_error_detail(response: Any, code: int) -> dict[str, Any]:
    assert response.status_code == code, response.text
    body = response.json()
    ErrorDetail.model_validate(body)
    assert body["code"] == code
    assert isinstance(body["detail"], str) and body["detail"]
    return body


# --------------------------------------------------------------------------------------------------------------------
# AC7: queries.cooccurrence is a pure Ibis builder
# --------------------------------------------------------------------------------------------------------------------
def test_ac7_builder_returns_an_ibis_table_expression():
    assert isinstance(queries.cooccurrence(_table(ROWS), "value", 50, 1), ir.Table)


def test_ac7_builder_works_on_an_unbound_table_without_any_backend():
    unbound = ibis.table(ibis.schema(TABLE_SCHEMA), name="annotations")

    expr = queries.cooccurrence(unbound, "value", 10, 1)

    assert isinstance(expr, ir.Table)
    assert list(expr.columns) == ["item_a", "item_b", "count"]


@pytest.mark.parametrize("by", ["type", "mapping", "value"])
def test_ac7_builder_output_columns_are_item_a_item_b_count(by: str):
    assert list(queries.cooccurrence(_table(ROWS), by, 50, 1).columns) == ["item_a", "item_b", "count"]


# --------------------------------------------------------------------------------------------------------------------
# AC2 / AC3: pair counts, duplicates within a sentence, sentence identity (builder)
# --------------------------------------------------------------------------------------------------------------------
def test_ac2_builder_counts_pairs_by_value():
    assert _build(ROWS, "value") == BY_VALUE


def test_ac2_builder_counts_pairs_by_type():
    assert _build(ROWS, "type") == BY_TYPE


def test_ac2_builder_counts_pairs_by_mapping():
    assert _build(ROWS, "mapping") == BY_MAPPING


def test_ac2_builder_item_a_sorts_before_item_b():
    rows = [("d", "s", "entity", "zeta", None), ("d", "s", "entity", "alpha", None)]
    assert _build(rows) == [{"item_a": "alpha", "item_b": "zeta", "count": 1}]


def test_ac2_same_sentence_id_in_two_documents_is_two_sentences():
    # Keyed on sentence_id alone, d1/s1 and d2/s1 would merge and X-Y would count 1.
    rows = [
        ("d1", "s1", "entity", "X", None),
        ("d1", "s1", "entity", "Y", None),
        ("d2", "s1", "entity", "X", None),
        ("d2", "s1", "entity", "Y", None),
    ]
    assert _build(rows) == [{"item_a": "X", "item_b": "Y", "count": 2}]


def test_ac2_items_in_different_documents_with_same_sentence_id_do_not_pair():
    rows = [("d1", "s1", "entity", "X", None), ("d2", "s1", "entity", "Y", None)]
    assert _build(rows) == []


def test_ac3_duplicates_of_an_item_in_one_sentence_count_once():
    rows = [
        ("d", "s1", "entity", "X", None),
        ("d", "s1", "entity", "X", None),
        ("d", "s1", "entity", "X", None),
        ("d", "s1", "entity", "Y", None),
        ("d", "s1", "entity", "Y", None),
    ]
    assert _build(rows) == [{"item_a": "X", "item_b": "Y", "count": 1}]


def test_ac3_an_item_alone_in_a_sentence_never_pairs_with_itself():
    rows = [("d", "s1", "entity", "X", None), ("d", "s1", "entity", "X", None)]
    assert _build(rows) == []


def test_ac3_pairs_never_repeat_the_same_item_or_appear_in_both_orders():
    rows = _build(ROWS, "value") + _build(ROWS, "type") + _build(ROWS, "mapping")
    assert rows
    for row in rows:
        assert row["item_a"] < row["item_b"]
    pairs = [(r["item_a"], r["item_b"]) for r in _build(ROWS, "value")]
    assert len(pairs) == len(set(pairs))


def test_ac2_builder_on_an_empty_table_gives_no_rows():
    assert _build([]) == []


# --------------------------------------------------------------------------------------------------------------------
# AC4: top and min_count (builder)
# --------------------------------------------------------------------------------------------------------------------
def test_ac4_top_keeps_the_most_frequent_items():
    # Acme, Alice, Bob are in 3 sentences each; "the", Carol and Paris in 1. top=3 drops the pairs with "the".
    assert _build(ROWS, top=3) == BY_VALUE[:3]


def test_ac4_top_tie_at_cutoff_is_broken_by_item_ascending():
    # Acme, Alice and Bob tie on 3 sentences; top=2 keeps Acme and Alice.
    assert _build(ROWS, top=2) == [{"item_a": "Acme", "item_b": "Alice", "count": 2}]


def test_ac4_top_tie_among_low_frequency_items_keeps_ascending_items():
    # Carol, Paris and "the" tie on 1 sentence; top=4 keeps Carol (uppercase sorts first), so "the" is dropped.
    assert _build(ROWS, top=4) == BY_VALUE[:3]
    # top=6 keeps every item.
    assert _build(ROWS, top=6) == BY_VALUE


def test_ac4_frequency_counts_sentences_not_annotations():
    # X has 5 annotations in one sentence; Y and Z are in 2 and 3 sentences. top=2 keeps Z and Y, not X.
    duplicates: list[Row] = [("d", "s1", "entity", "X", None)] * 5
    others: list[Row] = [
        ("d", "s1", "entity", "Z", None),
        ("d", "s2", "entity", "Y", None),
        ("d", "s2", "entity", "Z", None),
        ("d", "s3", "entity", "Y", None),
        ("d", "s3", "entity", "Z", None),
    ]
    rows = duplicates + others
    assert _build(rows, top=2) == [{"item_a": "Y", "item_b": "Z", "count": 2}]


def test_ac4_frequency_counts_same_sentence_id_in_other_documents_as_other_sentences():
    # By (document_id, sentence_id): P is in 3 sentences, Q in 3, R in 2, so top=2 keeps P and Q.
    # Keyed on sentence_id alone, P would be in 1 sentence and top=2 would keep Q and R instead.
    rows = [
        ("a", "s1", "entity", "P", None),
        ("b", "s1", "entity", "P", None),
        ("c", "s1", "entity", "P", None),
        ("a", "s1", "entity", "Q", None),
        ("a", "s2", "entity", "Q", None),
        ("a", "s3", "entity", "Q", None),
        ("a", "s2", "entity", "R", None),
        ("a", "s3", "entity", "R", None),
    ]
    assert _build(rows, top=2) == [{"item_a": "P", "item_b": "Q", "count": 1}]


def test_ac4_min_count_drops_rows_below_it():
    assert _build(ROWS, min_count=2) == BY_VALUE[:3]


def test_ac4_min_count_equal_to_count_keeps_the_row():
    assert _build(ROWS, "mapping", min_count=3) == BY_MAPPING


def test_ac4_min_count_above_every_count_gives_no_rows():
    assert _build(ROWS, min_count=3) == []


# --------------------------------------------------------------------------------------------------------------------
# AC5: sort order (builder)
# --------------------------------------------------------------------------------------------------------------------
def test_ac5_rows_sorted_by_count_desc_then_item_a_then_item_b():
    rows = [
        # (b, c) in 1 sentence, (a, d) in 2, (a, c) in 1, (a, b) in 1
        ("d", "s1", "entity", "c", None),
        ("d", "s1", "entity", "b", None),
        ("d", "s2", "entity", "d", None),
        ("d", "s2", "entity", "a", None),
        ("d", "s3", "entity", "a", None),
        ("d", "s3", "entity", "d", None),
        ("d", "s4", "entity", "c", None),
        ("d", "s4", "entity", "a", None),
        ("d", "s5", "entity", "b", None),
        ("d", "s5", "entity", "a", None),
    ]
    assert _build(rows) == [
        {"item_a": "a", "item_b": "d", "count": 2},
        {"item_a": "a", "item_b": "b", "count": 1},
        {"item_a": "a", "item_b": "c", "count": 1},
        {"item_a": "b", "item_b": "c", "count": 1},
    ]


# --------------------------------------------------------------------------------------------------------------------
# AC6: null items (builder)
# --------------------------------------------------------------------------------------------------------------------
def test_ac6_null_items_are_ignored():
    rows = [
        ("d", "s1", "entity", "X", None),
        ("d", "s1", "entity", None, None),
        ("d", "s2", "entity", None, None),
        ("d", "s2", "entity", None, None),
    ]
    assert _build(rows) == []


def test_ac6_null_items_do_not_take_a_top_slot():
    # The null value is in 3 sentences; if it counted it would take the only slot with X at top=2.
    rows = [
        ("d", "s1", "entity", None, None),
        ("d", "s2", "entity", None, None),
        ("d", "s3", "entity", None, None),
        ("d", "s1", "entity", "X", None),
        ("d", "s1", "entity", "Y", None),
    ]
    assert _build(rows, top=2) == [{"item_a": "X", "item_b": "Y", "count": 1}]


def test_ac6_null_mappings_are_ignored():
    rows = [("d", "s1", "entity", "X", None), ("d", "s1", "entity", "Y", "m1")]
    assert _build(rows, "mapping") == []


# --------------------------------------------------------------------------------------------------------------------
# AC1: query schema
# --------------------------------------------------------------------------------------------------------------------
def test_ac1_by_literal_has_type_mapping_and_value():
    assert set(get_args(schemas.AnnotationCooccurrenceBy.__value__)) == {"type", "mapping", "value"}


def test_ac1_schema_defaults():
    query = _query(by="value")
    assert query.by == "value"
    assert query.top == 50
    assert query.min_count == 1
    assert query.type is None
    assert query.node is None


def test_ac1_schema_extends_annotation_filter():
    assert issubclass(schemas.AnnotationCooccurrenceQuery, schemas.AnnotationFilter)
    query = _query(by="type", type="entity", node=PERSON, top=3, min_count=2)
    base = query.annotation_filter()
    assert type(base) is schemas.AnnotationFilter
    assert base.model_dump() == {"type": "entity", "node": PERSON}


@pytest.mark.parametrize("by", ["type", "mapping", "value"])
def test_ac1_schema_accepts_each_by(by: str):
    assert _query(by=by).by == by


@pytest.mark.parametrize(("top", "min_count"), [(1, 1), (200, 1), (50, 1000)])
def test_ac1_schema_accepts_bounds(top: int, min_count: int):
    query = _query(by="value", top=top, min_count=min_count)
    assert (query.top, query.min_count) == (top, min_count)


@pytest.mark.parametrize(
    "kwargs",
    [
        {},
        {"by": "content"},
        {"by": "source"},
        {"by": "node"},
        {"by": "document_id"},
        {"by": "value", "top": 0},
        {"by": "value", "top": 201},
        {"by": "value", "min_count": 0},
        {"by": "value", "min_count": -1},
        {"by": "value", "limit": 10},
        {"by": "value", "node": "ALL..Entity"},
    ],
)
def test_ac1_schema_rejects_invalid_queries(kwargs: dict[str, Any]):
    with pytest.raises(ValidationError):
        _query(**kwargs)


def test_ac2_response_rows_have_item_a_item_b_count():
    row = schemas.AnnotationCooccurrenceRow(item_a="a", item_b="b", count=3)
    response = schemas.AnnotationCooccurrenceResponse(rows=[row])
    assert response.model_dump() == {"rows": [{"item_a": "a", "item_b": "b", "count": 3}]}


# --------------------------------------------------------------------------------------------------------------------
# AC2 - AC6: repository over Parquet files
# --------------------------------------------------------------------------------------------------------------------
@pytest.mark.anyio
async def test_ac2_repository_counts_pairs_by_value(root: Path):
    assert await _rows(root, by="value") == BY_VALUE


@pytest.mark.anyio
async def test_ac2_repository_counts_pairs_by_type(root: Path):
    assert await _rows(root, by="type") == BY_TYPE


@pytest.mark.anyio
async def test_ac2_repository_counts_pairs_by_mapping(root: Path):
    assert await _rows(root, by="mapping") == BY_MAPPING


@pytest.mark.anyio
async def test_ac2_repository_counts_are_python_ints(root: Path):
    response = await AnalyticsRepository(root).annotation_cooccurrence(_query(by="value"))
    assert response.rows
    for row in response.rows:
        assert type(row.count) is int
        assert type(row.item_a) is str and type(row.item_b) is str


@pytest.mark.anyio
async def test_ac4_repository_applies_top_and_min_count(root: Path):
    assert await _rows(root, by="value", top=2) == [{"item_a": "Acme", "item_b": "Alice", "count": 2}]
    assert await _rows(root, by="value", min_count=2) == BY_VALUE[:3]


@pytest.mark.anyio
async def test_ac1_repository_type_filter(root: Path):
    # Only entity annotations: "the" (token) and the null event are gone.
    assert await _rows(root, by="value", type="entity") == BY_VALUE[:3]


@pytest.mark.anyio
async def test_ac1_repository_type_filter_matching_nothing_gives_no_rows(root: Path):
    assert await _rows(root, by="value", type="nope") == []


@pytest.mark.anyio
async def test_ac1_repository_node_filter_uses_node_mappings(root: Path):
    # Only entity:person annotations: Alice, Bob and Carol.
    rows = await _rows(root, node_mappings=["entity:person"], by="value", node=PERSON)
    assert rows == [{"item_a": "Alice", "item_b": "Bob", "count": 2}]


@pytest.mark.anyio
async def test_ac1_repository_node_filter_with_empty_mappings_gives_no_rows(root: Path):
    assert await _rows(root, node_mappings=[], by="value", node="ALL") == []


@pytest.mark.anyio
async def test_ac1_repository_passes_the_query_filters_to_sources(root: Path, monkeypatch: pytest.MonkeyPatch):
    real = sources_module.annotations
    seen: list[tuple[Any, Any]] = []

    def spy(con: Any, root_: Path, *args: Any, **kwargs: Any) -> Any:
        filters = args[0] if args else kwargs.get("filters")
        node_mappings = args[1] if len(args) > 1 else kwargs.get("node_mappings")
        seen.append((filters, node_mappings))
        return real(con, root_, *args, **kwargs)

    monkeypatch.setattr(sources_module, "annotations", spy)
    query = _query(by="value", type="entity", node=PERSON, top=7, min_count=1)

    await AnalyticsRepository(root).annotation_cooccurrence(query, node_mappings=["entity:person"])

    assert len(seen) == 1
    filters, node_mappings = seen[0]
    assert type(filters) is schemas.AnnotationFilter
    assert filters.model_dump() == {"type": "entity", "node": PERSON}
    assert list(node_mappings) == ["entity:person"]


@pytest.mark.anyio
async def test_ac6_repository_ignores_null_items(root: Path):
    # The null-value event shares d2/s2 with Carol, so a non-ignored null would pair with Carol.
    rows = await _rows(root, by="value")
    assert all(row["item_a"] is not None and row["item_b"] is not None for row in rows)
    assert not any("Carol" in (row["item_a"], row["item_b"]) for row in rows)


@pytest.mark.anyio
async def test_ac6_repository_missing_root_gives_no_rows(tmp_path: Path):
    assert await _rows(tmp_path / "missing", by="value") == []


@pytest.mark.anyio
async def test_ac6_repository_without_parquet_files_gives_no_rows(tmp_path: Path):
    (tmp_path / "annotations" / "job-1").mkdir(parents=True)
    assert await _rows(tmp_path, by="value") == []


@pytest.mark.anyio
async def test_ac6_repository_one_item_per_sentence_gives_no_rows(tmp_path: Path):
    _populate(
        tmp_path,
        [
            ("d", "s1", "entity", "X", None),
            ("d", "s2", "entity", "Y", None),
            ("d", "s3", "entity", "X", None),
        ],
    )
    assert await _rows(tmp_path, by="value") == []


@pytest.mark.anyio
async def test_ac7_repository_runs_through_the_duckdb_runner(root: Path, monkeypatch: pytest.MonkeyPatch):
    calls: list[Any] = []
    real_run = DuckDBRunner.run

    async def spying_run(self: DuckDBRunner, fn: Any) -> Any:
        calls.append(fn)
        return await real_run(self, fn)

    monkeypatch.setattr(DuckDBRunner, "run", spying_run)

    rows = await _rows(root, by="mapping")

    assert len(calls) == 1, "annotation_cooccurrence must run its query through DuckDBRunner.run"
    assert rows == BY_MAPPING


# --------------------------------------------------------------------------------------------------------------------
# AC1 - AC6: the HTTP route
# --------------------------------------------------------------------------------------------------------------------
def test_ac2_route_returns_rows_json(root: Path):
    response = _client(root).get(URL, params={"by": "value"})
    assert response.status_code == 200, response.text
    assert response.json() == {"rows": BY_VALUE}


def test_ac2_route_by_type_and_by_mapping(root: Path):
    client = _client(root)
    assert client.get(URL, params={"by": "type"}).json() == {"rows": BY_TYPE}
    assert client.get(URL, params={"by": "mapping"}).json() == {"rows": BY_MAPPING}


def test_ac4_route_applies_top_and_min_count(root: Path):
    client = _client(root)
    response = client.get(URL, params={"by": "value", "top": "2"})
    assert response.status_code == 200, response.text
    assert response.json() == {"rows": [{"item_a": "Acme", "item_b": "Alice", "count": 2}]}
    response = client.get(URL, params={"by": "value", "min_count": "2"})
    assert response.status_code == 200, response.text
    assert response.json() == {"rows": BY_VALUE[:3]}


def _hub_root(tmp_path: Path, n: int) -> Path:
    # "A" shares sentence i with v{i}: A is in n sentences, each v{i} in 1, so A pairs with every kept v{i}.
    rows: list[Row] = []
    for i in range(n):
        rows.append(("d", f"s{i}", "entity", "A", None))
        rows.append(("d", f"s{i}", "entity", f"v{i:04d}", None))
    return _populate(tmp_path, rows)


def test_ac4_route_default_top_is_50(tmp_path: Path):
    root = _hub_root(tmp_path, 60)
    response = _client(root).get(URL, params={"by": "value"})
    assert response.status_code == 200, response.text
    rows = response.json()["rows"]
    # A plus the 49 lowest v{i} are the top 50 items.
    assert rows == [{"item_a": "A", "item_b": f"v{i:04d}", "count": 1} for i in range(49)]


def test_ac4_route_accepts_top_200(tmp_path: Path):
    root = _hub_root(tmp_path, 60)
    response = _client(root).get(URL, params={"by": "value", "top": "200"})
    assert response.status_code == 200, response.text
    assert len(response.json()["rows"]) == 60


def test_ac1_route_applies_type_filter(root: Path):
    response = _client(root).get(URL, params={"by": "value", "type": "entity"})
    assert response.status_code == 200, response.text
    assert response.json() == {"rows": BY_VALUE[:3]}


def test_ac1_route_node_filter_resolves_subtree_mappings(root: Path):
    ontology = FakeOntologyRepository()
    analytics = SpyAnalyticsRepository(root)

    response = _client(root, ontology=ontology, analytics=analytics).get(URL, params={"by": "value", "node": PERSON})

    assert response.status_code == 200, response.text
    assert response.json() == {"rows": [{"item_a": "Alice", "item_b": "Bob", "count": 2}]}
    assert ontology.subtree_calls == [PERSON]
    assert analytics.received == [["entity:person"]]


def test_ac1_route_node_filter_over_a_parent_node(root: Path):
    # ALL.Entity covers person, organization and location mappings.
    response = _client(root).get(URL, params={"by": "value", "node": "ALL.Entity"})
    assert response.status_code == 200, response.text
    assert response.json() == {"rows": BY_VALUE[:3]}


def test_ac1_route_without_node_never_calls_subtree_mappings(root: Path):
    ontology = FakeOntologyRepository()
    analytics = SpyAnalyticsRepository(root)

    response = _client(root, ontology=ontology, analytics=analytics).get(URL, params={"by": "value"})

    assert response.status_code == 200, response.text
    assert ontology.subtree_calls == []
    assert analytics.received == [None]


def test_ac1_route_unknown_node_returns_404_error_detail(root: Path):
    analytics = SpyAnalyticsRepository(root)

    response = _client(root, analytics=analytics).get(URL, params={"by": "value", "node": "ALL.Entity.Nope"})

    body = _assert_error_detail(response, 404)
    assert "rows" not in body
    assert analytics.received == [], "the DuckDB query must not run for an unknown node"


def test_ac6_route_returns_empty_rows_when_no_files(tmp_path: Path):
    response = _client(tmp_path).get(URL, params={"by": "value"})
    assert response.status_code == 200, response.text
    assert response.json() == {"rows": []}


def test_ac6_route_returns_empty_rows_when_no_pair_qualifies(root: Path):
    response = _client(root).get(URL, params={"by": "value", "min_count": "3"})
    assert response.status_code == 200, response.text
    assert response.json() == {"rows": []}


def test_ac1_route_is_in_app_openapi_with_operation_id():
    spec = main_app.openapi()
    assert URL in spec["paths"]
    operation = spec["paths"][URL]["get"]
    assert operation["operationId"] == "analyticsAnnotationCooccurrence"
    params = {p["name"] for p in operation.get("parameters", [])}
    assert params == {"by", "top", "min_count", "type", "node"}


# --------------------------------------------------------------------------------------------------------------------
# AC1: 422 with ErrorDetail
# --------------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize(
    "params",
    [
        [],
        [("type", "entity")],
        [("by", "content")],
        [("by", "node")],
        [("by", "value; DROP TABLE x")],
        [("by", "")],
        [("by", "value"), ("top", "0")],
        [("by", "value"), ("top", "201")],
        [("by", "value"), ("top", "abc")],
        [("by", "value"), ("min_count", "0")],
        [("by", "value"), ("min_count", "-1")],
        [("by", "value"), ("min_count", "abc")],
        [("by", "value"), ("limit", "10")],
        [("by", "value"), ("group_by", "type")],
        [("by", "value"), ("node", "ALL..Entity")],
    ],
)
def test_ac1_route_rejects_invalid_query_with_error_detail(root: Path, params: list[tuple[str, str]]):
    _assert_validation_error(_client(root).get(URL, params=params))


# --------------------------------------------------------------------------------------------------------------------
# AC7: authentication
# --------------------------------------------------------------------------------------------------------------------
def test_ac7_route_without_token_returns_401_error_detail(root: Path):
    response = _client(root, authed=False).get(URL, params={"by": "value"})
    body = _assert_error_detail(response, 401)
    assert "rows" not in body


def test_ac7_route_with_invalid_token_returns_401(root: Path):
    response = _client(root, authed=False).get(
        URL, params={"by": "value"}, headers={"Authorization": "Bearer not-a-jwt"}
    )
    assert response.status_code == 401
    assert response.json()["code"] == 401


def test_ac7_any_authenticated_user_may_call_without_permissions(root: Path):
    # USER has no permissions at all; the route must still answer.
    response = _client(root).get(URL, params={"by": "mapping"})
    assert response.status_code == 200, response.text
    assert response.json() == {"rows": BY_MAPPING}


# --------------------------------------------------------------------------------------------------------------------
# Review follow-ups
# --------------------------------------------------------------------------------------------------------------------
INT64_MAX = 2**63 - 1


def test_ac1_schema_rejects_min_count_above_int64():
    with pytest.raises(ValidationError):
        _query(by="value", min_count=INT64_MAX + 1)


def test_ac1_schema_accepts_min_count_at_int64_max():
    assert _query(by="value", min_count=INT64_MAX).min_count == INT64_MAX


def test_ac1_route_rejects_min_count_above_int64_with_error_detail(root: Path):
    response = _client(root).get(URL, params={"by": "value", "min_count": str(INT64_MAX + 1)})
    _assert_validation_error(response)


def test_ac1_route_min_count_at_int64_max_returns_no_rows(root: Path):
    response = _client(root).get(URL, params={"by": "value", "min_count": str(INT64_MAX)})
    assert response.status_code == 200, response.text
    assert response.json() == {"rows": []}


def test_ac4_builder_top_1_gives_no_rows():
    # One item cannot form a pair.
    assert _build(ROWS, top=1) == []


def test_ac4_route_top_1_gives_no_rows(root: Path):
    response = _client(root).get(URL, params={"by": "value", "top": "1"})
    assert response.status_code == 200, response.text
    assert response.json() == {"rows": []}


def test_ac4_top_picks_items_before_pairing():
    # P and Q are in 3 sentences each but never together; R and S share 2 sentences.
    rows = [
        ("d", "s1", "entity", "P", None),
        ("d", "s2", "entity", "P", None),
        ("d", "s3", "entity", "P", None),
        ("d", "s4", "entity", "Q", None),
        ("d", "s5", "entity", "Q", None),
        ("d", "s6", "entity", "Q", None),
        ("d", "s7", "entity", "R", None),
        ("d", "s7", "entity", "S", None),
        ("d", "s8", "entity", "R", None),
        ("d", "s8", "entity", "S", None),
    ]
    # top=2 keeps P and Q, which never pair; it must not fall back to the most frequent pairs.
    assert _build(rows, top=2) == []
    assert _build(rows, top=4) == [{"item_a": "R", "item_b": "S", "count": 2}]


FILTER_BEFORE_TOP_ROWS: list[Row] = [
    *[("d", f"t{i}", "token", "the", "m:other") for i in range(5)],
    *[("d", f"t{i}", "token", "a", "m:other") for i in range(5)],
    ("d", "e1", "entity", "X", "m:person"),
    ("d", "e1", "entity", "Y", "m:person"),
    ("d", "e2", "entity", "X", "m:person"),
    ("d", "e2", "entity", "Y", "m:person"),
]
"""Tokens "the" and "a" share 5 sentences; entities X and Y share 2. Unfiltered, top=2 keeps only the tokens."""


@pytest.mark.anyio
async def test_ac4_fixture_without_filters_top_2_keeps_the_frequent_tokens(tmp_path: Path):
    _populate(tmp_path, FILTER_BEFORE_TOP_ROWS)
    assert await _rows(tmp_path, by="value", top=2) == [{"item_a": "a", "item_b": "the", "count": 5}]


@pytest.mark.anyio
async def test_ac4_type_filter_applies_before_the_top_cutoff(tmp_path: Path):
    _populate(tmp_path, FILTER_BEFORE_TOP_ROWS)
    assert await _rows(tmp_path, by="value", type="entity", top=2) == [{"item_a": "X", "item_b": "Y", "count": 2}]


@pytest.mark.anyio
async def test_ac4_node_filter_applies_before_the_top_cutoff(tmp_path: Path):
    _populate(tmp_path, FILTER_BEFORE_TOP_ROWS)
    rows = await _rows(tmp_path, node_mappings=["m:person"], by="value", node=PERSON, top=2)
    assert rows == [{"item_a": "X", "item_b": "Y", "count": 2}]


# --------------------------------------------------------------------------------------------------------------------
# Story 070-analytics-node-filter-hyphen-labels: hyphenated ontology nodes (separate HYPHEN_* fixture)
# --------------------------------------------------------------------------------------------------------------------
PRE = "ALL.Entity.Pre"
PRE_MED = "ALL.Entity.Pre-Med"
RESIDENT = "ALL.Entity.Pre-Med.Resident"

HYPHEN_ONTOLOGY: dict[str, list[str]] = {
    **ONTOLOGY,
    PRE: ["entity:pre"],
    PRE_MED: ["entity:pre-med"],
    RESIDENT: ["entity:resident"],
}
"""``ONTOLOGY`` plus ``ALL.Entity.Pre``, its sibling ``ALL.Entity.Pre-Med`` and the descendant ``RESIDENT``."""

HYPHEN_ROWS: list[Row] = [
    ("h1", "s1", "entity", "Mia", "entity:pre-med"),
    ("h1", "s1", "entity", "Rex", "entity:resident"),
    ("h1", "s1", "entity", "Paula", "entity:pre"),
    ("h1", "s2", "entity", "Mia", "entity:pre-med"),
    ("h1", "s2", "entity", "Rex", "entity:resident"),
    ("h1", "s3", "entity", "Paula", "entity:pre"),
    ("h1", "s3", "entity", "Pia", "entity:pre"),
]
"""By value: Pre-Med subtree pairs (Mia, Rex, 2); Pre pairs (Paula, Pia, 1)."""


class HyphenOntologyRepository(FakeOntologyRepository):
    """``FakeOntologyRepository`` over ``HYPHEN_ONTOLOGY`` (ltree ``<@``: the node or a descendant, label by label)."""

    async def subtree_mappings(self, path: str) -> list[str] | None:
        self.subtree_calls.append(path)
        if path not in HYPHEN_ONTOLOGY:
            return None
        return [m for p, mappings in HYPHEN_ONTOLOGY.items() if p == path or p.startswith(path + ".") for m in mappings]


@pytest.fixture
def hyphen_root(tmp_path: Path) -> Path:
    return _populate(tmp_path, HYPHEN_ROWS)


def test_s070_ac2_route_hyphenated_node_matches_itself_and_its_descendants(hyphen_root: Path):
    ontology = HyphenOntologyRepository()
    analytics = SpyAnalyticsRepository(hyphen_root)

    response = _client(hyphen_root, ontology=ontology, analytics=analytics).get(
        URL, params={"by": "value", "node": PRE_MED}
    )

    assert response.status_code == 200, response.text
    assert response.json() == {"rows": [{"item_a": "Mia", "item_b": "Rex", "count": 2}]}
    assert ontology.subtree_calls == [PRE_MED]
    assert analytics.received == [["entity:pre-med", "entity:resident"]]


def test_s070_ac2_route_unknown_hyphenated_node_returns_404_error_detail(hyphen_root: Path):
    ontology = HyphenOntologyRepository()
    analytics = SpyAnalyticsRepository(hyphen_root)

    response = _client(hyphen_root, ontology=ontology, analytics=analytics).get(
        URL, params={"by": "value", "node": "ALL.Entity.No-Such"}
    )

    _assert_error_detail(response, 404)
    assert ontology.subtree_calls == ["ALL.Entity.No-Such"]
    assert analytics.received == [], "the DuckDB query must not run for an unknown node"


@pytest.mark.parametrize("node", ["Pre-Med.", "ALL..Pre-Med", "ALL.Pre Med", "ALL.Pre-Med*", "ALL.Pré-Med"])
def test_s070_ac3_route_rejects_invalid_hyphenated_node_with_error_detail(hyphen_root: Path, node: str):
    ontology = HyphenOntologyRepository()
    response = _client(hyphen_root, ontology=ontology).get(URL, params={"by": "value", "node": node})
    _assert_validation_error(response)
    assert ontology.subtree_calls == []


def test_s070_ac4_route_pre_does_not_match_its_pre_med_sibling(hyphen_root: Path):
    response = _client(hyphen_root, ontology=HyphenOntologyRepository()).get(URL, params={"by": "value", "node": PRE})
    assert response.status_code == 200, response.text
    assert response.json() == {"rows": [{"item_a": "Paula", "item_b": "Pia", "count": 1}]}


def test_s070_ac4_route_pre_med_does_not_match_its_pre_sibling(hyphen_root: Path):
    response = _client(hyphen_root, ontology=HyphenOntologyRepository()).get(
        URL, params={"by": "mapping", "node": PRE_MED}
    )
    assert response.status_code == 200, response.text
    assert response.json() == {"rows": [{"item_a": "entity:pre-med", "item_b": "entity:resident", "count": 2}]}
