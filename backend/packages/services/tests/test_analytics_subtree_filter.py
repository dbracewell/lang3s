"""Story 065-analytics-ontology-subtree-filter: restrict analytics to annotations under one ontology node.

Story 070-analytics-node-filter-hyphen-labels widens the ``node`` label grammar to letters, digits, ``_`` and ``-``
(the characters ``OntologyConceptCreate.name`` and the ontology seeder allow), so ``ALL.Entity.Pre-Med`` is a valid
filter. Its tests are the ``test_s070_*`` functions near the end of this module, over the separate ``HYPHEN_*``
fixture described below.

Interface under test (agreed design), under ``lang3s.services.domain``:

- ``analytics.schemas.AnnotationFilter`` gains ``node: str | None = None``: at most 255 characters and matching
  ``^[A-Za-z0-9_-]+(\\.[A-Za-z0-9_-]+)*$`` (story 070 added ``-``). ``AnnotationCountsQuery`` inherits it, so
  ``GET /analytics/annotations/counts`` takes a ``node`` query parameter. Any other value answers 422 with an
  ``ErrorDetail``.
- ``ontology.repository.OntologyRepository.subtree_mappings(path: str) -> list[str] | None``: ``None`` when no ontology
  node has that path, otherwise the annotation mappings of that node and of every descendant. It uses the SQLAlchemy
  expression API with ltree descendant matching (``<@``) through ``self.session``; the path is a bound parameter.
- ``analytics.sources.annotations(con, root, filters=None, node_mappings: Sequence[str] | None = None)``: ``node`` is
  the only filter field with no column. When ``filters.node`` is set, only rows whose ``mapping`` is in
  ``node_mappings`` are kept (an empty list keeps nothing; a null mapping never matches). ``filters.node`` set with
  ``node_mappings`` ``None`` raises ``ValueError``. With ``node`` unset, ``node_mappings`` is ignored.
- ``analytics.repository.AnalyticsRepository.annotation_counts(query, mapping_nodes=(), node_mappings=None)`` passes
  ``node_mappings`` on to ``sources.annotations``. Each row holds the group columns then ``mention_count``,
  ``sentence_count`` and ``document_count``.
- ``analytics.router``: when ``query.node`` is set the counts route awaits ``ontology.subtree_mappings(query.node)``
  before the DuckDB query. ``None`` raises ``NotFoundException`` (404 with an ``ErrorDetail``); otherwise the list is
  passed as ``node_mappings``. With ``node`` unset, ``subtree_mappings`` is never called. The OpenAPI operation
  documents the ``node`` parameter and a 404 response.

Fixture ontology (path -> mappings)::

    ALL                          -> []
    ALL.Entity                   -> []
    ALL.Entity.Person            -> [entity:person]
    ALL.Entity.Person.Actor      -> [entity:actor]        (descendant of Person)
    ALL.Entity.PersonGroup       -> [entity:group]        (sibling whose name starts like Person)
    ALL.Entity.Organization      -> [entity:org]
    ALL.Event                    -> []                    (exists, but nothing is mapped under it)

Fixture data (``annotations/job-N/part.parquet``; tuples are ``(type, value, mapping, source)`` x count)::

    job 1: (entity, Alice, entity:person, ner) x3, (entity, Brad, entity:actor, ner) x2,
           (entity, Crew, entity:group, ner) x4, (entity, Acme, entity:org, ner) x1,
           (entity, Paris, entity:loc, ner) x1, (token, the, None, None) x2, (mention, he, entity:person, None) x1
    job 2: (entity, Bob, entity:person, gliner) x1, (entity, Dan, entity:actor, gliner) x1,
           (event, None, None, None) x1

So by mapping: entity:person 5 (entity 4, mention 1), entity:actor 3, entity:group 4, entity:org 1, unmapped
entity:loc 1, null mapping 3; 17 rows in total. Row ``i`` of job ``N`` sits in sentence ``jN-s{i}`` of document
``jN-d{i % 2}``, so every row is its own sentence (``sentence_count == mention_count``).

A second, separate fixture covers a node with several mappings (``MULTI_ONTOLOGY`` / ``MULTI_JOBS``): it is
``ONTOLOGY`` with ``ALL.Entity.Person -> [entity:person, entity:human]``, and ``JOBS`` plus job 3:
``(entity, Hank, entity:human, ner) x2``. The shared fixtures above, and their expected counts, are unchanged.

Story 070 adds a third, separate fixture with hyphenated labels (``HYPHEN_ONTOLOGY`` / ``HYPHEN_JOBS``): it is
``ONTOLOGY`` plus::

    ALL.Entity.Pre                -> [entity:pre]         (sibling that is a string prefix of Pre-Med)
    ALL.Entity.Pre-Med            -> [entity:pre-med]
    ALL.Entity.Pre-Med.Resident   -> [entity:resident]    (descendant of Pre-Med)
    ALL.Entity.Pre-Med-School     -> [entity:school]      (sibling whose name starts like Pre-Med)

and ``JOBS`` plus job 4: ``(entity, Paula, entity:pre, ner) x2, (entity, Mia, entity:pre-med, ner) x3,
(entity, Rex, entity:resident, gliner) x1, (entity, Sam, entity:school, ner) x4``.

Parquet files live in ``tmp_path``; the ontology repository and the database session are fakes. No models, GPU,
network or database are used.
"""

from collections import Counter, namedtuple
from collections.abc import Iterator, Sequence
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import ibis
import pyarrow as pa
import pyarrow.parquet as pq
import pytest
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import TextClause
from sqlalchemy.dialects import postgresql
from sqlalchemy.sql.selectable import Exists
from sqlalchemy_utils import Ltree

from lang3s.services.apps.main import app as main_app
from lang3s.services.apps.main import global_coded_exception_handler, validation_exception_handler
from lang3s.services.common.exceptions import CodedException, ErrorDetail
from lang3s.services.common.security import AuthedUser, require_auth
from lang3s.services.domain.analytics import schemas
from lang3s.services.domain.analytics import sources as sources_module
from lang3s.services.domain.analytics.repository import AnalyticsRepository, get_analytics_repository
from lang3s.services.domain.analytics.router import analytics_router
from lang3s.services.domain.analytics.snapshots import ANNOTATION_SCHEMA
from lang3s.services.domain.ontology import repository as ontology_repository_module
from lang3s.services.domain.ontology import schemas as ontology_schemas
from lang3s.services.domain.ontology.models import OntologyModel
from lang3s.services.domain.ontology.router import get_ontology_repository

USER = AuthedUser(user_id="user-1", role="user", permissions={})
URL = "/analytics/annotations/counts"

ALL = "ALL"
ENTITY = "ALL.Entity"
PERSON = "ALL.Entity.Person"
ACTOR = "ALL.Entity.Person.Actor"
GROUP = "ALL.Entity.PersonGroup"
ORG = "ALL.Entity.Organization"
EVENT = "ALL.Event"
NOPE = "ALL.Entity.Nope"

ONTOLOGY: dict[str, list[str]] = {
    ALL: [],
    ENTITY: [],
    PERSON: ["entity:person"],
    ACTOR: ["entity:actor"],
    GROUP: ["entity:group"],
    ORG: ["entity:org"],
    EVENT: [],
}
NODE_IDS: dict[str, int] = {path: i for i, path in enumerate(ONTOLOGY, start=1)}

PERSON_SUBTREE = ["entity:person", "entity:actor"]

