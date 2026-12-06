"""Story 052-generic-500-error-detail: unexpected server errors return a generic ``ErrorDetail``.

Interface under test (agreed design):

- ``lang3s.services.common.UnhandledExceptionMiddleware``: a pure ASGI middleware (``Middleware(app)``) that
  catches any exception escaping the inner stack, logs it with ``logger.exception(...)`` through a module-level
  ``logger = get_logger(__name__)``, and, if the response has not started, sends a 500 JSON ``ErrorDetail``
  ``{"code": 500, "detail": "Internal server error", "reason": "internal_error"}``. If the response already started,
  it re-raises.
- ``lang3s.services.apps.main`` registers it inside ``CORSMiddleware``, so a 500 still carries CORS headers.
- ``openapi_schema()`` documents a ``"500"`` ``ErrorDetail`` response on every operation.

These tests drive the real ``main.app`` (no lifespan, so no database). Test-only routes are added in a fixture and
removed afterwards. No models, GPU, network or database are used.
"""

import asyncio
import json
import logging
import sys
from collections.abc import AsyncIterator, Iterator
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest
from fastapi import APIRouter, HTTPException
from fastapi.responses import StreamingResponse
from fastapi.testclient import TestClient
from starlette.middleware.cors import CORSMiddleware

from lang3s.services.apps.main import app
from lang3s.services.common import errors
from lang3s.services.common.errors import UnhandledExceptionMiddleware
from lang3s.services.common.exceptions import NotFoundException
from lang3s.services.common.security import AuthedUser, require_auth
from lang3s.services.domain.analytics.repository import AnalyticsRepository, get_analytics_repository
from lang3s.services.domain.metadata.router import get_metadata_repository
from lang3s.services.domain.ontology.router import get_ontology_repository

GENERIC_500 = {"code": 500, "detail": "Internal server error", "reason": "internal_error"}
SECRET_MESSAGE = "boom /srv/secret/path.py"


class _NoMappingsOntologyRepository:
    """Stands in for the ontology repository the counts route injects; there are no nodes."""

    async def nodes_with_mappings(self) -> list[tuple[int, str, str, str | None]]:
        return []


class _NoMetadataRepository:
    """Stands in for the metadata repository the counts route injects (story 077); no database is used."""

    async def exists(self, source: Any, name: str) -> bool:
        return False


USER = AuthedUser(user_id="user-1", role="user", permissions={})
PREFIX = "/__test_052"
HTTP_METHODS = {"get", "put", "post", "delete", "patch", "options", "head", "trace"}


def _test_router() -> APIRouter:
    router = APIRouter(prefix=PREFIX)

    @router.get("/runtime")
    async def runtime_error() -> dict[str, str]:  # pyright: ignore[reportUnusedFunction]
        raise RuntimeError(SECRET_MESSAGE)

    @router.get("/key")
    async def key_error() -> dict[str, str]:  # pyright: ignore[reportUnusedFunction]
        raise KeyError("/srv/secret/key.py")

    @router.get("/value")
    def value_error() -> dict[str, str]:  # pyright: ignore[reportUnusedFunction]
        raise ValueError("bad value in /srv/secret/value.py")

    @router.get("/not-found")
    async def not_found() -> dict[str, str]:  # pyright: ignore[reportUnusedFunction]
        raise NotFoundException()

    @router.get("/teapot")
    async def teapot() -> dict[str, str]:  # pyright: ignore[reportUnusedFunction]
        raise HTTPException(status_code=418, detail="teapot")

    @router.get("/numbers")
    async def numbers(n: int) -> dict[str, int]:  # pyright: ignore[reportUnusedFunction]
        return {"n": n}

    return router


@pytest.fixture
def client() -> Iterator[TestClient]:
    """The real app with extra test-only routes; the route list, schema cache and overrides are restored after."""
    original_routes = list(app.router.routes)
    original_overrides = dict(app.dependency_overrides)
    app.include_router(_test_router())
    app.openapi_schema = None
    try:
        # ``raise_server_exceptions=True`` proves the middleware does not re-raise after it sent the generic 500.
        yield TestClient(app, raise_server_exceptions=True)
    finally:
        app.router.routes[:] = original_routes
        app.dependency_overrides.clear()
        app.dependency_overrides.update(original_overrides)
        app.openapi_schema = None


def _assert_generic_500(response: Any) -> None:
    assert response.status_code == 500, response.text
    assert response.headers["content-type"].startswith("application/json"), response.headers
    assert response.json() == GENERIC_500


