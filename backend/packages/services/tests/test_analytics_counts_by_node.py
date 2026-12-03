"""Story 064-analytics-counts-by-ontology-node: count annotations by the ontology node their mapping belongs to.

Interface under test (agreed design), under ``lang3s.services.domain``:

- ``analytics.schemas.AnnotationGroupBy`` gains ``"node"`` (``group_by`` still takes 1 to 3 distinct values).
- ``ontology.schemas.MappingNode(NamedTuple)``: ``mapping: str``, ``node_id: int``, ``path: str``.
- ``ontology.repository.OntologyRepository.mapping_nodes() -> list[MappingNode]``: one SQLAlchemy ``Select`` of
  ``AnnotationOntologyMappingModel.mapping``, ``OntologyModel.id`` and ``OntologyModel.path`` (joined), run through
  ``self.session.execute``; the Ltree path comes back as ``str``.
- ``analytics.queries.with_node(table, rows) -> ir.Table``: inner joins an ``ibis.memtable`` of ``(mapping, node_id,
  path)`` rows on ``mapping`` and adds a string ``node`` column holding the path. Rows whose mapping is null or not
  in ``rows`` are dropped. Keeps every original column in order, then ``node``; duplicate mapping rows never inflate
  counts; empty ``rows`` gives an empty table.
- ``analytics.repository.AnalyticsRepository.annotation_counts(query, mapping_nodes=())``: when ``"node"`` is in
  ``query.group_by``, applies ``with_node`` before ``queries.counts``, so annotations whose mapping is unmapped (or
  null) are dropped and no row has a null ``node``. With no mapping rows at all, a
  ``node`` grouping returns no rows. Each row holds the group columns then ``mention_count``, ``sentence_count`` and
  ``document_count``.
- ``analytics.router``: the counts route also injects the ontology repository through
  ``ontology.router.get_ontology_repository`` and, only when ``node`` is requested, awaits ``mapping_nodes()`` before
  the DuckDB query and passes the plain rows to ``annotation_counts``.

Fixture data (``annotations/job-N/part.parquet``; tuples are ``(type, value, mapping, source)`` x count)::

    job 1: (entity, Alice, entity:person, ner) x3, (entity, Acme, entity:org, ner) x2,
           (entity, Paris, entity:loc, ner) x1, (token, the, None, None) x2                      -> 8 rows
    job 2: (entity, Bob, entity:person, gliner) x1, (event, None, None, None) x1                 -> 2 rows

Default ontology mappings: ``entity:person -> ALL.Entity.Person``, ``entity:org -> ALL.Entity.Organization`` and an
unused ``unused:thing -> ALL.Other``. ``entity:loc`` is not mapped. Row ``i`` of job ``N`` sits in sentence ``jN-s{i}``
of document ``jN-d{i % 2}``, so every row is its own sentence (``sentence_count == mention_count``).

Parquet files live in ``tmp_path``; the ontology repository and the database session are fakes. No models, GPU,
network or database are used.
"""

import inspect
import json
import os
import subprocess
import sys
from collections import namedtuple
from collections.abc import Sequence
from pathlib import Path
from typing import Any, get_args
from unittest.mock import AsyncMock

import ibis
import pyarrow as pa
import pyarrow.parquet as pq
import pytest
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.testclient import TestClient
from sqlalchemy import Select
from sqlalchemy.dialects import postgresql
from sqlalchemy_utils import Ltree

from lang3s.services.apps.main import app as main_app
from lang3s.services.apps.main import global_coded_exception_handler, validation_exception_handler
from lang3s.services.common.base_model import Base
from lang3s.services.common.exceptions import CodedException
from lang3s.services.common.security import AuthedUser, require_auth
from lang3s.services.domain.analytics import queries, schemas
from lang3s.services.domain.analytics.repository import AnalyticsRepository, get_analytics_repository
from lang3s.services.domain.analytics.router import analytics_router
from lang3s.services.domain.analytics.snapshots import ANNOTATION_SCHEMA
from lang3s.services.domain.ontology import repository as ontology_repository_module
from lang3s.services.domain.ontology import schemas as ontology_schemas
from lang3s.services.domain.ontology.router import get_ontology_repository

USER = AuthedUser(user_id="user-1", role="user", permissions={})
URL = "/analytics/annotations/counts"

PERSON = "ALL.Entity.Person"
ORG = "ALL.Entity.Organization"

Spec = list[tuple[str | None, str | None, str | None, str | None, int]]
MappingRow = tuple[str, int, str]