MULTI_ONTOLOGY: dict[str, list[str]] = {**ONTOLOGY, PERSON: ["entity:person", "entity:human"]}
"""``ONTOLOGY`` with two mappings on ``ALL.Entity.Person``."""
MULTI_PERSON_SUBTREE = ["entity:person", "entity:human", "entity:actor"]

Spec = list[tuple[str | None, str | None, str | None, str | None, int]]

JOBS: dict[int, Spec] = {
    1: [
        ("entity", "Alice", "entity:person", "ner", 3),
        ("entity", "Brad", "entity:actor", "ner", 2),
        ("entity", "Crew", "entity:group", "ner", 4),
        ("entity", "Acme", "entity:org", "ner", 1),
        ("entity", "Paris", "entity:loc", "ner", 1),
        ("token", "the", None, None, 2),
        ("mention", "he", "entity:person", None, 1),
    ],
    2: [
        ("entity", "Bob", "entity:person", "gliner", 1),
        ("entity", "Dan", "entity:actor", "gliner", 1),
        ("event", None, None, None, 1),
    ],
}
TOTAL_ROWS = 17

MULTI_JOBS: dict[int, Spec] = {**JOBS, 3: [("entity", "Hank", "entity:human", "ner", 2)]}

VALID_PATTERN = r"^[A-Za-z0-9_-]+(\.[A-Za-z0-9_-]+)*$"

INVALID_NODES = [
    "",
    "ALL..Entity",
    ".ALL",
    "ALL.",
    ".",
    "ALL Entity",
    " ALL",
    "ALL.Entity.*",
    "ALL.Entity|x",
    "ALL.Entity\n",
    "ALL.Entity;DROP",
    "ALL.Entity' OR '1'='1",
    "ALL/Entity",
    "*",
    "ALL.\u00c9ntity",
    "ALL.Entity.\u0662",
    "A" * 256,
    "A" * 128 + "." + "B" * 127,
    # Story 070: a hyphen does not make an otherwise invalid path valid.
    "Pre-Med.",
    "ALL..Pre-Med",
    ".Pre-Med",
    "ALL.Pre-Med.",
    "-.",
    ".-",
    "ALL.Pre Med",
    "ALL.Pre-Med*",
    "ALL.Pre-Med|x",
    "ALL.Pre-Med;DROP",
    "ALL.Pre-Med'",
    'ALL.Pre-Med"',
    "ALL.Pr\u00e9-Med",
    "ALL.Pre\u2013Med",
    "A-" * 128,
]
"""Values that break the label grammar or are longer than 255 characters."""

VALID_NODES = [
    "ALL",
    "a",
    "_",
    "9",
    "ALL.Entity.Person",
    "a_b.C9._x",
    "A" * 255,
    "A" * 127 + "." + "B" * 127,
]

HYPHEN_VALID_NODES = [
    "ALL.Entity.Pre-Med",
    "ALL.Entity.Pre-Med.Resident",
    "-",
    "-a",
    "a-",
    "ALL.-Med",
    "ALL.Pre-",
    "ALL.-.-",
    "a-b_c-1",
    "--",
    "A-" * 127 + "A",
    "-" * 127 + "." + "-" * 127,
]
"""Story 070: labels of letters, digits, ``_`` and ``-`` (the last two are exactly 255 characters)."""

PRE = "ALL.Entity.Pre"
PRE_MED = "ALL.Entity.Pre-Med"
RESIDENT = "ALL.Entity.Pre-Med.Resident"
SCHOOL = "ALL.Entity.Pre-Med-School"
NO_SUCH = "ALL.Entity.No-Such"

HYPHEN_ONTOLOGY: dict[str, list[str]] = {
    **ONTOLOGY,
    PRE: ["entity:pre"],
    PRE_MED: ["entity:pre-med"],
    RESIDENT: ["entity:resident"],
    SCHOOL: ["entity:school"],
}
"""``ONTOLOGY`` plus hyphenated nodes (story 070)."""

HYPHEN_JOBS: dict[int, Spec] = {
    **JOBS,
    4: [
        ("entity", "Paula", "entity:pre", "ner", 2),
        ("entity", "Mia", "entity:pre-med", "ner", 3),
        ("entity", "Rex", "entity:resident", "gliner", 1),
        ("entity", "Sam", "entity:school", "ner", 4),
    ],
}
PRE_MED_SUBTREE = ["entity:pre-med", "entity:resident"]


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


@pytest.fixture
def con() -> Iterator[Any]:
    backend = ibis.duckdb.connect()
    yield backend
    backend.disconnect()


def _in_subtree(path: str, top: str) -> bool:
    """Ltree ``path <@ top``: the node itself or a descendant, label by label (never a mere string prefix)."""
    return path == top or path.startswith(top + ".")


def _subtree(top: str, ontology: dict[str, list[str]] = ONTOLOGY) -> list[str] | None:
    """What a correct ltree query returns for ``top`` over ``ontology``."""
    if top not in ontology:
        return None
    return [m for path, mappings in ontology.items() if _in_subtree(path, top) for m in mappings]


def _mapping_rows(ontology: dict[str, list[str]] = ONTOLOGY) -> list[tuple[str, int, str]]:
    ids = {path: i for i, path in enumerate(ontology, start=1)}
    return [(m, ids[path], path) for path, mappings in ontology.items() for m in mappings]


class FakeOntologyRepository:
    """Stands in for ``OntologyRepository``: answers as a correct ltree query over ``ontology`` would."""

    def __init__(self, events: list[str] | None = None, ontology: dict[str, list[str]] = ONTOLOGY) -> None:
        self.subtree_calls: list[str] = []
        self.mapping_calls = 0
        self.events = events
        self.ontology = ontology

    async def subtree_mappings(self, path: str) -> list[str] | None:
        self.subtree_calls.append(path)
        if self.events is not None:
            self.events.append("subtree_mappings")
        return _subtree(path, self.ontology)

    async def mapping_nodes(self) -> list[Any]:
        self.mapping_calls += 1
        if self.events is not None:
            self.events.append("mapping_nodes")
        return [ontology_schemas.MappingNode(*row) for row in _mapping_rows(self.ontology)]


class SpyAnalyticsRepository(AnalyticsRepository):
    """Records what the route passes to ``annotation_counts``."""

    def __init__(self, root: Path, events: list[str]) -> None:
        super().__init__(root)
        self.events = events
        self.received: list[Any] = []

    async def annotation_counts(
        self, query: Any, mapping_nodes: Sequence[Any] = (), node_mappings: Sequence[str] | None = None
    ) -> Any:
        self.events.append("annotation_counts")
        self.received.append(None if node_mappings is None else list(node_mappings))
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

    app.add_exception_handler(RequestValidationError, validation_exception_handler)
    app.include_router(analytics_router)
    app.dependency_overrides[require_auth] = lambda: USER
    repo = analytics if analytics is not None else AnalyticsRepository(root)
    app.dependency_overrides[get_analytics_repository] = lambda: repo
    fake = ontology if ontology is not None else FakeOntologyRepository()
    app.dependency_overrides[get_ontology_repository] = lambda: fake
    return TestClient(app, raise_server_exceptions=False)


def _get(client: TestClient, group_by: Sequence[str], **params: str) -> Any:
    return client.get(URL, params=[*(("group_by", g) for g in group_by), *params.items()])


def _filter(**kwargs: Any) -> Any:
    return schemas.AnnotationFilter(**kwargs)