def _allowed_origin() -> str:
    for middleware in app.user_middleware:
        if middleware.cls is CORSMiddleware:
            origins = [o for o in middleware.kwargs.get("allow_origins", []) if o != "*"]  # type: ignore[union-attr]
            return origins[0] if origins else "http://localhost:5173"
    raise AssertionError("CORSMiddleware is not registered on main.app")


# --------------------------------------------------------------------------------------------------------------------
# AC1: a non-coded exception becomes a 500 ErrorDetail
# --------------------------------------------------------------------------------------------------------------------
def test_ac1_runtime_error_returns_generic_error_detail(client: TestClient) -> None:
    _assert_generic_500(client.get(f"{PREFIX}/runtime"))


@pytest.mark.parametrize("path", ["/key", "/value"])
def test_ac1_other_exception_types_return_generic_error_detail(client: TestClient, path: str) -> None:
    _assert_generic_500(client.get(f"{PREFIX}{path}"))


def test_ac1_middleware_is_registered_on_main_app() -> None:
    assert any(m.cls is UnhandledExceptionMiddleware for m in app.user_middleware)


def test_ac1_middleware_is_inside_cors() -> None:
    """``user_middleware[0]`` is the outermost; CORS must wrap the error middleware so 500s get CORS headers."""
    classes = [m.cls for m in app.user_middleware]
    assert CORSMiddleware in classes
    assert UnhandledExceptionMiddleware in classes
    assert classes.index(CORSMiddleware) < classes.index(UnhandledExceptionMiddleware)


def test_ac1_cors_headers_present_on_generic_500(client: TestClient) -> None:
    origin = _allowed_origin()
    response = client.get(f"{PREFIX}/runtime", headers={"Origin": origin})
    _assert_generic_500(response)
    assert response.headers.get("access-control-allow-origin") == origin


# --------------------------------------------------------------------------------------------------------------------
# AC2: no internal detail in the body
# --------------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("path", "type_name", "fragments"),
    [
        ("/runtime", "RuntimeError", [SECRET_MESSAGE, "/srv/secret", "path.py"]),
        ("/key", "KeyError", ["/srv/secret", "key.py"]),
        ("/value", "ValueError", ["bad value", "/srv/secret", "value.py"]),
    ],
)
def test_ac2_body_leaks_no_internal_detail(client: TestClient, path: str, type_name: str, fragments: list[str]) -> None:
    response = client.get(f"{PREFIX}{path}")
    assert response.status_code == 500
    text = response.text
    for forbidden in [type_name, "Traceback", ".py", 'File "', *fragments]:
        assert forbidden not in text, f"{forbidden!r} leaked in {text!r}"


# --------------------------------------------------------------------------------------------------------------------
# AC3: the exception and traceback are logged through lang3s.core.get_logger
# --------------------------------------------------------------------------------------------------------------------
def test_ac3_errors_module_uses_core_logger() -> None:
    from lang3s.core import get_logger

    assert errors.logger is get_logger("lang3s.services.common.errors")


