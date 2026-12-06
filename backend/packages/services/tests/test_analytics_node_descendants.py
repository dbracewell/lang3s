"""Story 085-analytics-node-paths-include-descendants: a chosen node path also returns every node below it.

Behaviour under test, through ``GET /analytics/counts`` (``nodes``) and ``GET /analytics/cooccurrence``
(``row_nodes`` and ``col_nodes``):

- A named path is always listed (count 0 when it has no counted unit), as before.
- Every ontology node whose path starts with a named path plus ``.`` (a whole-label descendant) is listed too, but
  only when its count is at least 1, unless it is named itself.
- Each node's count equals its count when no ``nodes`` are given (the same ancestor roll-up), and the sort order is
  unchanged (count descending, then item ascending).
- Overlapping paths list each node once, and ``total`` and paging count each node once.
- Unknown paths (including a partial label) give a 404 ``ErrorDetail``, and omitting ``nodes`` means every node.

Fixture ontology: the story 074 ontology (``test_analytics_counts_by_category.py``) plus two nodes without counted
units, ``ALL.Entity.Person.Politician.Senator`` (mapped, never annotated) and ``ALL.Place.City`` (unmapped)::

    1  ALL                                    -> (none)            9 / 6 / 3   (mention / sentence / document)
    2  ALL.Entity                             -> (none)            8 / 6 / 3
    3  ALL.Entity.Person                      -> entity:person     5 / 4 / 2
    4  ALL.Entity.Person.Politician           -> entity:politician 2 / 2 / 1
    10 ALL.Entity.Person.Politician.Senator   -> entity:senator    0
    5  ALL.Entity.PersonGroup                 -> entity:group      1 / 1 / 1
    6  ALL.Entity.Organization                -> entity:org, entity:company  2 / 2 / 1
    7  ALL.Event                              -> (none)            1 / 1 / 1
    8  ALL.Event.Attack                       -> event:attack      1 / 1 / 1
    9  ALL.Place                              -> (none)            0
    11 ALL.Place.City                         -> (none)            0

Parquet files live in ``tmp_path``; the ontology and metadata repositories are fakes. No models, GPU, network or
database are used.
"""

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
from lang3s.services.domain.analytics import queries
from lang3s.services.domain.analytics.repository import AnalyticsRepository, get_analytics_repository
from lang3s.services.domain.analytics.router import analytics_router
from lang3s.services.domain.analytics.snapshots import ANNOTATION_SCHEMA
from lang3s.services.domain.metadata.router import get_metadata_repository
from lang3s.services.domain.ontology import schemas as ontology_schemas
from lang3s.services.domain.ontology.router import get_ontology_repository

USER = AuthedUser(user_id="user-1", role="user", permissions={})
COUNTS_URL = "/analytics/counts"
COOC_URL = "/analytics/cooccurrence"

ALL = "ALL"
ENTITY = "ALL.Entity"
PERSON = "ALL.Entity.Person"
POLITICIAN = "ALL.Entity.Person.Politician"
SENATOR = "ALL.Entity.Person.Politician.Senator"
GROUP = "ALL.Entity.PersonGroup"
ORG = "ALL.Entity.Organization"
EVENT = "ALL.Event"
ATTACK = "ALL.Event.Attack"
PLACE = "ALL.Place"
CITY = "ALL.Place.City"

NAMES = {
    ALL: "ALL",
    ENTITY: "Entity",
    PERSON: "Person",
    POLITICIAN: "Politician",
    SENATOR: "Senator",
    GROUP: "PersonGroup",
    ORG: "Organization",
    EVENT: "Event",
    ATTACK: "Attack",
    PLACE: "Place",
    CITY: "City",
}

UNITS = ["mention", "sentence", "document"]

OntologyRow = tuple[int, str, str, str | None]

