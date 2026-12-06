"""Story 074-analytics-counts-by-category: page through ontology node counts by mention, sentence or document.

Interface under test (agreed design), under ``lang3s.services.domain``:

- ``analytics.schemas``: ``AnalyticsCategory`` (``node``, ``annotation_metadata``, ``sentence_metadata``, ``topic``,
  ``document_metadata``), ``AnalyticsUnit`` (``mention``, ``sentence``, ``document``), ``CATEGORY_UNITS`` (allowed units
  per category), ``IMPLEMENTED_CATEGORIES == {"node"}``, ``CategorySpec`` (``category``, ``key``, ``nodes``),
  ``CountsQuery(CategorySpec, PaginatedQuery)`` with a required ``unit`` and ``extra="forbid"``, ``CountItem(item,
  label, count)`` and ``CountsResponse(PaginatedResponse[CountItem])``.
- ``ontology.schemas.OntologyNodeMapping(node_id, path, name, mapping)`` and
  ``OntologyRepository.nodes_with_mappings()``: one select of the ontology outer-joined to its mappings.
- ``analytics.queries``: ``unit_id``, ``node_units`` (the unit table: one row per item and counted unit, with
  ``item``, ``label`` and ``unit_id``) and ``unit_counts`` (``item``, ``label``, ``count``, sorted).
- ``AnalyticsRepository.counts(query, ontology) -> CountsResponse`` through ``DuckDBRunner``.
- ``GET /analytics/counts`` (``analyticsCounts``) reads ``ontology.nodes_with_mappings()`` once before the DuckDB query.

Fixture ontology (``node_id path name -> mappings``)::

    1 ALL                           ALL           -> (none)
    2 ALL.Entity                    Entity        -> (none)
    3 ALL.Entity.Person             Person        -> entity:person
    4 ALL.Entity.Person.Politician  Politician    -> entity:politician
    5 ALL.Entity.PersonGroup        PersonGroup   -> entity:group
    6 ALL.Entity.Organization       Organization  -> entity:org, entity:company
    7 ALL.Event                     Event         -> (none)
    8 ALL.Event.Attack              Attack        -> event:attack
    9 ALL.Place                     Place         -> (none)

Fixture annotations (``annotations/job-1/part.parquet``; ``(document_id, sentence_id, mapping)``)::

    a0  d1 s0 entity:person       a6  d2 s1 event:attack
    a1  d1 s0 entity:politician   a7  d3 s0 entity:group
    a2  d1 s1 entity:politician   a8  d3 s0 entity:loc      (not mapped)
    a3  d2 s0 entity:person       a9  d3 s1 None
    a4  d2 s0 entity:org          a10 d1 s2 entity:person
    a5  d2 s1 entity:company

Expected counts (mention / sentence / document)::

    ALL                          9 / 6 / 3      ALL.Entity.Person.Politician  2 / 2 / 1
    ALL.Entity                   8 / 6 / 3      ALL.Entity.PersonGroup        1 / 1 / 1
    ALL.Entity.Person            5 / 4 / 2      ALL.Event                     1 / 1 / 1
    ALL.Entity.Organization      2 / 2 / 1      ALL.Event.Attack              1 / 1 / 1
    ALL.Place                    0 (not listed unless requested through nodes)

Parquet files live in ``tmp_path``; the ontology repository and the database session are fakes. No models, GPU,
network or database are used.
"""

import inspect
from collections import namedtuple
from collections.abc import Sequence
from pathlib import Path
from typing import Any, get_args
from unittest.mock import AsyncMock

import ibis
import ibis.expr.operations as ops
import ibis.expr.types as ir
import pyarrow as pa
import pyarrow.parquet as pq
import pytest
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import Select
from sqlalchemy.dialects import postgresql
from sqlalchemy_utils import Ltree

from lang3s.services.apps.main import app as main_app
from lang3s.services.apps.main import global_coded_exception_handler, validation_exception_handler
from lang3s.services.common.base_model import Base
from lang3s.services.common.exceptions import CodedException
from lang3s.services.common.schemas import PaginatedQuery, PaginatedResponse
from lang3s.services.common.security import AuthedUser, require_auth
from lang3s.services.domain.analytics import queries, schemas
from lang3s.services.domain.analytics import repository as analytics_repository_module
from lang3s.services.domain.analytics.repository import AnalyticsRepository, get_analytics_repository
from lang3s.services.domain.analytics.router import analytics_router
from lang3s.services.domain.analytics.runner import DuckDBRunner
from lang3s.services.domain.analytics.snapshots import ANNOTATION_SCHEMA
from lang3s.services.domain.metadata.router import get_metadata_repository
from lang3s.services.domain.ontology import repository as ontology_repository_module
from lang3s.services.domain.ontology import schemas as ontology_schemas
from lang3s.services.domain.ontology.router import get_ontology_repository

USER = AuthedUser(user_id="user-1", role="user", permissions={})
URL = "/analytics/counts"

ALL = "ALL"
ENTITY = "ALL.Entity"
PERSON = "ALL.Entity.Person"
POLITICIAN = "ALL.Entity.Person.Politician"
GROUP = "ALL.Entity.PersonGroup"
ORG = "ALL.Entity.Organization"
EVENT = "ALL.Event"
ATTACK = "ALL.Event.Attack"
PLACE = "ALL.Place"

NAMES = {
    ALL: "ALL",
    ENTITY: "Entity",
    PERSON: "Person",
    POLITICIAN: "Politician",
    GROUP: "PersonGroup",
    ORG: "Organization",
    EVENT: "Event",
    ATTACK: "Attack",
    PLACE: "Place",
}

OntologyRow = tuple[int, str, str, str | None]
"""``(node_id, path, name, mapping)``: one row per node-mapping pair, or one row with ``None`` for an unmapped node."""

ONTOLOGY: list[OntologyRow] = [
    (1, ALL, "ALL", None),
    (2, ENTITY, "Entity", None),
    (3, PERSON, "Person", "entity:person"),
    (4, POLITICIAN, "Politician", "entity:politician"),
    (5, GROUP, "PersonGroup", "entity:group"),
    (6, ORG, "Organization", "entity:org"),
    (6, ORG, "Organization", "entity:company"),
    (7, EVENT, "Event", None),
    (8, ATTACK, "Attack", "event:attack"),
    (9, PLACE, "Place", None),
]

FixtureRow = tuple[str, str, str | None]

ROWS: list[FixtureRow] = [
    ("d1", "s0", "entity:person"),
    ("d1", "s0", "entity:politician"),
    ("d1", "s1", "entity:politician"),
    ("d2", "s0", "entity:person"),
    ("d2", "s0", "entity:org"),
    ("d2", "s1", "entity:company"),
    ("d2", "s1", "event:attack"),
    ("d3", "s0", "entity:group"),
    ("d3", "s0", "entity:loc"),
    ("d3", "s1", None),
    ("d1", "s2", "entity:person"),
]

# (item, mention, sentence, document)
EXPECTED: dict[str, tuple[int, int, int]] = {
    ALL: (9, 6, 3),
    ENTITY: (8, 6, 3),
    PERSON: (5, 4, 2),
    ORG: (2, 2, 1),
    POLITICIAN: (2, 2, 1),
    GROUP: (1, 1, 1),
    EVENT: (1, 1, 1),
    ATTACK: (1, 1, 1),
}
UNIT_INDEX = {"mention": 0, "sentence": 1, "document": 2}

