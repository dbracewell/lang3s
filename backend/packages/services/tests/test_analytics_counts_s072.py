"""Story 072-analytics-counts-mentions-sentences-documents: counts show mentions, sentences and documents, and a
``node`` grouping counts only annotations mapped to the ontology.

Contract under test, through ``GET /analytics/annotations/counts`` (``lang3s.services.domain.analytics``):

- Each row holds the ``group_by`` columns, in order, then ``mention_count`` (annotations), ``sentence_count``
  (distinct ``(document_id, sentence_id)`` pairs) and ``document_count`` (distinct ``document_id``), all JSON integers.
  There is no ``count`` key.
- A ``sentence_id`` is unique only within its document, repeated mentions in one sentence count once, and ids holding
  ``:`` never merge two sentences.
- Rows are sorted by ``mention_count`` descending, then the ``group_by`` columns ascending with nulls last; ``limit``
  applies after sorting.
- With ``node`` in ``group_by`` (with or without ``node_depth``), annotations whose mapping is null or unmapped are
  left out: no row has a null ``node``, and with no mappings at all there are no rows.
- ``GET /analytics/annotations/cooccurrence`` keeps its ``item_a``, ``item_b``, ``count`` rows, and a grouping
  without ``node`` keeps its null group.

Fixture (one published job, ``annotations/job-1/part.parquet``; ``(document_id, sentence_id, type, value, mapping)``)::

    d1 s0 entity Alice entity:person      d2 s1 event  bomb  event:attack
    d1 s0 entity Alice entity:person      d3 s0 entity Paris entity:loc     (not mapped)
    d1 s1 entity Obama entity:politician  d3 s0 entity Paris entity:loc     (not mapped)
    d2 s0 entity Obama entity:politician  d3 s1 token  the   None
    d2 s0 entity Acme  entity:org         d1 s1 token  the   None
                                          d3 s0 entity Bob   entity:person

Mappings: ``entity:person -> ALL.Entity.Person``, ``entity:politician -> ALL.Entity.Person.Politician``,
``entity:org -> ALL.Entity.Organization``, ``event:attack -> ALL.Event.Attack``. 7 of the 11 annotations are mapped.

Parquet files live in ``tmp_path``; the ontology repository is a fake. No models, GPU, network or database are used.
"""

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
from lang3s.services.domain.analytics.repository import AnalyticsRepository, get_analytics_repository
from lang3s.services.domain.analytics.router import analytics_router
from lang3s.services.domain.analytics.snapshots import ANNOTATION_SCHEMA
from lang3s.services.domain.ontology import schemas as ontology_schemas
from lang3s.services.domain.ontology.router import get_ontology_repository

USER = AuthedUser(user_id="user-1", role="user", permissions={})
COUNTS_URL = "/analytics/annotations/counts"
COOCCURRENCE_URL = "/analytics/annotations/cooccurrence"
COUNT_KEYS = ["mention_count", "sentence_count", "document_count"]

PERSON = "ALL.Entity.Person"
POLITICIAN = "ALL.Entity.Person.Politician"
ORG = "ALL.Entity.Organization"
ATTACK = "ALL.Event.Attack"

FixtureRow = tuple[str, str, str, str, str | None]
MappingRow = tuple[str, int, str]

ROWS: list[FixtureRow] = [
    ("d1", "s0", "entity", "Alice", "entity:person"),
    ("d1", "s0", "entity", "Alice", "entity:person"),
    ("d1", "s1", "entity", "Obama", "entity:politician"),
    ("d2", "s0", "entity", "Obama", "entity:politician"),
    ("d2", "s0", "entity", "Acme", "entity:org"),
    ("d2", "s1", "event", "bomb", "event:attack"),
    ("d3", "s0", "entity", "Paris", "entity:loc"),
    ("d3", "s0", "entity", "Paris", "entity:loc"),
    ("d3", "s1", "token", "the", None),
    ("d1", "s1", "token", "the", None),
    ("d3", "s0", "entity", "Bob", "entity:person"),
]

MAPPINGS: list[MappingRow] = [
    ("entity:person", 2, PERSON),
    ("entity:politician", 3, POLITICIAN),
    ("entity:org", 4, ORG),
    ("event:attack", 5, ATTACK),
]


