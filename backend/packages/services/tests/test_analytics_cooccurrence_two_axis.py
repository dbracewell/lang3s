"""Story 075-analytics-cooccurrence-two-axis: page a co-occurrence matrix along both axes.

Interface under test (agreed design), under ``lang3s.services.domain``:

- ``analytics.schemas.CooccurrenceQuery`` (``extra="forbid"``): ``row_category``, ``row_key``, ``row_nodes``,
  ``col_category``, ``col_key``, ``col_nodes`` (typed as ``CategorySpec``'s ``category``, ``key`` and ``nodes``), a
  required ``unit``, ``row_cursor`` / ``col_cursor`` (1 to 1_000_000, default 1), ``row_limit`` / ``col_limit`` (5 to
  100, default 25) and ``min_count`` (1 to ``INT64_MAX``, default 1). Both axes are validated as ``CategorySpec`` and
  ``unit`` must be in ``CATEGORY_UNITS`` of both categories. ``row_spec`` and ``col_spec`` return ``CategorySpec``.
- ``analytics.schemas.CooccurrenceCell(row, column, count)`` and ``CooccurrenceResponse(rows: CountsResponse,
  columns: CountsResponse, cells: list[CooccurrenceCell])``.
- ``analytics.queries.cooccurrence_cells(row_units, col_units, row_items, col_items, min_count) -> ir.Table``: pure
  Ibis, columns ``row``, ``column``, ``count``; sorted by position in ``row_items`` then in ``col_items``.
- ``AnalyticsRepository.cooccurrence(query, ontology) -> CooccurrenceResponse`` in one ``DuckDBRunner.run`` call.
- ``GET /analytics/cooccurrence`` (``analyticsCooccurrence``) reads ``ontology.nodes_with_mappings()`` once, before the
  query; unknown ``row_nodes`` or ``col_nodes`` give a 404 ``ErrorDetail``.

Fixture ontology and annotations are the ones of story 074 (``test_analytics_counts_by_category.py``)::

    1 ALL                           -> (none)          a0  d1 s0 entity:person       a6  d2 s1 event:attack
    2 ALL.Entity                    -> (none)          a1  d1 s0 entity:politician   a7  d3 s0 entity:group
    3 ALL.Entity.Person             -> entity:person   a2  d1 s1 entity:politician   a8  d3 s0 entity:loc
    4 ALL.Entity.Person.Politician  -> entity:politician a3 d2 s0 entity:person      a9  d3 s1 None
    5 ALL.Entity.PersonGroup        -> entity:group    a4  d2 s0 entity:org          a10 d1 s2 entity:person
    6 ALL.Entity.Organization       -> entity:org, entity:company                    a5  d2 s1 entity:company
    7 ALL.Event / 8 ALL.Event.Attack -> event:attack / 9 ALL.Place

Selected cells (mention / sentence / document)::

    Person x Organization   0 / 1 / 1      Person x Attack        0 / 0 / 1
    Entity x Person         5 / 4 / 2      Person x Politician    2 / 2 / 1

Expected cells are also computed by a brute-force oracle over the fixture rows. Parquet files live in ``tmp_path``;
the ontology repository is a fake. No models, GPU, network or database are used.
"""

from collections.abc import Sequence
from pathlib import Path
from typing import Any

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
from lang3s.services.common.exceptions import CodedException
from lang3s.services.common.security import AuthedUser, require_auth
from lang3s.services.domain.analytics import queries, schemas
from lang3s.services.domain.analytics.repository import AnalyticsRepository, get_analytics_repository
from lang3s.services.domain.analytics.router import analytics_router
from lang3s.services.domain.analytics.runner import DuckDBRunner
from lang3s.services.domain.analytics.snapshots import ANNOTATION_SCHEMA
from lang3s.services.domain.metadata.router import get_metadata_repository
from lang3s.services.domain.ontology import schemas as ontology_schemas
from lang3s.services.domain.ontology.router import get_ontology_repository

USER = AuthedUser(user_id="user-1", role="user", permissions={})
URL = "/analytics/cooccurrence"
COUNTS_URL = "/analytics/counts"
INT64_MAX = 2**63 - 1

ALL = "ALL"
ENTITY = "ALL.Entity"
PERSON = "ALL.Entity.Person"
POLITICIAN = "ALL.Entity.Person.Politician"
GROUP = "ALL.Entity.PersonGroup"
ORG = "ALL.Entity.Organization"
EVENT = "ALL.Event"
ATTACK = "ALL.Event.Attack"
PLACE = "ALL.Place"

UNITS = ["mention", "sentence", "document"]

OntologyRow = tuple[int, str, str, str | None]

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

# Every node with a count above zero, in the /analytics/counts order for each unit.
AXIS_ORDER = {
    "mention": [ALL, ENTITY, PERSON, ORG, POLITICIAN, GROUP, EVENT, ATTACK],
    "sentence": [ALL, ENTITY, PERSON, ORG, POLITICIAN, GROUP, EVENT, ATTACK],
    "document": [ALL, ENTITY, PERSON, ORG, POLITICIAN, GROUP, EVENT, ATTACK],
}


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
    """Stands in for ``OntologyRepository``: the route reads the ontology rows from it."""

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
    """Records the calls the route makes to ``cooccurrence``."""

    def __init__(self, root: Path, events: list[str]) -> None:
        super().__init__(root)
        self.events = events
        self.received: list[list[Any]] = []

    async def cooccurrence(self, query: Any, ontology: Sequence[Any]) -> Any:  # type: ignore[override]
        self.events.append("cooccurrence")
        self.received.append(list(ontology))
        return await super().cooccurrence(query, ontology)  # type: ignore[misc]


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


def _params(unit: str, *extra: tuple[str, str]) -> list[tuple[str, str]]:
    return [("row_category", "node"), ("col_category", "node"), ("unit", unit), *extra]


def _many(name: str, values: Sequence[str]) -> list[tuple[str, str]]:
    return [(name, value) for value in values]


def _get(root: Path, params: Params, ontology: FakeOntologyRepository | None = None) -> Any:
    return _client(root, ontology).get(URL, params=list(params))


def _ok(root: Path, params: Params, ontology: FakeOntologyRepository | None = None) -> dict[str, Any]:
    response = _get(root, params, ontology)
    assert response.status_code == 200, response.text
    return response.json()


