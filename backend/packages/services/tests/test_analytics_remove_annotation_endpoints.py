"""Story 081-analytics-remove-annotation-endpoints: the old annotation counts and co-occurrence endpoints are removed.

Acceptance criteria covered here (criterion 3 is ``frontend/src/lib/features/analytics/no-annotation-endpoints.test.ts``
and criterion 4 is the unchanged tests of ``GET /analytics/counts``, ``GET /analytics/cooccurrence`` and the pages):

- AC1: ``GET /analytics/annotations/counts`` and ``GET /analytics/annotations/cooccurrence`` answer 404 to an
  authenticated user, and neither path nor its operation id (``analyticsAnnotationCounts``,
  ``analyticsAnnotationCooccurrence``) is in the app's OpenAPI document.
- AC2: the schemas, ``queries.py`` builders, repository methods and helpers used only by those endpoints are gone:
  ``schemas.AnnotationGroupBy``, ``AnnotationFilter``, ``_AnnotationGrouping``, ``AnnotationCountsQuery``,
  ``AnnotationCountsResponse``, ``AnnotationCooccurrenceBy``, ``_AnnotationCooccurrenceItem``,
  ``AnnotationCooccurrenceQuery``, ``AnnotationCooccurrenceRow`` and ``AnnotationCooccurrenceResponse``;
  ``queries.counts``, ``queries.cooccurrence``, ``queries.with_node`` and ``queries.rollup_node``;
  ``AnalyticsRepository.annotation_counts`` and ``.annotation_cooccurrence`` (and the ``asyncio`` import kept only for
  their tests); the routes ``annotation_counts`` and ``annotation_cooccurrence`` and the helper ``_node_mappings``;
  ``sources.NODE_FILTER`` and the ``filters`` and ``node_mappings`` parameters of ``sources.annotations``, which takes
  only ``con`` and ``root``; ``OntologyRepository.mapping_nodes`` and ``.subtree_mappings``; and
  ``ontology.schemas.MappingNode``. The code used by ``GET /analytics/counts`` and ``GET /analytics/cooccurrence``
  stays.

Parquet files live in ``tmp_path``; the ontology and metadata repositories are fakes. No models, GPU, network or
database are used.
"""

import inspect
import json
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.testclient import TestClient

from lang3s.services.apps.main import app as main_app
from lang3s.services.apps.main import global_coded_exception_handler, validation_exception_handler
from lang3s.services.common.exceptions import CodedException
from lang3s.services.common.security import AuthedUser, require_auth
from lang3s.services.domain.analytics import queries, schemas, sources
from lang3s.services.domain.analytics import repository as analytics_repository
from lang3s.services.domain.analytics import router as analytics_router_module
from lang3s.services.domain.analytics.repository import AnalyticsRepository, get_analytics_repository
from lang3s.services.domain.analytics.router import analytics_router
from lang3s.services.domain.metadata.router import get_metadata_repository
from lang3s.services.domain.ontology import schemas as ontology_schemas
from lang3s.services.domain.ontology.repository import OntologyRepository
from lang3s.services.domain.ontology.router import get_ontology_repository

USER = AuthedUser(user_id="user-1", role="user", permissions={})

OLD_COUNTS_URL = "/analytics/annotations/counts"
OLD_COOCCURRENCE_URL = "/analytics/annotations/cooccurrence"
OLD_OPERATION_IDS = ["analyticsAnnotationCounts", "analyticsAnnotationCooccurrence"]


class FakeOntologyRepository:
    """Stands in for ``OntologyRepository``: the new routes read the ontology rows from it."""

    def __init__(self) -> None:
        self.calls = 0

    async def nodes_with_mappings(self) -> list[ontology_schemas.OntologyNodeMapping]:
        self.calls += 1
        return [ontology_schemas.OntologyNodeMapping(1, "ALL", "ALL", "entity:person")]


