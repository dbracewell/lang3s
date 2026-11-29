"""Story 022-api-key-verification: API-key check caching, failure handling and timeouts.

Time is controlled by monkeypatching ``time.monotonic`` in the stdlib ``time`` module; the production cache must look
it up at call time. Every test uses its own API key so cache entries from one test never affect another.
"""

import logging
import socket
import threading
import time
import uuid
from typing import Annotated, Any

import pytest
import requests
from fastapi import Depends, FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials
from fastapi.testclient import TestClient
from pydantic import SecretStr

from lang3s.services.common import security
from lang3s.services.common.exceptions import CodedException, UnauthorizedException
from lang3s.services.common.security import AuthedUser, AuthTokenError, require_auth

USER_PAYLOAD = {
    "valid": True,
    "id": "user-022",
    "role": "admin",
    "permissions": {"job": ["read", "create"]},
}


def _unique_key() -> str:
    return f"lang3s-api-key-test022-{uuid.uuid4().hex}"


def _creds(token: str) -> HTTPAuthorizationCredentials:
    return HTTPAuthorizationCredentials(scheme="Bearer", credentials=token)


class FakeResponse:
    """Mimics ``requests.Response``: ``ok`` is True for any status below 400 (so a 302 is ``ok``)."""

    def __init__(self, status_code: int = 200, payload: Any = None, json_error: BaseException | None = None):
        self.status_code = status_code
        self._payload = payload
        self._json_error = json_error

    @property
    def ok(self) -> bool:
        return self.status_code < 400

    def json(self) -> Any:
        if self._json_error is not None:
            raise self._json_error
        return self._payload

    def raise_for_status(self) -> None:
        if not self.ok:
            raise requests.HTTPError(f"{self.status_code}")


class FakeClock:
    """A controllable monotonic clock.

    Starts well behind the real monotonic clock so that, after the test, real time is still ahead of every value this
    clock produced (keeps any shared cache's time ordering monotonic across tests).
    """

    def __init__(self) -> None:
        self.now = time.monotonic() - 100_000.0

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


class AuthServer:
    """Records calls to ``requests.get`` and replies with a scripted sequence of outcomes."""

    def __init__(self, outcomes: list[Any]):
        self.outcomes = list(outcomes)
        self.calls: list[tuple[tuple[Any, ...], dict[str, Any]]] = []

    def set(self, outcomes: list[Any]) -> None:
        self.outcomes = list(outcomes)

    def __call__(self, *args: Any, **kwargs: Any) -> FakeResponse:
        self.calls.append((args, kwargs))
        outcome = self.outcomes.pop(0) if len(self.outcomes) > 1 else self.outcomes[0]
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> FakeClock:
    fake = FakeClock()
    monkeypatch.setattr(time, "monotonic", fake)
    return fake


@pytest.fixture(autouse=True)
def no_jwt_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    """require_auth never tries an API key as a JWT, so fail the test if verify_jwks_token sees one.

    Any other token is rejected without touching the network.
    """

    def _reject(token: str) -> AuthedUser:
        if token.startswith("lang3s-api-key-"):
            pytest.fail("require_auth passed an API-key credential to verify_jwks_token")
        raise AuthTokenError("Invalid token")

    monkeypatch.setattr(security, "verify_jwks_token", _reject)


@pytest.fixture
def auth_server(monkeypatch: pytest.MonkeyPatch) -> AuthServer:
    server = AuthServer([FakeResponse(200, dict(USER_PAYLOAD))])
    monkeypatch.setattr(security.requests, "get", server)
    return server


def _ok() -> FakeResponse:
    return FakeResponse(200, dict(USER_PAYLOAD))


def _revoked() -> FakeResponse:
    return FakeResponse(200, {"valid": False})


# ---------------------------------------------------------------------------------------------------------------------
# AC1: a successful check is cached for at most 60 seconds
# ---------------------------------------------------------------------------------------------------------------------


def test_ac1_valid_key_returns_user(clock: FakeClock, auth_server: AuthServer) -> None:
    key = _unique_key()
    user = require_auth(_creds(key))
    assert user == AuthedUser(user_id="user-022", role="admin", permissions={"job": ["read", "create"]})


