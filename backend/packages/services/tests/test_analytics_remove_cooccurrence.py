"""Story 087-analytics-remove-cooccurrence: co-occurrence is removed from the backend analytics domain.

Acceptance criteria covered here:
- AC1: ``GET /analytics/cooccurrence`` is removed from ``analytics_router`` and answers 404 (on both router and app),
  and neither ``/analytics/cooccurrence``, ``analyticsCooccurrence`` nor ``Cooccurrence*`` schemas appear in OpenAPI.
- AC2: ``CooccurrenceQuery``, ``CooccurrenceCell``, ``CooccurrenceResponse`` and ``INT64_MAX`` are removed from
  ``analytics.schemas``.
- AC3: ``queries.cooccurrence_cells``, ``AnalyticsRepository.cooccurrence`` and ``analytics.router.cooccurrence`` are
  removed.
- AC4: ``GET /analytics/counts`` (``analyticsCounts``) and ``POST /analytics/rebuild`` (``analyticsRebuild``) stay in
  OpenAPI and ``GET /analytics/counts`` answers 200.

Parquet files live in ``tmp_path``; ontology and metadata repositories are fakes. No models, GPU, network or database
are used.
"""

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
from lang3s.services.domain.analytics import queries, schemas
from lang3s.services.domain.analytics import router as analytics_router_module
from lang3s.services.domain.analytics.repository import AnalyticsRepository, get_analytics_repository
from lang3s.services.domain.analytics.router import analytics_router
from lang3s.services.domain.metadata.router import get_metadata_repository
from lang3s.services.domain.ontology import schemas as ontology_schemas
from lang3s.services.domain.ontology.router import get_ontology_repository

USER = AuthedUser(user_id="user-1", role="user", permissions={})
COOC_URL = "/analytics/cooccurrence"


class FakeOntologyRepository:
    """Stands in for ``OntologyRepository``."""

    def __init__(self) -> None:
        self.calls = 0

    async def nodes_with_mappings(self, paths: list[str] | None = None) -> list[ontology_schemas.OntologyNodeMapping]:
        self.calls += 1
        return [ontology_schemas.OntologyNodeMapping(1, "ALL", "ALL", "entity:person")]


class FakeMetadataRepository:
    """Stands in for ``MetadataRepository``."""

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


@pytest.mark.parametrize(
    "params",
    [
        pytest.param({"row_category": "node", "col_category": "node", "unit": "mention"}, id="with-params"),
        pytest.param({}, id="no-params"),
    ],
)
def test_ac1_cooccurrence_returns_404_on_router(tmp_path: Path, params: dict[str, str]):
    ontology = FakeOntologyRepository()
    response = _client(tmp_path, ontology).get(COOC_URL, params=params)
    assert response.status_code == 404, response.text
    assert ontology.calls == 0


def test_ac1_cooccurrence_returns_404_on_main_app(tmp_path: Path):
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
        response = TestClient(main_app, raise_server_exceptions=False).get(
            COOC_URL, params={"row_category": "node", "col_category": "node", "unit": "mention"}
        )
    finally:
        main_app.dependency_overrides.clear()
        main_app.dependency_overrides.update(original)

    assert response.status_code == 404, response.text
    assert ontology.calls == 0


def test_ac1_cooccurrence_absent_from_router_and_openapi():
    route_paths = {getattr(route, "path", "") for route in analytics_router.routes}
    assert COOC_URL not in route_paths
    assert not [path for path in route_paths if "cooccurrence" in path]

    openapi = main_app.openapi()
    assert COOC_URL not in openapi["paths"]
    assert "analyticsCooccurrence" not in json.dumps(openapi)
    schema_names = set(openapi.get("components", {}).get("schemas", {}))
    assert not {name for name in schema_names if "Cooccurrence" in name}


@pytest.mark.parametrize(
    ("owner", "name"),
    [
        (schemas, "CooccurrenceQuery"),
        (schemas, "CooccurrenceCell"),
        (schemas, "CooccurrenceResponse"),
        (schemas, "INT64_MAX"),
        (queries, "cooccurrence_cells"),
        (AnalyticsRepository, "cooccurrence"),
        (analytics_router_module, "cooccurrence"),
    ],
)
def test_ac2_ac3_cooccurrence_symbols_are_removed(owner: Any, name: str):
    assert not hasattr(owner, name), f"{name} should be removed"


def test_ac4_counts_and_rebuild_remain_available(tmp_path: Path):
    paths = main_app.openapi()["paths"]
    assert paths["/analytics/query"]["get"]["operationId"] == "analyticsQuery"
    assert paths["/analytics/rebuild"]["post"]["operationId"] == "analyticsRebuild"

    response = _client(tmp_path).get("/analytics/query", params={"category": "annotation", "value": "mention_count"})
    assert response.status_code == 200, response.text
    assert response.json()["items"] == []