class FakeOntologyRepository:
    """Stands in for ``OntologyRepository``: the counts and co-occurrence routes read the mapping rows from it."""

    def __init__(self, rows: Sequence[MappingRow] = MAPPINGS) -> None:
        self.rows = list(rows)

    async def mapping_nodes(self) -> list[Any]:
        return [ontology_schemas.MappingNode(*row) for row in self.rows]

    async def subtree_mappings(self, path: str) -> list[str] | None:
        return None


def _write(root: Path, rows: list[FixtureRow]) -> Path:
    columns: dict[str, list[Any]] = {name: [] for name in ANNOTATION_SCHEMA.names}
    for i, (document_id, sentence_id, type_, value, mapping) in enumerate(rows):
        columns["annotation_id"].append(f"a{i}")
        columns["document_id"].append(document_id)
        columns["sentence_id"].append(sentence_id)
        columns["type"].append(type_)
        columns["value"].append(value)
        columns["mapping"].append(mapping)
        columns["content"].append(value)
        columns["normalized"].append(value)
        columns["metadata_json"].append("{}")
        columns["source"].append(None)
    path = root / "annotations" / "job-1" / "part.parquet"
    path.parent.mkdir(parents=True, exist_ok=True)
    pq.write_table(pa.Table.from_pydict(columns, schema=ANNOTATION_SCHEMA), path)
    return root


@pytest.fixture
def root(tmp_path: Path) -> Path:
    return _write(tmp_path, ROWS)


def _client(root: Path, mappings: Sequence[MappingRow] = MAPPINGS) -> TestClient:
    app = FastAPI()

    @app.exception_handler(CodedException)
    async def _coded(request: Request, exc: CodedException):
        return await global_coded_exception_handler(request, exc)

    app.add_exception_handler(RequestValidationError, validation_exception_handler)  # type: ignore[arg-type]
    app.include_router(analytics_router)
    app.dependency_overrides[require_auth] = lambda: USER
    repo = AnalyticsRepository(root)
    app.dependency_overrides[get_analytics_repository] = lambda: repo
    ontology = FakeOntologyRepository(mappings)
    app.dependency_overrides[get_ontology_repository] = lambda: ontology
    return TestClient(app, raise_server_exceptions=False)


def _counts(root: Path, group_by: Sequence[str], mappings: Sequence[MappingRow] = MAPPINGS, **params: str) -> Any:
    response = _client(root, mappings).get(COUNTS_URL, params=[*(("group_by", g) for g in group_by), *params.items()])
    assert response.status_code == 200, response.text
    return response.json()["rows"]


def _c(mentions: int, sentences: int, documents: int) -> dict[str, int]:
    return {"mention_count": mentions, "sentence_count": sentences, "document_count": documents}


# --------------------------------------------------------------------------------------------------------------------
# AC1: group columns then mention_count, sentence_count and document_count, all JSON ints; no count key
# --------------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("group_by", [["type"], ["value", "type"], ["node", "mapping"]])
def test_s072_ac1_route_rows_are_group_columns_then_the_three_int_counts(root: Path, group_by: list[str]):
    rows = _counts(root, group_by)

    assert rows
    for row in rows:
        assert list(row) == [*group_by, *COUNT_KEYS]
        assert "count" not in row
        assert all(type(row[key]) is int for key in COUNT_KEYS)


def test_s072_ac1_route_counts_by_type(root: Path):
    # entity: 8 rows in sentences d1/s0, d1/s1, d2/s0, d3/s0 of d1, d2, d3; token: d3/s1, d1/s1; event: d2/s1.
    assert _counts(root, ["type"]) == [
        {"type": "entity", **_c(8, 4, 3)},
        {"type": "token", **_c(2, 2, 2)},
        {"type": "event", **_c(1, 1, 1)},
    ]


