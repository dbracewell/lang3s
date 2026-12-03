"""Story 066-analytics-ontology-rollup-depth: roll counts grouped by ontology node up to a level of the ontology.

Interface under test (agreed design), under ``lang3s.services.domain.analytics``:

- ``schemas.AnnotationCountsQuery`` gains ``node_depth: int | None`` (``ge=1``, ``le=10``, default ``None``). A model
  validator rejects it when ``"node"`` is not in ``group_by``.
- ``queries.rollup_node(table, depth) -> ir.Table``: a pure Ibis builder that replaces the ``node`` column with its
  first ``depth`` dot-separated labels. Shorter paths are unchanged and ``null`` stays ``null``. No I/O.
- ``repository.AnalyticsRepository.annotation_counts`` applies ``rollup_node`` after ``queries.with_node`` and before
  ``queries.counts`` when ``query.node_depth`` is set. ``with_node`` drops annotations with no node, so no row has a
  null ``node``. Each row holds the group columns then ``mention_count``, ``sentence_count``
  and ``document_count``. The router is unchanged.

Fixture data (``annotations/job-N/part.parquet``; tuples are ``(type, value, mapping, source)`` x count)::

    job 1: (entity, Obama, entity:politician, ner) x2, (entity, Alice, entity:person, ner) x1,
           (entity, Acme, entity:org, gliner) x1, (event, bomb, event:attack, ner) x3,
           (token, the, None, None) x2, (entity, Paris, entity:loc, ner) x1                    -> 10 rows
    job 2: (thing, x, root:all, None) x1, (entity, Bob, entity:person, gliner) x1             -> 2 rows

Mappings: ``entity:politician -> ALL.Entity.Person.Politician``, ``entity:person -> ALL.Entity.Person``,
``entity:org -> ALL.Entity.Organization``, ``event:attack -> ALL.Event.Attack`` and ``root:all -> ALL``.
``entity:loc`` is not mapped, so it is dropped with the tokens when grouping by node. Row ``i`` of job ``N`` sits in
sentence ``jN-s{i}`` of document ``jN-d{i % 2}``, so every row is its own sentence (``sentence_count ==
mention_count``).

Parquet files live in ``tmp_path``; the ontology repository is a fake. No models, GPU, network or database are used.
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

from lang3s.services.apps.main import app as main_app
from lang3s.services.apps.main import global_coded_exception_handler, validation_exception_handler
from lang3s.services.common.exceptions import CodedException, ErrorDetail
from lang3s.services.common.security import AuthedUser, require_auth
from lang3s.services.domain.analytics import queries, schemas
from lang3s.services.domain.analytics.repository import AnalyticsRepository, get_analytics_repository
from lang3s.services.domain.analytics.router import analytics_router
from lang3s.services.domain.analytics.snapshots import ANNOTATION_SCHEMA
from lang3s.services.domain.ontology import schemas as ontology_schemas
from lang3s.services.domain.ontology.router import get_ontology_repository

USER = AuthedUser(user_id="user-1", role="user", permissions={})
URL = "/analytics/annotations/counts"

POLITICIAN = "ALL.Entity.Person.Politician"
PERSON = "ALL.Entity.Person"
ORG = "ALL.Entity.Organization"
ATTACK = "ALL.Event.Attack"
ENTITY = "ALL.Entity"
# Mappings of the ALL.Entity subtree (story 065 ``node`` filter). entity:loc is not in the ontology.
ENTITY_SUBTREE = ["entity:person", "entity:org", "entity:politician"]

Spec = list[tuple[str | None, str | None, str | None, str | None, int]]
MappingRow = tuple[str, int, str]

JOBS: dict[int, Spec] = {
    1: [
        ("entity", "Obama", "entity:politician", "ner", 2),
        ("entity", "Alice", "entity:person", "ner", 1),
        ("entity", "Acme", "entity:org", "gliner", 1),
        ("event", "bomb", "event:attack", "ner", 3),
        ("token", "the", None, None, 2),
        ("entity", "Paris", "entity:loc", "ner", 1),
    ],
    2: [
        ("thing", "x", "root:all", None, 1),
        ("entity", "Bob", "entity:person", "gliner", 1),
    ],
}

MAPPINGS: list[MappingRow] = [
    ("root:all", 1, "ALL"),
    ("entity:person", 2, PERSON),
    ("entity:org", 3, ORG),
    ("entity:politician", 4, POLITICIAN),
    ("event:attack", 5, ATTACK),
]

# group_by=["node"] with no rollup: every full mapped path, sorted by mention_count desc then node asc.
UNROLLED = [
    {"node": ATTACK, "mention_count": 3, "sentence_count": 3, "document_count": 2},
    {"node": PERSON, "mention_count": 2, "sentence_count": 2, "document_count": 2},
    {"node": POLITICIAN, "mention_count": 2, "sentence_count": 2, "document_count": 2},
    {"node": "ALL", "mention_count": 1, "sentence_count": 1, "document_count": 1},
    {"node": ORG, "mention_count": 1, "sentence_count": 1, "document_count": 1},
]


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


# --------------------------------------------------------------------------------------------------------------------
# Fixture helpers
# --------------------------------------------------------------------------------------------------------------------
def _write_parquet(path: Path, job_id: int, spec: Spec) -> None:
    columns: dict[str, list[Any]] = {name: [] for name in ANNOTATION_SCHEMA.names}
    i = 0
    for type_, value, mapping, source, n in spec:
        for _ in range(n):
            columns["annotation_id"].append(f"j{job_id}-a{i}")
            columns["document_id"].append(f"j{job_id}-d{i % 2}")
            columns["sentence_id"].append(f"j{job_id}-s{i}")
            columns["type"].append(type_)
            columns["value"].append(value)
            columns["mapping"].append(mapping)
            columns["content"].append(f"content {i}")
            columns["normalized"].append(f"normalized {i}")
            columns["metadata_json"].append("{}")
            columns["source"].append(source)
            i += 1
    path.parent.mkdir(parents=True, exist_ok=True)
    pq.write_table(pa.Table.from_pydict(columns, schema=ANNOTATION_SCHEMA), path)


@pytest.fixture
def root(tmp_path: Path) -> Path:
    for job_id, spec in JOBS.items():
        _write_parquet(tmp_path / "annotations" / f"job-{job_id}" / "part.parquet", job_id, spec)
    return tmp_path


async def _counts(root: Path, mapping_nodes: Sequence[MappingRow] = MAPPINGS, **kwargs: Any) -> list[dict[str, Any]]:
    query = schemas.AnnotationCountsQuery(**kwargs)
    response = await AnalyticsRepository(root).annotation_counts(query, mapping_nodes)
    return response.rows


class FakeOntologyRepository:
    """Stands in for ``OntologyRepository``."""

    def __init__(self, rows: Sequence[MappingRow] = MAPPINGS, subtrees: dict[str, list[str]] | None = None) -> None:
        self.rows = list(rows)
        self.subtrees = dict(subtrees or {})
        self.calls = 0
        self.subtree_calls: list[str] = []

    async def mapping_nodes(self) -> list[Any]:
        self.calls += 1
        return [ontology_schemas.MappingNode(*row) for row in self.rows]

    async def subtree_mappings(self, path: str) -> list[str] | None:
        self.subtree_calls.append(path)
        return self.subtrees.get(path)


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
    return TestClient(app, raise_server_exceptions=False)


def _get(client: TestClient, group_by: Sequence[str], **params: str) -> Any:
    return client.get(URL, params=[*(("group_by", g) for g in group_by), *params.items()])


def _assert_error_detail(response: Any, code: int) -> dict[str, Any]:
    assert response.status_code == code, response.text
    body = response.json()
    ErrorDetail.model_validate(body)
    assert body["code"] == code
    assert isinstance(body["detail"], str) and body["detail"]
    return body


def _node_table(nodes: list[str | None]) -> Any:
    return ibis.memtable(
        {
            "annotation_id": [f"a{i}" for i in range(len(nodes))],
            "type": ["entity"] * len(nodes),
            "node": nodes,
        },
        schema={"annotation_id": "string", "type": "string", "node": "string"},
    )


def _execute(table: Any) -> list[dict[str, Any]]:
    return ibis.duckdb.connect().to_pyarrow(table).to_pylist()


# --------------------------------------------------------------------------------------------------------------------
# AC1: node_depth is an optional integer from 1 to 10, allowed only with group_by node (schema)
# --------------------------------------------------------------------------------------------------------------------
def test_ac1_node_depth_defaults_to_none():
    assert "node_depth" in schemas.AnnotationCountsQuery.model_fields
    assert schemas.AnnotationCountsQuery(group_by=["node"]).node_depth is None  # pyright: ignore[reportArgumentType]


@pytest.mark.parametrize("depth", [1, 2, 10])
def test_ac1_node_depth_accepts_1_to_10_with_group_by_node(depth: int):
    query = schemas.AnnotationCountsQuery(group_by=["type", "node"], node_depth=depth)  # pyright: ignore[reportArgumentType]
    assert query.node_depth == depth


@pytest.mark.parametrize(
    ("group_by", "depth"),
    [(["node"], 0), (["node"], 11), (["node"], -1), (["type"], 2), (["type", "mapping"], 1)],
)
def test_ac1_node_depth_rejects_out_of_range_or_missing_node(group_by: list[str], depth: int):
    with pytest.raises(ValueError, match="node_depth"):
        schemas.AnnotationCountsQuery(group_by=group_by, node_depth=depth)  # pyright: ignore[reportArgumentType]


# --------------------------------------------------------------------------------------------------------------------
# AC1: 422 with an ErrorDetail through the route
# --------------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("group_by", "depth"),
    [
        (["type"], "2"),  # node_depth without node
        (["type", "source"], "1"),  # node_depth without node, several group_by values
        (["node"], "0"),
        (["node"], "11"),
        (["node"], "-3"),
        (["node"], "abc"),
        (["node"], "2.5"),
        (["node"], ""),
    ],
)
def test_ac1_route_rejects_invalid_node_depth_with_error_detail(root: Path, group_by: list[str], depth: str):
    ontology = FakeOntologyRepository()
    body = _assert_error_detail(_get(_client(root, ontology), group_by, node_depth=depth), 422)
    assert body["reason"] == "validation_error"
    assert "node_depth" in body["detail"]
    assert ontology.calls == 0


def test_ac1_route_accepts_node_depth_with_node(root: Path):
    response = _get(_client(root), ["node"], node_depth="2")
    assert response.status_code == 200, response.text
    assert response.json() == {
        "rows": [
            {"node": "ALL.Entity", "mention_count": 5, "sentence_count": 5, "document_count": 3},
            {"node": "ALL.Event", "mention_count": 3, "sentence_count": 3, "document_count": 2},
            {"node": "ALL", "mention_count": 1, "sentence_count": 1, "document_count": 1},
        ]
    }


def test_ac1_openapi_documents_node_depth_as_an_optional_integer_query_parameter():
    operation = main_app.openapi()["paths"][URL]["get"]
    (param,) = [p for p in operation["parameters"] if p["name"] == "node_depth"]
    assert param["in"] == "query"
    assert param["required"] is False
    (integer,) = [s for s in param["schema"]["anyOf"] if s.get("type") == "integer"]
    assert integer["minimum"] == 1
    assert integer["maximum"] == 10


# --------------------------------------------------------------------------------------------------------------------
# AC2: queries.rollup_node keeps the first depth labels; shorter paths and null are unchanged
# --------------------------------------------------------------------------------------------------------------------
def test_ac2_rollup_node_keeps_the_first_two_labels():
    nodes = [POLITICIAN, PERSON, ORG, ATTACK, "ALL", None]
    rows = _execute(queries.rollup_node(_node_table(nodes), 2))
    assert [row["node"] for row in rows] == ["ALL.Entity", "ALL.Entity", "ALL.Entity", "ALL.Event", "ALL", None]


def test_ac2_rollup_node_depth_one_keeps_only_the_root_label():
    rows = _execute(queries.rollup_node(_node_table([POLITICIAN, "ALL", "Other.X", None]), 1))
    assert [row["node"] for row in rows] == ["ALL", "ALL", "Other", None]


@pytest.mark.parametrize("depth", [4, 5, 10])
def test_ac2_rollup_node_deeper_than_the_path_keeps_the_full_path(depth: int):
    nodes = [POLITICIAN, PERSON, "ALL", None]
    rows = _execute(queries.rollup_node(_node_table(nodes), depth))
    assert [row["node"] for row in rows] == nodes


def test_ac2_rollup_node_splits_on_dots_not_characters():
    nodes = ["A.Bbbbbb.C", "Aaaaaa.B.C", "A_1.B_2.C_3"]
    rows = _execute(queries.rollup_node(_node_table(nodes), 2))
    assert [row["node"] for row in rows] == ["A.Bbbbbb", "Aaaaaa.B", "A_1.B_2"]


def test_ac2_rollup_node_keeps_every_column_and_row_and_returns_an_expression():
    table = _node_table([POLITICIAN, None, "ALL"])
    rolled = queries.rollup_node(table, 2)
    assert isinstance(rolled, ir.Table)
    assert rolled.columns == table.columns
    assert rolled.schema()["node"].is_string()
    rows = _execute(rolled)
    assert [(row["annotation_id"], row["type"]) for row in rows] == [
        ("a0", "entity"),
        ("a1", "entity"),
        ("a2", "entity"),
    ]


# --------------------------------------------------------------------------------------------------------------------
# AC2 / AC3: counts roll up through the repository; sums, null group, sorting and limit
# --------------------------------------------------------------------------------------------------------------------
@pytest.mark.anyio
async def test_ac2_without_node_depth_counts_are_unchanged(root: Path):
    assert await _counts(root, group_by=["node"]) == UNROLLED


@pytest.mark.anyio
async def test_ac2_ac3_depth_one_sums_every_mapped_path_into_the_root_and_drops_unmapped(root: Path):
    # The 9 mapped rows span both documents of job 1 and both of job 2.
    assert await _counts(root, group_by=["node"], node_depth=1) == [
        {"node": "ALL", "mention_count": 9, "sentence_count": 9, "document_count": 4},
    ]


@pytest.mark.anyio
async def test_ac2_ac3_depth_two_rolls_subtypes_into_their_category(root: Path):
    # Story example: Politician (2) and Person (2) both count as ALL.Entity, with Organization (1). ALL has one label
    # so it keeps its path. The unmapped rows are dropped, so there is no null group.
    assert await _counts(root, group_by=["node"], node_depth=2) == [
        {"node": "ALL.Entity", "mention_count": 5, "sentence_count": 5, "document_count": 3},
        {"node": "ALL.Event", "mention_count": 3, "sentence_count": 3, "document_count": 2},
        {"node": "ALL", "mention_count": 1, "sentence_count": 1, "document_count": 1},
    ]


@pytest.mark.anyio
async def test_ac3_depth_three_merges_a_parent_node_with_its_descendants(root: Path):
    assert await _counts(root, group_by=["node"], node_depth=3) == [
        {"node": PERSON, "mention_count": 4, "sentence_count": 4, "document_count": 3},
        {"node": ATTACK, "mention_count": 3, "sentence_count": 3, "document_count": 2},
        {"node": "ALL", "mention_count": 1, "sentence_count": 1, "document_count": 1},
        {"node": ORG, "mention_count": 1, "sentence_count": 1, "document_count": 1},
    ]


@pytest.mark.anyio
@pytest.mark.parametrize("depth", [4, 10])
async def test_ac2_depth_deeper_than_the_tree_keeps_every_path(root: Path, depth: int):
    assert await _counts(root, group_by=["node"], node_depth=depth) == UNROLLED


@pytest.mark.anyio
async def test_ac3_rolled_up_counts_sum_to_the_mapped_total(root: Path):
    # 9 of the 12 annotations are mapped; the 3 unmapped ones are dropped at every depth.
    for depth in (1, 2, 3, 10):
        rows = await _counts(root, group_by=["node"], node_depth=depth)
        assert sum(row["mention_count"] for row in rows) == 9
        assert all(
            type(row[key]) is int for row in rows for key in ("mention_count", "sentence_count", "document_count")
        )
        assert all(row["node"] is not None for row in rows)
        assert len({row["node"] for row in rows}) == len(rows)


@pytest.mark.anyio
async def test_ac3_limit_applies_after_the_rollup(root: Path):
    # Unrolled, ALL.Event.Attack (3) ranks first; only after summing does ALL.Entity (5) take the top row.
    assert (await _counts(root, group_by=["node"], limit=1))[0] == {
        "node": ATTACK,
        "mention_count": 3,
        "sentence_count": 3,
        "document_count": 2,
    }
    assert await _counts(root, group_by=["node"], node_depth=2, limit=2) == [
        {"node": "ALL.Entity", "mention_count": 5, "sentence_count": 5, "document_count": 3},
        {"node": "ALL.Event", "mention_count": 3, "sentence_count": 3, "document_count": 2},
    ]


@pytest.mark.anyio
async def test_ac3_rollup_combines_with_another_group_by_column(root: Path):
    rows = await _counts(root, group_by=["node", "type"], node_depth=2)
    assert rows == [
        {"node": "ALL.Entity", "type": "entity", "mention_count": 5, "sentence_count": 5, "document_count": 3},
        {"node": "ALL.Event", "type": "event", "mention_count": 3, "sentence_count": 3, "document_count": 2},
        {"node": "ALL", "type": "thing", "mention_count": 1, "sentence_count": 1, "document_count": 1},
    ]
    assert all(list(row) == ["node", "type", "mention_count", "sentence_count", "document_count"] for row in rows)


@pytest.mark.anyio
async def test_ac3_rollup_keeps_other_groups_apart(root: Path):
    # Persons from two sources stay in separate rows even though they share the rolled-up node. The unmapped
    # ner entity (Paris) is dropped.
    assert await _counts(root, group_by=["source", "node"], node_depth=2, type="entity") == [
        {"source": "ner", "node": "ALL.Entity", "mention_count": 3, "sentence_count": 3, "document_count": 2},
        {"source": "gliner", "node": "ALL.Entity", "mention_count": 2, "sentence_count": 2, "document_count": 2},
    ]


@pytest.mark.anyio
async def test_ac2_no_mappings_with_node_depth_returns_no_rows(root: Path):
    assert await _counts(root, [], group_by=["node"], node_depth=2) == []


@pytest.mark.anyio
async def test_ac2_no_published_files_return_no_rows_with_node_depth(tmp_path: Path):
    assert await _counts(tmp_path / "missing", group_by=["node"], node_depth=2) == []


# --------------------------------------------------------------------------------------------------------------------
# AC1 / AC3: node_depth combined with the story 065 ``node`` subtree filter
# --------------------------------------------------------------------------------------------------------------------
@pytest.mark.anyio
async def test_ac3_node_filter_then_rollup_keeps_only_the_subtree_rolled_up(root: Path):
    # Only Entity-subtree annotations remain (Obama x2, Alice, Bob, Acme); Paris (entity:loc) and the null-mapping
    # rows are filtered out, so there is no null group. Politician (2) rolls into Person (2).
    query = schemas.AnnotationCountsQuery(group_by=["node"], node=ENTITY, node_depth=3)  # pyright: ignore[reportArgumentType]
    response = await AnalyticsRepository(root).annotation_counts(query, MAPPINGS, node_mappings=ENTITY_SUBTREE)
    assert response.rows == [
        {"node": PERSON, "mention_count": 4, "sentence_count": 4, "document_count": 3},
        {"node": ORG, "mention_count": 1, "sentence_count": 1, "document_count": 1},
    ]


@pytest.mark.anyio
async def test_ac3_node_filter_then_rollup_to_the_filter_depth_is_one_row(root: Path):
    query = schemas.AnnotationCountsQuery(group_by=["node"], node=ENTITY, node_depth=2)  # pyright: ignore[reportArgumentType]
    response = await AnalyticsRepository(root).annotation_counts(query, MAPPINGS, node_mappings=ENTITY_SUBTREE)
    assert response.rows == [{"node": ENTITY, "mention_count": 5, "sentence_count": 5, "document_count": 3}]


def test_ac3_route_node_filter_with_node_depth_rolls_up_the_subtree(root: Path):
    ontology = FakeOntologyRepository(subtrees={ENTITY: ENTITY_SUBTREE})
    response = _get(_client(root, ontology), ["node"], node=ENTITY, node_depth="3")
    assert response.status_code == 200, response.text
    assert response.json() == {
        "rows": [
            {"node": PERSON, "mention_count": 4, "sentence_count": 4, "document_count": 3},
            {"node": ORG, "mention_count": 1, "sentence_count": 1, "document_count": 1},
        ]
    }
    assert ontology.subtree_calls == [ENTITY]
    assert ontology.calls == 1


def test_ac1_route_node_filter_does_not_satisfy_the_node_depth_group_by_requirement(root: Path):
    ontology = FakeOntologyRepository(subtrees={ENTITY: ENTITY_SUBTREE})
    body = _assert_error_detail(_get(_client(root, ontology), ["type"], node=ENTITY, node_depth="2"), 422)
    assert body["reason"] == "validation_error"
    assert "node_depth" in body["detail"]
    assert ontology.calls == 0
    assert ontology.subtree_calls == []