@pytest.mark.parametrize("revoked_response", [_revoked(), FakeResponse(401, {"valid": False})])
def test_ac1_revoked_key_gets_401_after_ttl(
    clock: FakeClock, auth_server: AuthServer, revoked_response: FakeResponse
) -> None:
    key = _unique_key()
    assert require_auth(_creds(key)).user_id == "user-022"

    # The key is revoked on the auth server.
    auth_server.set([revoked_response])

    # Past the 60 second TTL the backend must re-check and reject the key.
    clock.advance(61)
    with pytest.raises(UnauthorizedException) as exc_info:
        require_auth(_creds(key))
    assert exc_info.value.code == 401


def test_ac1_cache_entry_expires_just_past_60_seconds(clock: FakeClock, auth_server: AuthServer) -> None:
    key = _unique_key()
    assert security._check_api_key(key) is not None

    auth_server.set([_revoked()])
    clock.advance(60.5)
    assert security._check_api_key(key) is None


def test_ac1_revoked_key_rechecked_with_auth_server_after_ttl(clock: FakeClock, auth_server: AuthServer) -> None:
    key = _unique_key()
    security._check_api_key(key)
    calls_before = len(auth_server.calls)

    clock.advance(61)
    security._check_api_key(key)
    assert len(auth_server.calls) == calls_before + 1


# ---------------------------------------------------------------------------------------------------------------------
# AC2: a failed check is never cached
# ---------------------------------------------------------------------------------------------------------------------

FAILURES = {
    "server_error_500": FakeResponse(500, {"error": "boom"}),
    "server_error_503": FakeResponse(503, None),
    "unauthorized_401": FakeResponse(401, {"valid": False}),
    "timeout": requests.Timeout("timed out"),
    "connection_error": requests.ConnectionError("connection refused"),
    "valid_false": FakeResponse(200, {"valid": False}),
    "invalid_json": FakeResponse(200, None, json_error=ValueError("Expecting value: line 1 column 1 (char 0)")),
    "empty_body": FakeResponse(200, {}),
    # Only the JSON boolean true authenticates; truthy non-booleans are failures.
    "valid_string_false": FakeResponse(200, {**USER_PAYLOAD, "valid": "false"}),
    "valid_string_true": FakeResponse(200, {**USER_PAYLOAD, "valid": "true"}),
    "valid_one": FakeResponse(200, {**USER_PAYLOAD, "valid": 1}),
}


@pytest.mark.parametrize("failure", list(FAILURES.values()), ids=list(FAILURES.keys()))
def test_ac2_failed_check_is_not_cached(clock: FakeClock, auth_server: AuthServer, failure: Any) -> None:
    key = _unique_key()
    auth_server.set([failure, _ok()])

    assert security._check_api_key(key) is None
    # No time passes: the second call succeeds only if the failure was not cached.
    user = security._check_api_key(key)
    assert user is not None
    assert user.user_id == "user-022"
    assert len(auth_server.calls) == 2


@pytest.mark.parametrize("failure", list(FAILURES.values()), ids=list(FAILURES.keys()))
def test_ac2_require_auth_returns_user_after_failed_first_call(
    clock: FakeClock, auth_server: AuthServer, failure: Any
) -> None:
    key = _unique_key()
    auth_server.set([failure, _ok()])

    with pytest.raises(UnauthorizedException) as exc_info:
        require_auth(_creds(key))
    assert exc_info.value.code == 401

    user = require_auth(_creds(key))
    assert user.user_id == "user-022"
    assert user.role == "admin"


# ---------------------------------------------------------------------------------------------------------------------
# AC3: the verify request uses a timeout of at most 5 seconds
# ---------------------------------------------------------------------------------------------------------------------


def test_ac3_verify_request_passes_timeout_of_at_most_5_seconds(clock: FakeClock, auth_server: AuthServer) -> None:
    key = _unique_key()
    security._check_api_key(key)

    assert len(auth_server.calls) == 1
    args, kwargs = auth_server.calls[0]
    url = kwargs.get("url", args[0] if args else None)
    assert url == f"{security.config.auth_url}/api/verify"
    assert kwargs.get("headers", {}).get("lang3s-api-key") == key

    assert "timeout" in kwargs, "requests.get to /api/verify must pass a timeout"
    timeout = kwargs["timeout"]
    # A scalar timeout applies to connect and read separately (up to ~10s in total), so require an explicit
    # (connect, read) tuple whose parts sum to at most 5 seconds.
    assert isinstance(timeout, tuple), f"timeout must be a (connect, read) tuple, got {timeout!r}"
    assert len(timeout) == 2
    connect, read = timeout
    for value in (connect, read):
        assert isinstance(value, (int, float)) and not isinstance(value, bool)
        assert value > 0
    assert connect + read <= 5