def _scan(con: Any, root: Path, filters: Any, node_mappings: Sequence[str] | None) -> list[dict[str, Any]]:
    table = sources_module.annotations(con, root, filters, node_mappings=node_mappings)
    assert table is not None
    return table.to_pyarrow().to_pylist()


def _mapping_counts(rows: list[dict[str, Any]]) -> Counter[str | None]:
    return Counter(r["mapping"] for r in rows)


async def _counts(root: Path, node_mappings: Sequence[str] | None, **kwargs: Any) -> list[dict[str, Any]]:
    query = schemas.AnnotationCountsQuery(**kwargs)
    response = await AnalyticsRepository(root).annotation_counts(query, _mapping_rows(), node_mappings=node_mappings)
    return response.rows


def _assert_error_detail(response: Any, code: int) -> dict[str, Any]:
    assert response.status_code == code, response.text
    body = response.json()
    ErrorDetail.model_validate(body)
    assert body["code"] == code
    assert isinstance(body["detail"], str) and body["detail"]
    return body


# --------------------------------------------------------------------------------------------------------------------
# AC1 / AC2: AnnotationFilter.node (schema)
# --------------------------------------------------------------------------------------------------------------------
def test_ac1_annotation_filter_has_an_optional_node_field_defaulting_to_none():
    assert "node" in schemas.AnnotationFilter.model_fields
    assert _filter().node is None
    assert _filter(node=PERSON).node == PERSON


def test_ac1_annotation_counts_query_inherits_node():
    query = schemas.AnnotationCountsQuery(group_by=["type"], node=PERSON)
    assert query.node == PERSON


def test_ac1_annotation_filter_projection_keeps_node():
    query = schemas.AnnotationCountsQuery(group_by=["type"], type="entity", node=PERSON, limit=5)
    f = query.annotation_filter()
    assert type(f) is schemas.AnnotationFilter
    assert f.model_dump() == {"type": "entity", "node": PERSON}


@pytest.mark.parametrize("value", VALID_NODES)
def test_ac2_schema_accepts_valid_paths_up_to_255_characters(value: str):
    assert _filter(node=value).node == value
    query = schemas.AnnotationCountsQuery(group_by=["type"], node=value)
    assert query.node == value


@pytest.mark.parametrize("value", INVALID_NODES)
def test_ac2_schema_rejects_invalid_paths(value: str):
    with pytest.raises(ValidationError):
        _filter(node=value)
    with pytest.raises(ValidationError):
        schemas.AnnotationCountsQuery(group_by=["type"], node=value)


def test_ac2_255_characters_is_the_exact_length_limit():
    assert len(VALID_NODES[-1]) == 255
    assert len(INVALID_NODES[-1]) == 256
    _filter(node="A" * 255)
    with pytest.raises(ValidationError):
        _filter(node="A" * 256)


# --------------------------------------------------------------------------------------------------------------------
# AC1 / AC2 / AC3: OpenAPI documents node and a 404 response
# --------------------------------------------------------------------------------------------------------------------
def _openapi_operation() -> dict[str, Any]:
    return main_app.openapi()["paths"][URL]["get"]


def test_ac1_openapi_documents_the_node_query_parameter():
    operation = _openapi_operation()
    assert [p["name"] for p in operation["parameters"]] == ["group_by", "type", "node", "limit", "node_depth"]
    (node,) = [p for p in operation["parameters"] if p["name"] == "node"]
    assert node["in"] == "query"
    assert node["required"] is False
    (string_schema,) = [s for s in node["schema"]["anyOf"] if s.get("type") == "string"]
    assert string_schema["maxLength"] == 255
    assert string_schema["pattern"] == VALID_PATTERN


def test_ac3_openapi_documents_a_404_error_detail_response():
    responses = _openapi_operation()["responses"]
    assert "404" in responses
    ref = responses["404"]["content"]["application/json"]["schema"]["$ref"]
    assert ref.rsplit("/", 1)[-1] == "ErrorDetail"


# --------------------------------------------------------------------------------------------------------------------
# AC1 / AC4 / AC5: sources.annotations applies the node subtree through node_mappings
# --------------------------------------------------------------------------------------------------------------------
def test_ac1_sources_keeps_the_node_itself_and_its_descendants(root: Path, con: Any):
    rows = _scan(con, root, _filter(node=PERSON), PERSON_SUBTREE)
    assert _mapping_counts(rows) == Counter({"entity:person": 5, "entity:actor": 3})


def test_ac1_sources_descendant_alone(root: Path, con: Any):
    rows = _scan(con, root, _filter(node=ACTOR), ["entity:actor"])
    assert _mapping_counts(rows) == Counter({"entity:actor": 3})


def test_ac4_sources_sibling_subtree_does_not_include_person(root: Path, con: Any):
    rows = _scan(con, root, _filter(node=GROUP), ["entity:group"])
    assert _mapping_counts(rows) == Counter({"entity:group": 4})


def test_ac5_sources_never_matches_unmapped_or_null_mappings(root: Path, con: Any):
    everything = [m for mappings in ONTOLOGY.values() for m in mappings]
    rows = _scan(con, root, _filter(node=ALL), everything)
    counts = _mapping_counts(rows)
    assert None not in counts
    assert "entity:loc" not in counts
    assert sum(counts.values()) == 13


def test_ac5_sources_empty_node_mappings_keeps_no_rows(root: Path, con: Any):
    table = sources_module.annotations(con, root, _filter(node=EVENT), node_mappings=[])
    assert table is not None, "a node with no mappings must give an empty table, not None"
    assert table.to_pyarrow().num_rows == 0


def test_ac5_sources_node_combined_with_type_applies_both(root: Path, con: Any):
    rows = _scan(con, root, _filter(node=PERSON, type="entity"), PERSON_SUBTREE)
    assert _mapping_counts(rows) == Counter({"entity:person": 4, "entity:actor": 3})
    assert {r["type"] for r in rows} == {"entity"}

    rows = _scan(con, root, _filter(node=PERSON, type="mention"), PERSON_SUBTREE)
    assert [(r["type"], r["value"], r["mapping"]) for r in rows] == [("mention", "he", "entity:person")]


def test_ac5_sources_node_combined_with_type_matching_nothing(root: Path, con: Any):
    assert _scan(con, root, _filter(node=PERSON, type="token"), PERSON_SUBTREE) == []


def test_ac1_sources_node_set_without_node_mappings_raises(root: Path, con: Any):
    with pytest.raises(ValueError):
        sources_module.annotations(con, root, _filter(node=PERSON))
    with pytest.raises(ValueError):
        sources_module.annotations(con, root, _filter(node=PERSON), node_mappings=None)


@pytest.mark.parametrize("node_mappings", [None, [], ["entity:person"]])
def test_ac1_sources_ignores_node_mappings_when_node_is_unset(root: Path, con: Any, node_mappings: Any):
    rows = _scan(con, root, _filter(), node_mappings)
    assert len(rows) == TOTAL_ROWS


def test_ac1_sources_node_is_not_required_to_be_a_column(root: Path, con: Any):
    # ``node`` has no annotation column; it must not trip the "every field names a column" check.
    assert "node" not in ANNOTATION_SCHEMA.names
    assert len(_scan(con, root, _filter(), None)) == TOTAL_ROWS


