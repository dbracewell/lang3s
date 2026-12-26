"""Tests for ``GET /analytics/type_breakdown`` (story 173).

Parquet files live in ``tmp_path``; the ontology repository is a fake that serves a real ``Ontology``. No models, GPU,
network or database are used.
"""

from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pyarrow as pa
import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

from lang3s.nlp.ontology import Ontology, OntologyEntry, OntologyMapping
from lang3s.services.apps.main import app as main_app
from lang3s.services.apps.main import global_coded_exception_handler
from lang3s.services.common.exceptions import CodedException
from lang3s.services.common.security import AuthedUser, require_auth
from lang3s.services.domain.analytics import generations, snapshots
from lang3s.services.domain.analytics.repository import AnalyticsRepository, get_analytics_repository
from lang3s.services.domain.analytics.router import analytics_router
from lang3s.services.domain.ontology.router import get_ontology_repository

USER = AuthedUser(user_id="user-1", role="user", permissions={})
OVERVIEW_URL = "/analytics/overview"
TYPE_BREAKDOWN_URL = "/analytics/type_breakdown"
KINDS = ("entity", "event")

type AnnotationTuple = tuple[str | None, str, str | None]
"""``(annotation_id, type, mapping)``."""


def _node(
    path: str, *children: OntologyEntry, mappings: Sequence[str] = (), name: str | None = None, color: str = "GRAY"
) -> OntologyEntry:
    return OntologyEntry(
        name=name or path.rsplit(".", 1)[-1],
        path=path,
        description=path,
        color=color,
        mappings=[OntologyMapping(mapping=mapping) for mapping in mappings],
        children=list(children),
    )


ONTOLOGY = Ontology(
    root=_node(
        "ALL",
        _node(
            "ALL.Entity",
            _node(
                "ALL.Entity.Physical",
                _node("ALL.Entity.Physical.Person", mappings=["entity:person", "entity:human"], color="GREEN"),
                _node("ALL.Entity.Physical.Place", mappings=["entity:place"]),
                color="TEAL",
            ),
            _node(
                "ALL.Entity.Organization",
                _node("ALL.Entity.Organization.Company", mappings=["entity:company"]),
                mappings=["entity:org"],
                color="AMBER",
            ),
            mappings=["entity:thing"],
            color="BLUE",
        ),
        _node("ALL.EntityOther", mappings=["entityother:thing"]),
        _node(
            "ALL.Event",
            _node("ALL.Event.Attack", mappings=["event:attack"], color="ROSE"),
            _node(
                "ALL.Event.Natural_Disaster",
                _node("ALL.Event.Natural_Disaster.Flood", mappings=["event:flood"], color="CYAN"),
                name="Natural disaster",
                color="ORANGE",
            ),
            color="PINK",
        ),
        mappings=["all:thing"],
        color="RED",
    )
)


class FakeOntologyRepository:
    """Stands in for ``OntologyRepository``."""

    async def get_ontology(self) -> Ontology:
        return ONTOLOGY


def _write_jobs(root: Path, *jobs: Sequence[AnnotationTuple]) -> None:
    """Publish one snapshot generation with one annotation file per job."""
    for number, annotations in enumerate(jobs, start=1):
        rows = [
            {
                "annotation_id": annotation_id,
                "document_id": "d1",
                "sentence_id": "s1",
                "type": type_,
                "value": "x",
                "mapping": mapping,
                "content": "x",
                "normalized": "x",
                "metadata_json": "{}",
                "source": "test",
            }
            for annotation_id, type_, mapping in annotations
        ]
        snapshots.write_annotation_file(
            root / "gen-0001" / "annotations" / f"job-{number}",
            pa.Table.from_pylist(rows, schema=snapshots.ANNOTATION_SCHEMA),
        )
    generations.write_current(root, "gen-0001")