JOBS: dict[int, Spec] = {
    1: [
        ("entity", "Alice", "entity:person", "ner", 3),
        ("entity", "Acme", "entity:org", "ner", 2),
        ("entity", "Paris", "entity:loc", "ner", 1),
        ("token", "the", None, None, 2),
    ],
    2: [
        ("entity", "Bob", "entity:person", "gliner", 1),
        ("event", None, None, None, 1),
    ],
}

MAPPINGS: list[MappingRow] = [
    ("entity:person", 2, PERSON),
    ("entity:org", 3, ORG),
    ("unused:thing", 4, "ALL.Other"),
]


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


# --------------------------------------------------------------------------------------------------------------------
# Fixture helpers
# --------------------------------------------------------------------------------------------------------------------
def _write_parquet(path: Path, job_id: int, spec: Spec) -> None:
    """Write one Parquet file with the snapshot schema."""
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


def _populate(root: Path, jobs: dict[int, Spec] = JOBS) -> Path:
    for job_id, spec in jobs.items():
        _write_parquet(root / "annotations" / f"job-{job_id}" / "part.parquet", job_id, spec)
    return root


@pytest.fixture
def root(tmp_path: Path) -> Path:
    return _populate(tmp_path)


async def _counts(root: Path, mapping_nodes: Sequence[MappingRow] = MAPPINGS, **kwargs: Any) -> list[dict[str, Any]]:
    query = schemas.AnnotationCountsQuery(**kwargs)
    response = await AnalyticsRepository(root).annotation_counts(query, mapping_nodes)
    return response.rows


class FakeOntologyRepository:
    """Stands in for ``OntologyRepository``; ``rows`` can be changed between requests to simulate remapping."""

    def __init__(self, rows: Sequence[MappingRow]) -> None:
        self.rows = list(rows)
        self.calls = 0
        self.events: list[str] | None = None

    async def mapping_nodes(self) -> list[Any]:
        self.calls += 1
        if self.events is not None:
            self.events.append("mapping_nodes")
        return [ontology_schemas.MappingNode(*row) for row in self.rows]


class SpyAnalyticsRepository(AnalyticsRepository):
    """Records what the route passes to ``annotation_counts``."""

    def __init__(self, root: Path, events: list[str]) -> None:
        super().__init__(root)
        self.events = events
        self.received: list[Any] = []

    async def annotation_counts(
        self, query: Any, mapping_nodes: Sequence[Any] = (), node_mappings: Sequence[str] | None = None
    ) -> Any:
        # Story 065: the route may also pass ``node_mappings``.
        self.events.append("annotation_counts")
        self.received.append(list(mapping_nodes))
        return await super().annotation_counts(query, mapping_nodes, node_mappings=node_mappings)


def _client(
    root: Path,
    ontology: FakeOntologyRepository | None = None,
    analytics: AnalyticsRepository | None = None,
) -> TestClient:
    app = FastAPI()

    @app.exception_handler(CodedException)
    async def _coded(request: Request, exc: CodedException):
        return await global_coded_exception_handler(request, exc)

    app.add_exception_handler(RequestValidationError, validation_exception_handler)  # type: ignore[arg-type]
    app.include_router(analytics_router)
    app.dependency_overrides[require_auth] = lambda: USER
    repo = analytics if analytics is not None else AnalyticsRepository(root)
    app.dependency_overrides[get_analytics_repository] = lambda: repo
    if ontology is not None:
        app.dependency_overrides[get_ontology_repository] = lambda: ontology
    return TestClient(app, raise_server_exceptions=False)


def _annotation_table(mappings: list[str | None]) -> Any:
    return ibis.memtable(
        {
            "annotation_id": [f"a{i}" for i in range(len(mappings))],
            "type": ["entity"] * len(mappings),
            "mapping": mappings,
        },
        schema={"annotation_id": "string", "type": "string", "mapping": "string"},
    )


def _execute(table: Any) -> list[dict[str, Any]]:
    con = ibis.duckdb.connect()
    return con.to_pyarrow(table).to_pylist()


# --------------------------------------------------------------------------------------------------------------------
# AC1: group_by accepts node (schema and OpenAPI)
# --------------------------------------------------------------------------------------------------------------------
def test_ac1_node_is_a_group_by_value():
    assert "node" in get_args(schemas.AnnotationGroupBy.__value__)
    query = schemas.AnnotationCountsQuery(group_by=["node"])  # pyright: ignore[reportArgumentType]
    assert query.group_by == ["node"]


def test_ac1_node_can_be_combined_with_two_other_group_by_values():
    query = schemas.AnnotationCountsQuery(group_by=["node", "type", "source"])  # pyright: ignore[reportArgumentType]
    assert query.group_by == ["node", "type", "source"]