MENTION_ITEMS = [
    {"item": ALL, "label": "ALL", "count": 9},
    {"item": ENTITY, "label": "Entity", "count": 8},
    {"item": PERSON, "label": "Person", "count": 5},
    # Ties on count sort by item ascending.
    {"item": ORG, "label": "Organization", "count": 2},
    {"item": POLITICIAN, "label": "Politician", "count": 2},
    {"item": GROUP, "label": "PersonGroup", "count": 1},
    {"item": EVENT, "label": "Event", "count": 1},
    {"item": ATTACK, "label": "Attack", "count": 1},
]
SENTENCE_ITEMS = [
    {"item": ALL, "label": "ALL", "count": 6},
    {"item": ENTITY, "label": "Entity", "count": 6},
    {"item": PERSON, "label": "Person", "count": 4},
    {"item": ORG, "label": "Organization", "count": 2},
    {"item": POLITICIAN, "label": "Politician", "count": 2},
    {"item": GROUP, "label": "PersonGroup", "count": 1},
    {"item": EVENT, "label": "Event", "count": 1},
    {"item": ATTACK, "label": "Attack", "count": 1},
]
DOCUMENT_ITEMS = [
    {"item": ALL, "label": "ALL", "count": 3},
    {"item": ENTITY, "label": "Entity", "count": 3},
    {"item": PERSON, "label": "Person", "count": 2},
    # "ALL.Entity.Person.Politician" < "ALL.Entity.PersonGroup" because "." sorts before "G".
    {"item": ORG, "label": "Organization", "count": 1},
    {"item": POLITICIAN, "label": "Politician", "count": 1},
    {"item": GROUP, "label": "PersonGroup", "count": 1},
    {"item": EVENT, "label": "Event", "count": 1},
    {"item": ATTACK, "label": "Attack", "count": 1},
]
ITEMS_BY_UNIT = {"mention": MENTION_ITEMS, "sentence": SENTENCE_ITEMS, "document": DOCUMENT_ITEMS}


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


# --------------------------------------------------------------------------------------------------------------------
# Fixture helpers
# --------------------------------------------------------------------------------------------------------------------
def _nodes(rows: Sequence[OntologyRow] = ONTOLOGY) -> list[Any]:
    return [ontology_schemas.OntologyNodeMapping(*row) for row in rows]


def _write(root: Path, rows: Sequence[FixtureRow]) -> Path:
    columns: dict[str, list[Any]] = {name: [] for name in ANNOTATION_SCHEMA.names}
    for i, (document_id, sentence_id, mapping) in enumerate(rows):
        columns["annotation_id"].append(f"a{i}")
        columns["document_id"].append(document_id)
        columns["sentence_id"].append(sentence_id)
        columns["type"].append("entity")
        columns["value"].append(f"v{i}")
        columns["mapping"].append(mapping)
        columns["content"].append(f"v{i}")
        columns["normalized"].append(f"v{i}")
        columns["metadata_json"].append("{}")
        columns["source"].append(None)
    path = root / "annotations" / "job-1" / "part.parquet"
    path.parent.mkdir(parents=True, exist_ok=True)
    pq.write_table(pa.Table.from_pydict(columns, schema=ANNOTATION_SCHEMA), path)
    return root


@pytest.fixture
def root(tmp_path: Path) -> Path:
    return _write(tmp_path, ROWS)


class FakeOntologyRepository:
    """Stands in for ``OntologyRepository``: the counts route reads the ontology rows from it."""

    def __init__(self, rows: Sequence[OntologyRow] = ONTOLOGY, events: list[str] | None = None) -> None:
        self.rows = list(rows)
        self.calls = 0
        self.events = events

    async def nodes_with_mappings(self) -> list[Any]:
        self.calls += 1
        if self.events is not None:
            self.events.append("nodes_with_mappings")
        return _nodes(self.rows)


class FakeMetadataRepository:
    """Stands in for ``MetadataRepository`` (story 077): every metadata entry exists."""

    async def exists(self, source: Any, name: str) -> bool:
        return True


class SpyAnalyticsRepository(AnalyticsRepository):
    """Records the calls the route makes to ``counts``."""

    def __init__(self, root: Path, events: list[str]) -> None:
        super().__init__(root)
        self.events = events
        self.received: list[list[Any]] = []

    async def counts(self, query: Any, ontology: Sequence[Any]) -> Any:  # type: ignore[override]
        self.events.append("counts")
        self.received.append(list(ontology))
        return await super().counts(query, ontology)  # type: ignore[misc]