# --------------------------------------------------------------------------------------------------------------------
# AC2: sentences are (document_id, sentence_id) pairs; documents are distinct
# --------------------------------------------------------------------------------------------------------------------
SENTENCE_ROWS: list[FixtureRow] = [
    # The same sentence_id in two documents: two sentences.
    ("d1", "0", "entity", "same-id", None),
    ("d2", "0", "entity", "same-id", None),
    # Three mentions in one sentence: one sentence.
    ("d3", "5", "entity", "repeat", None),
    ("d3", "5", "entity", "repeat", None),
    ("d3", "5", "entity", "repeat", None),
    # ("a:b", "c") and ("a", "b:c") would both join to "a:b:c" with a plain ":" separator.
    ("a:b", "c", "entity", "colon", None),
    ("a", "b:c", "entity", "colon", None),
    # Four sentences in two documents.
    ("d4", "0", "entity", "docs", None),
    ("d4", "1", "entity", "docs", None),
    ("d4", "2", "entity", "docs", None),
    ("d5", "0", "entity", "docs", None),
]


def test_s072_ac2_route_counts_sentences_per_document_and_distinct_documents(tmp_path: Path):
    root = _write(tmp_path, SENTENCE_ROWS)

    assert _counts(root, ["value"]) == [
        {"value": "docs", **_c(4, 4, 2)},
        {"value": "repeat", **_c(3, 1, 1)},
        {"value": "colon", **_c(2, 2, 2)},
        {"value": "same-id", **_c(2, 2, 2)},
    ]


def test_s072_ac2_route_sentence_and_document_counts_span_the_whole_group(tmp_path: Path):
    # All 11 rows are one type: 9 sentences (d1/0, d2/0, d3/5, a:b/c, a/b:c, d4/0, d4/1, d4/2, d5/0) in 7 documents
    # (d1, d2, d3, a:b, a, d4, d5).
    root = _write(tmp_path, SENTENCE_ROWS)

    assert _counts(root, ["type"]) == [{"type": "entity", **_c(11, 9, 7)}]


# --------------------------------------------------------------------------------------------------------------------
# AC3: mention_count desc, then group columns asc with nulls last; limit after sorting
# --------------------------------------------------------------------------------------------------------------------
MAPPING_ROWS = [
    {"mapping": "entity:person", **_c(3, 2, 2)},
    # Three groups tie on 2 mentions: ascending, with the null mapping (the two tokens) last.
    {"mapping": "entity:loc", **_c(2, 1, 1)},
    {"mapping": "entity:politician", **_c(2, 2, 2)},
    {"mapping": None, **_c(2, 2, 2)},
    {"mapping": "entity:org", **_c(1, 1, 1)},
    {"mapping": "event:attack", **_c(1, 1, 1)},
]


def test_s072_ac3_route_sorts_by_mention_count_then_group_columns_with_nulls_last(root: Path):
    # entity:loc has more mentions than sentences, entity:politician as many: the sort uses mentions only.
    assert _counts(root, ["mapping"]) == MAPPING_ROWS


@pytest.mark.parametrize("limit", [1, 3, 4])
def test_s072_ac3_route_limit_applies_after_sorting(root: Path, limit: int):
    assert _counts(root, ["mapping"], limit=str(limit)) == MAPPING_ROWS[:limit]


# --------------------------------------------------------------------------------------------------------------------
# AC4: grouping by node leaves out null and unmapped mappings; no mappings -> no rows
# --------------------------------------------------------------------------------------------------------------------
def test_s072_ac4_route_node_grouping_leaves_out_null_and_unmapped_mappings(root: Path):
    # Paris (entity:loc, unmapped) and the tokens (null mapping) are left out.
    assert _counts(root, ["node"]) == [
        {"node": PERSON, **_c(3, 2, 2)},
        {"node": POLITICIAN, **_c(2, 2, 2)},
        {"node": ORG, **_c(1, 1, 1)},
        {"node": ATTACK, **_c(1, 1, 1)},
    ]


def test_s072_ac4_route_node_with_other_columns_has_no_null_node(root: Path):
    rows = _counts(root, ["type", "node", "mapping"])

    assert all(row["node"] is not None for row in rows)
    assert {row["mapping"] for row in rows} == {"entity:person", "entity:politician", "entity:org", "event:attack"}
    assert sum(row["mention_count"] for row in rows) == 7


