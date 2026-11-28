"""Story 030-pagination-bounds: paged API routes reject oversized pages and invalid cursors.

Acceptance criteria covered here:
  criterion 1: ``PaginatedQuery.limit`` accepts 5 to 100 inclusive. ``?limit=101`` on ``/doc`` returns 422 and runs
               no query.
  criterion 2: ``PaginatedQuery.cursor`` must be at least 1. ``?cursor=0`` and ``?cursor=-3`` return 422, not 500.
               Omitting it still returns the first page. (Review fix: the cursor is also capped at 1,000,000 so a
               huge cursor cannot overflow the offset into a database error.)
  criterion 3: the OpenAPI schema for ``limit`` and ``cursor`` states these bounds.
  criterion 4: the single-document route is served at ``/doc/{document_id}``, not ``/doc/doc/{document_id}``.
  criterion 5: services tests cover each criterion above (this file).

The text repository is replaced with an ``AsyncMock`` through ``app.dependency_overrides``, and ``require_auth`` is
overridden with a plain user, so no database or JWKS is touched.
"""

from typing import Any
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.testclient import TestClient
from pydantic import ValidationError

from lang3s.nlp.schema import Document, Text
from lang3s.services.apps.main import app as main_app
from lang3s.services.apps.main import global_coded_exception_handler, validation_exception_handler
from lang3s.services.common.exceptions import CodedException
from lang3s.services.common.schemas import PaginatedQuery
from lang3s.services.common.security import AuthedUser, require_auth
from lang3s.services.domain.text.router import document_router, get_text_repository
from lang3s.services.domain.text.schemas import DocumentListResponse

USER = AuthedUser(user_id="user-1", role="user", permissions={})


def _repo() -> AsyncMock:
    repo = AsyncMock()
    repo.list_documents.return_value = DocumentListResponse(items=[], total=0)
    repo.get_document.return_value = Document(
        id="abc",
        title="A title",
        text=Text(content="hello world", document_id="abc", start=0, end=0),
    )
    return repo


def _client(repo: AsyncMock) -> TestClient:
    app = FastAPI()

    @app.exception_handler(CodedException)
    async def _coded(request: Request, exc: CodedException):
        return await global_coded_exception_handler(request, exc)

    app.add_exception_handler(RequestValidationError, validation_exception_handler)  # type: ignore[arg-type]
    app.include_router(document_router)
    app.dependency_overrides[require_auth] = lambda: USER
    app.dependency_overrides[get_text_repository] = lambda: repo
    return TestClient(app, raise_server_exceptions=False)


def _passed_query(repo: AsyncMock) -> PaginatedQuery:
    repo.list_documents.assert_awaited_once()
    query = repo.list_documents.await_args.args[0]
    assert isinstance(query, PaginatedQuery)
    return query


def _assert_validation_error(response: Any, param: str) -> None:
    """422 responses carry the generic ``ErrorDetail`` shape from ``validation_exception_handler``."""
    assert response.status_code == 422
    body = response.json()
    assert body["code"] == 422
    assert body["reason"] == "validation_error"
    assert isinstance(body["detail"], str)
    assert f"query.{param}" in body["detail"]


def _doc_list_params() -> dict[str, dict[str, Any]]:
    spec = main_app.openapi()
    operation = spec["paths"]["/doc"]["get"]
    return {p["name"]: p for p in operation.get("parameters", [])}


# --------------------------------------------------------------------------------------------------------------------
# criterion 1: limit bounds
# --------------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("limit", [5, 100])
def test_criterion_1_schema_accepts_limit_bounds(limit: int):
    assert PaginatedQuery(limit=limit).limit == limit


@pytest.mark.parametrize("limit", [4, 101, 0, -1])
def test_criterion_1_schema_rejects_limit_out_of_bounds(limit: int):
    with pytest.raises(ValidationError):
        PaginatedQuery(limit=limit)