@pytest.fixture
def hanging_server():
    """A TCP server on 127.0.0.1 that accepts connections and never responds."""
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    listener.bind(("127.0.0.1", 0))
    listener.listen(16)
    listener.settimeout(0.2)
    port = listener.getsockname()[1]
    stop = threading.Event()
    accepted = threading.Event()
    held: list[socket.socket] = []

    def _accept_forever() -> None:
        while not stop.is_set():
            try:
                conn, _ = listener.accept()
            except (TimeoutError, OSError):
                continue
            held.append(conn)
            accepted.set()

    thread = threading.Thread(target=_accept_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{port}", accepted
    finally:
        stop.set()
        thread.join(timeout=2)
        for conn in held:
            try:
                conn.close()
            except OSError:
                pass
        listener.close()


def test_ac3_hanging_auth_server_gets_401_within_timeout(
    monkeypatch: pytest.MonkeyPatch, hanging_server: tuple[str, threading.Event]
) -> None:
    url, accepted = hanging_server
    monkeypatch.setattr(security.config, "auth_url", url)
    key = _unique_key()
    result: dict[str, Any] = {}

    def _call() -> None:
        start = time.perf_counter()
        try:
            result["user"] = require_auth(_creds(key))
        except BaseException as exc:  # recorded and asserted on below
            result["exc"] = exc
        result["elapsed"] = time.perf_counter() - start

    worker = threading.Thread(target=_call, daemon=True)
    worker.start()
    worker.join(timeout=7)

    assert not worker.is_alive(), "require_auth hung on an unresponsive auth server (no request timeout)"
    assert "user" not in result
    exc = result.get("exc")
    assert isinstance(exc, UnauthorizedException)
    assert exc.code == 401
    assert result["elapsed"] <= 6
    # The request really reached the hanging server; an immediate connection error must not pass this test.
    assert accepted.is_set(), "the auth server never accepted a connection"


# ---------------------------------------------------------------------------------------------------------------------
# AC1: positive caching within the TTL
# ---------------------------------------------------------------------------------------------------------------------


def test_ac1_cached_user_returned_at_30_and_59_seconds_with_one_auth_call(
    clock: FakeClock, auth_server: AuthServer
) -> None:
    key = _unique_key()
    first = security._check_api_key(key)
    assert first is not None

    clock.advance(30)
    assert security._check_api_key(key) == first
    clock.advance(29)
    assert security._check_api_key(key) == first
    assert len(auth_server.calls) == 1


@pytest.mark.parametrize(
    "outage",
    [FakeResponse(500, {"error": "boom"}), requests.ConnectionError("connection refused")],
    ids=["server_error_500", "connection_error"],
)
def test_ac1_cached_user_survives_auth_server_outage_within_ttl(
    clock: FakeClock, auth_server: AuthServer, outage: Any
) -> None:
    key = _unique_key()
    assert require_auth(_creds(key)).user_id == "user-022"

    auth_server.set([outage])
    clock.advance(30)
    assert require_auth(_creds(key)).user_id == "user-022"
    clock.advance(29)
    assert require_auth(_creds(key)).user_id == "user-022"

    clock.advance(2)  # t = 61s, past the TTL
    with pytest.raises(UnauthorizedException) as exc_info:
        require_auth(_creds(key))
    assert exc_info.value.code == 401


def test_ac1_auth_server_recovery_after_expiry_returns_user_immediately(
    clock: FakeClock, auth_server: AuthServer
) -> None:
    key = _unique_key()
    assert security._check_api_key(key) is not None

    clock.advance(61)
    auth_server.set([FakeResponse(500, {"error": "boom"})])
    assert security._check_api_key(key) is None
    with pytest.raises(UnauthorizedException) as exc_info:
        require_auth(_creds(key))
    assert exc_info.value.code == 401

    # The auth server recovers; no further time passes.
    auth_server.set([_ok()])
    user = require_auth(_creds(key))
    assert user.user_id == "user-022"


# ---------------------------------------------------------------------------------------------------------------------
# AC2: malformed success responses are failures and are not cached
# ---------------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "payload",
    [
        {"valid": True, "role": "admin", "permissions": {"job": ["read"]}},
        {"valid": True, "id": None, "role": "admin", "permissions": {"job": ["read"]}},
    ],
    ids=["missing_id", "null_id"],
)
def test_ac2_valid_response_without_id_is_rejected_and_not_cached(
    clock: FakeClock, auth_server: AuthServer, payload: dict[str, Any]
) -> None:
    key = _unique_key()
    auth_server.set([FakeResponse(200, payload), _ok()])

    assert security._check_api_key(key) is None
    user = security._check_api_key(key)
    assert user is not None
    assert user.user_id == "user-022"
    assert len(auth_server.calls) == 2