class FakeMetadataRepository:
    """Stands in for ``MetadataRepository`` (story 077): every metadata entry exists."""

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
    repository = AnalyticsRepository(root)
    app.dependency_overrides[get_analytics_repository] = lambda: repository
    fake = ontology if ontology is not None else FakeOntologyRepository()
    app.dependency_overrides[get_ontology_repository] = lambda: fake
    metadata = FakeMetadataRepository()
    app.dependency_overrides[get_metadata_repository] = lambda: metadata
    return TestClient(app, raise_server_exceptions=False)


# ====================================================================================================================
# AC1: the old routes answer 404 and are not in the OpenAPI document
# ====================================================================================================================
@pytest.mark.parametrize(
    ("url", "params"),
    [
        pytest.param(OLD_COUNTS_URL, {"group_by": "type"}, id="counts"),
        pytest.param(OLD_COUNTS_URL, {}, id="counts-no-params"),
        pytest.param(OLD_COOCCURRENCE_URL, {"by": "type"}, id="cooccurrence"),
        pytest.param(OLD_COOCCURRENCE_URL, {}, id="cooccurrence-no-params"),
    ],
)
def test_ac1_old_routes_return_404_to_an_authenticated_user(tmp_path: Path, url: str, params: dict[str, str]):
    ontology = FakeOntologyRepository()

    response = _client(tmp_path, ontology).get(url, params=params)

    assert response.status_code == 404, response.text
    # No old handler ran: it would have read the ontology (or answered 200 or 422).
    assert ontology.calls == 0


@pytest.mark.parametrize(
    ("url", "params"),
    [(OLD_COUNTS_URL, {"group_by": "type"}), (OLD_COOCCURRENCE_URL, {"by": "type"})],
)
def test_ac1_old_routes_return_404_on_the_real_app(tmp_path: Path, url: str, params: dict[str, str]):
    # The real app with an authenticated user and no database: the repositories are fakes or read ``tmp_path``.
    ontology = FakeOntologyRepository()
    overrides = {
        require_auth: lambda: USER,
        get_analytics_repository: lambda: AnalyticsRepository(tmp_path),
        get_ontology_repository: lambda: ontology,
        get_metadata_repository: FakeMetadataRepository,
    }
    original = dict(main_app.dependency_overrides)
    main_app.dependency_overrides.update(overrides)
    try:
        response = TestClient(main_app, raise_server_exceptions=False).get(url, params=params)
    finally:
        main_app.dependency_overrides.clear()
        main_app.dependency_overrides.update(original)

    assert response.status_code == 404, response.text
    assert ontology.calls == 0


def test_ac1_analytics_router_has_no_annotation_routes():
    paths = {getattr(route, "path", "") for route in analytics_router.routes}
    assert OLD_COUNTS_URL not in paths
    assert OLD_COOCCURRENCE_URL not in paths
    assert not [path for path in paths if path.startswith("/analytics/annotations")]


def test_ac1_openapi_has_no_annotation_paths():
    paths = main_app.openapi()["paths"]
    assert OLD_COUNTS_URL not in paths
    assert OLD_COOCCURRENCE_URL not in paths
    assert not [path for path in paths if path.startswith("/analytics/annotations")]


@pytest.mark.parametrize("operation_id", OLD_OPERATION_IDS)
def test_ac1_openapi_has_no_old_operation_id(operation_id: str):
    assert operation_id not in json.dumps(main_app.openapi())


def test_ac1_openapi_has_no_old_annotation_schemas():
    names = set(main_app.openapi().get("components", {}).get("schemas", {}))
    assert not {name for name in names if name.startswith(("AnnotationCounts", "AnnotationCooccurrence"))}


def test_ac1_ac4_new_routes_stay_in_openapi():
    paths = main_app.openapi()["paths"]
    assert paths["/analytics/counts"]["get"]["operationId"] == "analyticsCounts"
    assert paths["/analytics/cooccurrence"]["get"]["operationId"] == "analyticsCooccurrence"