@pytest.mark.parametrize(
    "group_by",
    [["node", "node"], ["node", "type", "value", "source"], ["nodes"], ["node_id"], ["path"]],
)
def test_ac1_group_by_still_rejects_repeats_too_many_and_unknown_values(group_by: list[str]):
    with pytest.raises(ValueError):
        schemas.AnnotationCountsQuery(group_by=group_by)  # pyright: ignore[reportArgumentType]


def test_ac1_openapi_group_by_enum_lists_node():
    spec = main_app.openapi()
    operation = spec["paths"][URL]["get"]
    (group_by,) = [p for p in operation["parameters"] if p["name"] == "group_by"]
    ref = group_by["schema"]["items"]["$ref"]
    enum = spec["components"]["schemas"][ref.rsplit("/", 1)[-1]]["enum"]
    assert sorted(enum) == ["mapping", "node", "source", "type", "value"]


def test_ac1_openapi_parameters_do_not_expose_the_ontology_repository():
    operation = main_app.openapi()["paths"][URL]["get"]
    # Story 065 added the ``node`` filter and story 066 added ``node_depth``.
    assert [p["name"] for p in operation["parameters"]] == ["group_by", "type", "node", "limit", "node_depth"]


# --------------------------------------------------------------------------------------------------------------------
# AC1: mapped and unmapped annotations (repository)
# --------------------------------------------------------------------------------------------------------------------
@pytest.mark.anyio
async def test_ac1_mapped_annotations_get_their_node_path_and_unmapped_are_dropped(root: Path):
    # entity:loc is not mapped and the token/event rows have no mapping: those four rows are dropped, not counted
    # under a null node. PERSON is job 1 rows 0-2 (both documents) and job 2 row 0; ORG is job 1 rows 3-4.
    assert await _counts(root, group_by=["node"]) == [
        {"node": PERSON, "mention_count": 4, "sentence_count": 4, "document_count": 3},
        {"node": ORG, "mention_count": 2, "sentence_count": 2, "document_count": 2},
    ]


@pytest.mark.anyio
async def test_ac1_node_values_are_strings_and_counts_are_ints(root: Path):
    rows = await _counts(root, group_by=["node"])
    assert all(type(row["node"]) is str for row in rows)
    assert all(type(row[key]) is int for row in rows for key in ("mention_count", "sentence_count", "document_count"))
    # Only the 6 mapped annotations of the 10 are counted.
    assert sum(row["mention_count"] for row in rows) == 6


@pytest.mark.anyio
async def test_ac1_unused_mappings_produce_no_rows(root: Path):
    rows = await _counts(root, group_by=["node"])
    assert "ALL.Other" not in {row["node"] for row in rows}


@pytest.mark.anyio
async def test_ac1_null_and_unknown_mappings_are_both_dropped(root: Path):
    assert await _counts(root, group_by=["node", "mapping"]) == [
        {"node": PERSON, "mapping": "entity:person", "mention_count": 4, "sentence_count": 4, "document_count": 3},
        {"node": ORG, "mapping": "entity:org", "mention_count": 2, "sentence_count": 2, "document_count": 2},
    ]


@pytest.mark.anyio
async def test_ac1_mapping_matches_exactly_not_case_insensitively(tmp_path: Path):
    spec: Spec = [("entity", "Alice", "Entity:Person", None, 2), ("entity", "Bob", "entity:person", None, 1)]
    _populate(tmp_path, {1: spec})
    # The two Entity:Person rows match no mapping and are dropped.
    assert await _counts(tmp_path, group_by=["node"]) == [
        {"node": PERSON, "mention_count": 1, "sentence_count": 1, "document_count": 1},
    ]


@pytest.mark.anyio
async def test_ac1_injection_style_mapping_is_matched_literally(tmp_path: Path):
    evil = "x'; DROP TABLE annotations; --\""
    _populate(tmp_path, {1: [("entity", "A", evil, None, 2), ("entity", "B", "x", None, 1)]})
    rows = await _counts(tmp_path, [(evil, 7, "ALL.Evil")], group_by=["node"])
    assert rows == [{"node": "ALL.Evil", "mention_count": 2, "sentence_count": 2, "document_count": 2}]


@pytest.mark.anyio
async def test_ac1_node_path_with_quotes_is_returned_verbatim(tmp_path: Path):
    _populate(tmp_path, {1: [("entity", "A", "m", None, 1)]})
    rows = await _counts(tmp_path, [("m", 1, "ALL.It's")], group_by=["node"])
    assert rows == [{"node": "ALL.It's", "mention_count": 1, "sentence_count": 1, "document_count": 1}]


