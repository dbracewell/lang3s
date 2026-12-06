"""Story 086-analytics-show-item-parts: choose which parts of an item are shown.

Behaviour under test (human-approved design), through ``GET /analytics/counts`` (``show``) and
``GET /analytics/cooccurrence`` (``row_show`` and ``col_show``):

- ``show`` is one string. ``node`` allows ``node`` (the default, today's behaviour), ``content`` and ``node_content``;
  the metadata categories allow ``value`` (the default), ``key`` and ``key_value``; ``topic`` allows only ``name`` (the
  default). Omitting ``show`` gives the category default. Any other value is a 422 ``ErrorDetail``.
- Node ``content``: one item per distinct annotation ``value`` among the mentions under the chosen nodes (every node
  when ``nodes`` is omitted, so mentions mapped to no node are not counted); ``item`` and ``label`` are the value.
- Node ``node_content``: one item per node and value pair; ``item`` is ``"{path}:{value}"`` and ``label`` is
  ``"{name}: {value}"``. A mention counts for its node and for every ancestor (the roll-up of story 085), and ``nodes``
  keeps the named nodes and their descendants.
- Mentions with a null ``value`` are skipped in both modes. Units are counted as for nodes (distinct units per item),
  sorting is count descending, then item ascending, and named nodes are not zero-filled when ``show`` is not
  ``node``.
- Metadata ``key`` and ``key_value`` change only the label (``key`` and ``"{key}: {value}"``).
- Co-occurrence applies the same rules to each axis; cells are keyed by the axis ``item`` values.

Fixture ontology (the one of story 085, with ``Senator`` mapped but never annotated)::

    ALL > Entity > Person (entity:person) > Politician (entity:politician) > Senator (entity:senator)
                 > PersonGroup (entity:group)
                 > Organization (entity:org, entity:company)
        > Event > Attack (event:attack)
        > Place

Parquet files live in ``tmp_path``; the ontology and metadata repositories are fakes. No models, GPU, network or
database are used.
"""

import json
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pyarrow as pa
import pyarrow.parquet as pq
import pytest
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.testclient import TestClient

from lang3s.services.apps.main import global_coded_exception_handler, validation_exception_handler
from lang3s.services.common.exceptions import CodedException
from lang3s.services.common.security import AuthedUser, require_auth
from lang3s.services.domain.analytics import generations
from lang3s.services.domain.analytics.repository import AnalyticsRepository, get_analytics_repository
from lang3s.services.domain.analytics.router import analytics_router
from lang3s.services.domain.analytics.snapshots import (
    ANNOTATION_SCHEMA,
    DOCUMENT_SCHEMA,
    SENTENCE_SCHEMA,
    SENTENCE_TOPIC_SCHEMA,
)
from lang3s.services.domain.metadata.models import MetadataSource
from lang3s.services.domain.metadata.router import get_metadata_repository
from lang3s.services.domain.ontology import schemas as ontology_schemas
from lang3s.services.domain.ontology.router import get_ontology_repository

USER = AuthedUser(user_id="user-1", role="user", permissions={})
COUNTS_URL = "/analytics/counts"
COOC_URL = "/analytics/cooccurrence"
GEN = "gen-0001"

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

UNITS = ["mention", "sentence", "document"]
METADATA_CATEGORIES = ["annotation_metadata", "sentence_metadata", "document_metadata"]
ALLOWED_UNITS = {
    "node": ["mention", "sentence", "document"],
    "annotation_metadata": ["mention", "sentence", "document"],
    "sentence_metadata": ["sentence", "document"],
    "document_metadata": ["document"],
    "topic": ["sentence", "document"],
}
SHOWS = {
    "node": ["node", "content", "node_content"],
    "annotation_metadata": ["value", "key", "key_value"],
    "sentence_metadata": ["value", "key", "key_value"],
    "document_metadata": ["value", "key", "key_value"],
    "topic": ["name"],
}
DEFAULT_SHOW = {category: shows[0] for category, shows in SHOWS.items()}
EVERY_SHOW = sorted({show for shows in SHOWS.values() for show in shows})
# The metadata key read for each metadata category in this file.
KEY = {"annotation_metadata": "sentiment", "sentence_metadata": "topic", "document_metadata": "lang"}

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
]
NAMES = {path: name for _, path, name, _ in ONTOLOGY}

AnnotationRow = tuple[str, str, str | None, str | None, dict[str, Any]]
"""``(document_id, sentence_id, mapping, value, metadata)``; the annotation id is ``a<index>``."""