def _client(
    root: Path,
    ontology: FakeOntologyRepository | None = None,
    analytics: AnalyticsRepository | None = None,
    *,
    authed: bool = True,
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
    # Story 077: the routes read metadata entries through the request's session; no database in these tests.
    metadata = FakeMetadataRepository()
    app.dependency_overrides[get_metadata_repository] = lambda: metadata
    return TestClient(app, raise_server_exceptions=False)


Params = Sequence[tuple[str, str]]


def _get(root: Path, params: Params, ontology: FakeOntologyRepository | None = None) -> Any:
    return _client(root, ontology).get(URL, params=list(params))


def _ok(root: Path, params: Params, ontology: FakeOntologyRepository | None = None) -> dict[str, Any]:
    response = _get(root, params, ontology)
    assert response.status_code == 200, response.text
    return response.json()


def _node_params(unit: str, *extra: tuple[str, str]) -> list[tuple[str, str]]:
    return [("category", "node"), ("unit", unit), *extra]


def _assert_validation_error(response: Any) -> None:
    assert response.status_code == 422, response.text
    body = response.json()
    assert body["code"] == 422
    assert body["reason"] == "validation_error"
    assert isinstance(body["detail"], str)


def _literal_values(alias: Any) -> set[str]:
    return set(get_args(getattr(alias, "__value__", alias)))


def _execute(table: Any) -> list[dict[str, Any]]:
    return ibis.duckdb.connect().to_pyarrow(table).to_pylist()


def _annotations_table(rows: Sequence[FixtureRow]) -> Any:
    return ibis.memtable(
        {
            "annotation_id": [f"a{i}" for i in range(len(rows))],
            "document_id": [d for d, _, _ in rows],
            "sentence_id": [s for _, s, _ in rows],
            "mapping": [m for _, _, m in rows],
        },
        schema={"annotation_id": "string", "document_id": "string", "sentence_id": "string", "mapping": "string"},
    )


# --------------------------------------------------------------------------------------------------------------------
# AC2: CategorySpec and the table of allowed units
# --------------------------------------------------------------------------------------------------------------------
def test_ac2_category_and_unit_literals():
    assert _literal_values(schemas.AnalyticsCategory) == {
        "node",
        "annotation_metadata",
        "sentence_metadata",
        "topic",
        "document_metadata",
    }
    assert _literal_values(schemas.AnalyticsUnit) == {"mention", "sentence", "document"}


def test_ac2_category_units_table():
    assert schemas.CATEGORY_UNITS == {
        "node": frozenset({"mention", "sentence", "document"}),
        "annotation_metadata": frozenset({"mention", "sentence", "document"}),
        "topic": frozenset({"sentence", "document"}),
        "sentence_metadata": frozenset({"sentence", "document"}),
        "document_metadata": frozenset({"document"}),
    }


def test_ac2_node_metadata_and_topic_are_implemented():
    # Story 077 implements the metadata categories and story 078 implements topic.
    assert schemas.IMPLEMENTED_CATEGORIES == frozenset(
        {"node", "annotation_metadata", "sentence_metadata", "document_metadata", "topic"}
    )


def test_ac2_category_spec_accepts_node_with_and_without_nodes():
    assert schemas.CategorySpec(category="node").nodes is None
    spec = schemas.CategorySpec(category="node", nodes=[PERSON, PLACE])
    assert spec.category == "node"
    assert spec.key is None
    assert spec.nodes == [PERSON, PLACE]


def test_ac2_category_spec_rejects_key_with_node():
    with pytest.raises(ValidationError):
        schemas.CategorySpec(category="node", key="lang")


# Story 077 implements the metadata categories, so only topic is still unimplemented.
@pytest.mark.parametrize("category", ["topic"])
def test_ac2_category_spec_rejects_unimplemented_categories(category: str):
    with pytest.raises(ValidationError):
        schemas.CategorySpec(category=category, key="lang")


@pytest.mark.parametrize("category", ["annotation_metadata", "sentence_metadata", "topic", "document_metadata"])
def test_ac2_category_spec_rejects_nodes_with_other_categories(category: str):
    with pytest.raises(ValidationError):
        schemas.CategorySpec(category=category, key="lang", nodes=[PERSON])


def test_ac2_category_spec_rejects_unknown_category():
    with pytest.raises(ValidationError):
        schemas.CategorySpec(category="value")


def test_ac1_counts_query_is_a_category_spec_and_a_paginated_query():
    assert issubclass(schemas.CountsQuery, schemas.CategorySpec)
    assert issubclass(schemas.CountsQuery, PaginatedQuery)
    query = schemas.CountsQuery(category="node", unit="mention")
    assert (query.cursor, query.limit) == (1, 25)


def test_ac1_counts_query_requires_unit_and_forbids_extra_fields():
    with pytest.raises(ValidationError):
        schemas.CountsQuery(category="node")
    with pytest.raises(ValidationError):
        schemas.CountsQuery(category="node", unit="mention", group_by=["type"])


@pytest.mark.parametrize("unit", ["mention", "sentence", "document"])
def test_ac2_counts_query_accepts_every_unit_for_node(unit: str):
    assert schemas.CountsQuery(category="node", unit=unit).unit == unit


@pytest.mark.parametrize(
    ("category", "unit"),
    [
        ("topic", "mention"),
        ("sentence_metadata", "mention"),
        ("document_metadata", "mention"),
        ("document_metadata", "sentence"),
    ],
)
def test_ac2_counts_query_rejects_disallowed_pairs(category: str, unit: str):
    assert unit not in schemas.CATEGORY_UNITS[category]
    with pytest.raises(ValidationError):
        schemas.CountsQuery(category=category, key="lang", unit=unit)


METADATA_CATEGORIES = {"annotation_metadata", "sentence_metadata", "document_metadata"}
NON_NODE_CATEGORIES = ["annotation_metadata", "sentence_metadata", "topic", "document_metadata"]
DISALLOWED_PAIRS = [
    (category, unit)
    for category in ["node", *NON_NODE_CATEGORIES]
    for unit in ["mention", "sentence", "document"]
    if unit
    not in {
        "node": {"mention", "sentence", "document"},
        "annotation_metadata": {"mention", "sentence", "document"},
        "topic": {"sentence", "document"},
        "sentence_metadata": {"sentence", "document"},
        "document_metadata": {"document"},
    }[category]
]


def _messages(error: ValidationError) -> str:
    # Only the error messages: str(error) also echoes the input, which names every field.
    return " | ".join(e["msg"] for e in error.errors())


@pytest.fixture
def all_categories_implemented(monkeypatch: pytest.MonkeyPatch) -> None:
    """Pretend every category is implemented, so the unit and nodes rules are not hidden by the implemented check."""
    monkeypatch.setattr(schemas, "IMPLEMENTED_CATEGORIES", frozenset(schemas.CATEGORY_UNITS))


def test_ac2_disallowed_pairs_fixture_lists_every_disallowed_pair():
    assert sorted(DISALLOWED_PAIRS) == [
        ("document_metadata", "mention"),
        ("document_metadata", "sentence"),
        ("sentence_metadata", "mention"),
        ("topic", "mention"),
    ]


@pytest.mark.usefixtures("all_categories_implemented")
@pytest.mark.parametrize(("category", "unit"), DISALLOWED_PAIRS)
def test_ac2_counts_query_unit_check_rejects_disallowed_pairs_of_implemented_categories(category: str, unit: str):
    key = {"key": "lang"} if category in METADATA_CATEGORIES else {}
    with pytest.raises(ValidationError) as excinfo:
        schemas.CountsQuery(category=category, unit=unit, **key)
    message = _messages(excinfo.value)
    assert f"unit {unit}" in message
    assert f"category {category}" in message
    assert "not supported yet" not in message


@pytest.mark.usefixtures("all_categories_implemented")
@pytest.mark.parametrize(
    ("category", "unit"),
    [(c, u) for c, units in schemas.CATEGORY_UNITS.items() for u in sorted(units)],
)
def test_ac2_counts_query_accepts_allowed_pairs_of_implemented_categories(category: str, unit: str):
    key = {"key": "lang"} if category in METADATA_CATEGORIES else {}
    assert schemas.CountsQuery(category=category, unit=unit, **key).unit == unit


@pytest.mark.usefixtures("all_categories_implemented")
@pytest.mark.parametrize("category", NON_NODE_CATEGORIES)
def test_ac2_category_spec_nodes_check_rejects_nodes_with_implemented_non_node_categories(category: str):
    key = {"key": "lang"} if category in METADATA_CATEGORIES else {}
    with pytest.raises(ValidationError) as excinfo:
        schemas.CategorySpec(category=category, nodes=[PERSON], **key)
    message = _messages(excinfo.value)
    assert "nodes" in message
    assert "not supported yet" not in message


@pytest.mark.parametrize("category", NON_NODE_CATEGORIES)
def test_ac2_nodes_check_runs_before_the_implemented_category_check(category: str):
    # Without monkeypatching: the nodes rule is reported, not "not supported yet".
    with pytest.raises(ValidationError) as excinfo:
        schemas.CategorySpec(category=category, nodes=["ALL"])
    message = _messages(excinfo.value)
    assert "nodes" in message
    assert "not supported yet" not in message


def test_ac2_document_metadata_with_nodes_reports_nodes_not_unsupported():
    with pytest.raises(ValidationError) as excinfo:
        schemas.CategorySpec(category="document_metadata", nodes=["ALL"])
    message = _messages(excinfo.value)
    assert "nodes" in message
    assert "not supported yet" not in message


def test_ac6_count_item_and_response_shape():
    assert set(schemas.CountItem.model_fields) == {"item", "label", "count"}
    assert issubclass(schemas.CountsResponse, PaginatedResponse)
    response = schemas.CountsResponse(items=[schemas.CountItem(item=PERSON, label="Person", count=3)], total=1)
    assert response.model_dump() == {
        "items": [{"item": PERSON, "label": "Person", "count": 3}],
        "total": 1,
        "total_pages": 0,
        "next_cursor": None,
        "previous_cursor": None,
    }


# --------------------------------------------------------------------------------------------------------------------
# AC1 / AC2: 422 with an ErrorDetail from the route
# --------------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize(
    "params",
    [
        pytest.param([("unit", "mention")], id="missing-category"),
        pytest.param([("category", "node")], id="missing-unit"),
        pytest.param([], id="missing-both"),
        pytest.param([("category", "value"), ("unit", "mention")], id="unknown-category"),
        pytest.param([("category", "node"), ("unit", "word")], id="unknown-unit"),
        pytest.param([("category", "NODE"), ("unit", "mention")], id="category-case"),
        pytest.param(_node_params("mention", ("group_by", "type")), id="unknown-param-group_by"),
        pytest.param(_node_params("mention", ("job_id", "1")), id="unknown-param-job_id"),
        pytest.param(_node_params("mention", ("limit", "4")), id="limit-below-min"),
        pytest.param(_node_params("mention", ("limit", "101")), id="limit-above-max"),
        pytest.param(_node_params("mention", ("limit", "ten")), id="limit-not-int"),
        pytest.param(_node_params("mention", ("cursor", "0")), id="cursor-zero"),
        pytest.param(_node_params("mention", ("cursor", "1000001")), id="cursor-above-max"),
        pytest.param(_node_params("mention", ("cursor", "-1")), id="cursor-negative"),
        pytest.param(_node_params("mention", ("key", "lang")), id="key-with-node"),
        pytest.param(_node_params("mention", ("nodes", "ALL..Entity")), id="nodes-empty-label"),
        pytest.param(_node_params("mention", ("nodes", "ALL.Entity;DROP")), id="nodes-bad-char"),
        pytest.param(_node_params("mention", ("nodes", "ALL.Entity.")), id="nodes-trailing-dot"),
        pytest.param(_node_params("mention", ("nodes", "")), id="nodes-empty"),
        pytest.param(_node_params("mention", ("nodes", "A" * 256)), id="nodes-too-long"),
        pytest.param(_node_params("mention", ("nodes", PERSON), ("nodes", "bad path")), id="nodes-one-bad"),
    ],
)
def test_ac1_invalid_requests_return_422_error_detail(root: Path, params: list[tuple[str, str]]):
    ontology = FakeOntologyRepository()
    _assert_validation_error(_get(root, params, ontology))
    assert ontology.calls == 0