def _client(root: Path, *, authenticated: bool = True) -> TestClient:
    app = FastAPI()

    @app.exception_handler(CodedException)
    async def _coded(request: Request, exc: CodedException):
        return await global_coded_exception_handler(request, exc)

    app.include_router(analytics_router)
    if authenticated:
        app.dependency_overrides[require_auth] = lambda: USER
    app.dependency_overrides[get_analytics_repository] = lambda: AnalyticsRepository(root)
    app.dependency_overrides[get_ontology_repository] = FakeOntologyRepository
    return TestClient(app, raise_server_exceptions=False)


def _breakdown(root: Path, kind: str) -> list[dict[str, Any]]:
    """Return the nodes, after checking that each one is listed once and after its parent."""
    response = _client(root).get(TYPE_BREAKDOWN_URL, params={"kind": kind})
    assert response.status_code == 200, response.text
    nodes = response.json()
    seen: set[str | None] = {None}
    for node in nodes:
        assert node["path"] not in seen, f"{node['path']} is listed twice"
        assert node["parent_path"] in seen, f"{node['path']} comes before its parent"
        seen.add(node["path"])
    return nodes


def _counts(root: Path, kind: str) -> dict[str, int]:
    return {node["path"]: node["mention_count"] for node in _breakdown(root, kind)}


# ====================================================================================================================
# AC1 and AC4: contract, authentication and validation
# ====================================================================================================================
def test_ac1_openapi_registers_analytics_type_breakdown():
    paths = main_app.openapi()["paths"]
    assert TYPE_BREAKDOWN_URL in paths
    assert paths[TYPE_BREAKDOWN_URL]["get"]["operationId"] == "analyticsTypeBreakdown"


@pytest.mark.parametrize(
    ("kind", "expected"),
    [
        pytest.param(
            "entity",
            [
                ("ALL.Entity", None, "Entity", "BLUE", 0),
                ("ALL.Entity.Organization", "ALL.Entity", "Organization", "AMBER", 1),
                ("ALL.Entity.Physical", "ALL.Entity", "Physical", "TEAL", 0),
                ("ALL.Entity.Physical.Person", "ALL.Entity.Physical", "Person", "GREEN", 2),
            ],
            id="entity",
        ),
        pytest.param(
            "event",
            [
                ("ALL", None, "ALL", "RED", 0),
                ("ALL.Event", "ALL", "Event", "PINK", 0),
                ("ALL.Event.Natural_Disaster", "ALL.Event", "Natural disaster", "ORANGE", 0),
                ("ALL.Event.Natural_Disaster.Flood", "ALL.Event.Natural_Disaster", "Flood", "CYAN", 1),
            ],
            id="event",
        ),
    ],
)
def test_ac1_ac2_returns_the_mentioned_nodes_and_their_ancestors(
    tmp_path: Path, kind: str, expected: list[tuple[str, str | None, str, str, int]]
):
    _write_jobs(
        tmp_path,
        [("a1", "entity", "entity:person"), ("a2", "entity", "entity:org")],
        [("a3", "entity", "entity:human"), ("v1", "event", "event:flood")],
    )
    fields = ("path", "parent_path", "name", "color", "mention_count")
    nodes = sorted(_breakdown(tmp_path, kind), key=lambda node: node["path"])
    assert nodes == [dict(zip(fields, values, strict=True)) for values in expected]


@pytest.mark.parametrize("params", [{}, {"kind": "topic"}], ids=["missing", "unknown"])
def test_ac1_ac4_missing_or_unknown_kind_returns_422(tmp_path: Path, params: dict[str, str]):
    assert _client(tmp_path).get(TYPE_BREAKDOWN_URL, params=params).status_code == 422


def test_ac4_request_without_a_token_returns_401(tmp_path: Path):
    response = _client(tmp_path, authenticated=False).get(TYPE_BREAKDOWN_URL, params={"kind": "entity"})
    assert response.status_code == 401