def _assert_validation_error(response: Any) -> None:
    assert response.status_code == 422, response.text
    body = response.json()
    assert body["code"] == 422
    assert body["reason"] == "validation_error"
    assert isinstance(body["detail"], str)
    assert "cells" not in body


def _assert_not_found(response: Any) -> None:
    assert response.status_code == 404, response.text
    body = response.json()
    assert body["code"] == 404
    assert isinstance(body["detail"], str)
    assert "cells" not in body


def _messages(error: ValidationError) -> str:
    return " | ".join(e["msg"] for e in error.errors())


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


def _cells(body: dict[str, Any]) -> dict[tuple[str, str], int]:
    return {(cell["row"], cell["column"]): cell["count"] for cell in body["cells"]}


def _axis_items(axis: dict[str, Any]) -> list[str]:
    return [item["item"] for item in axis["items"]]


# --------------------------------------------------------------------------------------------------------------------
# Brute-force oracle over the fixture rows
# --------------------------------------------------------------------------------------------------------------------
def _unit_nodes(rows: Sequence[FixtureRow], unit: str) -> dict[Any, set[str]]:
    """Map each counted unit to the set of nodes (with ancestors) that its annotations count toward."""
    paths = {path for _, path, _, _ in ONTOLOGY}
    mapped: dict[str, set[str]] = {}
    for _, path, _, mapping in ONTOLOGY:
        if mapping is None:
            continue
        labels = path.split(".")
        ancestors = {".".join(labels[:depth]) for depth in range(1, len(labels) + 1)} & paths
        mapped.setdefault(mapping, set()).update(ancestors)
    result: dict[Any, set[str]] = {}
    for i, (document_id, sentence_id, mapping) in enumerate(rows):
        if mapping is None or mapping not in mapped:
            continue
        key = {"mention": f"a{i}", "sentence": (document_id, sentence_id), "document": document_id}[unit]
        result.setdefault(key, set()).update(mapped[mapping])
    return result


def _expected_cells(
    rows: Sequence[FixtureRow],
    unit: str,
    row_items: Sequence[str],
    col_items: Sequence[str],
    min_count: int = 1,
) -> list[dict[str, Any]]:
    units = _unit_nodes(rows, unit)
    cells = []
    for r in row_items:
        for c in col_items:
            count = sum(1 for nodes in units.values() if r in nodes and c in nodes)
            if count >= min_count:
                cells.append({"row": r, "column": c, "count": count})
    return cells


def test_oracle_matches_the_documented_cells():
    expected = {
        (PERSON, ORG): (0, 1, 1),
        (PERSON, ATTACK): (0, 0, 1),
        (ENTITY, PERSON): (5, 4, 2),
        (PERSON, POLITICIAN): (2, 2, 1),
    }
    for (r, c), counts in expected.items():
        got = tuple(sum(1 for nodes in _unit_nodes(ROWS, unit).values() if r in nodes and c in nodes) for unit in UNITS)
        assert got == counts, (r, c)


# --------------------------------------------------------------------------------------------------------------------
# AC1 / AC2: schema
# --------------------------------------------------------------------------------------------------------------------
def test_ac1_cooccurrence_query_defaults():
    query = schemas.CooccurrenceQuery(row_category="node", col_category="node", unit="mention")
    assert (query.row_cursor, query.row_limit, query.col_cursor, query.col_limit) == (1, 25, 1, 25)
    assert query.min_count == 1
    assert query.row_key is None and query.row_nodes is None
    assert query.col_key is None and query.col_nodes is None


def test_ac1_cooccurrence_query_exposes_each_axis_as_a_category_spec():
    query = schemas.CooccurrenceQuery(
        row_category="node", row_nodes=[PERSON, ORG], col_category="node", col_nodes=[ATTACK], unit="sentence"
    )
    assert isinstance(query.row_spec, schemas.CategorySpec)
    assert isinstance(query.col_spec, schemas.CategorySpec)
    assert (query.row_spec.category, query.row_spec.key, query.row_spec.nodes) == ("node", None, [PERSON, ORG])
    assert (query.col_spec.category, query.col_spec.key, query.col_spec.nodes) == ("node", None, [ATTACK])


def test_ac1_cooccurrence_query_requires_unit_and_forbids_extra_fields():
    with pytest.raises(ValidationError):
        schemas.CooccurrenceQuery(row_category="node", col_category="node")
    with pytest.raises(ValidationError):
        schemas.CooccurrenceQuery(row_category="node", col_category="node", unit="mention", cursor=2)


@pytest.mark.parametrize("axis", ["row", "col"])
def test_ac1_cooccurrence_query_validates_each_axis_as_a_category_spec(axis: str):
    other = "col" if axis == "row" else "row"
    base = {f"{other}_category": "node", "unit": "mention"}
    with pytest.raises(ValidationError):
        schemas.CooccurrenceQuery(**base, **{f"{axis}_category": "node", f"{axis}_key": "lang"})
    with pytest.raises(ValidationError):
        schemas.CooccurrenceQuery(**base, **{f"{axis}_category": "topic", f"{axis}_key": "lang"})
    with pytest.raises(ValidationError):
        schemas.CooccurrenceQuery(
            **base, **{f"{axis}_category": "annotation_metadata", f"{axis}_key": "lang", f"{axis}_nodes": [PERSON]}
        )
    with pytest.raises(ValidationError):
        schemas.CooccurrenceQuery(**base, **{f"{axis}_category": "node", f"{axis}_nodes": ["bad path"]})
    with pytest.raises(ValidationError):
        schemas.CooccurrenceQuery(
            **base, **{f"{axis}_category": "node", f"{axis}_nodes": [f"ALL.N{i}" for i in range(51)]}
        )


@pytest.fixture
def all_categories_implemented(monkeypatch: pytest.MonkeyPatch) -> None:
    """Pretend every category is implemented, so the unit rule is not hidden by the implemented check."""
    monkeypatch.setattr(schemas, "IMPLEMENTED_CATEGORIES", frozenset(schemas.CATEGORY_UNITS))