def test_ac2_valid_response_without_permissions_gives_empty_permissions(
    clock: FakeClock, auth_server: AuthServer
) -> None:
    key = _unique_key()
    auth_server.set([FakeResponse(200, {"valid": True, "id": "user-022", "role": "admin"})])

    user = security._check_api_key(key)
    assert user is not None
    assert user.user_id == "user-022"
    assert user.permissions == {}


# ---------------------------------------------------------------------------------------------------------------------
# AC2: redirects are not followed and never authenticate
# ---------------------------------------------------------------------------------------------------------------------


def test_ac2_verify_request_does_not_follow_redirects(clock: FakeClock, auth_server: AuthServer) -> None:
    key = _unique_key()
    security._check_api_key(key)

    assert len(auth_server.calls) == 1
    _, kwargs = auth_server.calls[0]
    assert kwargs.get("allow_redirects") is False


@pytest.mark.parametrize("status", [301, 302, 307, 308])
def test_ac2_redirect_response_does_not_authenticate(clock: FakeClock, auth_server: AuthServer, status: int) -> None:
    key = _unique_key()
    redirect = FakeResponse(status, dict(USER_PAYLOAD))
    assert redirect.ok  # matches requests: a 3xx is "ok"
    auth_server.set([redirect, _ok()])

    assert security._check_api_key(key) is None
    # Not cached: the next (successful) check returns the user.
    assert security._check_api_key(key) is not None


# ---------------------------------------------------------------------------------------------------------------------
# AC2: auth-server failures are logged as warnings without leaking the key
# ---------------------------------------------------------------------------------------------------------------------

LOGGED_FAILURES = {
    "server_error_500": FakeResponse(500, {"error": "boom"}),
    "timeout": requests.Timeout("timed out"),
    "connection_error": requests.ConnectionError("connection refused"),
}


@pytest.mark.parametrize("failure", list(LOGGED_FAILURES.values()), ids=list(LOGGED_FAILURES.keys()))
def test_ac2_auth_server_failure_logs_warning_without_api_key(
    clock: FakeClock, auth_server: AuthServer, caplog: pytest.LogCaptureFixture, failure: Any
) -> None:
    key = _unique_key()
    secret = key.rsplit("-", 1)[-1]
    auth_server.set([failure])

    with caplog.at_level(logging.WARNING, logger="lang3s.services.common.security"):
        with pytest.raises(UnauthorizedException) as exc_info:
            require_auth(_creds(key))
    assert exc_info.value.code == 401

    warnings = [r for r in caplog.records if r.levelno == logging.WARNING and r.name.startswith("lang3s.services")]
    assert warnings, "an auth-server failure must log a WARNING from lang3s.services.common.security"

    for record in caplog.records:
        for text in (record.getMessage(), record.exc_text or ""):
            assert key not in text
            assert secret not in text
    assert key not in caplog.text
    assert secret not in caplog.text


# =====================================================================================================================
# Story 044-rate-limit-client-keying, criterion 1: the verify request carries the system key and the caller's client
# IP, so /api/verify can key its rate limit on the real client instead of the backend's own address.
# =====================================================================================================================

SYSTEM_KEY_044 = "s044-system-key-7f3c9a1e5b2d4f6a8c0e1b3d5f7a9c2e"
CLIENT_IP_044 = "203.0.113.44"


def _request(client: tuple[str, int] | None = (CLIENT_IP_044, 51234)) -> Request:
    """A Starlette request whose ``request.client`` is ``client`` (None means the server could not tell)."""
    scope: dict[str, Any] = {
        "type": "http",
        "method": "GET",
        "path": "/",
        "headers": [],
        "query_string": b"",
        "client": client,
    }
    return Request(scope)


@pytest.fixture
def system_key(monkeypatch: pytest.MonkeyPatch) -> str:
    monkeypatch.setattr(security.config, "system_key", SecretStr(SYSTEM_KEY_044))
    return SYSTEM_KEY_044