def test_s072_ac4_route_node_grouping_keeps_mapped_rows_with_a_null_secondary_column(root: Path):
    # Every fixture annotation has a null source. The mapped ones stay, grouped under source None; Paris (unmapped)
    # and the tokens (null mapping) are still left out.
    assert _counts(root, ["node", "source"]) == [
        {"node": PERSON, "source": None, **_c(3, 2, 2)},
        {"node": POLITICIAN, "source": None, **_c(2, 2, 2)},
        {"node": ORG, "source": None, **_c(1, 1, 1)},
        {"node": ATTACK, "source": None, **_c(1, 1, 1)},
    ]


@pytest.mark.parametrize("group_by", [["node"], ["type", "node"]])
def test_s072_ac4_route_no_mappings_gives_no_rows(root: Path, group_by: list[str]):
    assert _counts(root, group_by, mappings=[]) == []


# --------------------------------------------------------------------------------------------------------------------
# AC5: node_depth also leaves out unmapped annotations; rolled-up counts sum only mapped annotations
# --------------------------------------------------------------------------------------------------------------------
def test_s072_ac5_route_depth_two_rolls_up_only_mapped_annotations(root: Path):
    # ALL.Entity: Alice x2, Obama x2, Acme, Bob in sentences d1/s0, d1/s1, d2/s0, d3/s0 of d1, d2, d3.
    assert _counts(root, ["node"], node_depth="2") == [
        {"node": "ALL.Entity", **_c(6, 4, 3)},
        {"node": "ALL.Event", **_c(1, 1, 1)},
    ]


def test_s072_ac5_route_depth_one_is_one_row_of_the_mapped_annotations(root: Path):
    # The 7 mapped annotations sit in d1/s0, d1/s1, d2/s0, d2/s1, d3/s0 of d1, d2, d3.
    assert _counts(root, ["node"], node_depth="1") == [{"node": "ALL", **_c(7, 5, 3)}]


@pytest.mark.parametrize("depth", ["1", "2", "3", "10"])
def test_s072_ac5_route_rolled_up_counts_sum_only_mapped_annotations(root: Path, depth: str):
    rows = _counts(root, ["node"], node_depth=depth)

    assert all(row["node"] is not None for row in rows)
    assert sum(row["mention_count"] for row in rows) == 7


def test_s072_ac5_route_no_mappings_with_node_depth_gives_no_rows(root: Path):
    assert _counts(root, ["node"], mappings=[], node_depth="2") == []


# --------------------------------------------------------------------------------------------------------------------
# AC6: co-occurrence is unchanged; grouping without node keeps null groups
# --------------------------------------------------------------------------------------------------------------------
def test_s072_ac6_route_cooccurrence_rows_keep_item_a_item_b_and_count(root: Path):
    # Sentences with two distinct values: d1/s1 (Obama, the), d2/s0 (Obama, Acme) and d3/s0 (Paris, Bob).
    response = _client(root).get(COOCCURRENCE_URL, params={"by": "value"})

    assert response.status_code == 200, response.text
    rows = response.json()["rows"]
    assert rows == [
        {"item_a": "Acme", "item_b": "Obama", "count": 1},
        {"item_a": "Bob", "item_b": "Paris", "count": 1},
        {"item_a": "Obama", "item_b": "the", "count": 1},
    ]
    assert all(list(row) == ["item_a", "item_b", "count"] for row in rows)


def test_s072_ac6_route_grouping_without_node_keeps_the_null_group(root: Path):
    rows = _counts(root, ["mapping"])

    null_row = {"mapping": None, **_c(2, 2, 2)}
    assert null_row in rows
    # Within its mention_count tie, the null group sorts after every non-null mapping.
    tied = [row for row in rows if row["mention_count"] == null_row["mention_count"]]
    assert tied[-1] == null_row
    assert len(tied) > 1
    assert all(row["mapping"] is not None for row in tied[:-1])


def test_s072_ac6_route_grouping_without_node_ignores_the_mappings(root: Path):
    # Without node, the ontology mappings do not drop anything: all 11 annotations are counted.
    assert _counts(root, ["type"], mappings=[]) == _counts(root, ["type"])
    assert sum(row["mention_count"] for row in _counts(root, ["type"])) == len(ROWS)