@pytest.mark.usefixtures("all_categories_implemented")
@pytest.mark.parametrize(
    ("row", "col", "unit"),
    [
        pytest.param(("node", None), ("topic", None), "mention", id="col-topic-mention"),
        pytest.param(("topic", None), ("node", None), "mention", id="row-topic-mention"),
        pytest.param(("node", None), ("document_metadata", "lang"), "sentence", id="col-docmeta-sentence"),
        pytest.param(("document_metadata", "lang"), ("node", None), "sentence", id="row-docmeta-sentence"),
        pytest.param(("sentence_metadata", "lang"), ("annotation_metadata", "x"), "mention", id="row-sentmeta"),
    ],
)
def test_ac2_unit_must_be_allowed_for_both_axes(row: tuple[str, str | None], col: tuple[str, str | None], unit: str):
    with pytest.raises(ValidationError) as excinfo:
        schemas.CooccurrenceQuery(row_category=row[0], row_key=row[1], col_category=col[0], col_key=col[1], unit=unit)
    message = _messages(excinfo.value)
    assert "unit" in message
    assert "not supported yet" not in message


@pytest.mark.usefixtures("all_categories_implemented")
@pytest.mark.parametrize(
    ("row", "col", "unit"),
    [
        (("node", None), ("topic", None), "sentence"),
        (("topic", None), ("document_metadata", "lang"), "document"),
        (("annotation_metadata", "x"), ("node", None), "mention"),
    ],
)
def test_ac2_unit_allowed_for_both_axes_is_accepted(
    row: tuple[str, str | None], col: tuple[str, str | None], unit: str
):
    query = schemas.CooccurrenceQuery(
        row_category=row[0], row_key=row[1], col_category=col[0], col_key=col[1], unit=unit
    )
    assert query.unit == unit


@pytest.mark.usefixtures("all_categories_implemented")
def test_ac2_route_rejects_a_unit_not_allowed_for_one_axis(root: Path):
    params = [("row_category", "node"), ("col_category", "topic"), ("unit", "mention")]
    ontology = FakeOntologyRepository()
    _assert_validation_error(_get(root, params, ontology))
    assert ontology.calls == 0


@pytest.mark.usefixtures("all_categories_implemented")
@pytest.mark.parametrize("axis", ["row", "col"])
@pytest.mark.parametrize("key", [pytest.param("", id="empty"), pytest.param("k" * 256, id="256-chars")])
def test_ac1_key_length_is_bounded_on_each_axis(axis: str, key: str):
    other = "col" if axis == "row" else "row"
    with pytest.raises(ValidationError) as excinfo:
        schemas.CooccurrenceQuery(
            **{f"{axis}_category": "annotation_metadata", f"{axis}_key": key, f"{other}_category": "node"},
            unit="mention",
        )
    errors = excinfo.value.errors()
    assert [e["loc"] for e in errors] == [(f"{axis}_key",)]
    assert errors[0]["type"] == ("string_too_short" if key == "" else "string_too_long")


@pytest.mark.usefixtures("all_categories_implemented")
@pytest.mark.parametrize("axis", ["row", "col"])
@pytest.mark.parametrize("key", [pytest.param("k", id="1-char"), pytest.param("k" * 255, id="255-chars")])
def test_ac1_key_length_at_the_bounds_is_accepted(axis: str, key: str):
    other = "col" if axis == "row" else "row"
    query = schemas.CooccurrenceQuery(
        **{f"{axis}_category": "annotation_metadata", f"{axis}_key": key, f"{other}_category": "node"},
        unit="mention",
    )
    assert getattr(query, f"{axis}_key") == key


@pytest.mark.usefixtures("all_categories_implemented")
@pytest.mark.parametrize("axis", ["row", "col"])
@pytest.mark.parametrize(
    ("key", "message"),
    [
        pytest.param("", "at least 1 character", id="empty"),
        pytest.param("k" * 256, "at most 255 characters", id="256-chars"),
    ],
)
def test_ac1_route_rejects_a_key_of_bad_length_on_each_axis(root: Path, axis: str, key: str, message: str):
    other = "col" if axis == "row" else "row"
    params = [
        (f"{axis}_category", "annotation_metadata"),
        (f"{axis}_key", key),
        (f"{other}_category", "node"),
        ("unit", "mention"),
    ]
    ontology = FakeOntologyRepository()
    response = _get(root, params, ontology)
    _assert_validation_error(response)
    detail = response.json()["detail"]
    assert f"{axis}_key" in detail
    assert message in detail
    assert ontology.calls == 0


@pytest.mark.parametrize("axis", ["row", "col"])
def test_ac1_axis_error_has_a_single_value_error_prefix(axis: str):
    other = "col" if axis == "row" else "row"
    with pytest.raises(ValidationError) as excinfo:
        schemas.CooccurrenceQuery(
            **{f"{axis}_category": "node", f"{axis}_key": "x", f"{other}_category": "node"}, unit="mention"
        )
    message = _messages(excinfo.value)
    assert f"{axis} axis: key is not allowed with category node" in message
    assert message.count("Value error,") == 1, message


@pytest.mark.parametrize("axis", ["row", "col"])
def test_ac1_route_axis_error_has_a_single_value_error_prefix(root: Path, axis: str):
    other = "col" if axis == "row" else "row"
    params = [(f"{axis}_category", "node"), (f"{axis}_key", "x"), (f"{other}_category", "node"), ("unit", "mention")]
    response = _get(root, params)
    _assert_validation_error(response)
    detail = response.json()["detail"]
    assert f"{axis} axis: key is not allowed with category node" in detail
    assert detail.count("Value error,") == 1, detail


@pytest.mark.parametrize("min_count", [1, INT64_MAX])
def test_ac1_min_count_bounds_accepted(min_count: int):
    query = schemas.CooccurrenceQuery(row_category="node", col_category="node", unit="mention", min_count=min_count)
    assert query.min_count == min_count


@pytest.mark.parametrize("min_count", [0, -1, INT64_MAX + 1])
def test_ac1_min_count_bounds_rejected(min_count: int):
    with pytest.raises(ValidationError):
        schemas.CooccurrenceQuery(row_category="node", col_category="node", unit="mention", min_count=min_count)


def test_ac5_cell_and_response_shape():
    assert list(schemas.CooccurrenceCell.model_fields) == ["row", "column", "count"]
    assert list(schemas.CooccurrenceResponse.model_fields) == ["rows", "columns", "cells"]
    empty = schemas.CountsResponse(items=[], total=0)
    response = schemas.CooccurrenceResponse(
        rows=empty, columns=empty, cells=[schemas.CooccurrenceCell(row=PERSON, column=ORG, count=1)]
    )
    dumped = response.model_dump()
    assert dumped["cells"] == [{"row": PERSON, "column": ORG, "count": 1}]
    assert dumped["rows"] == empty.model_dump()