@pytest.mark.anyio
async def test_ac1_no_published_files_return_no_rows_when_grouping_by_node(tmp_path: Path):
    assert await _counts(tmp_path / "missing", group_by=["node"]) == []


# --------------------------------------------------------------------------------------------------------------------
# AC1: node combined with other group_by values, filters and limit
# --------------------------------------------------------------------------------------------------------------------
@pytest.mark.anyio
async def test_ac1_node_then_type(root: Path):
    rows = await _counts(root, group_by=["node", "type"])
    assert rows == [
        {"node": PERSON, "type": "entity", "mention_count": 4, "sentence_count": 4, "document_count": 3},
        {"node": ORG, "type": "entity", "mention_count": 2, "sentence_count": 2, "document_count": 2},
    ]
    assert all(list(row) == ["node", "type", "mention_count", "sentence_count", "document_count"] for row in rows)


@pytest.mark.anyio
async def test_ac1_type_then_node_keeps_the_requested_key_order(root: Path):
    rows = await _counts(root, group_by=["type", "node"])
    assert rows == [
        {"type": "entity", "node": PERSON, "mention_count": 4, "sentence_count": 4, "document_count": 3},
        {"type": "entity", "node": ORG, "mention_count": 2, "sentence_count": 2, "document_count": 2},
    ]
    assert all(list(row) == ["type", "node", "mention_count", "sentence_count", "document_count"] for row in rows)


@pytest.mark.anyio
async def test_ac1_node_and_value(root: Path):
    assert await _counts(root, group_by=["node", "value"]) == [
        {"node": PERSON, "value": "Alice", "mention_count": 3, "sentence_count": 3, "document_count": 2},
        {"node": ORG, "value": "Acme", "mention_count": 2, "sentence_count": 2, "document_count": 2},
        {"node": PERSON, "value": "Bob", "mention_count": 1, "sentence_count": 1, "document_count": 1},
    ]


@pytest.mark.anyio
async def test_ac1_node_and_source(root: Path):
    assert await _counts(root, group_by=["node", "source"]) == [
        {"node": PERSON, "source": "ner", "mention_count": 3, "sentence_count": 3, "document_count": 2},
        {"node": ORG, "source": "ner", "mention_count": 2, "sentence_count": 2, "document_count": 2},
        {"node": PERSON, "source": "gliner", "mention_count": 1, "sentence_count": 1, "document_count": 1},
    ]


@pytest.mark.anyio
async def test_ac1_node_with_two_other_group_by_values(root: Path):
    rows = await _counts(root, group_by=["source", "node", "type"])
    assert rows == [
        {
            "source": "ner",
            "node": PERSON,
            "type": "entity",
            "mention_count": 3,
            "sentence_count": 3,
            "document_count": 2,
        },
        {"source": "ner", "node": ORG, "type": "entity", "mention_count": 2, "sentence_count": 2, "document_count": 2},
        {
            "source": "gliner",
            "node": PERSON,
            "type": "entity",
            "mention_count": 1,
            "sentence_count": 1,
            "document_count": 1,
        },
    ]
    assert all(
        list(row) == ["source", "node", "type", "mention_count", "sentence_count", "document_count"] for row in rows
    )


@pytest.mark.anyio
async def test_ac1_node_with_type_filter(root: Path):
    # The unmapped entity:loc entity is dropped.
    assert await _counts(root, group_by=["node"], type="entity") == [
        {"node": PERSON, "mention_count": 4, "sentence_count": 4, "document_count": 3},
        {"node": ORG, "mention_count": 2, "sentence_count": 2, "document_count": 2},
    ]


@pytest.mark.anyio
async def test_ac1_node_with_type_filter_matching_nothing(root: Path):
    assert await _counts(root, group_by=["node"], type="nope") == []


@pytest.mark.anyio
async def test_ac1_node_with_limit_keeps_top_rows_after_sorting(root: Path):
    assert await _counts(root, group_by=["node"], limit=1) == [
        {"node": PERSON, "mention_count": 4, "sentence_count": 4, "document_count": 3},
    ]


@pytest.mark.anyio
async def test_ac1_counts_without_node_ignore_the_mapping_rows(root: Path):
    # Mapping rows passed without ``node`` in group_by must not change the result or add a node key.
    with_rows = await _counts(root, group_by=["type"])
    without_rows = await _counts(root, (), group_by=["type"])
    assert (
        with_rows
        == without_rows
        == [
            {"type": "entity", "mention_count": 7, "sentence_count": 7, "document_count": 3},
            {"type": "token", "mention_count": 2, "sentence_count": 2, "document_count": 2},
            {"type": "event", "mention_count": 1, "sentence_count": 1, "document_count": 1},
        ]
    )