def test_ac3_exception_is_logged_with_traceback(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[BaseException | None] = []
    stub = MagicMock()
    stub.exception.side_effect = lambda *args, **kwargs: seen.append(sys.exc_info()[1])  # pyright: ignore[reportUnknownLambdaType]
    monkeypatch.setattr(errors, "logger", stub)

    response = client.get(f"{PREFIX}/runtime")

    _assert_generic_500(response)
    stub.exception.assert_called_once()
    assert len(seen) == 1
    logged = seen[0]
    assert isinstance(logged, RuntimeError)
    assert str(logged) == SECRET_MESSAGE
    assert logged.__traceback__ is not None


def test_ac3_exception_log_record_is_error_with_exc_info(client: TestClient) -> None:
    """Belt and braces: a real handler on the module logger sees an ERROR record carrying the original exception."""
    records: list[Any] = []

    class _Recorder(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            records.append(record)

    handler = _Recorder(level=logging.DEBUG)
    errors.logger.addHandler(handler)
    try:
        response = client.get(f"{PREFIX}/runtime")
    finally:
        errors.logger.removeHandler(handler)

    _assert_generic_500(response)
    error_records = [r for r in records if r.levelno >= logging.ERROR and r.exc_info]
    assert len(error_records) == 1
    exc_type, exc, tb = error_records[0].exc_info
    assert exc_type is RuntimeError
    assert str(exc) == SECRET_MESSAGE
    assert tb is not None


def test_ac3_coded_exceptions_are_not_logged_as_unhandled(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    stub = MagicMock()
    monkeypatch.setattr(errors, "logger", stub)

    client.get(f"{PREFIX}/not-found")
    client.get(f"{PREFIX}/teapot")
    client.get(f"{PREFIX}/numbers", params={"n": "abc"})

    stub.exception.assert_not_called()


# --------------------------------------------------------------------------------------------------------------------
# AC4: existing handlers are unchanged (regression guard)
# --------------------------------------------------------------------------------------------------------------------
def test_ac4_coded_exception_response_unchanged(client: TestClient) -> None:
    response = client.get(f"{PREFIX}/not-found")
    assert response.status_code == 404
    assert response.json() == {"code": 404, "detail": "Resource not found", "reason": "Resource not found"}


def test_ac4_http_exception_response_unchanged(client: TestClient) -> None:
    response = client.get(f"{PREFIX}/teapot")
    assert response.status_code == 418
    assert response.json() == {"code": 418, "detail": "teapot", "reason": None}


def test_ac4_validation_error_response_unchanged(client: TestClient) -> None:
    response = client.get(f"{PREFIX}/numbers", params={"n": "abc"})
    assert response.status_code == 422
    assert response.json() == {
        "code": 422,
        "detail": "query.n: Input should be a valid integer, unable to parse string as an integer",
        "reason": "validation_error",
    }


def test_ac4_unknown_route_still_404(client: TestClient) -> None:
    response = client.get(f"{PREFIX}/does-not-exist")
    assert response.status_code == 404
    # Starlette's router raises ``starlette.exceptions.HTTPException``, which the app's handler does not cover today.
    assert response.json() == {"detail": "Not Found"}


# --------------------------------------------------------------------------------------------------------------------
# AC5: OpenAPI documents a 500 ErrorDetail on every operation
# --------------------------------------------------------------------------------------------------------------------
def test_ac5_every_operation_documents_500_error_detail() -> None:
    app.openapi_schema = None
    try:
        spec = app.openapi()
    finally:
        app.openapi_schema = None

    assert "ErrorDetail" in spec["components"]["schemas"]
    operations = [
        (path, method, op)
        for path, methods in spec["paths"].items()
        for method, op in methods.items()
        if method in HTTP_METHODS
    ]
    assert operations, "main.app exposes no operations"
    missing = []
    for path, method, op in operations:
        response = op.get("responses", {}).get("500")
        schema = (response or {}).get("content", {}).get("application/json", {}).get("schema", {})
        if schema.get("$ref") != "#/components/schemas/ErrorDetail":
            missing.append(f"{method.upper()} {path}")
    assert not missing, f"operations without a 500 ErrorDetail response: {missing}"


def test_ac5_500_response_has_a_description() -> None:
    app.openapi_schema = None
    try:
        spec = app.openapi()
    finally:
        app.openapi_schema = None
    for methods in spec["paths"].values():
        for method, op in methods.items():
            if method in HTTP_METHODS:
                assert op["responses"]["500"].get("description")


# --------------------------------------------------------------------------------------------------------------------
# AC6: corrupt Parquet under annotations/job_id=1/ returns the generic 500 without the path
# --------------------------------------------------------------------------------------------------------------------
def _exception_chain(exc: BaseException | None) -> list[BaseException]:
    chain: list[BaseException] = []
    while exc is not None and exc not in chain:
        chain.append(exc)
        exc = exc.__cause__ or exc.__context__
    return chain


def test_ac6_corrupt_parquet_returns_generic_500_without_path(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[BaseException | None] = []
    stub = MagicMock()
    stub.exception.side_effect = lambda *args, **kwargs: seen.append(sys.exc_info()[1])  # pyright: ignore[reportUnknownLambdaType]
    monkeypatch.setattr(errors, "logger", stub)
    bad = tmp_path / "annotations" / "job_id=1" / "bad.parquet"
    bad.parent.mkdir(parents=True)
    bad.write_bytes(b"this is not a parquet file \x00\x01\x02 PAR1 garbage")
    app.dependency_overrides[require_auth] = lambda: USER
    app.dependency_overrides[get_analytics_repository] = lambda: AnalyticsRepository(tmp_path)
    app.dependency_overrides[get_ontology_repository] = _NoMappingsOntologyRepository
    app.dependency_overrides[get_metadata_repository] = _NoMetadataRepository

    # Story 081 removed /analytics/annotations/counts; /analytics/counts reads the same annotation files.
    response = client.get("/analytics/counts", params={"category": "node", "unit": "mention"})

    _assert_generic_500(response)
    for forbidden in [str(tmp_path), "bad.parquet", "annotations/", "job_id=1", ".parquet"]:
        assert forbidden not in response.text, f"{forbidden!r} leaked in {response.text!r}"

    # The logged exception is the failure to read the corrupt Parquet file, not some unrelated error.
    stub.exception.assert_called_once()
    assert len(seen) == 1
    chain_text = " ".join(f"{type(e).__module__}.{type(e).__name__}: {e}" for e in _exception_chain(seen[0])).lower()
    assert "parquet" in chain_text, chain_text


# --------------------------------------------------------------------------------------------------------------------
# Middleware unit behaviour: started responses re-raise; unstarted ones get exactly one 500
# --------------------------------------------------------------------------------------------------------------------
def _http_scope() -> dict[str, Any]:
    return {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "GET",
        "scheme": "http",
        "path": "/x",
        "raw_path": b"/x",
        "root_path": "",
        "query_string": b"",
        "headers": [],
        "client": ("testclient", 123),
        "server": ("testserver", 80),
    }


async def _receive() -> dict[str, Any]:
    return {"type": "http.request", "body": b"", "more_body": False}


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.mark.anyio
async def test_middleware_reraises_when_response_already_started(monkeypatch: pytest.MonkeyPatch) -> None:
    stub = MagicMock()
    monkeypatch.setattr(errors, "logger", stub)
    sent: list[dict[str, Any]] = []

    async def send(message: dict[str, Any]) -> None:
        sent.append(message)

    async def inner(scope: Any, receive: Any, send: Any) -> None:
        await send({"type": "http.response.start", "status": 200, "headers": [(b"content-type", b"text/plain")]})
        await send({"type": "http.response.body", "body": b"partial", "more_body": True})
        raise RuntimeError(SECRET_MESSAGE)

    middleware = UnhandledExceptionMiddleware(inner)
    with pytest.raises(RuntimeError, match="boom"):
        await middleware(_http_scope(), _receive, send)

    starts = [m for m in sent if m["type"] == "http.response.start"]
    assert len(starts) == 1
    assert starts[0]["status"] == 200
    stub.exception.assert_called_once()


@pytest.mark.anyio
async def test_middleware_sends_single_generic_500_when_not_started(monkeypatch: pytest.MonkeyPatch) -> None:
    stub = MagicMock()
    monkeypatch.setattr(errors, "logger", stub)
    sent: list[dict[str, Any]] = []

    async def send(message: dict[str, Any]) -> None:
        sent.append(message)

    async def inner(scope: Any, receive: Any, send: Any) -> None:
        raise LookupError(SECRET_MESSAGE)

    middleware = UnhandledExceptionMiddleware(inner)
    await middleware(_http_scope(), _receive, send)

    starts = [m for m in sent if m["type"] == "http.response.start"]
    assert len(starts) == 1
    assert starts[0]["status"] == 500
    headers = {k.decode().lower(): v.decode() for k, v in starts[0]["headers"]}
    assert headers["content-type"].startswith("application/json")
    body = b"".join(m.get("body", b"") for m in sent if m["type"] == "http.response.body")
    assert json.loads(body) == GENERIC_500
    stub.exception.assert_called_once()


def test_streaming_error_after_start_does_not_send_second_response(client: TestClient) -> None:
    """Through the real app: once streaming started, the client gets the original 200 status, never a 500 body."""

    async def chunks() -> AsyncIterator[bytes]:
        yield b"first chunk"
        raise RuntimeError(SECRET_MESSAGE)

    router = APIRouter(prefix=PREFIX)

    @router.get("/stream")
    async def stream() -> StreamingResponse:  # pyright: ignore[reportUnusedFunction]
        return StreamingResponse(chunks(), media_type="text/plain")

    app.include_router(router)

    # The stream error is re-raised by design, so this test alone tolerates server exceptions.
    response = TestClient(app, raise_server_exceptions=False).get(f"{PREFIX}/stream")

    assert response.status_code == 200
    assert "Internal server error" not in response.text
    assert SECRET_MESSAGE not in response.text


# --------------------------------------------------------------------------------------------------------------------
# Middleware unit behaviour: non-http scopes, cancellation, exception groups, log injection
# --------------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("scope_type", ["lifespan", "websocket"])
@pytest.mark.anyio
async def test_middleware_passes_non_http_scopes_straight_through(scope_type: str) -> None:
    calls: list[tuple[Any, Any, Any]] = []

    async def inner(scope: Any, receive: Any, send: Any) -> None:
        calls.append((scope, receive, send))

    async def send(message: dict[str, Any]) -> None:
        raise AssertionError("middleware must not send anything itself")

    scope: dict[str, Any] = {"type": scope_type, "asgi": {"version": "3.0"}}
    await UnhandledExceptionMiddleware(inner)(scope, _receive, send)

    assert len(calls) == 1
    assert calls[0][0] is scope
    assert calls[0][1] is _receive
    assert calls[0][2] is send


@pytest.mark.anyio
async def test_middleware_lifespan_exception_propagates_unlogged(monkeypatch: pytest.MonkeyPatch) -> None:
    stub = MagicMock()
    monkeypatch.setattr(errors, "logger", stub)
    sent: list[dict[str, Any]] = []
    error = RuntimeError("lifespan failed")

    async def inner(scope: Any, receive: Any, send: Any) -> None:
        raise error

    async def send(message: dict[str, Any]) -> None:
        sent.append(message)

    with pytest.raises(RuntimeError) as caught:
        await UnhandledExceptionMiddleware(inner)({"type": "lifespan"}, _receive, send)

    assert caught.value is error
    assert sent == []
    stub.exception.assert_not_called()


@pytest.mark.anyio
async def test_middleware_cancelled_error_propagates_without_response(monkeypatch: pytest.MonkeyPatch) -> None:
    stub = MagicMock()
    monkeypatch.setattr(errors, "logger", stub)
    sent: list[dict[str, Any]] = []

    async def inner(scope: Any, receive: Any, send: Any) -> None:
        raise asyncio.CancelledError()

    async def send(message: dict[str, Any]) -> None:
        sent.append(message)

    with pytest.raises(asyncio.CancelledError):
        await UnhandledExceptionMiddleware(inner)(_http_scope(), _receive, send)

    assert sent == []
    stub.exception.assert_not_called()


@pytest.mark.anyio
async def test_middleware_exception_group_returns_single_generic_500(monkeypatch: pytest.MonkeyPatch) -> None:
    stub = MagicMock()
    monkeypatch.setattr(errors, "logger", stub)
    sent: list[dict[str, Any]] = []

    async def inner(scope: Any, receive: Any, send: Any) -> None:
        raise ExceptionGroup("grp", [RuntimeError("secret /x.py")])

    async def send(message: dict[str, Any]) -> None:
        sent.append(message)

    await UnhandledExceptionMiddleware(inner)(_http_scope(), _receive, send)

    starts = [m for m in sent if m["type"] == "http.response.start"]
    assert len(starts) == 1
    assert starts[0]["status"] == 500
    body = b"".join(m.get("body", b"") for m in sent if m["type"] == "http.response.body")
    assert json.loads(body) == GENERIC_500
    text = body.decode()
    for forbidden in ["secret", "RuntimeError", "ExceptionGroup", ".py"]:
        assert forbidden not in text, f"{forbidden!r} leaked in {text!r}"
    stub.exception.assert_called_once()


@pytest.mark.anyio
async def test_middleware_log_escapes_control_characters_in_path() -> None:
    """A newline in the request path must not forge a new log line: the path is logged with ``%r``."""
    records: list[logging.LogRecord] = []

    class _Recorder(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            records.append(record)

    async def inner(scope: Any, receive: Any, send: Any) -> None:
        raise RuntimeError("boom")

    async def send(message: dict[str, Any]) -> None:
        return None

    scope = _http_scope()
    scope["path"] = "/x\nINJECTED"
    handler = _Recorder(level=logging.DEBUG)
    errors.logger.addHandler(handler)
    try:
        await UnhandledExceptionMiddleware(inner)(scope, _receive, send)
    finally:
        errors.logger.removeHandler(handler)

    error_records = [r for r in records if r.levelno >= logging.ERROR]
    assert len(error_records) == 1
    message = error_records[0].getMessage()
    assert "\n" not in message, f"raw newline in log message: {message!r}"
    assert "\\n" in message, f"escaped newline missing from log message: {message!r}"