# --------------------------------------------------------------------------------------------------------------------
# AC1 / AC2: 422 with an ErrorDetail from the route
# --------------------------------------------------------------------------------------------------------------------
def _axis_cases(axis: str) -> list[Any]:
    other = "col" if axis == "row" else "row"
    base = [(f"{other}_category", "node"), ("unit", "mention")]
    node = [*base, (f"{axis}_category", "node")]
    return [
        pytest.param(base, id=f"{axis}-missing-category"),
        pytest.param([*base, (f"{axis}_category", "value")], id=f"{axis}-unknown-category"),
        pytest.param([*base, (f"{axis}_category", "NODE")], id=f"{axis}-category-case"),
        pytest.param([*base, (f"{axis}_category", "topic"), (f"{axis}_key", "lang")], id=f"{axis}-unimplemented"),
        pytest.param(
            [*base, (f"{axis}_category", "annotation_metadata"), (f"{axis}_key", "lang"), (f"{axis}_nodes", PERSON)],
            id=f"{axis}-nodes-with-other-category",
        ),
        pytest.param([*node, (f"{axis}_key", "lang")], id=f"{axis}-key-with-node"),
        pytest.param([*node, (f"{axis}_nodes", "ALL..Entity")], id=f"{axis}-nodes-empty-label"),
        pytest.param([*node, (f"{axis}_nodes", "ALL.Entity;DROP")], id=f"{axis}-nodes-bad-char"),
        pytest.param([*node, (f"{axis}_nodes", "")], id=f"{axis}-nodes-empty"),
        pytest.param([*node, (f"{axis}_nodes", "A" * 256)], id=f"{axis}-nodes-too-long"),
        pytest.param([*node, *_many(f"{axis}_nodes", [f"ALL.N{i}" for i in range(51)])], id=f"{axis}-51-nodes"),
        pytest.param([*node, (f"{axis}_cursor", "0")], id=f"{axis}-cursor-zero"),
        pytest.param([*node, (f"{axis}_cursor", "1000001")], id=f"{axis}-cursor-above-max"),
        pytest.param([*node, (f"{axis}_cursor", "x")], id=f"{axis}-cursor-not-int"),
        pytest.param([*node, (f"{axis}_limit", "4")], id=f"{axis}-limit-below-min"),
        pytest.param([*node, (f"{axis}_limit", "101")], id=f"{axis}-limit-above-max"),
    ]


@pytest.mark.parametrize(
    "params",
    [
        *_axis_cases("row"),
        *_axis_cases("col"),
        pytest.param([("row_category", "node"), ("col_category", "node")], id="missing-unit"),
        pytest.param(_params("word"), id="unknown-unit"),
        pytest.param(_params("mention", ("limit", "5")), id="unknown-param-limit"),
        pytest.param(_params("mention", ("cursor", "2")), id="unknown-param-cursor"),
        pytest.param(_params("mention", ("category", "node")), id="unknown-param-category"),
        pytest.param(_params("mention", ("nodes", PERSON)), id="unknown-param-nodes"),
        pytest.param(_params("mention", ("by", "type")), id="unknown-param-by"),
        pytest.param(_params("mention", ("min_count", "0")), id="min-count-zero"),
        pytest.param(_params("mention", ("min_count", str(INT64_MAX + 1))), id="min-count-above-int64"),
        pytest.param(_params("mention", ("min_count", "x")), id="min-count-not-int"),
    ],
)
def test_ac1_invalid_requests_return_422_error_detail(root: Path, params: list[tuple[str, str]]):
    ontology = FakeOntologyRepository()
    _assert_validation_error(_get(root, params, ontology))
    assert ontology.calls == 0


@pytest.mark.parametrize(
    "params",
    [
        pytest.param(_params("mention", ("min_count", str(INT64_MAX))), id="min-count-int64-max"),
        pytest.param(_params("mention", ("row_cursor", "1000000"), ("col_cursor", "1000000")), id="cursors-at-max"),
        pytest.param(_params("mention", ("row_limit", "5"), ("col_limit", "100")), id="limits-at-bounds"),
        pytest.param(_params("mention", ("row_limit", "100"), ("col_limit", "5")), id="limits-at-bounds-swapped"),
    ],
)
def test_ac1_values_at_the_bounds_are_accepted(root: Path, params: list[tuple[str, str]]):
    _ok(root, params)


@pytest.mark.parametrize("axis", ["row", "col"])
def test_ac1_exactly_50_nodes_on_an_axis_passes_validation(root: Path, axis: str):
    # Valid but unknown paths: validation passes, so the answer is the 404 of the ontology lookup.
    params = _params("mention", *_many(f"{axis}_nodes", [f"ALL.N{i}" for i in range(50)]))
    ontology = FakeOntologyRepository()
    _assert_not_found(_get(root, params, ontology))
    assert ontology.calls == 1


# --------------------------------------------------------------------------------------------------------------------
# AC1: 404 for unknown nodes on either axis
# --------------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize(
    "extra",
    [
        pytest.param([("row_nodes", "ALL.Nope")], id="row-unknown"),
        pytest.param([("col_nodes", "ALL.Nope")], id="col-unknown"),
        pytest.param([("row_nodes", PERSON), ("row_nodes", "ALL.Nope")], id="row-one-unknown"),
        pytest.param([("row_nodes", PERSON), ("col_nodes", "ALL.Entity.Pers")], id="col-partial-label"),
        pytest.param([("col_nodes", "all.entity.person")], id="col-wrong-case"),
    ],
)
def test_ac1_unknown_node_returns_404_and_skips_the_query(root: Path, extra: list[tuple[str, str]]):
    events: list[str] = []
    ontology = FakeOntologyRepository(events=events)
    analytics = SpyAnalyticsRepository(root, events)
    response = _client(root, ontology, analytics).get(URL, params=_params("mention", *extra))
    _assert_not_found(response)
    assert events == ["nodes_with_mappings"]


def test_ac7_no_parquet_files_with_an_unknown_node_returns_404(tmp_path: Path):
    _assert_not_found(_get(tmp_path, _params("mention", ("col_nodes", "ALL.Nope"))))


# --------------------------------------------------------------------------------------------------------------------
# AC2 / AC3: counting per unit
# --------------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("unit", UNITS)
def test_ac3_cells_match_the_oracle_for_every_unit(root: Path, unit: str):
    body = _ok(root, _params(unit, ("row_limit", "100"), ("col_limit", "100")))
    rows = _axis_items(body["rows"])
    cols = _axis_items(body["columns"])
    assert rows == AXIS_ORDER[unit]
    assert cols == AXIS_ORDER[unit]
    assert body["cells"] == _expected_cells(ROWS, unit, rows, cols)