@pytest.mark.anyio
async def test_ac1_mapping_nodes_defaults_to_empty_so_a_node_grouping_has_no_rows(root: Path):
    query = schemas.AnnotationCountsQuery(group_by=["node"])  # pyright: ignore[reportArgumentType]
    response = await AnalyticsRepository(root).annotation_counts(query)
    assert response.rows == []


@pytest.mark.anyio
async def test_ac1_duplicate_mapping_rows_do_not_inflate_counts(root: Path):
    rows = await _counts(root, [*MAPPINGS, MAPPINGS[0], MAPPINGS[0], MAPPINGS[1]], group_by=["node"])
    assert rows == [
        {"node": PERSON, "mention_count": 4, "sentence_count": 4, "document_count": 3},
        {"node": ORG, "mention_count": 2, "sentence_count": 2, "document_count": 2},
    ]


MANY_TO_ONE: list[MappingRow] = [
    ("entity:person", 2, PERSON),
    ("entity:loc", 2, PERSON),
    ("entity:org", 3, ORG),
]
"""Two distinct mappings (``entity:person`` and ``entity:loc``) mapped to the same node."""


@pytest.mark.anyio
async def test_ac1_two_mappings_on_one_node_aggregate_into_one_row(root: Path):
    # entity:person (4) + entity:loc (1) both map to PERSON: one row with the sum, not one row per mapping. The
    # unmapped token and event rows are dropped.
    assert await _counts(root, MANY_TO_ONE, group_by=["node"]) == [
        {"node": PERSON, "mention_count": 5, "sentence_count": 5, "document_count": 3},
        {"node": ORG, "mention_count": 2, "sentence_count": 2, "document_count": 2},
    ]


@pytest.mark.anyio
async def test_ac1_repository_accepts_mapping_node_tuples(root: Path):
    nodes = [ontology_schemas.MappingNode(*row) for row in MAPPINGS]
    assert await _counts(root, nodes, group_by=["node"]) == [
        {"node": PERSON, "mention_count": 4, "sentence_count": 4, "document_count": 3},
        {"node": ORG, "mention_count": 2, "sentence_count": 2, "document_count": 2},
    ]


# --------------------------------------------------------------------------------------------------------------------
# AC5: no mappings -> every annotation is unmapped, so a node grouping has no rows
# --------------------------------------------------------------------------------------------------------------------
@pytest.mark.anyio
async def test_ac5_no_mappings_node_alone_returns_no_rows(root: Path):
    assert await _counts(root, [], group_by=["node"]) == []


@pytest.mark.anyio
async def test_ac5_no_mappings_with_another_group_returns_no_rows(root: Path):
    assert await _counts(root, [], group_by=["type", "node"]) == []


def test_ac5_route_with_no_mappings_returns_no_rows(root: Path):
    response = _client(root, FakeOntologyRepository([])).get(URL, params={"group_by": "node"})
    assert response.status_code == 200, response.text
    assert response.json() == {"rows": []}


# --------------------------------------------------------------------------------------------------------------------
# AC3: queries.with_node joins an ibis.memtable (inner join on mapping)
# --------------------------------------------------------------------------------------------------------------------
def test_ac3_with_node_gives_mapped_rows_their_path_and_drops_unmapped_and_null_mappings():
    table = _annotation_table(["entity:person", "entity:loc", None, "entity:org"])
    result = queries.with_node(table, MAPPINGS)

    rows = sorted(_execute(result), key=lambda r: r["annotation_id"])
    # entity:loc is not in MAPPINGS and a2 has no mapping: both are dropped.
    assert [(r["annotation_id"], r["mapping"], r["node"]) for r in rows] == [
        ("a0", "entity:person", PERSON),
        ("a3", "entity:org", ORG),
    ]


def test_ac3_with_node_keeps_the_table_columns_in_order_then_node():
    table = _annotation_table(["entity:person"])
    result = queries.with_node(table, MAPPINGS)
    assert list(result.columns) == [*table.columns, "node"]
    assert list(result.columns) == ["annotation_id", "type", "mapping", "node"]


def test_ac3_with_node_has_no_null_node_values():
    table = _annotation_table(["entity:person", "entity:loc", None, "unused:thing", "entity:org", None])
    rows = _execute(queries.with_node(table, MAPPINGS))
    assert len(rows) == 3
    assert all(r["node"] is not None for r in rows)