ANNOTATIONS: list[AnnotationRow] = [
    ("d1", "s0", "entity:person", "Barack Obama", {"sentiment": "pos"}),
    # The same value in the same sentence under a descendant node.
    ("d1", "s0", "entity:politician", "Barack Obama", {"sentiment": "neg"}),
    ("d1", "s1", "entity:politician", "Obama", {"sentiment": "pos"}),
    ("d2", "s0", "entity:person", "Michelle", {"sentiment": "pos"}),
    # The same value under two mappings of one node, in two sentences of one document.
    ("d2", "s0", "entity:org", "Acme", {}),
    ("d2", "s1", "entity:company", "Acme", {"sentiment": "neu"}),
    ("d2", "s1", "event:attack", "Bombing", {}),
    # A null value: skipped by content and node_content, still counted by node.
    ("d3", "s0", "entity:group", None, {"sentiment": "neg"}),
    # Not mapped to any node: no node, so no content either.
    ("d3", "s0", "entity:loc", "Paris", {"sentiment": "pos"}),
    ("d3", "s1", None, "Nobody", {}),
    # A null value on a node that also has values.
    ("d1", "s2", "entity:person", None, {"sentiment": "neu"}),
    # The value of a Person mention seen again under Attack (a different branch), in another document.
    ("d3", "s1", "event:attack", "Barack Obama", {}),
    # A value holding ": ", so node_content items and labels carry a second colon.
    ("d3", "s1", "event:attack", "Re: Summit", {}),
]

SENTENCES: list[tuple[str, str, dict[str, Any]]] = [
    ("d1", "s0", {"topic": "sports"}),
    ("d1", "s1", {"topic": "politics"}),
    ("d1", "s2", {"topic": "sports"}),
    ("d2", "s0", {"topic": "politics"}),
    ("d2", "s1", {}),
    ("d3", "s0", {"topic": "sports"}),
    ("d3", "s1", {"topic": "weather"}),
]

DOCUMENTS: list[tuple[str, dict[str, Any]]] = [
    ("d1", {"lang": "en"}),
    ("d2", {"lang": "fr"}),
    ("d3", {"lang": "en"}),
]

TOPICS: list[tuple[str, str, int, str]] = [
    ("d1", "s0", 1, "Politics"),
    ("d1", "s1", 2, "Sports"),
    ("d2", "s0", 2, "Sports"),
    ("d3", "s0", 1, "Politics"),
]


# --------------------------------------------------------------------------------------------------------------------
# Parquet fixtures
# --------------------------------------------------------------------------------------------------------------------
def _annotation_table(rows: Sequence[AnnotationRow]) -> pa.Table:
    columns: dict[str, list[Any]] = {name: [] for name in ANNOTATION_SCHEMA.names}
    for i, (document_id, sentence_id, mapping, value, metadata) in enumerate(rows):
        columns["annotation_id"].append(f"a{i}")
        columns["document_id"].append(document_id)
        columns["sentence_id"].append(sentence_id)
        columns["type"].append("entity")
        columns["value"].append(value)
        columns["mapping"].append(mapping)
        # content and normalized differ from value, so the tests prove value is the counted column.
        columns["content"].append(None if value is None else f"coref:{value}")
        columns["normalized"].append(None if value is None else f"norm:{value}")
        columns["metadata_json"].append(json.dumps(metadata))
        columns["source"].append(None)
    return pa.Table.from_pydict(columns, schema=ANNOTATION_SCHEMA)


@pytest.fixture
def root(tmp_path: Path) -> Path:
    job_dir = tmp_path / GEN / "annotations" / "job-1"
    (job_dir / generations.DOCUMENTS_DIR).mkdir(parents=True)
    (job_dir / generations.SENTENCES_DIR).mkdir(parents=True)
    pq.write_table(_annotation_table(ANNOTATIONS), job_dir / "part.parquet")
    pq.write_table(
        pa.Table.from_pylist(
            [{"document_id": d, "metadata_json": json.dumps(m)} for d, m in DOCUMENTS], schema=DOCUMENT_SCHEMA
        ),
        job_dir / generations.DOCUMENTS_DIR / "part.parquet",
    )
    pq.write_table(
        pa.Table.from_pylist(
            [{"document_id": d, "sentence_id": s, "metadata_json": json.dumps(m)} for d, s, m in SENTENCES],
            schema=SENTENCE_SCHEMA,
        ),
        job_dir / generations.SENTENCES_DIR / "part.parquet",
    )
    topics_dir = tmp_path / GEN / generations.TOPICS_DIR
    topics_dir.mkdir(parents=True)
    pq.write_table(
        pa.Table.from_pylist(
            [{"document_id": d, "sentence_id": s, "topic_id": t, "topic_name": n} for d, s, t, n in TOPICS],
            schema=SENTENCE_TOPIC_SCHEMA,
        ),
        topics_dir / "part.parquet",
    )
    generations.write_current(tmp_path, GEN)
    return tmp_path


# --------------------------------------------------------------------------------------------------------------------
# Fakes and HTTP helpers
# --------------------------------------------------------------------------------------------------------------------
class FakeOntologyRepository:
    def __init__(self) -> None:
        self.calls = 0

    async def nodes_with_mappings(self) -> list[Any]:
        self.calls += 1
        return [ontology_schemas.OntologyNodeMapping(*row) for row in ONTOLOGY]