def test_ac1_more_than_50_nodes_returns_422(root: Path):
    params = _node_params("mention", *(("nodes", f"ALL.N{i}") for i in range(51)))
    _assert_validation_error(_get(root, params))


def test_ac1_exactly_50_nodes_passes_validation(root: Path):
    # Valid but unknown paths: validation passes, so the answer is the 404 of the ontology lookup, not 422.
    params = _node_params("mention", *(("nodes", f"ALL.N{i}") for i in range(50)))
    ontology = FakeOntologyRepository()
    response = _get(root, params, ontology)
    assert response.status_code == 404, response.text
    assert response.json()["code"] == 404
    assert ontology.calls == 1


def test_ac1_node_path_of_255_characters_passes_validation(root: Path):
    ontology = FakeOntologyRepository()
    response = _get(root, _node_params("mention", ("nodes", "A" * 255)), ontology)
    assert response.status_code == 404, response.text
    assert response.json()["code"] == 404
    assert ontology.calls == 1


@pytest.mark.parametrize(
    ("category", "unit"),
    [
        ("topic", "mention"),
        ("sentence_metadata", "mention"),
        ("document_metadata", "mention"),
        ("document_metadata", "sentence"),
    ],
)
def test_ac2_route_rejects_disallowed_category_unit_pairs(root: Path, category: str, unit: str):
    _assert_validation_error(_get(root, [("category", category), ("key", "lang"), ("unit", unit)]))


@pytest.mark.parametrize(
    ("category", "unit"),
    # Story 077 implements the metadata categories, so only topic is still unimplemented.
    [
        ("topic", "sentence"),
        ("topic", "document"),
    ],
)
def test_ac2_route_rejects_unimplemented_categories_even_with_allowed_units(root: Path, category: str, unit: str):
    _assert_validation_error(_get(root, [("category", category), ("key", "lang"), ("unit", unit)]))


@pytest.mark.parametrize("category", ["annotation_metadata", "topic", "sentence_metadata", "document_metadata"])
def test_ac2_route_rejects_nodes_with_other_categories(root: Path, category: str):
    params = [("category", category), ("key", "lang"), ("unit", "document"), ("nodes", PERSON)]
    _assert_validation_error(_get(root, params))


# --------------------------------------------------------------------------------------------------------------------
# AC3 / AC5 / AC6: node counts with ancestors, units, labels and sorting
# --------------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("unit", ["mention", "sentence", "document"])
def test_ac3_ac5_ac6_route_counts_every_node_with_its_descendants(root: Path, unit: str):
    body = _ok(root, _node_params(unit, ("limit", "100")))
    assert body["items"] == ITEMS_BY_UNIT[unit]
    assert body["total"] == 8


def test_ac3_politician_annotation_counts_toward_every_ancestor(tmp_path: Path):
    root = _write(tmp_path, [("d1", "s0", "entity:politician")])
    body = _ok(root, _node_params("mention"))
    assert body["items"] == [
        {"item": ALL, "label": "ALL", "count": 1},
        {"item": ENTITY, "label": "Entity", "count": 1},
        {"item": PERSON, "label": "Person", "count": 1},
        {"item": POLITICIAN, "label": "Politician", "count": 1},
    ]
    assert body["total"] == 4


def test_ac3_only_nodes_with_a_count_above_zero_are_listed(root: Path):
    items = _ok(root, _node_params("mention", ("limit", "100")))["items"]
    assert PLACE not in {item["item"] for item in items}
    assert all(item["count"] > 0 for item in items)


def test_ac3_unmapped_and_null_mappings_are_not_counted(root: Path):
    items = {item["item"]: item["count"] for item in _ok(root, _node_params("mention", ("limit", "100")))["items"]}
    # 11 annotations, of which entity:loc and the null mapping are not counted.
    assert items[ALL] == 9


def test_ac3_no_mapped_annotations_gives_no_items(tmp_path: Path):
    root = _write(tmp_path, [("d1", "s0", "entity:loc"), ("d1", "s1", None)])
    body = _ok(root, _node_params("mention"))
    assert body["items"] == []
    assert body["total"] == 0


def test_ac3_empty_ontology_gives_no_items(root: Path):
    body = _ok(root, _node_params("mention"), FakeOntologyRepository([]))
    assert body["items"] == []
    assert body["total"] == 0


def test_ac3_sibling_with_a_shared_name_prefix_is_not_a_descendant(tmp_path: Path):
    # ALL.Entity.PersonGroup starts with "ALL.Entity.Person" but is a sibling, not a child, of Person.
    root = _write(tmp_path, [("d1", "s0", "entity:group"), ("d1", "s1", "entity:group")])
    items = _ok(root, _node_params("mention"))["items"]
    assert items == [
        {"item": ALL, "label": "ALL", "count": 2},
        {"item": ENTITY, "label": "Entity", "count": 2},
        {"item": GROUP, "label": "PersonGroup", "count": 2},
    ]