def test_ac3_with_node_with_empty_rows_gives_an_empty_table():
    table = _annotation_table(["entity:person", None])
    result = queries.with_node(table, [])
    assert list(result.columns) == [*table.columns, "node"]
    assert _execute(result) == []


def test_ac3_with_node_where_nothing_is_mapped_gives_an_empty_table():
    table = _annotation_table(["entity:loc", None])
    assert _execute(queries.with_node(table, MAPPINGS)) == []


def test_ac3_with_node_node_column_is_a_string():
    result = queries.with_node(_annotation_table(["entity:person"]), [])
    assert result.schema()["node"].is_string()


def test_ac3_with_node_duplicate_rows_do_not_duplicate_annotations():
    table = _annotation_table(["entity:person", "entity:org"])
    result = queries.with_node(table, [MAPPINGS[0], MAPPINGS[0], MAPPINGS[1], MAPPINGS[1]])
    rows = sorted(_execute(result), key=lambda r: r["annotation_id"])
    assert [(r["annotation_id"], r["node"]) for r in rows] == [("a0", PERSON), ("a1", ORG)]


def test_ac3_with_node_does_no_io_and_returns_an_expression():
    result = queries.with_node(_annotation_table(["entity:person"]), MAPPINGS)
    assert isinstance(result, ibis.expr.types.Table)


def test_ac3_queries_source_uses_memtable_and_inner_join():
    source = inspect.getsource(queries.with_node)
    assert "ibis.memtable" in source
    assert "inner_join" in source or 'how="inner"' in source
    assert "left_join" not in source


def test_ac3_analytics_query_code_never_connects_to_postgres_or_runs_raw_sql():
    analytics_dir = Path(queries.__file__).parent
    for name in ["queries.py", "repository.py", "sources.py", "runner.py"]:
        source = (analytics_dir / name).read_text(encoding="utf-8")
        lowered = source.lower()
        assert "attach" not in lowered, name
        assert "postgres" not in lowered, name
        assert "con.sql(" not in source, name
        assert ".sql(" not in source, name
        assert "raw_sql" not in source, name


# --------------------------------------------------------------------------------------------------------------------
# AC3 / AC6: import boundaries (fresh subprocess, as in test_analytics_lazy_import.py)
# --------------------------------------------------------------------------------------------------------------------
_LOADED_SCRIPT = """
import importlib, json, sys
importlib.import_module(sys.argv[1])
watch = json.loads(sys.argv[2])
print("@@RESULT@@" + json.dumps([m for m in watch if m in sys.modules]))
"""

DB_MODULES = ["sqlalchemy", "asyncpg", "psycopg", "psycopg2", "lang3s.services.domain.ontology"]


def _loaded_after_import(tmp_path: Path, module: str, watch: list[str]) -> list[str]:
    env = dict(os.environ)
    env["ROOT_DIR"] = str(tmp_path / "does-not-exist")
    env.pop("LANG3S_ENV_FILE", None)
    workdir = tmp_path / "cwd"
    workdir.mkdir(exist_ok=True)
    proc = subprocess.run(
        [sys.executable, "-c", _LOADED_SCRIPT, module, json.dumps(watch)],
        capture_output=True,
        text=True,
        env=env,
        cwd=workdir,
        timeout=120,
    )
    assert proc.returncode == 0, f"import {module} exited {proc.returncode}:\n{proc.stderr[-4000:]}"
    marker = [line for line in proc.stdout.splitlines() if line.startswith("@@RESULT@@")]
    assert marker, f"import {module} printed no result:\n{proc.stderr[-4000:]}"
    return json.loads(marker[-1].removeprefix("@@RESULT@@"))


@pytest.mark.parametrize(
    "module",
    ["lang3s.services.domain.analytics.queries", "lang3s.services.domain.analytics.repository"],
)
def test_ac6_analytics_query_modules_do_not_load_postgres_or_the_ontology_domain(tmp_path: Path, module: str):
    assert _loaded_after_import(tmp_path, module, DB_MODULES) == []


def test_ac6_with_node_exists_in_the_analytics_queries_module():
    # Guards the subprocess check above against passing only because ``with_node`` lives somewhere else.
    assert callable(getattr(queries, "with_node", None))
    assert inspect.getmodule(queries.with_node) is queries


# --------------------------------------------------------------------------------------------------------------------
# AC2: OntologyRepository.mapping_nodes (SQLAlchemy expression API, plain rows)
# --------------------------------------------------------------------------------------------------------------------
_DbRow = namedtuple("_DbRow", ["mapping", "id", "path"])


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