def _sent_headers(auth_server: AuthServer) -> dict[str, str]:
    assert len(auth_server.calls) == 1, f"expected one call to /api/verify, got {len(auth_server.calls)}"
    _, kwargs = auth_server.calls[0]
    headers = kwargs.get("headers")
    assert isinstance(headers, dict)
    return headers


def test_s044_c1_verify_sends_system_key_and_client_ip_headers(
    clock: FakeClock, auth_server: AuthServer, system_key: str
) -> None:
    key = _unique_key()
    user = require_auth(_creds(key), request=_request())

    assert user.user_id == "user-022"
    headers = _sent_headers(auth_server)
    assert headers.get("lang3s-api-key") == key
    assert headers.get("x-lang3s-system-key") == system_key
    assert headers.get("x-lang3s-client-ip") == CLIENT_IP_044


def test_s044_c1_verify_sends_exactly_the_three_headers(
    clock: FakeClock, auth_server: AuthServer, system_key: str
) -> None:
    key = _unique_key()
    require_auth(_creds(key), request=_request())

    assert _sent_headers(auth_server) == {
        "lang3s-api-key": key,
        "x-lang3s-system-key": system_key,
        "x-lang3s-client-ip": CLIENT_IP_044,
    }


@pytest.mark.parametrize("client_ip", ["198.51.100.7", "2001:db8::44"], ids=["ipv4", "ipv6"])
def test_s044_c1_client_ip_comes_from_request_client_host(
    clock: FakeClock, auth_server: AuthServer, system_key: str, client_ip: str
) -> None:
    require_auth(_creds(_unique_key()), request=_request((client_ip, 40000)))
    assert _sent_headers(auth_server).get("x-lang3s-client-ip") == client_ip


def test_s044_c1_verify_api_key_takes_the_client_ip(clock: FakeClock, auth_server: AuthServer, system_key: str) -> None:
    key = _unique_key()
    user = security._verify_api_key(key, client_ip="192.0.2.10")

    assert user is not None
    headers = _sent_headers(auth_server)
    assert headers.get("x-lang3s-client-ip") == "192.0.2.10"
    assert headers.get("x-lang3s-system-key") == system_key