@pytest.mark.parametrize(
    ("unit", "expected"),
    [
        ("mention", {}),
        ("sentence", {(PERSON, ORG): 1}),
        ("document", {(PERSON, ORG): 1, (PERSON, ATTACK): 1}),
    ],
)
def test_ac2_ac3_counts_differ_by_unit(root: Path, unit: str, expected: dict[tuple[str, str], int]):
    params = _params(unit, ("row_nodes", PERSON), *_many("col_nodes", [ORG, ATTACK]))
    assert _cells(_ok(root, params)) == expected


def test_ac2_mention_pairs_only_items_of_the_same_annotation(tmp_path: Path):
    # Person and Organization annotations in one sentence: they co-occur by sentence, never by mention.
    root = _write(tmp_path, [("d1", "s0", "entity:person"), ("d1", "s0", "entity:org")])
    params = [("row_nodes", PERSON), ("col_nodes", ORG)]
    assert _ok(root, _params("mention", *params))["cells"] == []
    assert _ok(root, _params("sentence", *params))["cells"] == [{"row": PERSON, "column": ORG, "count": 1}]
    assert _ok(root, _params("document", *params))["cells"] == [{"row": PERSON, "column": ORG, "count": 1}]


def test_ac2_mention_pairs_a_node_with_its_ancestors_and_descendants(root: Path):
    params = _params(
        "mention", *_many("row_nodes", [ENTITY, PERSON, POLITICIAN]), *_many("col_nodes", [PERSON, ORG, ALL])
    )
    cells = _cells(_ok(root, params))
    # Entity x Person: every Person mention is also an Entity mention.
    assert cells[(ENTITY, PERSON)] == 5
    # Politician x Person: a1 and a2 are Politician mentions, so also Person mentions.
    assert cells[(POLITICIAN, PERSON)] == 2
    assert cells[(POLITICIAN, ALL)] == 2
    assert cells[(ENTITY, ORG)] == 2
    # Person and Organization are siblings: no annotation is both.
    assert (PERSON, ORG) not in cells
    assert (POLITICIAN, ORG) not in cells


@pytest.mark.parametrize(("unit", "count"), [("mention", 5), ("sentence", 4), ("document", 2)])
def test_ac6_node_paired_with_its_ancestor(root: Path, unit: str, count: int):
    # Story 085: both paths also bring in their descendants, so the Person x Entity cell is one of several.
    body = _ok(root, _params(unit, ("row_nodes", PERSON), ("col_nodes", ENTITY)))
    assert {"row": PERSON, "column": ENTITY, "count": count} in body["cells"]
    assert _cells(body)[(PERSON, ENTITY)] == count


def test_ac3_same_sentence_id_in_two_documents_is_two_sentences(tmp_path: Path):
    # s0 of d1 holds Person only, s0 of d2 holds Organization only, s1 of d2 holds Person.
    root = _write(tmp_path, [("d1", "s0", "entity:person"), ("d2", "s0", "entity:org"), ("d2", "s1", "entity:person")])
    params = [("row_nodes", PERSON), ("col_nodes", ORG)]
    assert _ok(root, _params("sentence", *params))["cells"] == []
    assert _ok(root, _params("document", *params))["cells"] == [{"row": PERSON, "column": ORG, "count": 1}]


def test_ac3_same_sentence_id_in_two_documents_counts_twice(tmp_path: Path):
    rows: list[FixtureRow] = [
        ("d1", "s0", "entity:person"),
        ("d1", "s0", "entity:org"),
        ("d2", "s0", "entity:person"),
        ("d2", "s0", "entity:org"),
    ]
    root = _write(tmp_path, rows)
    body = _ok(root, _params("sentence", ("row_nodes", PERSON), ("col_nodes", ORG)))
    assert body["cells"] == [{"row": PERSON, "column": ORG, "count": 2}]


def test_ac3_a_unit_counts_once_per_cell(tmp_path: Path):
    # Two annotations under Person (Person and Politician) and one Organization, all in one sentence.
    rows: list[FixtureRow] = [
        ("d1", "s0", "entity:person"),
        ("d1", "s0", "entity:politician"),
        ("d1", "s0", "entity:org"),
    ]
    root = _write(tmp_path, rows)
    # Story 085: the Person row also brings in Politician, its descendant with a count.
    params = [("row_nodes", PERSON), ("col_nodes", ORG)]
    expected = [{"row": PERSON, "column": ORG, "count": 1}, {"row": POLITICIAN, "column": ORG, "count": 1}]
    assert _ok(root, _params("sentence", *params))["cells"] == expected
    assert _ok(root, _params("document", *params))["cells"] == expected
    assert _ok(root, _params("mention", *params))["cells"] == []


def test_ac3_repeated_mentions_in_one_sentence_count_once(tmp_path: Path):
    root = _write(tmp_path, [("d1", "s0", "entity:person")] * 3 + [("d1", "s0", "entity:org")] * 2)
    body = _ok(root, _params("sentence", ("row_nodes", PERSON), ("col_nodes", ORG)))
    assert body["cells"] == [{"row": PERSON, "column": ORG, "count": 1}]


# --------------------------------------------------------------------------------------------------------------------
# AC4: each axis equals /analytics/counts, and the axes page independently
# --------------------------------------------------------------------------------------------------------------------
def _counts_params(unit: str, nodes: Sequence[str] | None, cursor: int, limit: int) -> list[tuple[str, str]]:
    return [
        ("category", "node"),
        ("unit", unit),
        ("cursor", str(cursor)),
        ("limit", str(limit)),
        *_many("nodes", nodes or []),
    ]


def _axis_params(axis: str, nodes: Sequence[str] | None, cursor: int, limit: int) -> list[tuple[str, str]]:
    return [(f"{axis}_cursor", str(cursor)), (f"{axis}_limit", str(limit)), *_many(f"{axis}_nodes", nodes or [])]