def test_criterion_1_schema_default_limit_is_25():
    assert PaginatedQuery().limit == 25


@pytest.mark.parametrize("limit", ["101", "4", "0", "-1", "abc", "10.5"])
def test_criterion_1_route_rejects_invalid_limit_with_error_detail_without_querying(limit: str):
    repo = _repo()
    response = _client(repo).get("/doc", params={"limit": limit})
    _assert_validation_error(response, "limit")
    repo.list_documents.assert_not_awaited()


@pytest.mark.parametrize("limit", [5, 100])
def test_criterion_1_route_accepts_limit_bounds(limit: int):
    repo = _repo()
    response = _client(repo).get("/doc", params={"limit": limit})
    assert response.status_code == 200
    assert _passed_query(repo).limit == limit


def test_criterion_1_route_default_limit_is_25():
    repo = _repo()
    response = _client(repo).get("/doc")
    assert response.status_code == 200
    assert _passed_query(repo).limit == 25


# --------------------------------------------------------------------------------------------------------------------
# criterion 2: cursor bounds
# --------------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("cursor", [0, -3])
def test_criterion_2_schema_rejects_cursor_below_one(cursor: int):
    with pytest.raises(ValidationError):
        PaginatedQuery(cursor=cursor)


def test_criterion_2_schema_rejects_null_cursor():
    with pytest.raises(ValidationError):
        PaginatedQuery(cursor=None)  # type: ignore[arg-type]


@pytest.mark.parametrize("cursor", [1, 2])
def test_criterion_2_schema_accepts_cursor_at_least_one(cursor: int):
    assert PaginatedQuery(cursor=cursor).cursor == cursor


def test_criterion_2_schema_default_cursor_is_first_page_with_zero_offset():
    query = PaginatedQuery()
    assert query.cursor == 1
    assert query.offset == 0


def test_criterion_2_schema_offset_is_cursor_minus_one_times_limit():
    assert PaginatedQuery(cursor=3, limit=10).offset == 20


@pytest.mark.parametrize("cursor", ["0", "-3", "", "abc"])
def test_criterion_2_route_rejects_invalid_cursor_with_error_detail_without_querying(cursor: str):
    repo = _repo()
    response = _client(repo).get("/doc", params={"cursor": cursor})
    _assert_validation_error(response, "cursor")
    repo.list_documents.assert_not_awaited()


def test_criterion_2_schema_accepts_cursor_upper_bound():
    assert PaginatedQuery(cursor=1_000_000).cursor == 1_000_000


@pytest.mark.parametrize("cursor", [1_000_001, 10**20])
def test_criterion_2_schema_rejects_cursor_above_upper_bound(cursor: int):
    with pytest.raises(ValidationError):
        PaginatedQuery(cursor=cursor)


@pytest.mark.parametrize("cursor", ["1000001", "100000000000000000000"])
def test_criterion_2_route_rejects_cursor_above_upper_bound_without_querying(cursor: str):
    repo = _repo()
    response = _client(repo).get("/doc", params={"cursor": cursor})
    _assert_validation_error(response, "cursor")
    repo.list_documents.assert_not_awaited()


def test_criterion_2_route_accepts_cursor_upper_bound():
    repo = _repo()
    response = _client(repo).get("/doc", params={"cursor": "1000000"})
    assert response.status_code == 200
    assert _passed_query(repo).cursor == 1_000_000


def test_criterion_2_route_without_cursor_returns_first_page():
    repo = _repo()
    response = _client(repo).get("/doc")
    assert response.status_code == 200
    query = _passed_query(repo)
    assert query.cursor == 1
    assert query.offset == 0


def test_criterion_2_route_passes_cursor_and_offset():
    repo = _repo()
    response = _client(repo).get("/doc", params={"cursor": 3, "limit": 10})
    assert response.status_code == 200
    query = _passed_query(repo)
    assert query.cursor == 3
    assert query.limit == 10
    assert query.offset == 20