def test_ac2_mapping_node_is_a_named_tuple_of_mapping_node_id_and_path():
    node = ontology_schemas.MappingNode(mapping="entity:person", node_id=2, path=PERSON)
    assert isinstance(node, tuple)
    assert ontology_schemas.MappingNode._fields == ("mapping", "node_id", "path")
    assert tuple(node) == ("entity:person", 2, PERSON)


@pytest.mark.anyio
async def test_ac2_mapping_nodes_returns_mapping_node_tuples_with_str_paths():
    session = _mock_session([_DbRow("entity:person", 2, Ltree(PERSON)), _DbRow("entity:org", 3, Ltree(ORG))])
    repo = ontology_repository_module.OntologyRepository(session)

    result = await repo.mapping_nodes()

    assert result == [
        ontology_schemas.MappingNode("entity:person", 2, PERSON),
        ontology_schemas.MappingNode("entity:org", 3, ORG),
    ]
    assert all(type(node) is ontology_schemas.MappingNode for node in result)
    assert all(type(node.path) is str and type(node.mapping) is str and type(node.node_id) is int for node in result)
    assert not any(isinstance(value, Base) for node in result for value in node)


@pytest.mark.anyio
async def test_ac2_mapping_nodes_returns_empty_list_when_there_are_no_mappings():
    repo = ontology_repository_module.OntologyRepository(_mock_session([]))
    assert await repo.mapping_nodes() == []


@pytest.mark.anyio
async def test_ac2_mapping_nodes_runs_one_sqlalchemy_select_joining_mappings_to_ontology():
    session = _mock_session([])
    await ontology_repository_module.OntologyRepository(session).mapping_nodes()

    session.execute.assert_awaited_once()
    stmt = session.execute.await_args.args[0]
    assert isinstance(stmt, Select)
    sql = str(stmt.compile(dialect=postgresql.dialect())).lower()
    assert "annotation_ontology_mappings.mapping" in sql
    assert "ontology.id" in sql
    assert "ontology.path" in sql
    assert "join" in sql
    assert [c.name for c in stmt.selected_columns] == ["mapping", "id", "path"]
    assert "annotation_ontology_mappings.ontology_id = ontology.id" in sql
    assert "outer" not in sql
    assert "left" not in sql


# --------------------------------------------------------------------------------------------------------------------
# AC2 / AC4: the route reads mappings through the ontology repository, only when node is requested
# --------------------------------------------------------------------------------------------------------------------
def test_ac2_route_groups_by_node_with_the_ontology_repository_rows(root: Path):
    ontology = FakeOntologyRepository(MAPPINGS)
    response = _client(root, ontology).get(URL, params={"group_by": "node"})
    assert response.status_code == 200, response.text
    assert response.json() == {
        "rows": [
            {"node": PERSON, "mention_count": 4, "sentence_count": 4, "document_count": 3},
            {"node": ORG, "mention_count": 2, "sentence_count": 2, "document_count": 2},
        ]
    }


def test_ac2_route_awaits_mapping_nodes_once_before_counting(root: Path):
    events: list[str] = []
    ontology = FakeOntologyRepository(MAPPINGS)
    ontology.events = events
    analytics = SpyAnalyticsRepository(root, events)

    response = _client(root, ontology, analytics).get(URL, params=[("group_by", "type"), ("group_by", "node")])

    assert response.status_code == 200, response.text
    assert ontology.calls == 1
    assert events == ["mapping_nodes", "annotation_counts"]


def test_ac2_route_passes_plain_tuples_not_orm_models(root: Path):
    events: list[str] = []
    analytics = SpyAnalyticsRepository(root, events)
    response = _client(root, FakeOntologyRepository(MAPPINGS), analytics).get(URL, params={"group_by": "node"})

    assert response.status_code == 200, response.text
    (received,) = analytics.received
    assert [tuple(row) for row in received] == MAPPINGS
    assert all(isinstance(row, tuple) and not isinstance(row, Base) for row in received)
    assert all(not isinstance(value, Base) for row in received for value in row)


@pytest.mark.parametrize("group_by", [["type"], ["mapping"], ["value", "source"]])
def test_ac2_route_does_not_read_mappings_when_node_is_not_requested(root: Path, group_by: list[str]):
    ontology = FakeOntologyRepository(MAPPINGS)
    response = _client(root, ontology).get(URL, params=[("group_by", g) for g in group_by])
    assert response.status_code == 200, response.text
    assert ontology.calls == 0
    assert all("node" not in row for row in response.json()["rows"])


