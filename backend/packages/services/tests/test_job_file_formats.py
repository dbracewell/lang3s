"""Story 150-file-format-catalog-api: ``GET /job/annotate/formats``.

Covers criteria 6-7: the route returns the serialized ``file_format_catalog()`` for a user with ``job:create``, answers
``403`` with an ``ErrorDetail`` body without that permission, and ``401`` without a token. No database, Redis, models
or network are used.
"""

from typing import Any
from unittest.mock import AsyncMock

from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

from lang3s.core.io.format import file_format_catalog
from lang3s.services.apps.main import app as main_app
from lang3s.services.apps.main import global_coded_exception_handler
from lang3s.services.common.deps import get_redis_client
from lang3s.services.common.exceptions import CodedException, ErrorDetail
from lang3s.services.common.security import AuthedUser, require_auth
from lang3s.services.domain.job.router import get_jobs_repository, jobs_router

FORMATS_URL = "/job/annotate/formats"

CREATOR = AuthedUser(user_id="u-1", role="dataLoader", permissions={"job": ["create"]})
LISTER = AuthedUser(user_id="u-2", role="user", permissions={"job": ["list"]})
NO_PERMS = AuthedUser(user_id="u-3", role="user", permissions={})


def _client(user: AuthedUser | None) -> tuple[TestClient, AsyncMock, AsyncMock]:
    app = FastAPI()

    @app.exception_handler(CodedException)
    async def _coded(request: Request, exc: CodedException) -> Any:
        return await global_coded_exception_handler(request, exc)

    app.include_router(jobs_router)
    if user is not None:
        app.dependency_overrides[require_auth] = lambda: user
    repo = AsyncMock()
    redis = AsyncMock()
    app.dependency_overrides[get_jobs_repository] = lambda: repo
    app.dependency_overrides[get_redis_client] = lambda: redis
    return TestClient(app, raise_server_exceptions=False), repo, redis


# --------------------------------------------------------------------------------------------------------------------
# Criterion 6: route, operation id and body
# --------------------------------------------------------------------------------------------------------------------


def test_openapi_registers_list_file_formats_operation():
    operation = main_app.openapi()["paths"][FORMATS_URL]["get"]
    assert operation["operationId"] == "jobsListFileFormats"


def test_openapi_response_is_a_list_of_file_format_info():
    operation = main_app.openapi()["paths"][FORMATS_URL]["get"]
    schema = operation["responses"]["200"]["content"]["application/json"]["schema"]
    assert schema["type"] == "array"
    assert schema["items"]["$ref"].endswith("/FileFormatInfo")


def test_returns_the_serialized_catalog_for_a_job_creator():
    client, repo, _ = _client(CREATOR)
    response = client.get(FORMATS_URL)
    assert response.status_code == 200, response.text
    assert response.json() == [info.model_dump(mode="json") for info in file_format_catalog()]
    assert repo.mock_calls == []


def test_returns_one_entry_per_format_with_lowercase_values():
    client, _, _ = _client(CREATOR)
    body = client.get(FORMATS_URL).json()
    assert [entry["format"] for entry in body] == [
        "text",
        "markdown",
        "html",
        "csv",
        "tsv",
        "json",
        "file",
        "json_lines",
        "file_lines",
    ]


# --------------------------------------------------------------------------------------------------------------------
# Criterion 7: authorization and authentication
# --------------------------------------------------------------------------------------------------------------------


def test_user_with_only_job_list_gets_403_error_detail():
    client, _, _ = _client(LISTER)
    response = client.get(FORMATS_URL)
    assert response.status_code == 403
    body = response.json()
    ErrorDetail.model_validate(body)
    assert body["code"] == 403
    assert isinstance(body["detail"], str)


def test_user_without_permissions_gets_403():
    client, _, _ = _client(NO_PERMS)
    response = client.get(FORMATS_URL)
    assert response.status_code == 403
    assert response.json()["code"] == 403


def test_request_without_a_token_gets_401():
    client, _, _ = _client(None)
    assert client.get(FORMATS_URL).status_code == 401