def test_ac1_sources_other_fields_without_a_column_are_still_rejected(root: Path, con: Any):
    class _Extra(schemas.AnnotationFilter):
        nonexistent: str | None = None

    with pytest.raises(ValueError, match="nonexistent"):
        sources_module.annotations(con, root, _Extra(node=PERSON), node_mappings=PERSON_SUBTREE)


def test_ac1_sources_keeps_every_column(root: Path, con: Any):
    table = sources_module.annotations(con, root, _filter(node=PERSON), node_mappings=PERSON_SUBTREE)
    assert table is not None
    assert list(table.columns) == ANNOTATION_SCHEMA.names


def test_ac1_sources_matches_mappings_literally(tmp_path: Path, con: Any):
    evil = "x' OR '1'='1"
    _populate(tmp_path, {1: [("entity", "A", evil, None, 2), ("entity", "B", "x", None, 1)]})
    rows = _scan(con, tmp_path, _filter(node=PERSON), [evil])
    assert _mapping_counts(rows) == Counter({evil: 2})
    assert _scan(con, tmp_path, _filter(node=PERSON), ["x' OR '1'='1' --", "%"]) == []


def test_ac1_sources_mapping_match_is_exact(tmp_path: Path, con: Any):
    _populate(tmp_path, {1: [("entity", "A", "Entity:Person", None, 2), ("entity", "B", "entity:person2", None, 1)]})
    assert _scan(con, tmp_path, _filter(node=PERSON), ["entity:person"]) == []


def test_ac1_sources_no_published_files_still_returns_none(tmp_path: Path, con: Any):
    assert sources_module.annotations(con, tmp_path / "missing", _filter(node=PERSON), node_mappings=[]) is None


# --------------------------------------------------------------------------------------------------------------------
# AC1: the repository passes node_mappings to sources
# --------------------------------------------------------------------------------------------------------------------
@pytest.mark.anyio
async def test_ac1_repository_passes_node_mappings_to_sources(root: Path, monkeypatch: pytest.MonkeyPatch):
    real = sources_module.annotations
    seen: list[tuple[Any, Any]] = []

    def spy(con: Any, root_: Path, *args: Any, **kwargs: Any) -> Any:
        filters = args[0] if args else kwargs.get("filters")
        node_mappings = args[1] if len(args) > 1 else kwargs.get("node_mappings")
        seen.append((filters, node_mappings))
        return real(con, root_, *args, **kwargs)

    monkeypatch.setattr(sources_module, "annotations", spy)
    query = schemas.AnnotationCountsQuery(group_by=["mapping"], node=PERSON)

    response = await AnalyticsRepository(root).annotation_counts(query, node_mappings=PERSON_SUBTREE)

    assert len(seen) == 1
    filters, node_mappings = seen[0]
    assert filters.node == PERSON
    assert list(node_mappings) == PERSON_SUBTREE
    assert response.rows == [
        {"mapping": "entity:person", "mention_count": 5, "sentence_count": 5, "document_count": 3},
        {"mapping": "entity:actor", "mention_count": 3, "sentence_count": 3, "document_count": 3},
    ]


@pytest.mark.anyio
async def test_ac1_repository_node_filter_with_group_by_node(root: Path):
    assert await _counts(root, PERSON_SUBTREE, group_by=["node"], node=PERSON) == [
        {"node": PERSON, "mention_count": 5, "sentence_count": 5, "document_count": 3},
        {"node": ACTOR, "mention_count": 3, "sentence_count": 3, "document_count": 3},
    ]


@pytest.mark.anyio
async def test_ac5_repository_node_and_type(root: Path):
    assert await _counts(root, PERSON_SUBTREE, group_by=["type"], node=PERSON, type="entity") == [
        {"type": "entity", "mention_count": 7, "sentence_count": 7, "document_count": 4},
    ]


@pytest.mark.anyio
async def test_ac5_repository_existing_node_without_mappings_gives_no_rows(root: Path):
    assert await _counts(root, [], group_by=["type"], node=EVENT) == []


@pytest.mark.anyio
async def test_ac1_repository_without_node_ignores_node_mappings(root: Path):
    rows = await _counts(root, ["entity:org"], group_by=["type"])
    assert rows == [
        {"type": "entity", "mention_count": 13, "sentence_count": 13, "document_count": 4},
        {"type": "token", "mention_count": 2, "sentence_count": 2, "document_count": 2},
        {"type": "event", "mention_count": 1, "sentence_count": 1, "document_count": 1},
        {"type": "mention", "mention_count": 1, "sentence_count": 1, "document_count": 1},
    ]


# --------------------------------------------------------------------------------------------------------------------
# AC1 / AC4 / AC5: the counts route filters to the node's subtree
# --------------------------------------------------------------------------------------------------------------------
def test_ac1_route_node_matches_the_node_itself_and_its_descendants(root: Path):
    response = _get(_client(root), ["mapping"], node=PERSON)
    assert response.status_code == 200, response.text
    assert response.json() == {
        "rows": [
            {"mapping": "entity:person", "mention_count": 5, "sentence_count": 5, "document_count": 3},
            {"mapping": "entity:actor", "mention_count": 3, "sentence_count": 3, "document_count": 3},
        ]
    }


def test_ac1_route_descendant_node_matches_only_its_own_subtree(root: Path):
    response = _get(_client(root), ["mapping"], node=ACTOR)
    assert response.status_code == 200, response.text
    assert response.json() == {
        "rows": [{"mapping": "entity:actor", "mention_count": 3, "sentence_count": 3, "document_count": 3}]
    }


def test_ac1_route_ancestor_node_matches_every_mapped_descendant(root: Path):
    for top in (ENTITY, ALL):
        response = _get(_client(root), ["mapping"], node=top)
        assert response.status_code == 200, response.text
        assert response.json() == {
            "rows": [
                {"mapping": "entity:person", "mention_count": 5, "sentence_count": 5, "document_count": 3},
                {"mapping": "entity:group", "mention_count": 4, "sentence_count": 4, "document_count": 2},
                {"mapping": "entity:actor", "mention_count": 3, "sentence_count": 3, "document_count": 3},
                {"mapping": "entity:org", "mention_count": 1, "sentence_count": 1, "document_count": 1},
            ]
        }


def test_ac4_route_person_does_not_match_the_person_group_sibling(root: Path):
    response = _get(_client(root), ["mapping"], node=PERSON)
    assert response.status_code == 200, response.text
    assert "entity:group" not in {row["mapping"] for row in response.json()["rows"]}


def test_ac4_route_person_group_does_not_match_person(root: Path):
    response = _get(_client(root), ["mapping"], node=GROUP)
    assert response.status_code == 200, response.text
    assert response.json() == {
        "rows": [{"mapping": "entity:group", "mention_count": 4, "sentence_count": 4, "document_count": 2}]
    }


def test_ac5_route_never_matches_unmapped_or_null_mapping_annotations(root: Path):
    response = _get(_client(root), ["mapping", "type"], node=ALL)
    assert response.status_code == 200, response.text
    rows = response.json()["rows"]
    mappings = {row["mapping"] for row in rows}
    assert None not in mappings
    assert "entity:loc" not in mappings
    assert {row["type"] for row in rows} == {"entity", "mention"}
    assert sum(row["mention_count"] for row in rows) == 13


