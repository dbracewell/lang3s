"""Story 091-analytics-remove-legacy-counts: legacy counts endpoint and old query code are removed.

Acceptance criteria covered here:
- AC1: ``GET /analytics/counts`` and ``_check_metadata_key`` are removed from ``analytics.router``, requests to
  ``/analytics/counts`` return 404 on both router and app, and ``analyticsCounts`` / legacy schemas are absent from
  OpenAPI.
- AC2: Legacy query models/constants (``CategorySpec``, ``CountsQuery``, ``CountItem``, ``CountsResponse``,
  ``AnalyticsUnit``, ``AnalyticsShow``, ``CATEGORY_UNITS``, ``CATEGORY_SHOWS``, ``NODE_PATH_PATTERN``,
  ``NODE_PATH_MAX_LENGTH``, ``MAX_NODES``, ``NodePath``, ``IMPLEMENTED_CATEGORIES``) are removed from
  ``analytics.schemas``.
- AC3: Legacy query builders (``node_units``, ``expand_paths``, ``topic_units``, ``metadata_units``, ``unit_counts``)
  and legacy repository code (``AnalyticsRepository.counts``, ``_Axis``, ``_AxisPage``, ``_read_sources``) are removed
  from ``analytics.queries`` and ``analytics.repository``.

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
from lang3s.services.domain.analytics import repository as analytics_repository
from lang3s.services.domain.analytics import router as analytics_router_module
from lang3s.services.domain.analytics.repository import AnalyticsRepository, get_analytics_repository
from lang3s.services.domain.analytics.router import analytics_router
from lang3s.services.domain.metadata.models import DataType, MetadataSource
from lang3s.services.domain.metadata.router import get_metadata_repository
from lang3s.services.domain.ontology import schemas as ontology_schemas
from lang3s.services.domain.ontology.router import get_ontology_repository

USER = AuthedUser(user_id="user-1", role="user", permissions={})
COUNTS_URL = "/analytics/counts"


class FakeOntologyRepository:
    def __init__(self) -> None:
        self.calls = 0

    async def nodes_with_mappings(self, paths: list[str] | None = None) -> list[ontology_schemas.OntologyNodeMapping]:
        self.calls += 1
        return []


class FakeMetadataRepository:
    async def types_by_source(self, source: MetadataSource) -> dict[str, DataType]:
        return {}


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
    app.dependency_overrides[get_metadata_repository] = FakeMetadataRepository
    return TestClient(app, raise_server_exceptions=False)


@pytest.mark.parametrize(
    "params",
    [
        pytest.param({"category": "node", "unit": "mention"}, id="with-params"),
        pytest.param({}, id="no-params"),
    ],
)
def test_ac1_legacy_counts_returns_404_on_router(tmp_path: Path, params: dict[str, str]):
    ontology = FakeOntologyRepository()
    response = _client(tmp_path, ontology).get(COUNTS_URL, params=params)
    assert response.status_code == 404, response.text
    assert ontology.calls == 0


def test_ac1_legacy_counts_returns_404_on_main_app(tmp_path: Path):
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
            COUNTS_URL, params={"category": "node", "unit": "mention"}
        )
    finally:
        main_app.dependency_overrides.clear()
        main_app.dependency_overrides.update(original)

    assert response.status_code == 404, response.text
    assert ontology.calls == 0


def test_ac1_legacy_counts_absent_from_router_and_openapi():
    route_paths = {getattr(route, "path", "") for route in analytics_router.routes}
    assert COUNTS_URL not in route_paths

    openapi = main_app.openapi()
    assert COUNTS_URL not in openapi["paths"]
    assert "analyticsCounts" not in json.dumps(openapi)
    schema_names = set(openapi.get("components", {}).get("schemas", {}))
    for legacy_schema in ("CountsQuery", "CountsResponse", "CountItem", "CategorySpec"):
        assert legacy_schema not in schema_names


REMOVED_SYMBOLS: list[tuple[Any, str]] = [
    (analytics_router_module, "counts"),
    (analytics_router_module, "_check_metadata_key"),
    (schemas, "CategorySpec"),
    (schemas, "CountsQuery"),
    (schemas, "CountItem"),
    (schemas, "CountsResponse"),
    (schemas, "AnalyticsUnit"),
    (schemas, "AnalyticsShow"),
    (schemas, "CATEGORY_UNITS"),
    (schemas, "CATEGORY_SHOWS"),
    (schemas, "NODE_PATH_PATTERN"),
    (schemas, "NODE_PATH_MAX_LENGTH"),
    (schemas, "NodePath"),
    (schemas, "IMPLEMENTED_CATEGORIES"),
    (queries, "node_units"),
    (queries, "expand_paths"),
    (queries, "topic_units"),
    (queries, "metadata_units"),
    (queries, "unit_counts"),
    (AnalyticsRepository, "counts"),
    (analytics_repository, "_Axis"),
    (analytics_repository, "_AxisPage"),
    (analytics_repository, "_read_sources"),
]


@pytest.mark.parametrize(("owner", "name"), REMOVED_SYMBOLS)
def test_ac1_ac2_ac3_legacy_symbols_are_removed(owner: Any, name: str):
    assert not hasattr(owner, name), f"{name} should be removed"


def test_simplified_query_and_rebuild_remain_available(tmp_path: Path):
    paths = main_app.openapi()["paths"]
    assert paths["/analytics/query"]["get"]["operationId"] == "analyticsQuery"
    assert paths["/analytics/rebuild"]["post"]["operationId"] == "analyticsRebuild"

    response = _client(tmp_path).get("/analytics/query", params={"category": "annotation", "value": "mention_count"})
    assert response.status_code == 200, response.text
    assert response.json()["items"] == []