def test_ac3_two_mappings_on_one_node_both_count(root: Path):
    items = {item["item"]: item["count"] for item in _ok(root, _node_params("mention", ("limit", "100")))["items"]}
    # entity:org (a4) and entity:company (a5) are both mapped to Organization.
    assert items[ORG] == 2


def test_ac5_a_unit_counts_once_per_node(tmp_path: Path):
    # Person and Politician mentions in one sentence of one document.
    root = _write(tmp_path, [("d1", "s0", "entity:person"), ("d1", "s0", "entity:politician")])
    by_unit = {
        unit: {item["item"]: item["count"] for item in _ok(root, _node_params(unit))["items"]}
        for unit in ("mention", "sentence", "document")
    }
    assert by_unit["mention"] == {ALL: 2, ENTITY: 2, PERSON: 2, POLITICIAN: 1}
    assert by_unit["sentence"] == {ALL: 1, ENTITY: 1, PERSON: 1, POLITICIAN: 1}
    assert by_unit["document"] == {ALL: 1, ENTITY: 1, PERSON: 1, POLITICIAN: 1}


def test_ac5_same_sentence_id_in_two_documents_counts_twice(tmp_path: Path):
    root = _write(tmp_path, [("d1", "s0", "entity:person"), ("d2", "s0", "entity:person")])
    items = {item["item"]: item["count"] for item in _ok(root, _node_params("sentence"))["items"]}
    assert items[PERSON] == 2


def test_ac5_sentence_ids_holding_colons_never_merge(tmp_path: Path):
    # ("a:b", "c") and ("a", "b:c") would both join to "a:b:c" with a plain ":" separator.
    root = _write(tmp_path, [("a:b", "c", "entity:person"), ("a", "b:c", "entity:person")])
    items = {item["item"]: item["count"] for item in _ok(root, _node_params("sentence"))["items"]}
    assert items[PERSON] == 2


def test_ac5_repeated_mentions_in_one_sentence_count_once_as_sentences(tmp_path: Path):
    root = _write(tmp_path, [("d1", "s0", "entity:person")] * 3)
    by_unit = {
        unit: {item["item"]: item["count"] for item in _ok(root, _node_params(unit))["items"]}[PERSON]
        for unit in ("mention", "sentence", "document")
    }
    assert by_unit == {"mention": 3, "sentence": 1, "document": 1}


def test_ac6_counts_are_json_ints_and_items_have_exactly_three_keys(root: Path):
    items = _ok(root, _node_params("mention", ("limit", "100")))["items"]
    for item in items:
        assert list(item) == ["item", "label", "count"]
        assert type(item["count"]) is int
        assert type(item["item"]) is str
        assert item["label"] == NAMES[item["item"]]


def test_ac6_label_is_the_node_name_not_derived_from_the_path(tmp_path: Path):
    root = _write(tmp_path, [("d1", "s0", "entity:person")])
    ontology = FakeOntologyRepository([(1, ALL, "Root", None), (3, PERSON, "Human", "entity:person")])
    items = _ok(root, _node_params("mention"), ontology)["items"]
    assert items == [{"item": ALL, "label": "Root", "count": 1}, {"item": PERSON, "label": "Human", "count": 1}]


def test_ac6_ties_sort_by_item_ascending(tmp_path: Path):
    # Every node has the same count: the order is by path.
    root = _write(tmp_path, [("d1", "s0", "event:attack")])
    items = _ok(root, _node_params("document"))["items"]
    assert [item["item"] for item in items] == [ALL, EVENT, ATTACK]


# --------------------------------------------------------------------------------------------------------------------
# AC4: nodes
# --------------------------------------------------------------------------------------------------------------------
def test_ac4_nodes_returns_only_those_nodes_with_descendants_and_zero_counts(root: Path):
    params = _node_params("mention", ("nodes", PLACE), ("nodes", PERSON), ("nodes", EVENT))
    body = _ok(root, params)
    # Story 085: Person and Event also bring in their descendants with a count, Politician and Attack.
    assert body["items"] == [
        {"item": PERSON, "label": "Person", "count": 5},
        {"item": POLITICIAN, "label": "Politician", "count": 2},
        {"item": EVENT, "label": "Event", "count": 1},
        {"item": ATTACK, "label": "Attack", "count": 1},
        {"item": PLACE, "label": "Place", "count": 0},
    ]
    assert body["total"] == 5
    assert body["total_pages"] == 1


@pytest.mark.parametrize(("unit", "person", "politician"), [("mention", 5, 2), ("sentence", 4, 2), ("document", 2, 1)])
def test_ac4_nodes_counts_each_unit(root: Path, unit: str, person: int, politician: int):
    # Story 085: Person also brings in Politician, its descendant with a count.
    items = _ok(root, _node_params(unit, ("nodes", PERSON), ("nodes", PLACE)))["items"]
    assert items == [
        {"item": PERSON, "label": "Person", "count": person},
        {"item": POLITICIAN, "label": "Politician", "count": politician},
        {"item": PLACE, "label": "Place", "count": 0},
    ]


def test_ac4_nodes_does_not_count_a_prefix_sibling(root: Path):
    # a7 (entity:group) belongs to PersonGroup, not to Person. Story 085: Person also brings in Politician.
    items = _ok(root, _node_params("mention", ("nodes", PERSON), ("nodes", GROUP)))["items"]
    assert items == [
        {"item": PERSON, "label": "Person", "count": 5},
        {"item": POLITICIAN, "label": "Politician", "count": 2},
        {"item": GROUP, "label": "PersonGroup", "count": 1},
    ]


def test_ac4_nodes_with_only_zero_count_nodes(root: Path):
    body = _ok(root, _node_params("mention", ("nodes", PLACE)))
    assert body["items"] == [{"item": PLACE, "label": "Place", "count": 0}]
    assert body["total"] == 1


def test_ac4_nodes_include_a_node_whose_annotations_are_all_descendants(root: Path):
    # ALL.Entity has no mapping of its own; everything is counted through its descendants. Story 085: those
    # descendants are listed too.
    items = _ok(root, _node_params("document", ("nodes", ENTITY)))["items"]
    assert items == [
        {"item": ENTITY, "label": "Entity", "count": 3},
        {"item": PERSON, "label": "Person", "count": 2},
        {"item": ORG, "label": "Organization", "count": 1},
        {"item": POLITICIAN, "label": "Politician", "count": 1},
        {"item": GROUP, "label": "PersonGroup", "count": 1},
    ]


def test_ac4_repeated_nodes_return_one_item(root: Path):
    # A leaf node, so story 085's descendant expansion adds nothing.
    body = _ok(root, _node_params("mention", ("nodes", POLITICIAN), ("nodes", POLITICIAN)))
    assert body["items"] == [{"item": POLITICIAN, "label": "Politician", "count": 2}]
    assert body["total"] == 1
    assert body["total_pages"] == 1