def test_ac5_route_node_combined_with_type_applies_both(root: Path):
    response = _get(_client(root), ["mapping"], node=PERSON, type="entity")
    assert response.status_code == 200, response.text
    assert response.json() == {
        "rows": [
            {"mapping": "entity:person", "mention_count": 4, "sentence_count": 4, "document_count": 3},
            {"mapping": "entity:actor", "mention_count": 3, "sentence_count": 3, "document_count": 3},
        ]
    }

    response = _get(_client(root), ["mapping"], node=PERSON, type="mention")
    assert response.status_code == 200, response.text
    assert response.json() == {
        "rows": [{"mapping": "entity:person", "mention_count": 1, "sentence_count": 1, "document_count": 1}]
    }

    response = _get(_client(root), ["mapping"], node=GROUP, type="mention")
    assert response.status_code == 200, response.text
    assert response.json() == {"rows": []}


def test_ac1_route_node_combined_with_group_by_node(root: Path):
    ontology = FakeOntologyRepository()
    response = _get(_client(root, ontology), ["node"], node=PERSON)
    assert response.status_code == 200, response.text
    assert response.json() == {
        "rows": [
            {"node": PERSON, "mention_count": 5, "sentence_count": 5, "document_count": 3},
            {"node": ACTOR, "mention_count": 3, "sentence_count": 3, "document_count": 3},
        ]
    }
    assert ontology.subtree_calls == [PERSON]
    assert ontology.mapping_calls == 1


def test_ac1_route_node_with_group_by_node_and_type(root: Path):
    response = _get(_client(root), ["node", "type"], node=ENTITY)
    assert response.status_code == 200, response.text
    assert response.json() == {
        "rows": [
            {"node": PERSON, "type": "entity", "mention_count": 4, "sentence_count": 4, "document_count": 3},
            {"node": GROUP, "type": "entity", "mention_count": 4, "sentence_count": 4, "document_count": 2},
            {"node": ACTOR, "type": "entity", "mention_count": 3, "sentence_count": 3, "document_count": 3},
            {"node": ORG, "type": "entity", "mention_count": 1, "sentence_count": 1, "document_count": 1},
            {"node": PERSON, "type": "mention", "mention_count": 1, "sentence_count": 1, "document_count": 1},
        ]
    }


def test_ac5_route_existing_node_without_mapped_annotations_gives_empty_rows(root: Path):
    response = _get(_client(root), ["type"], node=EVENT)
    assert response.status_code == 200, response.text
    assert response.json() == {"rows": []}


def test_ac1_route_awaits_subtree_mappings_once_before_counting(root: Path):
    events: list[str] = []
    ontology = FakeOntologyRepository(events)
    analytics = SpyAnalyticsRepository(root, events)

    response = _get(_client(root, ontology, analytics), ["type"], node=PERSON)

    assert response.status_code == 200, response.text
    assert ontology.subtree_calls == [PERSON]
    assert events == ["subtree_mappings", "annotation_counts"]
    assert analytics.received == [PERSON_SUBTREE]


@pytest.mark.parametrize(
    ("group_by", "total"),
    # Grouping by node drops the 4 annotations with an unmapped (entity:loc) or null mapping.
    [(["type"], TOTAL_ROWS), (["mapping"], TOTAL_ROWS), (["node"], TOTAL_ROWS - 4)],
)
def test_ac1_route_does_not_read_the_subtree_when_node_is_unset(root: Path, group_by: list[str], total: int):
    ontology = FakeOntologyRepository()
    response = _get(_client(root, ontology), group_by)
    assert response.status_code == 200, response.text
    assert ontology.subtree_calls == []
    assert sum(row["mention_count"] for row in response.json()["rows"]) == total


# --------------------------------------------------------------------------------------------------------------------
# AC2: invalid node -> 422 with ErrorDetail
# --------------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("value", INVALID_NODES)
def test_ac2_route_rejects_invalid_node_with_error_detail(root: Path, value: str):
    events: list[str] = []
    ontology = FakeOntologyRepository(events)
    analytics = SpyAnalyticsRepository(root, events)

    body = _assert_error_detail(_get(_client(root, ontology, analytics), ["type"], node=value), 422)

    assert body["reason"] == "validation_error"
    assert "node" in body["detail"]
    assert events == []


def test_ac2_route_accepts_exactly_255_valid_characters(root: Path):
    # Valid, so it is looked up; the fake ontology has no such node, so the answer is 404 rather than 422.
    ontology = FakeOntologyRepository()
    response = _get(_client(root, ontology), ["type"], node="A" * 255)
    assert response.status_code == 404, response.text
    assert ontology.subtree_calls == ["A" * 255]


# --------------------------------------------------------------------------------------------------------------------
# AC3: a valid path that names no node -> 404 with ErrorDetail
# --------------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("value", [NOPE, "ALL.Entity.Per", "ALL.Entity.Person.Act", "Entity.Person", "all"])
def test_ac3_route_unknown_node_is_404_with_error_detail(root: Path, value: str):
    events: list[str] = []
    ontology = FakeOntologyRepository(events)
    analytics = SpyAnalyticsRepository(root, events)

    _assert_error_detail(_get(_client(root, ontology, analytics), ["type"], node=value), 404)

    assert ontology.subtree_calls == [value]
    assert events == ["subtree_mappings"], "the DuckDB query must not run for an unknown node"


def test_ac3_route_unknown_node_is_404_even_with_no_published_files(tmp_path: Path):
    _assert_error_detail(_get(_client(tmp_path / "missing"), ["type"], node=NOPE), 404)


def test_ac3_route_unknown_node_with_type_is_still_404(root: Path):
    _assert_error_detail(_get(_client(root), ["type"], node=NOPE, type="entity"), 404)


@pytest.mark.parametrize("group_by", [["node"], ["node", "type"]])
def test_ac3_route_unknown_node_with_group_by_node_is_404_before_any_other_work(root: Path, group_by: list[str]):
    events: list[str] = []
    ontology = FakeOntologyRepository(events)
    analytics = SpyAnalyticsRepository(root, events)

    _assert_error_detail(_get(_client(root, ontology, analytics), group_by, node=NOPE), 404)

    assert ontology.subtree_calls == [NOPE]
    assert ontology.mapping_calls == 0, "mapping_nodes must not be awaited for an unknown node"
    assert events == ["subtree_mappings"], "the DuckDB query must not run for an unknown node"


def test_ac5_route_existing_node_without_mappings_with_group_by_node_gives_empty_rows(root: Path):
    response = _get(_client(root), ["node"], node=EVENT)
    assert response.status_code == 200, response.text
    assert response.json() == {"rows": []}


# --------------------------------------------------------------------------------------------------------------------
# AC1: a node with several mappings (separate MULTI_* fixture)
# --------------------------------------------------------------------------------------------------------------------
@pytest.fixture
def multi_root(tmp_path: Path) -> Path:
    return _populate(tmp_path, MULTI_JOBS)


def _multi_client(root: Path, ontology: FakeOntologyRepository | None = None) -> TestClient:
    return _client(root, ontology if ontology is not None else FakeOntologyRepository(ontology=MULTI_ONTOLOGY))


def test_ac1_sources_keeps_rows_of_every_mapping_on_the_node(multi_root: Path, con: Any):
    rows = _scan(con, multi_root, _filter(node=PERSON), MULTI_PERSON_SUBTREE)
    assert _mapping_counts(rows) == Counter({"entity:person": 5, "entity:actor": 3, "entity:human": 2})