AXIS_SCENARIOS = [
    pytest.param("mention", None, 1, 5, None, 2, 5, id="mention-all-pages-1-2"),
    pytest.param("sentence", None, 2, 5, None, 1, 25, id="sentence-all-pages-2-1"),
    pytest.param("document", None, 1, 100, None, 1, 100, id="document-all"),
    pytest.param("mention", [PLACE, PERSON, EVENT], 1, 5, [ORG, ATTACK, PLACE], 1, 5, id="mention-nodes-zero"),
    pytest.param("document", None, 3, 5, None, 50, 5, id="document-cursor-past-end-clamped"),
    pytest.param(
        "sentence",
        [PERSON, PLACE, EVENT, ATTACK, GROUP, ORG],
        2,
        5,
        [PERSON, PERSON, ORG],
        1,
        5,
        id="sentence-nodes-page-2-repeated",
    ),
]


@pytest.mark.parametrize(
    ("unit", "row_nodes", "row_cursor", "row_limit", "col_nodes", "col_cursor", "col_limit"), AXIS_SCENARIOS
)
def test_ac4_each_axis_equals_the_counts_endpoint(
    root: Path,
    unit: str,
    row_nodes: list[str] | None,
    row_cursor: int,
    row_limit: int,
    col_nodes: list[str] | None,
    col_cursor: int,
    col_limit: int,
):
    client = _client(root)
    response = client.get(
        URL,
        params=_params(
            unit,
            *_axis_params("row", row_nodes, row_cursor, row_limit),
            *_axis_params("col", col_nodes, col_cursor, col_limit),
        ),
    )
    assert response.status_code == 200, response.text
    body = response.json()
    expected_rows = client.get(COUNTS_URL, params=_counts_params(unit, row_nodes, row_cursor, row_limit))
    expected_cols = client.get(COUNTS_URL, params=_counts_params(unit, col_nodes, col_cursor, col_limit))
    assert expected_rows.status_code == 200, expected_rows.text
    assert expected_cols.status_code == 200, expected_cols.text
    assert body["rows"] == expected_rows.json()
    assert body["columns"] == expected_cols.json()


@pytest.mark.parametrize("unit", UNITS)
@pytest.mark.parametrize(
    ("row_nodes", "row_cursor", "col_nodes"),
    [
        pytest.param([PERSON, PLACE, EVENT, ATTACK, GROUP, ORG], 2, [PERSON, PERSON, ORG], id="repeated-col-page-2"),
        pytest.param([PERSON, PERSON, ORG, ENTITY], 1, [PERSON, PERSON, ORG], id="repeated-both-axes"),
        pytest.param([ORG, ORG, ORG], 1, [ALL, ORG, ALL, PERSON], id="repeated-row-only"),
    ],
)
def test_ac3_ac5_repeated_nodes_give_no_duplicate_cells(
    root: Path, unit: str, row_nodes: list[str], row_cursor: int, col_nodes: list[str]
):
    params = _params(
        unit,
        ("row_cursor", str(row_cursor)),
        ("row_limit", "5"),
        ("col_limit", "5"),
        *_many("row_nodes", row_nodes),
        *_many("col_nodes", col_nodes),
    )
    body = _ok(root, params)
    rows = _axis_items(body["rows"])
    cols = _axis_items(body["columns"])
    assert len(rows) == len(set(rows))
    assert len(cols) == len(set(cols))
    pairs = [(cell["row"], cell["column"]) for cell in body["cells"]]
    assert len(pairs) == len(set(pairs)), pairs
    assert body["cells"] == _expected_cells(ROWS, unit, rows, cols)


def test_ac4_cursor_past_the_end_matches_counts_clamp(root: Path):
    body = _ok(root, _params("mention", ("row_limit", "5"), ("row_cursor", "50")))
    assert body["rows"]["items"] == []
    assert body["rows"]["total"] == 8
    assert body["rows"]["total_pages"] == 2
    assert body["rows"]["next_cursor"] is None
    assert body["rows"]["previous_cursor"] == 2
    # No row items on the page, so no cells.
    assert body["cells"] == []


@pytest.mark.parametrize("unit", UNITS)
def test_ac4_changing_col_cursor_never_changes_rows(root: Path, unit: str):
    pages = [
        _ok(root, _params(unit, ("row_limit", "5"), ("col_limit", "5"), ("col_cursor", str(cursor))))
        for cursor in (1, 2, 3)
    ]
    assert pages[0]["rows"] == pages[1]["rows"] == pages[2]["rows"]
    assert _axis_items(pages[0]["columns"]) != _axis_items(pages[1]["columns"])


@pytest.mark.parametrize("unit", UNITS)
def test_ac4_changing_row_cursor_never_changes_columns(root: Path, unit: str):
    pages = [
        _ok(root, _params(unit, ("row_limit", "5"), ("col_limit", "5"), ("row_cursor", str(cursor))))
        for cursor in (1, 2, 3)
    ]
    assert pages[0]["columns"] == pages[1]["columns"] == pages[2]["columns"]
    assert _axis_items(pages[0]["rows"]) != _axis_items(pages[1]["rows"])


def test_ac4_axis_counts_are_the_axis_unit_counts_not_the_cell_counts(root: Path):
    # Attack has 1 mention even though it never co-occurs by mention with Person. Story 085: the Person column also
    # brings in Politician, its descendant with a count.
    body = _ok(root, _params("mention", ("row_nodes", ATTACK), ("col_nodes", PERSON)))
    assert body["rows"]["items"] == [{"item": ATTACK, "label": "Attack", "count": 1}]
    assert body["columns"]["items"] == [
        {"item": PERSON, "label": "Person", "count": 5},
        {"item": POLITICIAN, "label": "Politician", "count": 2},
    ]
    assert body["cells"] == []


# --------------------------------------------------------------------------------------------------------------------
# AC5: response shape, page-only cells, min_count and sort order
# --------------------------------------------------------------------------------------------------------------------
def test_ac5_response_keys_and_cell_shape(root: Path):
    body = _ok(root, _params("sentence"))
    assert list(body) == ["rows", "columns", "cells"]
    for axis in ("rows", "columns"):
        assert set(body[axis]) == {"items", "total", "total_pages", "next_cursor", "previous_cursor"}
        for item in body[axis]["items"]:
            assert list(item) == ["item", "label", "count"]
    assert body["cells"]
    for cell in body["cells"]:
        assert list(cell) == ["row", "column", "count"]
        assert type(cell["count"]) is int
        assert cell["count"] >= 1