@pytest.mark.parametrize(
    "nodes",
    [
        pytest.param(["ALL.Nope"], id="unknown"),
        pytest.param(["ALL.Entity.Pers"], id="partial-label"),
        pytest.param([PERSON, "ALL.Nope"], id="one-unknown"),
        pytest.param(["all.entity.person"], id="wrong-case"),
    ],
)
def test_ac4_unknown_node_path_returns_404_error_detail(root: Path, nodes: list[str]):
    events: list[str] = []
    ontology = FakeOntologyRepository(events=events)
    analytics = SpyAnalyticsRepository(root, events)
    response = _client(root, ontology, analytics).get(
        URL, params=_node_params("mention", *(("nodes", n) for n in nodes))
    )
    assert response.status_code == 404, response.text
    body = response.json()
    assert body["code"] == 404
    assert isinstance(body["detail"], str)
    assert "items" not in body
    # The DuckDB query never runs for an unknown node.
    assert events == ["nodes_with_mappings"]


# --------------------------------------------------------------------------------------------------------------------
# AC6: paging
# --------------------------------------------------------------------------------------------------------------------
def test_ac6_first_page(root: Path):
    body = _ok(root, _node_params("mention", ("limit", "5")))
    assert body == {
        "items": MENTION_ITEMS[:5],
        "total": 8,
        "total_pages": 2,
        "next_cursor": 2,
        "previous_cursor": None,
    }


def test_ac6_last_page(root: Path):
    body = _ok(root, _node_params("mention", ("limit", "5"), ("cursor", "2")))
    assert body == {
        "items": MENTION_ITEMS[5:],
        "total": 8,
        "total_pages": 2,
        "next_cursor": None,
        "previous_cursor": 1,
    }


@pytest.mark.parametrize("cursor", [3, 50, 1_000_000])
def test_ac6_cursor_past_the_last_page_returns_no_items(root: Path, cursor: int):
    body = _ok(root, _node_params("mention", ("limit", "5"), ("cursor", str(cursor))))
    assert body["items"] == []
    assert body["next_cursor"] is None
    assert body["total"] == 8
    assert body["total_pages"] == 2
    # previous_cursor is clamped to the last page: min(cursor - 1, total_pages).
    assert body["previous_cursor"] == 2


@pytest.mark.parametrize(("cursor", "previous"), [(3, 2), (50, 2)])
def test_ac6_previous_cursor_past_the_last_page_is_clamped_to_total_pages(root: Path, cursor: int, previous: int):
    body = _ok(root, _node_params("mention", ("limit", "5"), ("cursor", str(cursor))))
    assert (body["total"], body["total_pages"]) == (8, 2)
    assert body["previous_cursor"] == previous


def test_ac6_no_parquet_files_with_cursor_2_has_no_previous_page(tmp_path: Path):
    body = _ok(tmp_path, _node_params("mention", ("cursor", "2")))
    assert body["items"] == []
    assert body["total"] == 0
    assert body["total_pages"] == 0
    assert body["next_cursor"] is None
    assert body["previous_cursor"] is None


def test_ac6_nothing_mapped_with_cursor_2_has_no_previous_page(tmp_path: Path):
    root = _write(tmp_path, [("d1", "s0", "entity:loc"), ("d1", "s1", None)])
    body = _ok(root, _node_params("mention", ("cursor", "2")))
    assert body["items"] == []
    assert body["total"] == 0
    assert body["total_pages"] == 0
    assert body["next_cursor"] is None
    assert body["previous_cursor"] is None


@pytest.mark.anyio
async def test_ac6_repository_with_total_0_and_cursor_2_has_no_previous_page(tmp_path: Path):
    query = schemas.CountsQuery(category="node", unit="mention", cursor=2)
    response = await AnalyticsRepository(tmp_path).counts(query, _nodes())
    assert response.total == 0
    assert response.total_pages == 0
    assert response.previous_cursor is None


@pytest.mark.parametrize(("limit", "pages"), [(5, 2), (6, 2), (7, 2), (8, 1), (25, 1), (100, 1)])
def test_ac6_total_pages_rounds_up(root: Path, limit: int, pages: int):
    body = _ok(root, _node_params("mention", ("limit", str(limit))))
    assert body["total"] == 8
    assert body["total_pages"] == pages
    assert body["items"] == MENTION_ITEMS[:limit]
    assert body["next_cursor"] == (2 if pages > 1 else None)
    assert body["previous_cursor"] is None


def test_ac6_exact_multiple_has_no_next_page(tmp_path: Path):
    # Ten nodes with a count above zero, limit 5: exactly two full pages.
    ontology = [(i, f"ALL.N{i}", f"N{i}", f"m:{i}") for i in range(9)] + [(99, ALL, "ALL", None)]
    root = _write(tmp_path, [("d1", "s0", f"m:{i}") for i in range(9)])
    fake = FakeOntologyRepository(ontology)
    first = _ok(root, _node_params("mention", ("limit", "5")), fake)
    second = _ok(root, _node_params("mention", ("limit", "5"), ("cursor", "2")), fake)
    assert (first["total"], first["total_pages"], first["next_cursor"]) == (10, 2, 2)
    assert (second["total"], second["total_pages"], second["next_cursor"], second["previous_cursor"]) == (
        10,
        2,
        None,
        1,
    )
    assert len(first["items"]) == 5
    assert len(second["items"]) == 5
    assert first["items"][0] == {"item": ALL, "label": "ALL", "count": 9}
    # Pages never overlap and together hold every item.
    assert len({item["item"] for item in first["items"] + second["items"]}) == 10


def test_ac6_pages_of_nodes_with_zero_counts(root: Path):
    # Event's only descendant, Attack, is named too, so story 085's descendant expansion adds nothing.
    nodes = [POLITICIAN, PLACE, EVENT, ATTACK, GROUP, ORG]
    params = _node_params("document", ("limit", "5"), ("cursor", "2"), *(("nodes", n) for n in nodes))
    body = _ok(root, params)
    # The ones (Organization, Politician, PersonGroup, Event, Attack by item), then Place 0.
    assert body["items"] == [{"item": PLACE, "label": "Place", "count": 0}]
    assert (body["total"], body["total_pages"], body["next_cursor"], body["previous_cursor"]) == (6, 2, None, 1)


# --------------------------------------------------------------------------------------------------------------------
# AC8: empty case and 401
# --------------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("unit", ["mention", "sentence", "document"])
def test_ac8_no_parquet_files_return_no_items(tmp_path: Path, unit: str):
    body = _ok(tmp_path, _node_params(unit))
    assert body["items"] == []
    assert body["total"] == 0
    assert body["total_pages"] == 0
    assert body["next_cursor"] is None
    assert body["previous_cursor"] is None


def test_ac8_no_parquet_files_with_valid_nodes_return_no_items(tmp_path: Path):
    body = _ok(tmp_path, _node_params("mention", ("nodes", PERSON), ("nodes", PLACE)))
    assert body["items"] == []
    assert body["total"] == 0
    assert body["total_pages"] == 0


def test_ac8_no_parquet_files_with_an_unknown_node_returns_404_error_detail(tmp_path: Path):
    response = _get(tmp_path, _node_params("mention", ("nodes", "ALL.Nope")))
    assert response.status_code == 404, response.text
    body = response.json()
    assert body["code"] == 404
    assert isinstance(body["detail"], str)
    assert "items" not in body


@pytest.mark.anyio
async def test_ac8_repository_without_parquet_returns_an_empty_response(tmp_path: Path):
    response = await AnalyticsRepository(tmp_path).counts(
        schemas.CountsQuery(category="node", unit="mention"), _nodes()
    )
    assert isinstance(response, schemas.CountsResponse)
    assert response.items == []
    assert response.total == 0