def test_s044_c1_no_system_key_configured_omits_the_system_key_header(
    clock: FakeClock, auth_server: AuthServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(security.config, "system_key", SecretStr(""))
    key = _unique_key()
    require_auth(_creds(key), request=_request())

    headers = _sent_headers(auth_server)
    assert "x-lang3s-system-key" not in headers
    assert headers.get("x-lang3s-client-ip") == CLIENT_IP_044
    assert headers.get("lang3s-api-key") == key


def test_s044_c1_without_a_request_the_client_ip_header_is_omitted(
    clock: FakeClock, auth_server: AuthServer, system_key: str
) -> None:
    key = _unique_key()
    require_auth(_creds(key))

    headers = _sent_headers(auth_server)
    assert "x-lang3s-client-ip" not in headers
    assert headers.get("x-lang3s-system-key") == system_key
    assert headers.get("lang3s-api-key") == key


def test_s044_c1_request_without_a_client_omits_the_client_ip_header(
    clock: FakeClock, auth_server: AuthServer, system_key: str
) -> None:
    require_auth(_creds(_unique_key()), request=_request(None))

    headers = _sent_headers(auth_server)
    assert "x-lang3s-client-ip" not in headers
    assert headers.get("x-lang3s-system-key") == system_key


def _whoami_app() -> FastAPI:
    """A minimal app whose one route injects ``require_auth``, as every real route does through ``Depends``."""
    app = FastAPI()

    @app.exception_handler(CodedException)
    async def _coded(_: Request, exc: CodedException) -> JSONResponse:
        return JSONResponse({"detail": "error"}, status_code=exc.code)

    @app.get("/whoami")
    def whoami(user: Annotated[AuthedUser, Depends(require_auth)]) -> dict[str, str]:
        return {"id": user.user_id}

    return app


def test_s044_c1_require_auth_via_fastapi_forwards_the_connection_client_host(
    clock: FakeClock, auth_server: AuthServer, system_key: str
) -> None:
    app = _whoami_app()
    key = _unique_key()
    with TestClient(app, client=("198.51.100.23", 40123)) as client:
        response = client.get("/whoami", headers={"Authorization": f"Bearer {key}"})

    assert response.status_code == 200
    assert response.json() == {"id": "user-022"}
    headers = _sent_headers(auth_server)
    assert headers.get("x-lang3s-client-ip") == "198.51.100.23"
    assert headers.get("x-lang3s-system-key") == system_key
    assert headers.get("lang3s-api-key") == key


def test_s044_c1_require_auth_via_fastapi_still_rejects_a_bad_key(
    clock: FakeClock, auth_server: AuthServer, system_key: str
) -> None:
    app = _whoami_app()
    auth_server.set([_revoked()])
    with TestClient(app, client=("198.51.100.24", 40124), raise_server_exceptions=False) as client:
        response = client.get("/whoami", headers={"Authorization": f"Bearer {_unique_key()}"})

    assert response.status_code == 401
    headers = _sent_headers(auth_server)
    assert headers.get("x-lang3s-client-ip") == "198.51.100.24"


S044_LOGGED_FAILURES = {
    **LOGGED_FAILURES,
    "server_error_429": FakeResponse(429, {"valid": False}),
    "invalid_json": FakeResponse(200, None, json_error=ValueError("Expecting value: line 1 column 1 (char 0)")),
    "valid_false": FakeResponse(200, {"valid": False}),
}


@pytest.mark.parametrize("failure", list(S044_LOGGED_FAILURES.values()), ids=list(S044_LOGGED_FAILURES.keys()))
def test_s044_c1_failures_never_log_the_api_key_or_the_system_key(
    clock: FakeClock,
    auth_server: AuthServer,
    system_key: str,
    caplog: pytest.LogCaptureFixture,
    failure: Any,
) -> None:
    key = _unique_key()
    secret = key.rsplit("-", 1)[-1]
    auth_server.set([failure])

    with caplog.at_level(logging.DEBUG):
        with pytest.raises(UnauthorizedException):
            require_auth(_creds(key), request=_request())

    # The headers were really sent, so a leak-free log is not just the result of never sending them.
    headers = _sent_headers(auth_server)
    assert headers.get("x-lang3s-system-key") == system_key
    assert headers.get("x-lang3s-client-ip") == CLIENT_IP_044

    for record in caplog.records:
        for text in (record.getMessage(), record.exc_text or "", str(record.args or "")):
            assert key not in text
            assert secret not in text
            assert system_key not in text
    assert key not in caplog.text
    assert secret not in caplog.text
    assert system_key not in caplog.text


def _all_log_text(record: logging.LogRecord) -> list[str]:
    """Every rendering of ``record`` a handler could emit: message, cached exception text and formatted traceback."""
    texts = [record.getMessage(), record.exc_text or "", str(record.args or "")]
    if record.exc_info:
        texts.append(logging.Formatter().formatException(record.exc_info))
    if record.stack_info:
        texts.append(record.stack_info)
    texts.append(logging.Formatter("%(message)s").format(record))
    return texts


@pytest.mark.parametrize(
    "exc_type",
    [requests.RequestException, requests.ConnectionError, requests.Timeout],
    ids=["request_exception", "connection_error", "timeout"],
)
def test_s044_c1_exception_message_with_secrets_is_never_logged(
    clock: FakeClock,
    auth_server: AuthServer,
    system_key: str,
    caplog: pytest.LogCaptureFixture,
    exc_type: type[requests.RequestException],
) -> None:
    key = _unique_key()
    secret = key.rsplit("-", 1)[-1]
    auth_server.set([exc_type(f"failed sending lang3s-api-key={key} x-lang3s-system-key={system_key}")])

    with caplog.at_level(logging.DEBUG):
        with pytest.raises(UnauthorizedException):
            require_auth(_creds(key), request=_request())

    headers = _sent_headers(auth_server)
    assert headers.get("x-lang3s-system-key") == system_key
    assert headers.get("lang3s-api-key") == key

    warnings = [r for r in caplog.records if r.levelno == logging.WARNING and r.name.startswith("lang3s.services")]
    assert warnings, "a failed verify request must still log a WARNING"

    for record in caplog.records:
        for text in _all_log_text(record):
            assert key not in text
            assert secret not in text
            assert system_key not in text
    assert key not in caplog.text
    assert secret not in caplog.text
    assert system_key not in caplog.text


def test_s044_c1_openapi_does_not_expose_the_request_as_a_parameter() -> None:
    schema = _whoami_app().openapi()
    operation = schema["paths"]["/whoami"]["get"]
    names = [param.get("name") for param in operation.get("parameters", [])]
    assert "request" not in names
    assert "requestBody" not in operation