def test_ac1_route_counts_rows_of_every_mapping_on_the_node(multi_root: Path):
    response = _get(_multi_client(multi_root), ["mapping"], node=PERSON)
    assert response.status_code == 200, response.text
    assert response.json() == {
        "rows": [
            {"mapping": "entity:person", "mention_count": 5, "sentence_count": 5, "document_count": 3},
            {"mapping": "entity:actor", "mention_count": 3, "sentence_count": 3, "document_count": 3},
            {"mapping": "entity:human", "mention_count": 2, "sentence_count": 2, "document_count": 2},
        ]
    }


def test_ac1_route_passes_every_mapping_on_the_node_to_the_repository(multi_root: Path):
    events: list[str] = []
    ontology = FakeOntologyRepository(events, MULTI_ONTOLOGY)
    analytics = SpyAnalyticsRepository(multi_root, events)

    response = _get(_client(multi_root, ontology, analytics), ["type"], node=PERSON)

    assert response.status_code == 200, response.text
    assert len(analytics.received) == 1
    assert sorted(analytics.received[0]) == sorted(MULTI_PERSON_SUBTREE)
    assert response.json() == {
        "rows": [
            {"type": "entity", "mention_count": 9, "sentence_count": 9, "document_count": 6},
            {"type": "mention", "mention_count": 1, "sentence_count": 1, "document_count": 1},
        ]
    }


def test_ac1_route_multi_mapping_node_with_group_by_node(multi_root: Path):
    response = _get(_multi_client(multi_root), ["node"], node=PERSON)
    assert response.status_code == 200, response.text
    assert response.json() == {
        "rows": [
            {"node": PERSON, "mention_count": 7, "sentence_count": 7, "document_count": 5},
            {"node": ACTOR, "mention_count": 3, "sentence_count": 3, "document_count": 3},
        ]
    }


def test_ac1_route_descendant_of_a_multi_mapping_node_excludes_its_parent_mappings(multi_root: Path):
    response = _get(_multi_client(multi_root), ["mapping"], node=ACTOR)
    assert response.status_code == 200, response.text
    assert response.json() == {
        "rows": [{"mapping": "entity:actor", "mention_count": 3, "sentence_count": 3, "document_count": 3}]
    }


# --------------------------------------------------------------------------------------------------------------------
# AC1 / AC3 / AC4: OntologyRepository.subtree_mappings (SQLAlchemy expression API, ltree <@)
# --------------------------------------------------------------------------------------------------------------------
class _FakeScalars:
    def __init__(self, values: list[Any]) -> None:
        self._values = values

    def __iter__(self):
        return iter(self._values)

    def all(self) -> list[Any]:
        return list(self._values)

    def first(self) -> Any:
        return self._values[0] if self._values else None

    def one_or_none(self) -> Any:
        assert len(self._values) <= 1
        return self.first()

    def unique(self) -> "_FakeScalars":
        return self


class _FakeResult:
    def __init__(self, rows: list[tuple[Any, ...]]) -> None:
        self._rows = rows

    def __iter__(self):
        return iter(self._rows)

    def all(self) -> list[tuple[Any, ...]]:
        return list(self._rows)

    def fetchall(self) -> list[tuple[Any, ...]]:
        return list(self._rows)

    def tuples(self) -> "_FakeResult":
        return self

    def unique(self) -> "_FakeResult":
        return self

    def first(self) -> Any:
        return self._rows[0] if self._rows else None

    def one_or_none(self) -> Any:
        assert len(self._rows) <= 1
        return self.first()

    def scalar(self) -> Any:
        return self._rows[0][0] if self._rows else None

    def scalar_one_or_none(self) -> Any:
        assert len(self._rows) <= 1
        return self.scalar()

    def scalars(self) -> _FakeScalars:
        return _FakeScalars([row[0] for row in self._rows])


class FakeOntologySession:
    """A tiny stand-in for ``AsyncSession`` over ``ONTOLOGY``.

    It evaluates a captured SQLAlchemy statement against the fixture ontology: the bound path parameter selects the
    node itself (``=``) or, when the compiled SQL uses ltree ``<@``, the node and its descendants (label by label). It
    then returns the selected columns (``id``, ``path``, ``name``, ``mapping``, ``ontology_id``, an ``OntologyModel``
    entity, ``count(*)`` or ``EXISTS``) for the matching node or mapping rows. Raw SQL text is refused.
    """

    def __init__(self, ontology: dict[str, list[str]] = ONTOLOGY) -> None:
        self.ontology = ontology
        self.ids = {path: i for i, path in enumerate(ontology, start=1)}
        self.statements: list[Any] = []

    def _rows(self, stmt: Any) -> list[tuple[Any, ...]]:
        assert not isinstance(stmt, (str, TextClause)), "use the SQLAlchemy expression API, not SQL text"
        self.statements.append(stmt)
        compiled = stmt.compile(dialect=postgresql.dialect())
        sql = str(compiled).lower()
        paths = [str(v) for v in compiled.params.values() if isinstance(v, (str, Ltree))]
        assert paths, f"no bound path parameter in {sql}"
        target = paths[0]
        descendant = "<@" in sql

        def matches(path: str) -> bool:
            return path == target or (descendant and path.startswith(target + "."))

        virtual: list[dict[str, Any]] = []
        with_mappings = "annotation_ontology_mappings" in sql
        outer = "outer join" in sql
        for path, mappings in self.ontology.items():
            if not matches(path):
                continue
            node = {"id": self.ids[path], "path": Ltree(path), "name": path.rsplit(".", 1)[-1]}
            if with_mappings:
                virtual += [{**node, "mapping": m, "ontology_id": self.ids[path]} for m in mappings]
                if outer and not mappings:
                    virtual.append({**node, "mapping": None, "ontology_id": None})
            else:
                virtual.append(node)

        descriptions = stmt.column_descriptions
        if len(descriptions) == 1:
            expr = descriptions[0].get("expr")
            name = (descriptions[0].get("name") or "").lower()
            if isinstance(expr, Exists) or name in {"exists", "anon_1"} and "exists" in sql:
                return [(bool(virtual),)]
            if name.startswith("count"):
                return [(len(virtual),)]
        out: list[tuple[Any, ...]] = []
        names = [d.get("name") or f"c{i}" for i, d in enumerate(descriptions)]
        Row = namedtuple("Row", names, rename=True)
        for record in virtual:
            values: list[Any] = []
            for d in descriptions:
                if d.get("type") is OntologyModel and d.get("expr") is OntologyModel:
                    values.append(SimpleNamespace(**record))
                elif d.get("name") in record:
                    values.append(record[d["name"]])
                else:
                    raise AssertionError(f"FakeOntologySession cannot evaluate column {d!r} of {sql}")
            out.append(Row(*values))
        return out

    async def execute(self, stmt: Any, *args: Any, **kwargs: Any) -> _FakeResult:
        return _FakeResult(self._rows(stmt))

    async def scalar(self, stmt: Any, *args: Any, **kwargs: Any) -> Any:
        rows = self._rows(stmt)
        return rows[0][0] if rows else None

    async def scalars(self, stmt: Any, *args: Any, **kwargs: Any) -> _FakeScalars:
        return _FakeScalars([row[0] for row in self._rows(stmt)])


async def _subtree_mappings(path: str, ontology: dict[str, list[str]] = ONTOLOGY) -> tuple[Any, FakeOntologySession]:
    session = FakeOntologySession(ontology)
    repo = ontology_repository_module.OntologyRepository(session)
    return await repo.subtree_mappings(path), session