class FakeMetadataRepository:
    """Every metadata entry exists; each call is recorded."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []

    async def exists(self, source: Any, name: str) -> bool:
        self.calls.append((MetadataSource(source).value, name))
        return True


def _client(
    root: Path, metadata: FakeMetadataRepository | None = None, ontology: FakeOntologyRepository | None = None
) -> TestClient:
    app = FastAPI()

    @app.exception_handler(CodedException)
    async def _coded(request: Request, exc: CodedException):
        return await global_coded_exception_handler(request, exc)

    app.add_exception_handler(RequestValidationError, validation_exception_handler)  # type: ignore[arg-type]
    app.include_router(analytics_router)
    app.dependency_overrides[require_auth] = lambda: USER
    repo = AnalyticsRepository(root)
    app.dependency_overrides[get_analytics_repository] = lambda: repo
    fake_ontology = ontology if ontology is not None else FakeOntologyRepository()
    app.dependency_overrides[get_ontology_repository] = lambda: fake_ontology
    fake_metadata = metadata if metadata is not None else FakeMetadataRepository()
    app.dependency_overrides[get_metadata_repository] = lambda: fake_metadata
    return TestClient(app, raise_server_exceptions=False)


Params = Sequence[tuple[str, str]]


def _get(root: Path, url: str, params: Params, **kwargs: Any) -> Any:
    return _client(root, **kwargs).get(url, params=list(params))


def _ok(root: Path, url: str, params: Params) -> dict[str, Any]:
    response = _get(root, url, params)
    assert response.status_code == 200, response.text
    return response.json()


def _assert_validation_error(response: Any) -> str:
    assert response.status_code == 422, response.text
    body = response.json()
    assert body["code"] == 422
    assert body["reason"] == "validation_error"
    assert isinstance(body["detail"], str)
    assert "items" not in body and "cells" not in body
    return body["detail"]


def _category_params(prefix: str, category: str) -> list[tuple[str, str]]:
    params = [(f"{prefix}category", category)]
    if category in KEY:
        params.append((f"{prefix}key", KEY[category]))
    return params


def _counts_params(
    category: str,
    unit: str,
    show: str | None = None,
    nodes: Sequence[str] = (),
    *extra: tuple[str, str],
) -> list[tuple[str, str]]:
    params = [*_category_params("", category), ("unit", unit), ("limit", "100")]
    params += [("nodes", node) for node in nodes]
    if show is not None:
        params.append(("show", show))
    return [*params, *extra]


def _counts(
    root: Path, category: str, unit: str, show: str | None = None, nodes: Sequence[str] = (), *extra: tuple[str, str]
) -> dict[str, Any]:
    return _ok(root, COUNTS_URL, _counts_params(category, unit, show, nodes, *extra))


def _cooc_params(
    row: tuple[str, str | None],
    col: tuple[str, str | None],
    unit: str,
    *extra: tuple[str, str],
) -> list[tuple[str, str]]:
    params: list[tuple[str, str]] = []
    for prefix, (category, show) in (("row_", row), ("col_", col)):
        params += _category_params(prefix, category)
        if show is not None:
            params.append((f"{prefix}show", show))
    return [*params, ("unit", unit), ("row_limit", "100"), ("col_limit", "100"), *extra]


def _items(body: dict[str, Any]) -> list[str]:
    return [item["item"] for item in body["items"]]


# --------------------------------------------------------------------------------------------------------------------
# Brute-force oracle over the fixture rows
# --------------------------------------------------------------------------------------------------------------------
def _node_paths_of(mapping: str | None) -> set[str]:
    """The node paths an annotation with ``mapping`` counts for: its node and every ancestor."""
    paths: set[str] = set()
    for _, path, _, node_mapping in ONTOLOGY:
        if mapping is None or node_mapping != mapping:
            continue
        labels = path.split(".")
        paths.update(".".join(labels[:depth]) for depth in range(1, len(labels) + 1))
    return paths & set(NAMES)


def _expand(nodes: Sequence[str]) -> set[str] | None:
    if not nodes:
        return None
    return {path for path in NAMES if any(path == node or path.startswith(f"{node}.") for node in nodes)}


def _unit_key(unit: str, index: int, document_id: str, sentence_id: str) -> Any:
    return {"mention": f"a{index}", "sentence": (document_id, sentence_id), "document": document_id}[unit]


def _node_unit_items(unit: str, show: str, nodes: Sequence[str] = ()) -> dict[Any, dict[str, str]]:
    """For each unit, the ``{item: label}`` of the node items it holds under ``show``."""
    wanted = _expand(nodes)
    result: dict[Any, dict[str, str]] = {}
    for i, (document_id, sentence_id, mapping, value, _) in enumerate(ANNOTATIONS):
        paths = _node_paths_of(mapping)
        if wanted is not None:
            paths &= wanted
        if not paths:
            continue
        key = _unit_key(unit, i, document_id, sentence_id)
        items = result.setdefault(key, {})
        if show == "node":
            items.update({path: NAMES[path] for path in paths})
        elif value is None:
            continue
        elif show == "content":
            items[value] = value
        else:
            items.update({f"{path}:{value}": f"{NAMES[path]}: {value}" for path in paths})
    return result


def _document_lang_items(show: str) -> dict[Any, dict[str, str]]:
    labels = {"value": lambda v: v, "key": lambda v: "lang", "key_value": lambda v: f"lang: {v}"}[show]
    return {d: {m["lang"]: labels(m["lang"])} for d, m in DOCUMENTS if "lang" in m}


def _expected_items(unit_items: dict[Any, dict[str, str]]) -> list[dict[str, Any]]:
    counts: dict[str, int] = {}
    labels: dict[str, str] = {}
    for items in unit_items.values():
        for item, label in items.items():
            counts[item] = counts.get(item, 0) + 1
            labels[item] = label
    return sorted(
        ({"item": item, "label": labels[item], "count": count} for item, count in counts.items()),
        key=lambda entry: (-entry["count"], entry["item"]),
    )


def _expected_cells(
    row_units: dict[Any, dict[str, str]], col_units: dict[Any, dict[str, str]], rows: list[str], cols: list[str]
) -> list[dict[str, Any]]:
    cells = []
    for r in rows:
        for c in cols:
            count = sum(1 for unit, items in row_units.items() if r in items and c in col_units.get(unit, {}))
            if count >= 1:
                cells.append({"row": r, "column": c, "count": count})
    return cells


def test_oracle_matches_the_documented_content_counts():
    assert _expected_items(_node_unit_items("mention", "content")) == [
        {"item": "Barack Obama", "label": "Barack Obama", "count": 3},
        {"item": "Acme", "label": "Acme", "count": 2},
        {"item": "Bombing", "label": "Bombing", "count": 1},
        {"item": "Michelle", "label": "Michelle", "count": 1},
        {"item": "Obama", "label": "Obama", "count": 1},
        {"item": "Re: Summit", "label": "Re: Summit", "count": 1},
    ]


# --------------------------------------------------------------------------------------------------------------------
# AC1: node show=node (default), content and node_content
# --------------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("unit", UNITS)
def test_ac1_node_show_node_is_todays_behaviour(root: Path, unit: str):
    default = _counts(root, "node", unit)
    assert _counts(root, "node", unit, "node") == default
    assert default["items"] == _expected_items(_node_unit_items(unit, "node"))


@pytest.mark.parametrize("unit", UNITS)
def test_ac1_node_content_counts_each_distinct_value(root: Path, unit: str):
    body = _counts(root, "node", unit, "content")
    assert body["items"] == _expected_items(_node_unit_items(unit, "content"))
    assert body["total"] == 6
    assert body["total_pages"] == 1


def test_ac1_node_content_exact_items_by_unit(root: Path):
    # Barack Obama: a0 and a1 share d1 s0; a11 is in d3 s1.
    assert _counts(root, "node", "sentence", "content")["items"] == [
        {"item": "Acme", "label": "Acme", "count": 2},
        {"item": "Barack Obama", "label": "Barack Obama", "count": 2},
        {"item": "Bombing", "label": "Bombing", "count": 1},
        {"item": "Michelle", "label": "Michelle", "count": 1},
        {"item": "Obama", "label": "Obama", "count": 1},
        {"item": "Re: Summit", "label": "Re: Summit", "count": 1},
    ]
    assert _counts(root, "node", "document", "content")["items"] == [
        {"item": "Barack Obama", "label": "Barack Obama", "count": 2},
        {"item": "Acme", "label": "Acme", "count": 1},
        {"item": "Bombing", "label": "Bombing", "count": 1},
        {"item": "Michelle", "label": "Michelle", "count": 1},
        {"item": "Obama", "label": "Obama", "count": 1},
        {"item": "Re: Summit", "label": "Re: Summit", "count": 1},
    ]


def test_ac1_node_content_skips_mentions_mapped_to_no_node(root: Path):
    items = _items(_counts(root, "node", "mention", "content"))
    assert "Paris" not in items
    assert "Nobody" not in items


@pytest.mark.parametrize("unit", UNITS)
def test_ac1_node_content_pairs_each_node_with_each_value(root: Path, unit: str):
    body = _counts(root, "node", unit, "node_content")
    expected = _expected_items(_node_unit_items(unit, "node_content"))
    assert body["items"] == expected
    assert body["total"] == len(expected)


def test_ac1_node_content_item_is_path_colon_value_and_label_is_name_colon_space_value(root: Path):
    items = {entry["item"]: entry for entry in _counts(root, "node", "mention", "node_content")["items"]}
    assert items[f"{PERSON}:Barack Obama"] == {
        "item": "ALL.Entity.Person:Barack Obama",
        "label": "Person: Barack Obama",
        "count": 2,
    }
    assert items[f"{POLITICIAN}:Barack Obama"] == {
        "item": "ALL.Entity.Person.Politician:Barack Obama",
        "label": "Politician: Barack Obama",
        "count": 1,
    }
    assert items[f"{ATTACK}:Barack Obama"]["label"] == "Attack: Barack Obama"
    assert items[f"{ORG}:Acme"] == {"item": f"{ORG}:Acme", "label": "Organization: Acme", "count": 2}


def test_ac1_node_content_rolls_up_to_ancestors(root: Path):
    items = {entry["item"]: entry["count"] for entry in _counts(root, "node", "mention", "node_content")["items"]}
    # a0, a1 (Person / Politician) and a11 (Attack) all say Barack Obama.
    assert items[f"{ALL}:Barack Obama"] == 3
    assert items[f"{ENTITY}:Barack Obama"] == 2
    assert items[f"{EVENT}:Barack Obama"] == 1
    assert items[f"{ENTITY}:Acme"] == 2
    assert items[f"{EVENT}:Bombing"] == 1


@pytest.mark.parametrize("show", ["content", "node_content"])
@pytest.mark.parametrize("unit", UNITS)
def test_ac1_null_values_are_skipped(root: Path, unit: str, show: str):
    body = _counts(root, "node", unit, show)
    for entry in body["items"]:
        assert "None" not in entry["item"]
        assert "None" not in entry["label"]
        assert entry["item"] != ""
    # PersonGroup has only a null-valued mention, so it never appears paired with a value.
    assert not any(entry["item"].startswith(f"{GROUP}:") for entry in body["items"])


def test_ac1_null_values_still_count_for_show_node(root: Path):
    items = {entry["item"]: entry["count"] for entry in _counts(root, "node", "mention", "node")["items"]}
    assert items[GROUP] == 1
    assert items[PERSON] == 5


def test_ac1_content_only_null_values_gives_an_empty_page(root: Path):
    body = _counts(root, "node", "mention", "content", [GROUP])
    assert body["items"] == []
    assert body["total"] == 0


@pytest.mark.parametrize("unit", UNITS)
def test_ac1_content_is_restricted_to_mentions_under_the_chosen_nodes(root: Path, unit: str):
    body = _counts(root, "node", unit, "content", [PERSON])
    assert body["items"] == _expected_items(_node_unit_items(unit, "content", [PERSON]))
    assert set(_items(body)) == {"Barack Obama", "Obama", "Michelle"}


def test_ac1_content_under_chosen_nodes_counts_only_those_mentions(root: Path):
    # Barack Obama is said 3 times, but only once under Politician and once under Event.
    assert _counts(root, "node", "mention", "content", [POLITICIAN])["items"] == [
        {"item": "Barack Obama", "label": "Barack Obama", "count": 1},
        {"item": "Obama", "label": "Obama", "count": 1},
    ]
    assert _counts(root, "node", "mention", "content", [EVENT])["items"] == [
        {"item": "Barack Obama", "label": "Barack Obama", "count": 1},
        {"item": "Bombing", "label": "Bombing", "count": 1},
        {"item": "Re: Summit", "label": "Re: Summit", "count": 1},
    ]


def test_ac1_content_includes_mentions_of_descendants(root: Path):
    # Entity has no mapping of its own; its content comes from its descendants.
    body = _counts(root, "node", "mention", "content", [ENTITY])
    assert body["items"] == [
        {"item": "Acme", "label": "Acme", "count": 2},
        {"item": "Barack Obama", "label": "Barack Obama", "count": 2},
        {"item": "Michelle", "label": "Michelle", "count": 1},
        {"item": "Obama", "label": "Obama", "count": 1},
    ]


def test_ac1_content_with_overlapping_nodes_counts_each_mention_once(root: Path):
    assert _counts(root, "node", "mention", "content", [PERSON, POLITICIAN]) == _counts(
        root, "node", "mention", "content", [PERSON]
    )


@pytest.mark.parametrize("unit", UNITS)
def test_ac1_node_content_under_chosen_nodes_lists_named_nodes_and_descendants(root: Path, unit: str):
    body = _counts(root, "node", unit, "node_content", [PERSON])
    assert body["items"] == _expected_items(_node_unit_items(unit, "node_content", [PERSON]))
    assert set(_items(body)) == {
        f"{PERSON}:Barack Obama",
        f"{PERSON}:Obama",
        f"{PERSON}:Michelle",
        f"{POLITICIAN}:Barack Obama",
        f"{POLITICIAN}:Obama",
    }


def test_ac1_node_content_exact_items_under_person_by_mention(root: Path):
    assert _counts(root, "node", "mention", "node_content", [PERSON])["items"] == [
        {"item": f"{PERSON}:Barack Obama", "label": "Person: Barack Obama", "count": 2},
        # "." sorts before ":", so the Politician items come before the other Person items.
        {"item": f"{POLITICIAN}:Barack Obama", "label": "Politician: Barack Obama", "count": 1},
        {"item": f"{POLITICIAN}:Obama", "label": "Politician: Obama", "count": 1},
        {"item": f"{PERSON}:Michelle", "label": "Person: Michelle", "count": 1},
        {"item": f"{PERSON}:Obama", "label": "Person: Obama", "count": 1},
    ]


@pytest.mark.parametrize("show", ["content", "node_content"])
def test_ac1_named_nodes_without_mentions_are_not_zero_filled(root: Path, show: str):
    # Place and Senator have no mentions; with show=node they are listed at 0.
    assert _counts(root, "node", "mention", "node", [PLACE])["items"] == [{"item": PLACE, "label": "Place", "count": 0}]
    body = _counts(root, "node", "mention", show, [PLACE])
    assert body["items"] == []
    assert body["total"] == 0
    body = _counts(root, "node", "mention", show, [POLITICIAN, SENATOR])
    assert all(entry["count"] >= 1 for entry in body["items"])
    assert SENATOR not in _items(body)
    assert not any(item.startswith(f"{SENATOR}:") for item in _items(body))


@pytest.mark.parametrize("show", ["content", "node_content"])
def test_ac1_sort_is_count_descending_then_item(root: Path, show: str):
    for unit in UNITS:
        items = _counts(root, "node", unit, show)["items"]
        assert items == sorted(items, key=lambda entry: (-entry["count"], entry["item"]))


def test_ac1_node_content_pages_by_item(root: Path):
    expected = _expected_items(_node_unit_items("mention", "node_content"))
    pages = []
    cursor: int | None = 1
    while cursor is not None:
        params = [p for p in _counts_params("node", "mention", "node_content") if p[0] != "limit"]
        body = _ok(root, COUNTS_URL, [*params, ("limit", "5"), ("cursor", str(cursor))])
        assert body["total"] == len(expected)
        assert body["total_pages"] == -(-len(expected) // 5)
        pages.extend(body["items"])
        cursor = body["next_cursor"]
    assert pages == expected


def test_ac1_counts_value_not_content_or_normalized(root: Path):
    for show in ("content", "node_content"):
        for entry in _counts(root, "node", "mention", show)["items"]:
            assert "coref:" not in entry["item"] and "norm:" not in entry["item"]
            assert "coref:" not in entry["label"] and "norm:" not in entry["label"]


def test_ac1_value_with_a_colon_is_one_content_item(root: Path):
    body = _counts(root, "node", "mention", "content", [ATTACK])
    assert body["items"] == [
        {"item": "Barack Obama", "label": "Barack Obama", "count": 1},
        {"item": "Bombing", "label": "Bombing", "count": 1},
        {"item": "Re: Summit", "label": "Re: Summit", "count": 1},
    ]


def test_ac1_value_with_a_colon_node_content_items_and_labels(root: Path):
    items = {entry["item"]: entry for entry in _counts(root, "node", "mention", "node_content")["items"]}
    assert items[f"{ALL}:Re: Summit"] == {"item": "ALL:Re: Summit", "label": "ALL: Re: Summit", "count": 1}
    assert items[f"{EVENT}:Re: Summit"] == {"item": "ALL.Event:Re: Summit", "label": "Event: Re: Summit", "count": 1}
    assert items[f"{ATTACK}:Re: Summit"] == {
        "item": "ALL.Event.Attack:Re: Summit",
        "label": "Attack: Re: Summit",
        "count": 1,
    }
    assert not any(item.startswith(f"{ENTITY}") and "Re: Summit" in item for item in items)


def test_ac1_value_with_a_colon_node_content_exact_items_under_event(root: Path):
    assert _counts(root, "node", "mention", "node_content", [EVENT])["items"] == [
        {"item": f"{ATTACK}:Barack Obama", "label": "Attack: Barack Obama", "count": 1},
        {"item": f"{ATTACK}:Bombing", "label": "Attack: Bombing", "count": 1},
        {"item": f"{ATTACK}:Re: Summit", "label": "Attack: Re: Summit", "count": 1},
        {"item": f"{EVENT}:Barack Obama", "label": "Event: Barack Obama", "count": 1},
        {"item": f"{EVENT}:Bombing", "label": "Event: Bombing", "count": 1},
        {"item": f"{EVENT}:Re: Summit", "label": "Event: Re: Summit", "count": 1},
    ]


# --------------------------------------------------------------------------------------------------------------------
# AC2: metadata show=value (default), key and key_value change only the label
# --------------------------------------------------------------------------------------------------------------------
METADATA_PAIRS = [(category, unit) for category in METADATA_CATEGORIES for unit in ALLOWED_UNITS[category]]


@pytest.mark.parametrize(("category", "unit"), METADATA_PAIRS)
def test_ac2_metadata_show_value_is_the_default(root: Path, category: str, unit: str):
    default = _counts(root, category, unit)
    assert _counts(root, category, unit, "value") == default
    assert default["items"]
    for entry in default["items"]:
        assert entry["label"] == entry["item"]


@pytest.mark.parametrize("show", ["key", "key_value"])
@pytest.mark.parametrize(("category", "unit"), METADATA_PAIRS)
def test_ac2_metadata_show_changes_only_the_label(root: Path, category: str, unit: str, show: str):
    default = _counts(root, category, unit)
    body = _counts(root, category, unit, show)
    key = KEY[category]
    label = (lambda value: key) if show == "key" else (lambda value: f"{key}: {value}")
    assert body["items"] == [{**entry, "label": label(entry["item"])} for entry in default["items"]]
    for field in ("total", "total_pages", "next_cursor", "previous_cursor"):
        assert body[field] == default[field]


@pytest.mark.parametrize(
    ("show", "labels"),
    [
        pytest.param("value", ["en", "fr"], id="value"),
        pytest.param("key", ["lang", "lang"], id="key"),
        pytest.param("key_value", ["lang: en", "lang: fr"], id="key_value"),
    ],
)
def test_ac2_document_lang_exact_labels(root: Path, show: str, labels: list[str]):
    body = _counts(root, "document_metadata", "document", show)
    assert body["items"] == [
        {"item": "en", "label": labels[0], "count": 2},
        {"item": "fr", "label": labels[1], "count": 1},
    ]
    assert body["items"] == _expected_items(_document_lang_items(show))


def test_ac2_annotation_sentiment_key_value_exact_items(root: Path):
    assert _counts(root, "annotation_metadata", "mention", "key_value")["items"] == [
        {"item": "pos", "label": "sentiment: pos", "count": 4},
        {"item": "neg", "label": "sentiment: neg", "count": 2},
        {"item": "neu", "label": "sentiment: neu", "count": 2},
    ]


def test_ac2_sentence_topic_key_exact_items(root: Path):
    assert _counts(root, "sentence_metadata", "sentence", "key")["items"] == [
        {"item": "sports", "label": "topic", "count": 3},
        {"item": "politics", "label": "topic", "count": 2},
        {"item": "weather", "label": "topic", "count": 1},
    ]


# --------------------------------------------------------------------------------------------------------------------
# AC3: topic accepts only show=name; any other show value is a 422 ErrorDetail
# --------------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("unit", ALLOWED_UNITS["topic"])
def test_ac3_topic_show_name_is_the_default(root: Path, unit: str):
    default = _counts(root, "topic", unit)
    assert default["items"]
    assert _counts(root, "topic", unit, "name") == default


def test_ac3_topic_show_name_exact_items(root: Path):
    assert _counts(root, "topic", "sentence", "name")["items"] == [
        {"item": "1", "label": "Politics", "count": 2},
        {"item": "2", "label": "Sports", "count": 2},
    ]


INVALID_SHOWS = [
    *((category, show) for category in SHOWS for show in EVERY_SHOW if show not in SHOWS[category]),
    *((category, bad) for category in SHOWS for bad in ("foo", "", "NODE", "Value", "key value", "node:content")),
]


@pytest.mark.parametrize(
    ("category", "show"), [pytest.param(c, s, id=f"{c}-show={s or 'empty'}") for c, s in INVALID_SHOWS]
)
def test_ac3_counts_show_not_allowed_for_the_category_returns_422(root: Path, category: str, show: str):
    metadata = FakeMetadataRepository()
    ontology = FakeOntologyRepository()
    unit = ALLOWED_UNITS[category][-1]
    response = _get(root, COUNTS_URL, _counts_params(category, unit, show), metadata=metadata, ontology=ontology)
    _assert_validation_error(response)
    assert metadata.calls == []
    assert ontology.calls == 0


@pytest.mark.parametrize(
    ("category", "show"),
    [
        pytest.param("topic", "node", id="topic-node"),
        pytest.param("node", "value", id="node-value"),
        pytest.param("annotation_metadata", "content", id="annotation_metadata-content"),
        pytest.param("document_metadata", "name", id="document_metadata-name"),
    ],
)
def test_ac3_counts_invalid_show_detail_names_show(root: Path, category: str, show: str):
    unit = ALLOWED_UNITS[category][-1]
    detail = _assert_validation_error(_get(root, COUNTS_URL, _counts_params(category, unit, show)))
    assert "show" in detail


# --------------------------------------------------------------------------------------------------------------------
# AC4: co-occurrence row_show and col_show, per axis
# --------------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("row", "col"),
    [
        pytest.param(("node", "content"), ("document_metadata", "key_value"), id="content-x-lang-key_value"),
        pytest.param(("node", "node_content"), ("node", "node"), id="node_content-x-node"),
        pytest.param(("document_metadata", "key"), ("node", "node_content"), id="lang-key-x-node_content"),
        pytest.param(("node", "content"), ("node", "content"), id="content-x-content"),
    ],
)
def test_ac4_each_axis_equals_counts_with_the_same_show(root: Path, row: tuple[str, str], col: tuple[str, str]):
    body = _ok(root, COOC_URL, _cooc_params(row, col, "document"))
    assert body["rows"] == _counts(root, row[0], "document", row[1])
    assert body["columns"] == _counts(root, col[0], "document", col[1])


def _unit_items(category: str, show: str, unit: str) -> dict[Any, dict[str, str]]:
    if category == "node":
        return _node_unit_items(unit, show)
    assert (category, unit) == ("document_metadata", "document")
    return _document_lang_items(show)


@pytest.mark.parametrize(
    ("row", "col"),
    [
        pytest.param(("node", "content"), ("document_metadata", "key_value"), id="content-x-lang-key_value"),
        pytest.param(("node", "node_content"), ("node", "content"), id="node_content-x-content"),
        pytest.param(("document_metadata", "key"), ("node", "node_content"), id="lang-key-x-node_content"),
    ],
)
def test_ac4_cells_are_keyed_by_axis_items(root: Path, row: tuple[str, str], col: tuple[str, str]):
    body = _ok(root, COOC_URL, _cooc_params(row, col, "document"))
    row_units = _unit_items(*row, "document")
    col_units = _unit_items(*col, "document")
    assert body["rows"]["items"] == _expected_items(row_units)
    assert body["columns"]["items"] == _expected_items(col_units)
    assert body["cells"] == _expected_cells(row_units, col_units, _items(body["rows"]), _items(body["columns"]))


def test_ac4_content_x_lang_key_value_exact(root: Path):
    body = _ok(root, COOC_URL, _cooc_params(("node", "content"), ("document_metadata", "key_value"), "document"))
    assert body["columns"]["items"] == [
        {"item": "en", "label": "lang: en", "count": 2},
        {"item": "fr", "label": "lang: fr", "count": 1},
    ]
    cells = {(cell["row"], cell["column"]): cell["count"] for cell in body["cells"]}
    assert cells == {
        ("Barack Obama", "en"): 2,
        ("Acme", "fr"): 1,
        ("Bombing", "fr"): 1,
        ("Michelle", "fr"): 1,
        ("Obama", "en"): 1,
        ("Re: Summit", "en"): 1,
    }


@pytest.mark.parametrize("unit", UNITS)
def test_ac4_node_content_cells_use_path_colon_value_items(root: Path, unit: str):
    params = _cooc_params(("node", "node_content"), ("node", None), unit, ("row_nodes", PERSON), ("col_nodes", ORG))
    body = _ok(root, COOC_URL, params)
    rows = _items(body["rows"])
    assert set(rows) == set(_items(_counts(root, "node", unit, "node_content", [PERSON])))
    assert body["cells"] == _expected_cells(
        _node_unit_items(unit, "node_content", [PERSON]), _node_unit_items(unit, "node", [ORG]), rows, [ORG]
    )
    for cell in body["cells"]:
        assert cell["row"] in rows
        assert ":" in cell["row"]


@pytest.mark.parametrize("unit", UNITS)
def test_ac4_cell_keyed_by_node_content_item_with_a_colon_value(root: Path, unit: str):
    params = _cooc_params(("node", "node_content"), ("node", "content"), unit, ("row_nodes", ATTACK))
    body = _ok(root, COOC_URL, params)
    assert f"{ATTACK}:Re: Summit" in _items(body["rows"])
    assert "Re: Summit" in _items(body["columns"])
    cells = {(cell["row"], cell["column"]): cell["count"] for cell in body["cells"]}
    assert cells[(f"{ATTACK}:Re: Summit", "Re: Summit")] == 1
    # a11 (Barack Obama under Attack) shares d3 s1 with the Re: Summit mention.
    shared = 0 if unit == "mention" else 1
    assert cells.get((f"{ATTACK}:Re: Summit", "Barack Obama"), 0) == shared
    assert body["cells"] == _expected_cells(
        _node_unit_items(unit, "node_content", [ATTACK]),
        _node_unit_items(unit, "content"),
        _items(body["rows"]),
        _items(body["columns"]),
    )


def test_ac4_node_content_with_a_colon_value_x_lang(root: Path):
    params = _cooc_params(
        ("node", "node_content"), ("document_metadata", "key_value"), "document", ("row_nodes", ATTACK)
    )
    body = _ok(root, COOC_URL, params)
    assert body["rows"]["items"] == [
        {"item": f"{ATTACK}:Barack Obama", "label": "Attack: Barack Obama", "count": 1},
        {"item": f"{ATTACK}:Bombing", "label": "Attack: Bombing", "count": 1},
        {"item": f"{ATTACK}:Re: Summit", "label": "Attack: Re: Summit", "count": 1},
    ]
    cells = {(cell["row"], cell["column"]): cell["count"] for cell in body["cells"]}
    assert cells == {
        (f"{ATTACK}:Barack Obama", "en"): 1,
        (f"{ATTACK}:Bombing", "fr"): 1,
        (f"{ATTACK}:Re: Summit", "en"): 1,
    }


def test_ac4_omitted_axis_show_is_todays_behaviour(root: Path):
    with_default = _ok(root, COOC_URL, _cooc_params(("node", "node"), ("document_metadata", "value"), "document"))
    omitted = _ok(root, COOC_URL, _cooc_params(("node", None), ("document_metadata", None), "document"))
    assert with_default == omitted


def test_ac4_topic_axis_accepts_only_name(root: Path):
    body = _ok(root, COOC_URL, _cooc_params(("topic", "name"), ("node", "content"), "sentence"))
    assert body["rows"] == _counts(root, "topic", "sentence")


@pytest.mark.parametrize("axis", ["row", "col"])
@pytest.mark.parametrize(
    ("category", "show"),
    [
        pytest.param("topic", "node", id="topic-node"),
        pytest.param("topic", "value", id="topic-value"),
        pytest.param("node", "value", id="node-value"),
        pytest.param("node", "name", id="node-name"),
        pytest.param("document_metadata", "content", id="document_metadata-content"),
        pytest.param("document_metadata", "node_content", id="document_metadata-node_content"),
        pytest.param("node", "foo", id="node-foo"),
        pytest.param("document_metadata", "", id="document_metadata-empty"),
    ],
)
def test_ac4_cooccurrence_invalid_axis_show_returns_422(root: Path, axis: str, category: str, show: str):
    other = ("node", None)
    unit = "document"
    row, col = ((category, show), other) if axis == "row" else (other, (category, show))
    metadata = FakeMetadataRepository()
    ontology = FakeOntologyRepository()
    response = _get(root, COOC_URL, _cooc_params(row, col, unit), metadata=metadata, ontology=ontology)
    detail = _assert_validation_error(response)
    assert f"{axis}_show" in detail or f"{axis} axis" in detail
    assert metadata.calls == []
    assert ontology.calls == 0


def test_ac4_cooccurrence_rejects_plain_show(root: Path):
    params = [*_cooc_params(("node", None), ("node", None), "document"), ("show", "content")]
    _assert_validation_error(_get(root, COOC_URL, params))