def test_ac8_without_token_returns_401(root: Path):
    response = _client(root, authed=False).get(URL, params=_node_params("mention"))
    assert response.status_code == 401
    body = response.json()
    assert body["code"] == 401
    assert "items" not in body


def test_ac8_with_invalid_token_returns_401(root: Path):
    response = _client(root, authed=False).get(
        URL, params=_node_params("mention"), headers={"Authorization": "Bearer not-a-jwt"}
    )
    assert response.status_code == 401
    assert response.json()["code"] == 401


def test_ac8_any_authenticated_user_without_permissions_may_call(root: Path):
    response = _get(root, _node_params("document", ("limit", "5")))
    assert response.status_code == 200, response.text


# --------------------------------------------------------------------------------------------------------------------
# AC1: OpenAPI
# --------------------------------------------------------------------------------------------------------------------
def _operation() -> dict[str, Any]:
    return main_app.openapi()["paths"][URL]["get"]


def test_ac1_openapi_operation_id():
    assert _operation()["operationId"] == "analyticsCounts"


def test_ac1_openapi_parameters():
    parameters = {p["name"]: p for p in _operation()["parameters"]}
    assert {"category", "unit", "key", "nodes", "cursor", "limit"} <= set(parameters)
    assert parameters["category"]["required"] is True
    assert parameters["unit"]["required"] is True
    assert not parameters["nodes"].get("required", False)
    # The ontology repository and session are not request parameters.
    assert not {"ontology", "session", "repository"} & set(parameters)


def test_ac1_openapi_documents_404_error_detail():
    responses = _operation()["responses"]
    assert "404" in responses
    ref = responses["404"]["content"]["application/json"]["schema"]["$ref"]
    assert ref.rsplit("/", 1)[-1] == "ErrorDetail"


# --------------------------------------------------------------------------------------------------------------------
# AC7: the ontology is read once, before the DuckDB query, through the shared runner
# --------------------------------------------------------------------------------------------------------------------
def test_ac7_route_reads_the_ontology_once_before_counting(root: Path):
    events: list[str] = []
    ontology = FakeOntologyRepository(events=events)
    analytics = SpyAnalyticsRepository(root, events)
    response = _client(root, ontology, analytics).get(URL, params=_node_params("mention", ("nodes", PERSON)))
    assert response.status_code == 200, response.text
    assert ontology.calls == 1
    assert events == ["nodes_with_mappings", "counts"]


def test_ac7_route_passes_plain_ontology_tuples_not_orm_models(root: Path):
    events: list[str] = []
    analytics = SpyAnalyticsRepository(root, events)
    response = _client(root, FakeOntologyRepository(), analytics).get(URL, params=_node_params("mention"))
    assert response.status_code == 200, response.text
    (received,) = analytics.received
    assert [tuple(row) for row in received] == ONTOLOGY
    assert all(isinstance(row, tuple) and not isinstance(row, Base) for row in received)


def test_ac7_counts_run_through_the_shared_duckdb_runner(root: Path, monkeypatch: pytest.MonkeyPatch):
    calls: list[Any] = []
    real_run = DuckDBRunner.run

    async def spy_run(self: DuckDBRunner, fn: Any) -> Any:
        calls.append(fn)
        return await real_run(self, fn)

    monkeypatch.setattr(DuckDBRunner, "run", spy_run)
    body = _ok(root, _node_params("mention", ("limit", "100")))
    assert body["items"] == MENTION_ITEMS
    assert len(calls) == 1


@pytest.mark.anyio
@pytest.mark.parametrize("unit", ["mention", "sentence", "document"])
async def test_ac7_repository_counts(root: Path, unit: str):
    query = schemas.CountsQuery(category="node", unit=unit, limit=100)
    response = await AnalyticsRepository(root).counts(query, _nodes())
    assert isinstance(response, schemas.CountsResponse)
    assert [item.model_dump() for item in response.items] == ITEMS_BY_UNIT[unit]
    assert response.total == 8
    assert response.total_pages == 1


def test_ac7_repository_counts_is_defined_on_the_analytics_repository():
    assert inspect.iscoroutinefunction(getattr(analytics_repository_module.AnalyticsRepository, "counts", None))


# --------------------------------------------------------------------------------------------------------------------
# AC7: OntologyRepository.nodes_with_mappings (fake session)
# --------------------------------------------------------------------------------------------------------------------
_DbRow = namedtuple("_DbRow", ["id", "path", "name", "mapping"])


class _FakeResult:
    def __init__(self, rows: list[Any]) -> None:
        self._rows = rows

    def __iter__(self):
        return iter(self._rows)

    def all(self) -> list[Any]:
        return list(self._rows)

    def fetchall(self) -> list[Any]:
        return list(self._rows)

    def tuples(self) -> "_FakeResult":
        return self


def _mock_session(rows: list[Any]) -> AsyncMock:
    session = AsyncMock()
    session.execute = AsyncMock(return_value=_FakeResult(rows))
    return session


def test_ac7_ontology_node_mapping_is_a_named_tuple():
    node = ontology_schemas.OntologyNodeMapping(node_id=3, path=PERSON, name="Person", mapping="entity:person")
    assert isinstance(node, tuple)
    assert ontology_schemas.OntologyNodeMapping._fields == ("node_id", "path", "name", "mapping")
    assert tuple(node) == (3, PERSON, "Person", "entity:person")
    assert ontology_schemas.OntologyNodeMapping(1, ALL, "ALL", None).mapping is None


@pytest.mark.anyio
async def test_ac7_nodes_with_mappings_returns_plain_tuples_with_str_paths_and_lower_cased_mappings():
    session = _mock_session(
        [
            _DbRow(1, Ltree(ALL), "ALL", None),
            _DbRow(3, Ltree(PERSON), "Person", "Entity:Person"),
            _DbRow(6, Ltree(ORG), "Organization", "entity:org"),
            _DbRow(6, Ltree(ORG), "Organization", "ENTITY:COMPANY"),
        ]
    )
    result = await ontology_repository_module.OntologyRepository(session).nodes_with_mappings()

    assert result == [
        ontology_schemas.OntologyNodeMapping(1, ALL, "ALL", None),
        ontology_schemas.OntologyNodeMapping(3, PERSON, "Person", "entity:person"),
        ontology_schemas.OntologyNodeMapping(6, ORG, "Organization", "entity:org"),
        ontology_schemas.OntologyNodeMapping(6, ORG, "Organization", "entity:company"),
    ]
    assert all(type(row) is ontology_schemas.OntologyNodeMapping for row in result)
    assert all(type(row.path) is str and type(row.node_id) is int and type(row.name) is str for row in result)
    assert not any(isinstance(value, Base) for row in result for value in row)


@pytest.mark.anyio
async def test_ac7_nodes_with_mappings_returns_empty_list_for_an_empty_ontology():
    assert await ontology_repository_module.OntologyRepository(_mock_session([])).nodes_with_mappings() == []


@pytest.mark.anyio
async def test_ac7_nodes_with_mappings_runs_one_select_outer_joining_mappings_to_ontology():
    session = _mock_session([])
    await ontology_repository_module.OntologyRepository(session).nodes_with_mappings()

    session.execute.assert_awaited_once()
    stmt = session.execute.await_args.args[0]
    assert isinstance(stmt, Select)
    assert [(c.table.name, c.name) for c in stmt.selected_columns] == [
        ("ontology", "id"),
        ("ontology", "path"),
        ("ontology", "name"),
        ("annotation_ontology_mappings", "mapping"),
    ]
    sql = str(stmt.compile(dialect=postgresql.dialect())).lower()
    assert "from ontology left outer join annotation_ontology_mappings" in sql
    assert "annotation_ontology_mappings.ontology_id = ontology.id" in sql
    assert "where" not in sql