def test_criterion_2_generate_page_with_extra_item_returns_next_cursor_and_trims():
    query = PaginatedQuery(cursor=2, limit=5)
    items = list(range(6))
    assert query.generate_page(items) == (3, [0, 1, 2, 3, 4])


def test_criterion_2_generate_page_on_last_page_returns_no_cursor_and_all_items():
    query = PaginatedQuery(cursor=2, limit=5)
    items = list(range(5))
    assert query.generate_page(items) == (None, [0, 1, 2, 3, 4])


def test_criterion_2_generate_page_with_no_items_returns_no_cursor_and_empty_list():
    assert PaginatedQuery(cursor=1, limit=5).generate_page([]) == (None, [])


def test_criterion_2_generate_page_with_partial_page_returns_no_cursor_and_same_items():
    assert PaginatedQuery(cursor=1, limit=5).generate_page([0, 1, 2]) == (None, [0, 1, 2])


def test_criterion_2_generate_page_on_first_page_with_extra_item_returns_cursor_two():
    query = PaginatedQuery(cursor=1, limit=5)
    assert query.generate_page(list(range(6))) == (2, [0, 1, 2, 3, 4])


# --------------------------------------------------------------------------------------------------------------------
# criterion 3: OpenAPI states the bounds
# --------------------------------------------------------------------------------------------------------------------


def test_criterion_3_openapi_limit_states_bounds_and_default():
    schema = _doc_list_params()["limit"]["schema"]
    assert schema.get("minimum") == 5
    assert schema.get("maximum") == 100
    assert schema.get("default") == 25


def test_criterion_3_openapi_cursor_states_minimum_and_default():
    schema = _doc_list_params()["cursor"]["schema"]
    assert schema.get("minimum") == 1
    assert schema.get("default") == 1
    assert schema.get("type") == "integer"


def test_criterion_3_openapi_cursor_states_maximum():
    schema = _doc_list_params()["cursor"]["schema"]
    assert schema.get("maximum") == 1_000_000


def test_criterion_3_model_json_schema_cursor_states_maximum():
    field_schema = PaginatedQuery.model_json_schema()["properties"]["cursor"]
    assert field_schema.get("maximum") == 1_000_000


def test_criterion_3_openapi_cursor_is_not_nullable():
    schema = _doc_list_params()["cursor"]["schema"]
    assert schema.get("nullable") is not True
    assert "anyOf" not in schema
    assert schema.get("type") != "null"


def test_criterion_3_openapi_cursor_bounds_come_from_the_model_constraints():
    field_schema = PaginatedQuery.model_json_schema()["properties"]["cursor"]
    assert field_schema.get("nullable") is not True
    assert "anyOf" not in field_schema
    assert field_schema.get("minimum") == 1
    limit_schema = PaginatedQuery.model_json_schema()["properties"]["limit"]
    assert limit_schema.get("minimum") == 5
    assert limit_schema.get("maximum") == 100


# --------------------------------------------------------------------------------------------------------------------
# criterion 4: single-document route path
# --------------------------------------------------------------------------------------------------------------------


def test_criterion_4_get_document_served_at_doc_document_id():
    repo = _repo()
    response = _client(repo).get("/doc/abc")
    assert response.status_code == 200
    repo.get_document.assert_awaited_once_with("abc")
    assert response.json()["id"] == "abc"


def test_criterion_4_old_doc_doc_path_is_not_routed():
    repo = _repo()
    response = _client(repo).get("/doc/doc/abc")
    assert response.status_code == 404
    repo.get_document.assert_not_awaited()


def test_criterion_4_openapi_has_new_document_path_and_not_old_one():
    paths = main_app.openapi()["paths"]
    assert "/doc/{document_id}" in paths
    assert paths["/doc/{document_id}"]["get"]["operationId"] == "documentsGetOne"
    assert "/doc/doc/{document_id}" not in paths