@pytest.mark.anyio
async def test_ac1_subtree_mappings_returns_the_node_and_descendant_mappings():
    result, _ = await _subtree_mappings(PERSON)
    assert isinstance(result, list)
    assert sorted(result) == sorted(PERSON_SUBTREE)
    assert all(type(m) is str for m in result)


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("path", "expected"),
    [
        (ACTOR, ["entity:actor"]),
        (GROUP, ["entity:group"]),
        (ORG, ["entity:org"]),
        (ENTITY, ["entity:actor", "entity:group", "entity:org", "entity:person"]),
        (ALL, ["entity:actor", "entity:group", "entity:org", "entity:person"]),
    ],
)
async def test_ac1_subtree_mappings_for_each_fixture_node(path: str, expected: list[str]):
    result, _ = await _subtree_mappings(path)
    assert result is not None
    assert sorted(result) == expected


@pytest.mark.anyio
async def test_ac4_subtree_mappings_person_excludes_the_person_group_sibling():
    result, _ = await _subtree_mappings(PERSON)
    assert result is not None
    assert "entity:group" not in result


@pytest.mark.anyio
async def test_ac5_subtree_mappings_existing_node_without_mappings_is_an_empty_list():
    result, _ = await _subtree_mappings(EVENT)
    assert result == []


@pytest.mark.anyio
@pytest.mark.parametrize("path", [NOPE, "ALL.Entity.Per", "ALL.Entity.Person.Act", "Entity.Person"])
async def test_ac3_subtree_mappings_unknown_node_is_none(path: str):
    result, _ = await _subtree_mappings(path)
    assert result is None


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("path", "expected"),
    [
        (PERSON, ["entity:actor", "entity:human", "entity:person"]),
        (ENTITY, ["entity:actor", "entity:group", "entity:human", "entity:org", "entity:person"]),
        (ACTOR, ["entity:actor"]),
    ],
)
async def test_ac1_subtree_mappings_returns_every_mapping_of_a_multi_mapping_node(path: str, expected: list[str]):
    result, _ = await _subtree_mappings(path, MULTI_ONTOLOGY)
    assert result is not None
    assert sorted(result) == expected
    assert len(result) == len(set(result))


@pytest.mark.anyio
async def test_ac1_subtree_mappings_uses_ltree_descendant_match_with_a_bound_path():
    _, session = await _subtree_mappings(PERSON)
    assert session.statements, "subtree_mappings must query through self.session"
    compiled = [stmt.compile(dialect=postgresql.dialect()) for stmt in session.statements]
    sqls = [str(c) for c in compiled]
    assert any("<@" in sql for sql in sqls), sqls
    for c, sql in zip(compiled, sqls, strict=True):
        assert PERSON not in sql, f"the path must be a bound parameter, not formatted into SQL: {sql}"
        assert PERSON in {str(v) for v in c.params.values() if isinstance(v, (str, Ltree))}, sql
    assert any("ontology.path" in sql.lower() for sql in sqls)


# ====================================================================================================================
# Story 070-analytics-node-filter-hyphen-labels
# ====================================================================================================================
@pytest.fixture
def hyphen_root(tmp_path: Path) -> Path:
    return _populate(tmp_path, HYPHEN_JOBS)


def _hyphen_client(root: Path, ontology: FakeOntologyRepository | None = None, analytics: Any = None) -> TestClient:
    fake = ontology if ontology is not None else FakeOntologyRepository(ontology=HYPHEN_ONTOLOGY)
    return _client(root, fake, analytics)


# --------------------------------------------------------------------------------------------------------------------
# AC1: the node filter accepts labels of letters, digits, _ and -, at most 255 characters
# --------------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("value", HYPHEN_VALID_NODES)
def test_s070_ac1_schema_accepts_hyphenated_labels(value: str):
    assert _filter(node=value).node == value
    assert schemas.AnnotationCountsQuery(group_by=["type"], node=value).node == value
    assert schemas.AnnotationCooccurrenceQuery(by="value", node=value).node == value


def test_s070_ac1_255_characters_with_hyphens_is_the_exact_length_limit():
    at_limit = "A-" * 127 + "A"
    over_limit = "A-" * 128
    assert len(at_limit) == 255
    assert len(over_limit) == 256
    assert _filter(node=at_limit).node == at_limit
    with pytest.raises(ValidationError):
        _filter(node=over_limit)


def test_s070_ac1_node_pattern_on_the_field_allows_hyphens():
    field = schemas.AnnotationFilter.model_fields["node"]
    patterns = [getattr(m, "pattern", None) for m in field.metadata if getattr(m, "pattern", None)]
    assert patterns == [VALID_PATTERN]
    max_lengths = [getattr(m, "max_length", None) for m in field.metadata if getattr(m, "max_length", None)]
    assert max_lengths == [255]


def test_s070_ac1_openapi_cooccurrence_node_parameter_allows_hyphens():
    operation = main_app.openapi()["paths"]["/analytics/annotations/cooccurrence"]["get"]
    (node,) = [p for p in operation["parameters"] if p["name"] == "node"]
    (string_schema,) = [s for s in node["schema"]["anyOf"] if s.get("type") == "string"]
    assert string_schema["maxLength"] == 255
    assert string_schema["pattern"] == VALID_PATTERN


@pytest.mark.parametrize("value", HYPHEN_VALID_NODES)
def test_s070_ac1_route_accepts_hyphenated_labels_and_looks_them_up(root: Path, value: str):
    # Valid, so it is looked up; the default fake ontology has none of these nodes, so 404 rather than 422.
    ontology = FakeOntologyRepository()
    _assert_error_detail(_get(_client(root, ontology), ["type"], node=value), 404)
    assert ontology.subtree_calls == [value]


def test_s070_ac1_route_rejects_256_characters_with_hyphens(root: Path):
    events: list[str] = []
    ontology = FakeOntologyRepository(events)
    body = _assert_error_detail(_get(_client(root, ontology), ["type"], node="A-" * 128), 422)
    assert body["reason"] == "validation_error"
    assert events == []


# --------------------------------------------------------------------------------------------------------------------
# AC2: a hyphenated node matches itself and its descendants; an unknown hyphenated path is 404
# --------------------------------------------------------------------------------------------------------------------
def test_s070_ac2_sources_keeps_the_hyphenated_node_and_its_descendants(hyphen_root: Path, con: Any):
    rows = _scan(con, hyphen_root, _filter(node=PRE_MED), PRE_MED_SUBTREE)
    assert _mapping_counts(rows) == Counter({"entity:pre-med": 3, "entity:resident": 1})


def test_s070_ac2_route_hyphenated_node_matches_itself_and_its_descendants(hyphen_root: Path):
    events: list[str] = []
    ontology = FakeOntologyRepository(events, HYPHEN_ONTOLOGY)
    analytics = SpyAnalyticsRepository(hyphen_root, events)

    response = _get(_hyphen_client(hyphen_root, ontology, analytics), ["mapping"], node=PRE_MED)

    assert response.status_code == 200, response.text
    assert response.json() == {
        "rows": [
            {"mapping": "entity:pre-med", "mention_count": 3, "sentence_count": 3, "document_count": 2},
            {"mapping": "entity:resident", "mention_count": 1, "sentence_count": 1, "document_count": 1},
        ]
    }
    assert ontology.subtree_calls == [PRE_MED]
    assert events == ["subtree_mappings", "annotation_counts"]
    assert analytics.received == [PRE_MED_SUBTREE]