@pytest.mark.parametrize("unit", UNITS)
def test_ac5_cells_hold_only_pairs_on_the_current_pages(root: Path, unit: str):
    body = _ok(root, _params(unit, ("row_limit", "5"), ("row_cursor", "2"), ("col_limit", "5")))
    rows = _axis_items(body["rows"])
    cols = _axis_items(body["columns"])
    assert rows == AXIS_ORDER[unit][5:]
    assert cols == AXIS_ORDER[unit][:5]
    assert body["cells"] == _expected_cells(ROWS, unit, rows, cols)
    assert all(cell["row"] in rows and cell["column"] in cols for cell in body["cells"])


@pytest.mark.parametrize("min_count", [2, 3, 5, 6])
def test_ac5_min_count_filters_cells_but_not_the_axes(root: Path, min_count: int):
    base = _ok(root, _params("mention", ("row_limit", "100"), ("col_limit", "100")))
    body = _ok(root, _params("mention", ("row_limit", "100"), ("col_limit", "100"), ("min_count", str(min_count))))
    assert body["rows"] == base["rows"]
    assert body["columns"] == base["columns"]
    rows = _axis_items(body["rows"])
    cols = _axis_items(body["columns"])
    assert body["cells"] == _expected_cells(ROWS, "mention", rows, cols, min_count)
    assert all(cell["count"] >= min_count for cell in body["cells"])
    assert len(body["cells"]) < len(base["cells"])


def test_ac5_min_count_above_every_cell_gives_no_cells_but_full_axes(root: Path):
    body = _ok(root, _params("document", ("min_count", str(INT64_MAX))))
    assert body["cells"] == []
    assert body["rows"]["total"] == 8
    assert body["columns"]["total"] == 8


def test_ac5_cells_sort_by_axis_position_not_alphabetically(root: Path):
    # By mention, rows sort Person (5), Organization (2), Politician (2, Person's descendant), Attack (1) and columns
    # ALL (9), Entity (8), Person (5), Organization (2), ... (story 085: ALL brings in every node below it).
    # Alphabetically, Organization would come before Person on both axes.
    params = _params("mention", *_many("row_nodes", [ATTACK, ORG, PERSON]), *_many("col_nodes", [ORG, PERSON, ALL]))
    body = _ok(root, params)
    rows = _axis_items(body["rows"])
    cols = _axis_items(body["columns"])
    assert rows == [PERSON, ORG, POLITICIAN, ATTACK]
    assert cols == AXIS_ORDER["mention"]
    assert body["cells"] == _expected_cells(ROWS, "mention", rows, cols)
    assert body["cells"][:3] == [
        {"row": PERSON, "column": ALL, "count": 5},
        {"row": PERSON, "column": ENTITY, "count": 5},
        {"row": PERSON, "column": PERSON, "count": 5},
    ]
    assert body["cells"][-1] == {"row": ATTACK, "column": ATTACK, "count": 1}


# --------------------------------------------------------------------------------------------------------------------
# AC6: symmetry
# --------------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("unit", UNITS)
@pytest.mark.parametrize("nodes", [None, [PERSON, POLITICIAN, ORG, ATTACK, PLACE, ENTITY]])
def test_ac6_same_axes_give_symmetric_cells_with_the_axis_count_on_the_diagonal(
    root: Path, unit: str, nodes: list[str] | None
):
    extra = [("row_limit", "100"), ("col_limit", "100"), *_many("row_nodes", nodes or [])]
    extra += _many("col_nodes", nodes or [])
    body = _ok(root, _params(unit, *extra))
    assert body["rows"] == body["columns"]
    cells = _cells(body)
    assert cells
    for (r, c), count in cells.items():
        assert cells.get((c, r)) == count, (r, c)
    for item in body["rows"]["items"]:
        if item["count"] > 0:
            assert cells[(item["item"], item["item"])] == item["count"]
        else:
            assert (item["item"], item["item"]) not in cells


# --------------------------------------------------------------------------------------------------------------------
# AC7: the pure Ibis builder
# --------------------------------------------------------------------------------------------------------------------
def test_ac7_cooccurrence_cells_is_a_pure_builder_on_unbound_tables():
    unbound = ibis.table(
        {"annotation_id": "string", "document_id": "string", "sentence_id": "string", "mapping": "string"},
        name="annotations",
    )
    row_units = queries.node_units(unbound, _nodes(), "sentence", [PERSON])
    col_units = queries.node_units(unbound, _nodes(), "sentence", [ORG])
    expr = queries.cooccurrence_cells(row_units, col_units, [PERSON], [ORG], 1)
    assert isinstance(expr, ir.Table)
    assert list(expr.columns) == ["row", "column", "count"]


def _units(rows: Sequence[tuple[str, str]]) -> Any:
    return ibis.memtable(
        {"item": [i for i, _ in rows], "label": [i.upper() for i, _ in rows], "unit_id": [u for _, u in rows]},
        schema={"item": "string", "label": "string", "unit_id": "string"},
    )


def test_ac7_cooccurrence_cells_joins_on_the_unit_and_counts_each_unit_once():
    row_units = _units([("a", "u1"), ("a", "u1"), ("a", "u2"), ("b", "u2"), ("b", "u3")])
    col_units = _units([("x", "u1"), ("x", "u2"), ("x", "u2"), ("y", "u3"), ("y", "u9")])
    rows = _execute(queries.cooccurrence_cells(row_units, col_units, ["a", "b"], ["x", "y"], 1))
    assert [(r["row"], r["column"], int(r["count"])) for r in rows] == [("a", "x", 2), ("b", "x", 1), ("b", "y", 1)]


def test_ac7_cooccurrence_cells_keeps_only_the_listed_items_in_their_given_order():
    row_units = _units([("a", "u1"), ("b", "u1"), ("c", "u1"), ("c", "u2")])
    col_units = _units([("x", "u1"), ("y", "u1"), ("z", "u2")])
    rows = _execute(queries.cooccurrence_cells(row_units, col_units, ["c", "a"], ["y", "z"], 1))
    assert [(r["row"], r["column"], int(r["count"])) for r in rows] == [
        ("c", "y", 1),
        ("c", "z", 1),
        ("a", "y", 1),
    ]


def test_ac7_cooccurrence_cells_drops_cells_below_min_count():
    row_units = _units([("a", "u1"), ("a", "u2"), ("b", "u1")])
    col_units = _units([("x", "u1"), ("x", "u2")])
    rows = _execute(queries.cooccurrence_cells(row_units, col_units, ["a", "b"], ["x"], 2))
    assert [(r["row"], r["column"], int(r["count"])) for r in rows] == [("a", "x", 2)]