ONTOLOGY: list[OntologyRow] = [
    (1, ALL, "ALL", None),
    (2, ENTITY, "Entity", None),
    (3, PERSON, "Person", "entity:person"),
    (4, POLITICIAN, "Politician", "entity:politician"),
    (10, SENATOR, "Senator", "entity:senator"),
    (5, GROUP, "PersonGroup", "entity:group"),
    (6, ORG, "Organization", "entity:org"),
    (6, ORG, "Organization", "entity:company"),
    (7, EVENT, "Event", None),
    (8, ATTACK, "Attack", "event:attack"),
    (9, PLACE, "Place", None),
    (11, CITY, "City", None),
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

# Today's count of every node, by unit (mention, sentence, document).
COUNTS: dict[str, tuple[int, int, int]] = {
    ALL: (9, 6, 3),
    ENTITY: (8, 6, 3),
    PERSON: (5, 4, 2),
    POLITICIAN: (2, 2, 1),
    SENATOR: (0, 0, 0),
    GROUP: (1, 1, 1),
    ORG: (2, 2, 1),
    EVENT: (1, 1, 1),
    ATTACK: (1, 1, 1),
    PLACE: (0, 0, 0),
    CITY: (0, 0, 0),
}


# --------------------------------------------------------------------------------------------------------------------
# Fixture helpers
# --------------------------------------------------------------------------------------------------------------------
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
    """Stands in for ``OntologyRepository``: the routes read the ontology rows from it."""

    def __init__(self, rows: Sequence[OntologyRow] = ONTOLOGY) -> None:
        self.rows = list(rows)
        self.calls = 0

    async def nodes_with_mappings(self) -> list[Any]:
        self.calls += 1
        return [ontology_schemas.OntologyNodeMapping(*row) for row in self.rows]


class FakeMetadataRepository:
    """Stands in for ``MetadataRepository``: every metadata entry exists."""

    async def exists(self, source: Any, name: str) -> bool:
        return True


def _client(root: Path, ontology: FakeOntologyRepository | None = None) -> TestClient:
    app = FastAPI()

    @app.exception_handler(CodedException)
    async def _coded(request: Request, exc: CodedException):
        return await global_coded_exception_handler(request, exc)

    app.add_exception_handler(RequestValidationError, validation_exception_handler)  # type: ignore[arg-type]
    app.include_router(analytics_router)
    app.dependency_overrides[require_auth] = lambda: USER
    repo = AnalyticsRepository(root)
    app.dependency_overrides[get_analytics_repository] = lambda: repo
    fake = ontology if ontology is not None else FakeOntologyRepository()
    app.dependency_overrides[get_ontology_repository] = lambda: fake
    metadata = FakeMetadataRepository()
    app.dependency_overrides[get_metadata_repository] = lambda: metadata
    return TestClient(app, raise_server_exceptions=False)


Params = Sequence[tuple[str, str]]


def _many(name: str, values: Sequence[str]) -> list[tuple[str, str]]:
    return [(name, value) for value in values]


def _counts_params(unit: str, nodes: Sequence[str] | None = None, *extra: tuple[str, str]) -> list[tuple[str, str]]:
    return [("category", "node"), ("unit", unit), ("limit", "100"), *_many("nodes", nodes or []), *extra]


def _cooc_params(unit: str, *extra: tuple[str, str]) -> list[tuple[str, str]]:
    return [
        ("row_category", "node"),
        ("col_category", "node"),
        ("unit", unit),
        ("row_limit", "100"),
        ("col_limit", "100"),
        *extra,
    ]


def _ok(root: Path, url: str, params: Params) -> dict[str, Any]:
    response = _client(root).get(url, params=list(params))
    assert response.status_code == 200, response.text
    return response.json()


def _counts(root: Path, unit: str, nodes: Sequence[str] | None = None, *extra: tuple[str, str]) -> dict[str, Any]:
    return _ok(root, COUNTS_URL, _counts_params(unit, nodes, *extra))


def _item(path: str, unit: str) -> dict[str, Any]:
    return {"item": path, "label": NAMES[path], "count": COUNTS[path][UNITS.index(unit)]}


def _sorted(items: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    return sorted(items, key=lambda item: (-item["count"], item["item"]))


def _expected_items(unit: str, named: Sequence[str]) -> list[dict[str, Any]]:
    """The items for ``named`` paths: each named node, plus each whole-label descendant with a count of 1 or more."""
    listed = []
    for path in NAMES:
        is_named = path in named
        is_descendant = any(path.startswith(f"{name}.") for name in named)
        if is_named or (is_descendant and COUNTS[path][UNITS.index(unit)] >= 1):
            listed.append(_item(path, unit))
    return _sorted(listed)


def _paths(body: dict[str, Any]) -> list[str]:
    return [item["item"] for item in body["items"]]


def _assert_not_found(response: Any) -> None:
    assert response.status_code == 404, response.text
    body = response.json()
    assert body["code"] == 404
    assert isinstance(body["detail"], str)
    assert "items" not in body
    assert "cells" not in body


# Brute-force co-occurrence oracle over the fixture rows.
def _unit_nodes(unit: str) -> dict[Any, set[str]]:
    mapped: dict[str, set[str]] = {}
    for _, path, _, mapping in ONTOLOGY:
        if mapping is None:
            continue
        labels = path.split(".")
        ancestors = {".".join(labels[:depth]) for depth in range(1, len(labels) + 1)} & set(NAMES)
        mapped.setdefault(mapping, set()).update(ancestors)
    result: dict[Any, set[str]] = {}
    for i, (document_id, sentence_id, mapping) in enumerate(ROWS):
        if mapping is None or mapping not in mapped:
            continue
        key = {"mention": f"a{i}", "sentence": (document_id, sentence_id), "document": document_id}[unit]
        result.setdefault(key, set()).update(mapped[mapping])
    return result


def _expected_cells(unit: str, rows: Sequence[str], cols: Sequence[str]) -> list[dict[str, Any]]:
    units = _unit_nodes(unit)
    cells = []
    for r in rows:
        for c in cols:
            count = sum(1 for nodes in units.values() if r in nodes and c in nodes)
            if count >= 1:
                cells.append({"row": r, "column": c, "count": count})
    return cells


def test_fixture_counts_match_the_oracle():
    for unit in UNITS:
        units = _unit_nodes(unit)
        for path in NAMES:
            assert sum(1 for nodes in units.values() if path in nodes) == COUNTS[path][UNITS.index(unit)], (unit, path)


# --------------------------------------------------------------------------------------------------------------------
# AC1: a named path returns itself and every descendant with a counted unit, with unchanged counts
# --------------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("unit", UNITS)
def test_ac1_entity_returns_entity_and_every_descendant_with_a_count(root: Path, unit: str):
    body = _counts(root, unit, [ENTITY])
    assert body["items"] == _expected_items(unit, [ENTITY])
    assert set(_paths(body)) == {ENTITY, PERSON, POLITICIAN, GROUP, ORG}
    assert body["total"] == 5
    assert body["total_pages"] == 1


def test_ac1_entity_by_mention_exact_items(root: Path):
    assert _counts(root, "mention", [ENTITY])["items"] == [
        {"item": ENTITY, "label": "Entity", "count": 8},
        {"item": PERSON, "label": "Person", "count": 5},
        {"item": ORG, "label": "Organization", "count": 2},
        {"item": POLITICIAN, "label": "Politician", "count": 2},
        {"item": GROUP, "label": "PersonGroup", "count": 1},
    ]


@pytest.mark.parametrize("unit", UNITS)
def test_ac1_each_count_equals_the_count_without_nodes(root: Path, unit: str):
    everything = {item["item"]: item for item in _counts(root, unit)["items"]}
    for item in _counts(root, unit, [ENTITY])["items"]:
        assert item == everything[item["item"]]


@pytest.mark.parametrize("unit", UNITS)
def test_ac1_no_node_outside_the_branch_is_listed(root: Path, unit: str):
    paths = set(_paths(_counts(root, unit, [ENTITY])))
    assert paths.isdisjoint({ALL, EVENT, ATTACK, PLACE, CITY})
    assert all(path == ENTITY or path.startswith(f"{ENTITY}.") for path in paths)


def test_ac1_descendant_without_counted_units_is_omitted(root: Path):
    # Senator sits below Entity, Person and Politician but has no annotations.
    for named in (ENTITY, PERSON, POLITICIAN):
        assert SENATOR not in _paths(_counts(root, "mention", [named])), named
    assert _counts(root, "mention", [POLITICIAN])["items"] == [{"item": POLITICIAN, "label": "Politician", "count": 2}]


def test_ac1_named_path_without_counted_units_is_still_listed_with_zero(root: Path):
    # Place is named, so it is listed at 0; City is only a descendant with no units, so it is not.
    body = _counts(root, "document", [PLACE])
    assert body["items"] == [{"item": PLACE, "label": "Place", "count": 0}]
    assert body["total"] == 1


def test_ac1_a_named_descendant_is_listed_even_at_zero(root: Path):
    body = _counts(root, "mention", [ENTITY, SENATOR])
    assert body["items"] == [*_expected_items("mention", [ENTITY]), {"item": SENATOR, "label": "Senator", "count": 0}]
    assert body["total"] == 6


@pytest.mark.parametrize("unit", UNITS)
def test_ac1_the_root_path_lists_the_same_items_as_no_nodes(root: Path, unit: str):
    body = _counts(root, unit, [ALL])
    assert body == _counts(root, unit)
    assert len(body["items"]) == 8


def test_ac1_sort_order_is_count_descending_then_item(root: Path):
    items = _counts(root, "sentence", [ENTITY, EVENT, PLACE])["items"]
    assert items == _sorted(items)
    assert [item["item"] for item in items] == [ENTITY, PERSON, ORG, POLITICIAN, GROUP, EVENT, ATTACK, PLACE]


# --------------------------------------------------------------------------------------------------------------------
# AC2: descendants are matched on whole labels
# --------------------------------------------------------------------------------------------------------------------
def test_ac2_person_includes_politician_but_not_person_group(root: Path):
    paths = _paths(_counts(root, "mention", [PERSON]))
    assert POLITICIAN in paths
    assert GROUP not in paths
    assert paths == [PERSON, POLITICIAN]


@pytest.mark.parametrize("unit", UNITS)
def test_ac2_person_items_and_counts(root: Path, unit: str):
    assert _counts(root, unit, [PERSON])["items"] == _expected_items(unit, [PERSON])


def test_ac2_a_label_prefix_sibling_is_never_a_descendant(tmp_path: Path):
    # ``ALL.EventLog`` starts with ``ALL.Event`` as a string, but it is a sibling, not a descendant.
    ontology = [*ONTOLOGY, (12, "ALL.EventLog", "EventLog", "log:entry")]
    rows = [*ROWS, ("d4", "s0", "log:entry")]
    client = _client(_write(tmp_path, rows), FakeOntologyRepository(ontology))
    response = client.get(COUNTS_URL, params=_counts_params("mention", [EVENT]))
    assert response.status_code == 200, response.text
    assert _paths(response.json()) == [EVENT, ATTACK]


def test_ac2_cooccurrence_axis_matches_whole_labels(root: Path):
    body = _ok(root, COOC_URL, _cooc_params("mention", ("row_nodes", PERSON), ("col_nodes", PERSON)))
    for axis in ("rows", "columns"):
        assert _paths(body[axis]) == [PERSON, POLITICIAN]


# --------------------------------------------------------------------------------------------------------------------
# AC3: overlapping paths list each node once; total and paging count each node once
# --------------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize(
    "nodes",
    [
        pytest.param([ENTITY, PERSON], id="ancestor-first"),
        pytest.param([PERSON, ENTITY], id="descendant-first"),
        pytest.param([ENTITY, PERSON, POLITICIAN], id="three-levels"),
        pytest.param([POLITICIAN, ENTITY, PERSON, ENTITY], id="repeated"),
    ],
)
@pytest.mark.parametrize("unit", UNITS)
def test_ac3_overlapping_paths_list_each_node_once(root: Path, unit: str, nodes: list[str]):
    body = _counts(root, unit, nodes)
    assert body["items"] == _expected_items(unit, [ENTITY])
    assert len(_paths(body)) == len(set(_paths(body)))
    assert body["total"] == 5
    assert body["total_pages"] == 1


def test_ac3_named_zero_node_overlapping_an_expansion_is_listed_once(root: Path):
    # Place is named and also a descendant of ALL; it is listed once, at 0.
    body = _counts(root, "mention", [ALL, PLACE])
    assert _paths(body).count(PLACE) == 1
    assert body["items"][-1] == {"item": PLACE, "label": "Place", "count": 0}
    assert body["total"] == 9


def test_ac3_paging_counts_each_node_once(root: Path):
    nodes = [ALL, ENTITY, PERSON, PLACE, ATTACK]
    first = _counts(root, "mention", nodes, ("limit", "5"))
    second = _counts(root, "mention", nodes, ("limit", "5"), ("cursor", "2"))
    # ALL brings in the 7 nodes below it with a count; Place is named. 9 distinct nodes in all.
    for body in (first, second):
        assert body["total"] == 9
        assert body["total_pages"] == 2
    assert len(first["items"]) == 5
    assert len(second["items"]) == 4
    assert (first["next_cursor"], first["previous_cursor"]) == (2, None)
    assert (second["next_cursor"], second["previous_cursor"]) == (None, 1)
    paths = _paths(first) + _paths(second)
    assert len(paths) == len(set(paths)) == 9
    assert first["items"] + second["items"] == _expected_items("mention", nodes)


def test_ac3_overlap_on_a_cooccurrence_axis_lists_each_node_once(root: Path):
    params = _cooc_params(
        "sentence", *_many("row_nodes", [ENTITY, PERSON]), *_many("col_nodes", [PERSON, POLITICIAN, PERSON])
    )
    body = _ok(root, COOC_URL, params)
    assert _paths(body["rows"]) == [item["item"] for item in _expected_items("sentence", [ENTITY])]
    assert body["rows"]["total"] == 5
    assert _paths(body["columns"]) == [PERSON, POLITICIAN]
    assert body["columns"]["total"] == 2
    keys = [(cell["row"], cell["column"]) for cell in body["cells"]]
    assert len(keys) == len(set(keys))


# --------------------------------------------------------------------------------------------------------------------
# AC4: co-occurrence expands row_nodes and col_nodes independently
# --------------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("unit", UNITS)
def test_ac4_rows_and_columns_expand_independently(root: Path, unit: str):
    body = _ok(root, COOC_URL, _cooc_params(unit, ("row_nodes", EVENT), ("col_nodes", PERSON)))
    assert body["rows"]["items"] == _expected_items(unit, [EVENT])
    assert body["columns"]["items"] == _expected_items(unit, [PERSON])
    assert _paths(body["rows"]) == [EVENT, ATTACK]
    assert _paths(body["columns"]) == [PERSON, POLITICIAN]


@pytest.mark.parametrize("unit", UNITS)
def test_ac4_cells_include_descendant_items(root: Path, unit: str):
    body = _ok(root, COOC_URL, _cooc_params(unit, ("row_nodes", PERSON), ("col_nodes", ENTITY)))
    rows = _paths(body["rows"])
    cols = _paths(body["columns"])
    assert rows == [PERSON, POLITICIAN]
    assert cols == [item["item"] for item in _expected_items(unit, [ENTITY])]
    assert body["cells"] == _expected_cells(unit, rows, cols)
    cells = {(cell["row"], cell["column"]): cell["count"] for cell in body["cells"]}
    assert cells[(POLITICIAN, POLITICIAN)] == COUNTS[POLITICIAN][UNITS.index(unit)]
    assert cells[(POLITICIAN, ENTITY)] == COUNTS[POLITICIAN][UNITS.index(unit)]


def test_ac4_mention_cells_by_exact_value(root: Path):
    body = _ok(root, COOC_URL, _cooc_params("mention", ("row_nodes", PERSON), ("col_nodes", ORG)))
    # Politician is a row only because Person brings it in; it never shares a mention with Organization.
    assert _paths(body["rows"]) == [PERSON, POLITICIAN]
    assert _paths(body["columns"]) == [ORG]
    assert body["cells"] == []


@pytest.mark.parametrize("unit", UNITS)
def test_ac4_only_one_axis_named_leaves_the_other_as_every_node(root: Path, unit: str):
    body = _ok(root, COOC_URL, _cooc_params(unit, ("row_nodes", EVENT)))
    assert _paths(body["rows"]) == [EVENT, ATTACK]
    assert body["columns"]["items"] == _counts(root, unit)["items"]
    body = _ok(root, COOC_URL, _cooc_params(unit, ("col_nodes", EVENT)))
    assert _paths(body["columns"]) == [EVENT, ATTACK]
    assert body["rows"]["items"] == _counts(root, unit)["items"]


@pytest.mark.parametrize(
    ("row_nodes", "col_nodes"),
    [
        pytest.param([ENTITY], [EVENT, PLACE], id="entity-x-event-place"),
        pytest.param([PERSON, ENTITY], [SENATOR], id="overlap-x-named-zero"),
        pytest.param([ALL], [POLITICIAN], id="root-x-leaf"),
    ],
)
@pytest.mark.parametrize("unit", UNITS)
def test_ac4_each_axis_equals_the_counts_endpoint_with_the_same_paths(
    root: Path, unit: str, row_nodes: list[str], col_nodes: list[str]
):
    body = _ok(root, COOC_URL, _cooc_params(unit, *_many("row_nodes", row_nodes), *_many("col_nodes", col_nodes)))
    expected_rows = _counts(root, unit, row_nodes)
    expected_cols = _counts(root, unit, col_nodes)
    assert body["rows"] == expected_rows
    assert body["columns"] == expected_cols
    assert body["rows"]["items"] == _expected_items(unit, row_nodes)
    assert body["columns"]["items"] == _expected_items(unit, col_nodes)
    assert body["cells"] == _expected_cells(unit, _paths(body["rows"]), _paths(body["columns"]))


def test_ac4_axis_paging_counts_each_expanded_node_once(root: Path):
    params = _cooc_params("mention", *_many("row_nodes", [ALL, PERSON, PLACE]), ("col_nodes", ATTACK))
    params = [p for p in params if p[0] != "row_limit"] + [("row_limit", "5"), ("row_cursor", "2")]
    body = _ok(root, COOC_URL, params)
    assert body["rows"]["total"] == 9
    assert body["rows"]["total_pages"] == 2
    assert body["rows"]["items"] == _expected_items("mention", [ALL, PLACE])[5:]


# --------------------------------------------------------------------------------------------------------------------
# AC5: unknown paths still give 404, and omitting nodes still means every node
# --------------------------------------------------------------------------------------------------------------------
UNKNOWN_PATHS = [
    pytest.param(["ALL.Nope"], id="unknown"),
    pytest.param(["ALL.Entity.Pers"], id="partial-label"),
    pytest.param(["ALL.Ent"], id="partial-first-label"),
    pytest.param(["ALL.Entity.Person.Politician.Senator.Junior"], id="below-a-leaf"),
    pytest.param([ENTITY, "ALL.Nope"], id="valid-and-unknown"),
]


@pytest.mark.parametrize("nodes", UNKNOWN_PATHS)
def test_ac5_counts_unknown_path_returns_404(root: Path, nodes: list[str]):
    _assert_not_found(_client(root).get(COUNTS_URL, params=_counts_params("mention", nodes)))


@pytest.mark.parametrize("axis", ["row", "col"])
@pytest.mark.parametrize("nodes", UNKNOWN_PATHS)
def test_ac5_cooccurrence_unknown_path_on_either_axis_returns_404(root: Path, axis: str, nodes: list[str]):
    other = "col" if axis == "row" else "row"
    params = _cooc_params("mention", *_many(f"{axis}_nodes", nodes), (f"{other}_nodes", ENTITY))
    _assert_not_found(_client(root).get(COOC_URL, params=params))


@pytest.mark.parametrize("unit", UNITS)
def test_ac5_omitting_nodes_means_every_node_with_a_count(root: Path, unit: str):
    body = _counts(root, unit)
    expected = _sorted([_item(path, unit) for path in NAMES if COUNTS[path][UNITS.index(unit)] >= 1])
    assert body["items"] == expected
    assert body["total"] == 8


@pytest.mark.parametrize("unit", UNITS)
def test_ac5_cooccurrence_without_nodes_means_every_node_on_both_axes(root: Path, unit: str):
    body = _ok(root, COOC_URL, _cooc_params(unit))
    expected = _counts(root, unit)
    assert body["rows"] == expected
    assert body["columns"] == expected


# --------------------------------------------------------------------------------------------------------------------
# Direct unit tests: queries.expand_paths
# --------------------------------------------------------------------------------------------------------------------
def test_ac1_expand_paths_lists_the_path_then_its_descendants_in_path_order():
    assert queries.expand_paths(ONTOLOGY, [ENTITY]) == [ENTITY, ORG, PERSON, POLITICIAN, SENATOR, GROUP]


def test_ac2_expand_paths_matches_whole_labels_only():
    rows: list[OntologyRow] = [
        *ONTOLOGY,
        (12, "ALL.EventLog", "EventLog", None),
        (13, "ALL.EventLog.Entry", "Entry", None),
    ]
    assert queries.expand_paths(rows, [PERSON]) == [PERSON, POLITICIAN, SENATOR]
    assert queries.expand_paths(rows, [EVENT]) == [EVENT, ATTACK]


def test_ac1_expand_paths_leaf_returns_only_itself():
    assert queries.expand_paths(ONTOLOGY, [SENATOR]) == [SENATOR]
    assert queries.expand_paths(ONTOLOGY, [GROUP]) == [GROUP]


def test_ac3_expand_paths_ancestor_first_lists_each_path_once():
    assert queries.expand_paths(ONTOLOGY, [PERSON, POLITICIAN]) == [PERSON, POLITICIAN, SENATOR]


def test_ac3_expand_paths_descendant_first_keeps_first_place():
    assert queries.expand_paths(ONTOLOGY, [POLITICIAN, PERSON]) == [POLITICIAN, SENATOR, PERSON]


def test_ac3_expand_paths_repeated_path_listed_once():
    assert queries.expand_paths(ONTOLOGY, [EVENT, EVENT]) == [EVENT, ATTACK]


def test_ac3_expand_paths_duplicate_ontology_rows_do_not_duplicate_output():
    rows: list[OntologyRow] = [*ONTOLOGY, (4, POLITICIAN, "Politician", "entity:mp")]
    assert queries.expand_paths(rows, [PERSON]) == [PERSON, POLITICIAN, SENATOR]
    # ORG already has two mappings in the fixture ontology.
    assert queries.expand_paths(ONTOLOGY, [ORG]) == [ORG]
    assert queries.expand_paths(ONTOLOGY, [ALL]).count(ORG) == 1


def test_expand_paths_empty_paths_returns_empty_list():
    assert queries.expand_paths(ONTOLOGY, []) == []


# --------------------------------------------------------------------------------------------------------------------
# Direct unit tests: queries.unit_counts
# --------------------------------------------------------------------------------------------------------------------
def _units(rows: Sequence[tuple[str, str, str]]) -> Any:
    return ibis.memtable(
        {
            "item": [item for item, _, _ in rows],
            "label": [label for _, label, _ in rows],
            "unit_id": [unit for _, _, unit in rows],
        },
        schema={"item": "string", "label": "string", "unit_id": "string"},
    )


def _unit_counts(units: Any, items: Sequence[tuple[str, str]] | None = None) -> list[tuple[str, str, int]]:
    rows = ibis.duckdb.connect().to_pyarrow(queries.unit_counts(units, items)).to_pylist()
    return [(row["item"], row["label"], int(row["count"])) for row in rows]


UNIT_ROWS = [
    ("a", "A", "u1"),
    ("a", "A", "u2"),
    ("b", "B", "u1"),
    ("c", "C", "u3"),
    ("c", "C", "u4"),
    ("c", "C", "u5"),
]


def test_ac1_unit_counts_keeps_unit_items_not_named_in_items():
    assert _unit_counts(_units(UNIT_ROWS), [("a", "A")]) == [("c", "C", 3), ("a", "A", 2), ("b", "B", 1)]


def test_ac1_unit_counts_adds_named_items_missing_from_units_at_zero():
    assert _unit_counts(_units(UNIT_ROWS), [("z", "Z"), ("m", "M")]) == [
        ("c", "C", 3),
        ("a", "A", 2),
        ("b", "B", 1),
        ("m", "M", 0),
        ("z", "Z", 0),
    ]


def test_ac3_unit_counts_named_item_present_in_units_appears_once_with_its_count():
    assert _unit_counts(_units(UNIT_ROWS), [("b", "B"), ("c", "C")]) == [("c", "C", 3), ("a", "A", 2), ("b", "B", 1)]


def test_ac3_unit_counts_repeated_named_items_appear_once():
    rows = _unit_counts(_units(UNIT_ROWS), [("z", "Z"), ("z", "Z"), ("a", "A"), ("a", "A")])
    assert rows == [("c", "C", 3), ("a", "A", 2), ("b", "B", 1), ("z", "Z", 0)]


def test_ac1_unit_counts_without_items_counts_only_unit_items():
    assert _unit_counts(_units(UNIT_ROWS)) == [("c", "C", 3), ("a", "A", 2), ("b", "B", 1)]


def test_ac1_unit_counts_with_items_on_empty_units_returns_named_items_at_zero():
    assert _unit_counts(_units([]), [("b", "B"), ("a", "A")]) == [("a", "A", 0), ("b", "B", 0)]


def test_ac1_unit_counts_sorts_by_count_descending_then_item():
    units = _units([("y", "Y", "u1"), ("x", "X", "u2"), ("w", "W", "u3"), ("w", "W", "u4")])
    assert _unit_counts(units, [("v", "V"), ("a", "A")]) == [
        ("w", "W", 2),
        ("x", "X", 1),
        ("y", "Y", 1),
        ("a", "A", 0),
        ("v", "V", 0),
    ]