def test_ac1_ac4_new_routes_still_answer(tmp_path: Path):
    client = _client(tmp_path)

    counts = client.get("/analytics/counts", params={"category": "node", "unit": "mention"})
    cooccurrence = client.get(
        "/analytics/cooccurrence", params={"row_category": "node", "col_category": "node", "unit": "mention"}
    )

    assert counts.status_code == 200, counts.text
    assert counts.json()["items"] == []
    assert cooccurrence.status_code == 200, cooccurrence.text
    assert cooccurrence.json()["cells"] == []


# ====================================================================================================================
# AC2: the code used only by the old endpoints is removed; the code of the new endpoints stays
# ====================================================================================================================
REMOVED: list[tuple[Any, str]] = [
    (schemas, "AnnotationGroupBy"),
    (schemas, "AnnotationFilter"),
    (schemas, "_AnnotationGrouping"),
    (schemas, "AnnotationCountsQuery"),
    (schemas, "AnnotationCountsResponse"),
    (schemas, "AnnotationCooccurrenceBy"),
    (schemas, "_AnnotationCooccurrenceItem"),
    (schemas, "AnnotationCooccurrenceQuery"),
    (schemas, "AnnotationCooccurrenceRow"),
    (schemas, "AnnotationCooccurrenceResponse"),
    (queries, "counts"),
    (queries, "cooccurrence"),
    (queries, "with_node"),
    (queries, "rollup_node"),
    (AnalyticsRepository, "annotation_counts"),
    (AnalyticsRepository, "annotation_cooccurrence"),
    (analytics_repository, "asyncio"),
    (analytics_repository, "_cell"),
    (analytics_router_module, "annotation_counts"),
    (analytics_router_module, "annotation_cooccurrence"),
    (analytics_router_module, "_node_mappings"),
    (sources, "NODE_FILTER"),
    (OntologyRepository, "mapping_nodes"),
    (OntologyRepository, "subtree_mappings"),
    (ontology_schemas, "MappingNode"),
]


def _id(owner: Any) -> str:
    """``analytics.schemas`` for a module, the class name for a class."""
    name: str = getattr(owner, "__name__", str(owner))
    return ".".join(name.split(".")[-2:])


@pytest.mark.parametrize(("owner", "name"), [pytest.param(o, n, id=f"{_id(o)}.{n}") for o, n in REMOVED])
def test_ac2_old_only_code_is_removed(owner: Any, name: str):
    assert not hasattr(owner, name), f"{_id(owner)}.{name} is used only by the removed endpoints"


def test_ac2_sources_annotations_takes_only_con_and_root():
    assert list(inspect.signature(sources.annotations).parameters) == ["con", "root"]


def test_ac2_sources_annotations_needs_no_filter_types():
    source = inspect.getsource(sources)
    assert "AnnotationFilter" not in source
    assert "node_mappings" not in source


KEPT: list[tuple[Any, str]] = [
    (schemas, "NODE_PATH_PATTERN"),
    (schemas, "NODE_PATH_MAX_LENGTH"),
    (schemas, "INT64_MAX"),
    (schemas, "NodePath"),
    (schemas, "CategorySpec"),
    (schemas, "CountsQuery"),
    (schemas, "CountsResponse"),
    (schemas, "CooccurrenceQuery"),
    (schemas, "CooccurrenceResponse"),
    (queries, "unit_counts"),
    (queries, "cooccurrence_cells"),
    (queries, "node_units"),
    (queries, "metadata_units"),
    (queries, "topic_units"),
    (queries, "sentence_key"),
    (AnalyticsRepository, "counts"),
    (AnalyticsRepository, "cooccurrence"),
    (analytics_router_module, "counts"),
    (analytics_router_module, "cooccurrence"),
    (OntologyRepository, "nodes_with_mappings"),
    (ontology_schemas, "OntologyNodeMapping"),
    (sources, "annotations"),
    (sources, "SOURCE_COLUMN"),
]


@pytest.mark.parametrize(("owner", "name"), [pytest.param(o, n, id=f"{_id(o)}.{n}") for o, n in KEPT])
def test_ac2_code_of_the_new_endpoints_stays(owner: Any, name: str):
    assert hasattr(owner, name), f"{_id(owner)}.{name} is used by GET /analytics/counts or GET /analytics/cooccurrence"