@pytest.mark.parametrize("kind", KINDS)
def test_ac4_without_a_published_snapshot_the_list_is_empty(tmp_path: Path, kind: str):
    assert _breakdown(tmp_path, kind) == []


# ====================================================================================================================
# AC2 and AC3: which annotations count, and where
# ====================================================================================================================
@pytest.mark.parametrize(
    ("type_", "mapping", "entity_counts", "event_counts"),
    [
        pytest.param("entity", "entity:thing", {"ALL.Entity": 1}, {}, id="entity-root-itself"),
        pytest.param(
            "entity",
            "entity:company",
            {"ALL.Entity": 0, "ALL.Entity.Organization": 0, "ALL.Entity.Organization.Company": 1},
            {},
            id="not-added-to-a-mapped-parent",
        ),
        pytest.param("entity", "event:attack", {}, {}, id="entity-mapped-outside-the-entity-tree"),
        pytest.param("entity", "entityother:thing", {}, {}, id="path-that-only-starts-like-entity"),
        pytest.param("entity", "all:thing", {}, {}, id="entity-mapped-to-the-ontology-root"),
        pytest.param("entity", "entity:unknown", {}, {}, id="entity-mapping-not-in-ontology"),
        pytest.param("entity", None, {}, {}, id="entity-without-mapping"),
        pytest.param("event", "event:attack", {}, {"ALL": 0, "ALL.Event": 0, "ALL.Event.Attack": 1}, id="event"),
        pytest.param(
            "event",
            "entity:org",
            {"ALL.Entity": 0, "ALL.Entity.Organization": 1},
            {"ALL": 0, "ALL.Entity": 0, "ALL.Entity.Organization": 1},
            id="event-mapped-inside-the-entity-tree",
        ),
        pytest.param("event", "all:thing", {}, {"ALL": 1}, id="event-mapped-to-the-ontology-root"),
        pytest.param("event", "event:unknown", {}, {}, id="event-mapping-not-in-ontology"),
        pytest.param("event", None, {}, {}, id="event-without-mapping"),
    ],
)
def test_ac2_ac3_an_annotation_counts_only_for_the_node_it_is_mapped_to(
    tmp_path: Path, type_: str, mapping: str | None, entity_counts: dict[str, int], event_counts: dict[str, int]
):
    _write_jobs(tmp_path, [("a1", type_, mapping)])
    assert {kind: _counts(tmp_path, kind) for kind in KINDS} == {"entity": entity_counts, "event": event_counts}


def test_ac2_each_annotation_counts_once_and_entity_counts_add_up_to_the_overview_total(tmp_path: Path):
    repeated: list[AnnotationTuple] = [
        ("a1", "entity", "entity:person"),
        ("a2", "entity", "entity:org"),
        ("v1", "event", "event:attack"),
    ]
    _write_jobs(
        tmp_path,
        [*repeated, ("a3", "entity", "entity:person"), ("a4", "entity", "event:attack")],
        [
            *repeated,
            ("a5", "entity", "entity:company"),
            ("v2", "event", "event:attack"),
            ("v3", "event", "entity:place"),
            (None, "entity", "entity:person"),
            (None, "event", "event:flood"),
        ],
    )
    entity_counts = _counts(tmp_path, "entity")
    assert entity_counts == {
        "ALL.Entity": 0,
        "ALL.Entity.Organization": 1,
        "ALL.Entity.Organization.Company": 1,
        "ALL.Entity.Physical": 0,
        "ALL.Entity.Physical.Person": 2,
        "ALL.Entity.Physical.Place": 1,
    }
    assert _counts(tmp_path, "event") == {
        "ALL": 0,
        "ALL.Entity": 0,
        "ALL.Entity.Physical": 0,
        "ALL.Entity.Physical.Place": 1,
        "ALL.Event": 0,
        "ALL.Event.Attack": 2,
    }
    overview = _client(tmp_path).get(OVERVIEW_URL).json()
    assert sum(entity_counts.values()) == overview["entity_mention_count"]