def test_ac7_cooccurrence_cells_with_no_items_is_empty():
    row_units = _units([("a", "u1")])
    col_units = _units([("x", "u1")])
    assert _execute(queries.cooccurrence_cells(row_units, col_units, [], ["x"], 1)) == []
    assert _execute(queries.cooccurrence_cells(row_units, col_units, ["a"], [], 1)) == []


@pytest.mark.parametrize("unit", UNITS)
def test_ac7_cooccurrence_cells_on_node_units_matches_the_oracle(unit: str):
    table = _annotations_table(ROWS)
    row_items = [PERSON, ENTITY, ATTACK]
    col_items = [ORG, POLITICIAN, ALL, EVENT]
    expr = queries.cooccurrence_cells(
        queries.node_units(table, _nodes(), unit, row_items),
        queries.node_units(table, _nodes(), unit, col_items),
        row_items,
        col_items,
        1,
    )
    rows = [{"row": r["row"], "column": r["column"], "count": int(r["count"])} for r in _execute(expr)]
    assert rows == _expected_cells(ROWS, unit, row_items, col_items)


# --------------------------------------------------------------------------------------------------------------------
# AC7: repository, runner, ontology read, empty case and 401
# --------------------------------------------------------------------------------------------------------------------
@pytest.mark.anyio
async def test_ac7_repository_cooccurrence_returns_a_cooccurrence_response(root: Path):
    query = schemas.CooccurrenceQuery(
        row_category="node", row_nodes=[PERSON], col_category="node", col_nodes=[ORG, ATTACK], unit="document"
    )
    response = await AnalyticsRepository(root).cooccurrence(query, _nodes())
    assert isinstance(response, schemas.CooccurrenceResponse)
    assert isinstance(response.rows, schemas.CountsResponse)
    assert isinstance(response.columns, schemas.CountsResponse)
    assert [cell.model_dump() for cell in response.cells] == [
        {"row": PERSON, "column": ORG, "count": 1},
        {"row": PERSON, "column": ATTACK, "count": 1},
    ]


def test_ac7_cooccurrence_makes_one_runner_call(root: Path, monkeypatch: pytest.MonkeyPatch):
    calls: list[Any] = []
    real_run = DuckDBRunner.run

    async def spy_run(self: DuckDBRunner, fn: Any) -> Any:
        calls.append(fn)
        return await real_run(self, fn)

    monkeypatch.setattr(DuckDBRunner, "run", spy_run)
    body = _ok(root, _params("sentence", ("row_limit", "5"), ("col_limit", "5"), ("col_cursor", "2")))
    assert body["cells"] == _expected_cells(ROWS, "sentence", AXIS_ORDER["sentence"][:5], AXIS_ORDER["sentence"][5:])
    assert len(calls) == 1


@pytest.mark.parametrize(
    "extra",
    [
        pytest.param([], id="no-nodes"),
        pytest.param([("row_nodes", PERSON), ("col_nodes", ORG)], id="both-node-lists"),
    ],
)
def test_ac7_route_reads_the_ontology_once_before_the_query(root: Path, extra: list[tuple[str, str]]):
    events: list[str] = []
    ontology = FakeOntologyRepository(events=events)
    analytics = SpyAnalyticsRepository(root, events)
    response = _client(root, ontology, analytics).get(URL, params=_params("mention", *extra))
    assert response.status_code == 200, response.text
    assert ontology.calls == 1
    assert events == ["nodes_with_mappings", "cooccurrence"]
    (received,) = analytics.received
    assert [tuple(row) for row in received] == ONTOLOGY


@pytest.mark.parametrize("unit", UNITS)
def test_ac7_no_parquet_files_give_empty_axes_and_cells(tmp_path: Path, unit: str):
    body = _ok(tmp_path, _params(unit, ("row_cursor", "2"), ("row_nodes", PERSON), ("col_nodes", PLACE)))
    empty = {"items": [], "total": 0, "total_pages": 0, "next_cursor": None, "previous_cursor": None}
    assert body == {"rows": empty, "columns": empty, "cells": []}


@pytest.mark.anyio
async def test_ac7_repository_without_parquet_returns_empty(tmp_path: Path):
    query = schemas.CooccurrenceQuery(row_category="node", col_category="node", unit="mention")
    response = await AnalyticsRepository(tmp_path).cooccurrence(query, _nodes())
    assert response.rows.items == [] and response.rows.total == 0
    assert response.columns.items == [] and response.columns.total == 0
    assert response.cells == []


def test_ac7_without_token_returns_401(root: Path):
    response = _client(root, authed=False).get(URL, params=_params("mention"))
    assert response.status_code == 401
    body = response.json()
    assert body["code"] == 401
    assert "cells" not in body


def test_ac7_with_invalid_token_returns_401(root: Path):
    response = _client(root, authed=False).get(
        URL, params=_params("mention"), headers={"Authorization": "Bearer not-a-jwt"}
    )
    assert response.status_code == 401
    assert response.json()["code"] == 401


def test_ac7_any_authenticated_user_without_permissions_may_call(root: Path):
    assert _get(root, _params("document")).status_code == 200


# --------------------------------------------------------------------------------------------------------------------
# AC1: OpenAPI
# --------------------------------------------------------------------------------------------------------------------
def _operation() -> dict[str, Any]:
    return main_app.openapi()["paths"][URL]["get"]


def test_ac1_openapi_operation_id():
    assert _operation()["operationId"] == "analyticsCooccurrence"


def test_ac1_openapi_parameters():
    parameters = {p["name"]: p for p in _operation()["parameters"]}
    assert set(parameters) == {
        "row_category",
        "row_key",
        "row_nodes",
        "col_category",
        "col_key",
        "col_nodes",
        "unit",
        "row_cursor",
        "row_limit",
        "col_cursor",
        "col_limit",
        "min_count",
        "row_show",
        "col_show",
    }
    for name in ("row_category", "col_category", "unit"):
        assert parameters[name]["required"] is True, name
    for name in set(parameters) - {"row_category", "col_category", "unit"}:
        assert not parameters[name].get("required", False), name


def test_ac1_openapi_documents_404_error_detail():
    responses = _operation()["responses"]
    assert "404" in responses
    ref = responses["404"]["content"]["application/json"]["schema"]["$ref"]
    assert ref.rsplit("/", 1)[-1] == "ErrorDetail"