def test_s070_ac2_route_hyphenated_descendant_matches_only_its_own_subtree(hyphen_root: Path):
    response = _get(_hyphen_client(hyphen_root), ["mapping"], node=RESIDENT)
    assert response.status_code == 200, response.text
    assert response.json() == {
        "rows": [{"mapping": "entity:resident", "mention_count": 1, "sentence_count": 1, "document_count": 1}]
    }


def test_s070_ac2_route_hyphenated_node_with_group_by_node(hyphen_root: Path):
    response = _get(_hyphen_client(hyphen_root), ["node"], node=PRE_MED)
    assert response.status_code == 200, response.text
    assert response.json() == {
        "rows": [
            {"node": PRE_MED, "mention_count": 3, "sentence_count": 3, "document_count": 2},
            {"node": RESIDENT, "mention_count": 1, "sentence_count": 1, "document_count": 1},
        ]
    }


def test_s070_ac2_route_hyphenated_node_combined_with_type(hyphen_root: Path):
    response = _get(_hyphen_client(hyphen_root), ["type"], node=PRE_MED, type="entity")
    assert response.status_code == 200, response.text
    assert response.json() == {
        "rows": [{"type": "entity", "mention_count": 4, "sentence_count": 4, "document_count": 2}]
    }

    response = _get(_hyphen_client(hyphen_root), ["type"], node=PRE_MED, type="mention")
    assert response.status_code == 200, response.text
    assert response.json() == {"rows": []}


@pytest.mark.parametrize("value", [NO_SUCH, "ALL.Entity.Pre-", "ALL.Entity.Pre-Me", "ALL.Entity.Pre-Med.Res", "-"])
def test_s070_ac2_route_unknown_hyphenated_node_is_404_with_error_detail(hyphen_root: Path, value: str):
    events: list[str] = []
    ontology = FakeOntologyRepository(events, HYPHEN_ONTOLOGY)
    analytics = SpyAnalyticsRepository(hyphen_root, events)

    body = _assert_error_detail(_get(_hyphen_client(hyphen_root, ontology, analytics), ["type"], node=value), 404)

    assert body["reason"] != "validation_error"
    assert ontology.subtree_calls == [value]
    assert events == ["subtree_mappings"], "the DuckDB query must not run for an unknown node"


def test_s070_ac2_route_unknown_hyphenated_node_with_group_by_node_is_404(hyphen_root: Path):
    ontology = FakeOntologyRepository(ontology=HYPHEN_ONTOLOGY)
    _assert_error_detail(_get(_hyphen_client(hyphen_root, ontology), ["node"], node=NO_SUCH), 404)
    assert ontology.subtree_calls == [NO_SUCH]
    assert ontology.mapping_calls == 0


# --------------------------------------------------------------------------------------------------------------------
# AC3: empty labels and other characters are still 422 with an ErrorDetail (also covered by INVALID_NODES above)
# --------------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize(
    "value",
    [
        "ALL..Entity",
        ".ALL",
        "ALL.",
        "Pre-Med.",
        "ALL..Pre-Med",
        ".Pre-Med",
        "ALL.Pre Med",
        "ALL.Pre-Med*",
        "ALL.Pre-Med|x",
        "ALL.Pre-Med;",
        "ALL.Pre-Med'",
        "ALL.Pré-Med",
        "ALL.Pre–Med",
    ],
)
def test_s070_ac3_route_still_rejects_bad_paths_over_the_hyphen_fixture(hyphen_root: Path, value: str):
    events: list[str] = []
    ontology = FakeOntologyRepository(events, HYPHEN_ONTOLOGY)
    analytics = SpyAnalyticsRepository(hyphen_root, events)

    body = _assert_error_detail(_get(_hyphen_client(hyphen_root, ontology, analytics), ["type"], node=value), 422)

    assert body["reason"] == "validation_error"
    assert "node" in body["detail"]
    assert events == [], "nothing is looked up for an invalid node"


# --------------------------------------------------------------------------------------------------------------------
# AC4: Pre and Pre-Med (and Pre-Med-School) are siblings, never each other's subtree
# --------------------------------------------------------------------------------------------------------------------
def test_s070_ac4_route_pre_does_not_match_its_pre_med_sibling(hyphen_root: Path):
    response = _get(_hyphen_client(hyphen_root), ["mapping"], node=PRE)
    assert response.status_code == 200, response.text
    assert response.json() == {
        "rows": [{"mapping": "entity:pre", "mention_count": 2, "sentence_count": 2, "document_count": 2}]
    }


def test_s070_ac4_route_pre_med_does_not_match_pre_or_pre_med_school(hyphen_root: Path):
    response = _get(_hyphen_client(hyphen_root), ["mapping"], node=PRE_MED)
    assert response.status_code == 200, response.text
    mappings = {row["mapping"] for row in response.json()["rows"]}
    assert "entity:pre" not in mappings
    assert "entity:school" not in mappings


def test_s070_ac4_route_pre_med_school_does_not_match_pre_med(hyphen_root: Path):
    response = _get(_hyphen_client(hyphen_root), ["mapping"], node=SCHOOL)
    assert response.status_code == 200, response.text
    assert response.json() == {
        "rows": [{"mapping": "entity:school", "mention_count": 4, "sentence_count": 4, "document_count": 2}]
    }


def test_s070_ac4_route_parent_covers_both_siblings(hyphen_root: Path):
    response = _get(_hyphen_client(hyphen_root), ["mapping"], node=ENTITY)
    assert response.status_code == 200, response.text
    mappings = {row["mapping"] for row in response.json()["rows"]}
    assert {"entity:pre", "entity:pre-med", "entity:resident", "entity:school"} <= mappings


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("path", "expected"),
    [
        (PRE, ["entity:pre"]),
        (PRE_MED, ["entity:pre-med", "entity:resident"]),
        (RESIDENT, ["entity:resident"]),
        (SCHOOL, ["entity:school"]),
    ],
)
async def test_s070_ac4_subtree_mappings_keeps_hyphen_siblings_apart(path: str, expected: list[str]):
    result, _ = await _subtree_mappings(path, HYPHEN_ONTOLOGY)
    assert result is not None
    assert sorted(result) == expected


@pytest.mark.anyio
async def test_s070_ac2_subtree_mappings_unknown_hyphenated_path_is_none():
    result, _ = await _subtree_mappings(NO_SUCH, HYPHEN_ONTOLOGY)
    assert result is None


@pytest.mark.anyio
@pytest.mark.parametrize("path", [PRE_MED, RESIDENT, "-", "a-b_c-1"])
async def test_s070_ac4_subtree_mappings_binds_the_hyphenated_path_unchanged_with_ltree_descendant_of(path: str):
    _, session = await _subtree_mappings(path, HYPHEN_ONTOLOGY)
    assert session.statements, "subtree_mappings must query through self.session"
    compiled = [stmt.compile(dialect=postgresql.dialect()) for stmt in session.statements]
    sqls = [str(c) for c in compiled]
    assert any("<@" in sql for sql in sqls), sqls
    for c, sql in zip(compiled, sqls, strict=True):
        assert path not in sql, f"the path must be a bound parameter, not formatted into SQL: {sql}"
        bound = [v for v in c.params.values() if isinstance(v, (str, Ltree))]
        assert path in {str(v) for v in bound}, sql
        assert any(isinstance(v, Ltree) and str(v) == path for v in bound), "the path is passed through Ltree"