# --------------------------------------------------------------------------------------------------------------------
# AC5 / AC7: pure Ibis builders in queries.py
# --------------------------------------------------------------------------------------------------------------------
def test_ac7_query_builders_live_in_the_queries_module():
    for name in ("unit_id", "node_units", "unit_counts"):
        fn = getattr(queries, name, None)
        assert callable(fn), name
        assert inspect.getmodule(fn) is queries


def test_ac7_node_units_joins_the_ontology_as_a_memtable():
    # An unbound table cannot be executed, so building on it also shows that node_units is a pure builder.
    unbound = ibis.table(
        {"annotation_id": "string", "document_id": "string", "sentence_id": "string", "mapping": "string"},
        name="annotations",
    )
    expr = queries.node_units(unbound, _nodes(), "mention", None)
    memtables = list(expr.op().find(ops.InMemoryTable))
    assert len(memtables) == 1
    assert set(memtables[0].schema.names) == {"node_mapping", "item", "label"}


def test_ac5_unit_id_rejects_an_unknown_unit():
    table = _annotations_table([("d1", "s0", "m")])
    with pytest.raises(ValueError):
        queries.unit_id(table, "bogus")


@pytest.mark.parametrize(
    ("unit", "distinct"),
    [("mention", 4), ("sentence", 3), ("document", 2)],
)
def test_ac5_unit_id_identifies_mentions_sentences_and_documents(unit: str, distinct: int):
    # a0, a1 in d1/s0; a2 in d2/s0 (same sentence_id, other document); a3 in d2/s1.
    table = _annotations_table([("d1", "s0", "m"), ("d1", "s0", "m"), ("d2", "s0", "m"), ("d2", "s1", "m")])
    expr = table.select(u=queries.unit_id(table, unit)).distinct()
    assert len(_execute(expr)) == distinct


def test_ac5_unit_id_for_mentions_is_the_annotation_id():
    table = _annotations_table([("d1", "s0", "m"), ("d2", "s1", "m")])
    rows = _execute(table.select(u=queries.unit_id(table, "mention")))
    assert sorted(row["u"] for row in rows) == ["a0", "a1"]


def test_ac5_unit_id_for_documents_is_the_document_id():
    table = _annotations_table([("d1", "s0", "m"), ("d2", "s1", "m")])
    rows = _execute(table.select(u=queries.unit_id(table, "document")))
    assert sorted(row["u"] for row in rows) == ["d1", "d2"]


def test_ac5_unit_id_for_sentences_never_merges_colon_ids():
    table = _annotations_table([("a:b", "c", "m"), ("a", "b:c", "m")])
    rows = _execute(table.select(u=queries.unit_id(table, "sentence")).distinct())
    assert len(rows) == 2


def test_ac7_node_units_is_a_lazy_ibis_table_with_item_label_and_unit_id():
    table = _annotations_table(ROWS)
    units = queries.node_units(table, _nodes(), "mention", None)
    assert isinstance(units, ir.Table)
    assert set(units.columns) == {"item", "label", "unit_id"}


def test_ac3_node_units_counts_each_mapping_toward_its_node_and_every_ancestor():
    table = _annotations_table([("d1", "s0", "entity:politician")])
    rows = _execute(queries.node_units(table, _nodes(), "mention", None))
    assert sorted((row["item"], row["label"], row["unit_id"]) for row in rows) == [
        (ALL, "ALL", "a0"),
        (ENTITY, "Entity", "a0"),
        (PERSON, "Person", "a0"),
        (POLITICIAN, "Politician", "a0"),
    ]


def test_ac3_node_units_drops_unmapped_and_null_mappings():
    table = _annotations_table([("d1", "s0", "entity:loc"), ("d1", "s1", None)])
    assert _execute(queries.node_units(table, _nodes(), "mention", None)) == []


def test_ac3_node_units_is_label_boundary_aware():
    table = _annotations_table([("d1", "s0", "entity:group")])
    items = {row["item"] for row in _execute(queries.node_units(table, _nodes(), "mention", None))}
    assert items == {ALL, ENTITY, GROUP}


def test_ac4_node_units_restricted_to_paths():
    table = _annotations_table(ROWS)
    rows = _execute(queries.node_units(table, _nodes(), "mention", [PERSON, PLACE]))
    assert {row["item"] for row in rows} == {PERSON}
    assert sorted(row["unit_id"] for row in rows) == ["a0", "a1", "a10", "a2", "a3"]


def test_ac5_node_units_has_one_row_per_item_and_counted_unit():
    # Person and Politician in one sentence: one row for (Person, that sentence) at the sentence unit.
    table = _annotations_table([("d1", "s0", "entity:person"), ("d1", "s0", "entity:politician")])
    rows = _execute(queries.node_units(table, _nodes(), "sentence", [PERSON]))
    assert len(rows) == 1
    mention_rows = _execute(queries.node_units(table, _nodes(), "mention", [PERSON]))
    assert len(mention_rows) == 2


def test_ac5_duplicate_ontology_rows_do_not_inflate_units():
    table = _annotations_table([("d1", "s0", "entity:person")])
    duplicated = _nodes([*ONTOLOGY, (3, PERSON, "Person", "entity:person")])
    rows = _execute(queries.unit_counts(queries.node_units(table, duplicated, "mention", None)))
    assert {row["item"]: row["count"] for row in rows}[PERSON] == 1


@pytest.mark.parametrize("unit", ["mention", "sentence", "document"])
def test_ac5_ac6_unit_counts_counts_and_sorts(unit: str):
    table = _annotations_table(ROWS)
    rows = _execute(queries.unit_counts(queries.node_units(table, _nodes(), unit, None)))
    assert [{"item": r["item"], "label": r["label"], "count": int(r["count"])} for r in rows] == ITEMS_BY_UNIT[unit]


def test_ac4_unit_counts_with_items_adds_missing_items_at_zero():
    # Every unit item is kept; a named item with no units (PLACE) is added with a count of 0.
    table = _annotations_table(ROWS)
    items = [(PERSON, "Person"), (PLACE, "Place"), (EVENT, "Event")]
    units = queries.node_units(table, _nodes(), "mention", [path for path, _ in items])
    rows = _execute(queries.unit_counts(units, items))
    assert [(r["item"], r["label"], int(r["count"])) for r in rows] == [
        (PERSON, "Person", 5),
        (EVENT, "Event", 1),
        (PLACE, "Place", 0),
    ]


def test_ac6_unit_counts_ties_sort_by_item():
    units = ibis.memtable(
        {"item": ["b", "a", "c", "c"], "label": ["B", "A", "C", "C"], "unit_id": ["u1", "u2", "u3", "u4"]},
        schema={"item": "string", "label": "string", "unit_id": "string"},
    )
    rows = _execute(queries.unit_counts(units))
    assert [(r["item"], int(r["count"])) for r in rows] == [("c", 2), ("a", 1), ("b", 1)]