def test_ac2_route_aggregates_two_mappings_on_one_node_into_one_row(root: Path):
    response = _client(root, FakeOntologyRepository(MANY_TO_ONE)).get(URL, params={"group_by": "node"})
    assert response.status_code == 200, response.text
    assert response.json() == {
        "rows": [
            {"node": PERSON, "mention_count": 5, "sentence_count": 5, "document_count": 3},
            {"node": ORG, "mention_count": 2, "sentence_count": 2, "document_count": 2},
        ]
    }


def test_ac2_route_combines_node_with_type_filter_and_limit(root: Path):
    response = _client(root, FakeOntologyRepository(MAPPINGS)).get(
        URL, params=[("group_by", "node"), ("group_by", "source"), ("type", "entity"), ("limit", "2")]
    )
    assert response.status_code == 200, response.text
    assert response.json() == {
        "rows": [
            {"node": PERSON, "source": "ner", "mention_count": 3, "sentence_count": 3, "document_count": 2},
            {"node": ORG, "source": "ner", "mention_count": 2, "sentence_count": 2, "document_count": 2},
        ]
    }


def test_ac2_route_rejects_unknown_group_by_value_with_error_detail(root: Path):
    response = _client(root, FakeOntologyRepository(MAPPINGS)).get(URL, params={"group_by": "node_path"})
    assert response.status_code == 422, response.text
    body = response.json()
    assert body["code"] == 422
    assert body["reason"] == "validation_error"


# --------------------------------------------------------------------------------------------------------------------
# AC4: remapping changes the next response with no reannotation and no rebuild
# --------------------------------------------------------------------------------------------------------------------
def _snapshot_files(root: Path) -> dict[Path, tuple[int, bytes]]:
    return {p: (p.stat().st_mtime_ns, p.read_bytes()) for p in sorted(root.rglob("*")) if p.is_file()}


def test_ac4_remapped_concept_changes_the_next_counts_response(root: Path):
    ontology = FakeOntologyRepository(MAPPINGS)
    client = _client(root, ontology)
    before_files = _snapshot_files(root)

    first = client.get(URL, params={"group_by": "node"})
    assert first.status_code == 200, first.text
    assert first.json()["rows"] == [
        {"node": PERSON, "mention_count": 4, "sentence_count": 4, "document_count": 3},
        {"node": ORG, "mention_count": 2, "sentence_count": 2, "document_count": 2},
    ]

    # A concept's mappings change through the ontology API: entity:person moves to a new concept, and entity:loc is
    # mapped for the first time.
    ontology.rows = [
        ("entity:person", 5, "ALL.Entity.Agent"),
        ("entity:org", 3, ORG),
        ("entity:loc", 6, "ALL.Entity.Location"),
    ]
    second = client.get(URL, params={"group_by": "node"})
    assert second.status_code == 200, second.text
    assert second.json()["rows"] == [
        {"node": "ALL.Entity.Agent", "mention_count": 4, "sentence_count": 4, "document_count": 3},
        {"node": ORG, "mention_count": 2, "sentence_count": 2, "document_count": 2},
        {"node": "ALL.Entity.Location", "mention_count": 1, "sentence_count": 1, "document_count": 1},
    ]

    assert ontology.calls == 2
    assert _snapshot_files(root) == before_files


def test_ac4_removing_all_mappings_leaves_no_node_rows_on_the_next_request(root: Path):
    ontology = FakeOntologyRepository(MAPPINGS)
    client = _client(root, ontology)
    assert client.get(URL, params={"group_by": "node"}).json()["rows"][0] == {
        "node": PERSON,
        "mention_count": 4,
        "sentence_count": 4,
        "document_count": 3,
    }

    ontology.rows = []
    response = client.get(URL, params={"group_by": "node"})
    assert response.status_code == 200, response.text
    assert response.json() == {"rows": []}


@pytest.mark.anyio
async def test_ac4_remapped_rows_change_repository_counts_on_the_same_repository(root: Path):
    repo = AnalyticsRepository(root)
    query = schemas.AnnotationCountsQuery(group_by=["node"])  # pyright: ignore[reportArgumentType]

    first = await repo.annotation_counts(query, MAPPINGS)
    second = await repo.annotation_counts(query, [("entity:org", 3, PERSON)])

    assert first.rows[0] == {"node": PERSON, "mention_count": 4, "sentence_count": 4, "document_count": 3}
    # Only entity:org (job 1 rows 3-4) is mapped now; every other annotation is dropped.
    assert second.rows == [{"node": PERSON, "mention_count": 2, "sentence_count": 2, "document_count": 2}]
