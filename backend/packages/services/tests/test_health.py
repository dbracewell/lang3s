"""``GET /health`` (story 183-backend-image, criterion 6): 200 when Postgres and Redis both respond, otherwise a 503
that never says why.

The real ``main.app`` is driven without its lifespan. The fakes sit below the application code, at the session that
``DatabaseSessionManager`` hands out and at redis-py's ``ping``, so no server is needed. The hanging cases shorten
``lang3s.services.apps.health.HEALTH_CHECK_TIMEOUT_SECONDS``, which must be read when a request arrives.
"""

import asyncio
import importlib
import logging
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager, suppress

import httpx
import pytest
import redis.exceptions
from sqlalchemy.exc import OperationalError

from lang3s.services.apps.main import app
from lang3s.services.common.db import DatabaseSessionManager

HOST = "db-7.internal.example"
PASSWORD = "hunter2"
GENERIC_503 = {
    "code": 503,
    "detail": "Service temporarily unavailable",
    "reason": "Service temporarily unavailable",
}

type Check = Callable[[], Awaitable[None]]


async def _respond() -> None:
    return None


async def _hang() -> None:
    await asyncio.Event().wait()


async def _refuse_postgres() -> None:
    raise OperationalError("SELECT 1", {}, Exception(f"password {PASSWORD} rejected by {HOST}"))


async def _refuse_redis() -> None:
    raise redis.exceptions.ConnectionError(f"password {PASSWORD} rejected by {HOST}")


class _FakeSession:
    """Runs ``query`` for any statement, whichever way the endpoint executes it."""

    def __init__(self, query: Check) -> None:
        self._query = query

    async def execute(self, *_args: object, **_kwargs: object) -> None:
        await self._query()

    async def scalar(self, *_args: object, **_kwargs: object) -> int:
        await self._query()
        return 1


def _install(
    monkeypatch: pytest.MonkeyPatch, *, postgres: Check = _respond, redis: Check = _respond, close: Check = _respond
) -> None:
    """Make the Postgres query, the Redis ping and the closing of the database session behave as given."""

    @asynccontextmanager
    async def session(_self: DatabaseSessionManager) -> AsyncIterator[_FakeSession]:
        try:
            yield _FakeSession(postgres)
        finally:
            await close()

    async def ping(_self: object, **_kwargs: object) -> bool:
        await redis()
        return True

    monkeypatch.setattr(DatabaseSessionManager, "init", lambda _self: None)
    monkeypatch.setattr(DatabaseSessionManager, "is_current_loop", lambda _self: True)
    monkeypatch.setattr(DatabaseSessionManager, "session", session)
    monkeypatch.setattr("redis.asyncio.Redis.ping", ping)


async def _get_health() -> httpx.Response:
    """Call the endpoint without an Authorization header, giving up after 10 seconds."""
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        async with asyncio.timeout(10):
            return await client.get("/health")


@pytest.mark.anyio
async def test_responds_200_without_sign_in_and_is_not_in_the_api_schema(monkeypatch: pytest.MonkeyPatch):
    """Both checks run at the same time: each fake answers only once the other one has been called."""
    both_called = asyncio.Barrier(2)

    async def respond_together() -> None:
        await both_called.wait()

    _install(monkeypatch, postgres=respond_together, redis=respond_together)

    response = await _get_health()

    assert response.status_code == 200
    monkeypatch.setattr(app, "openapi_schema", None)
    assert "/health" not in app.openapi()["paths"]


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("postgres", "redis", "logged"),
    [
        pytest.param(_refuse_postgres, _respond, "OperationalError", id="postgres"),
        pytest.param(_respond, _refuse_redis, "ConnectionError", id="redis"),
    ],
)
async def test_failed_dependency_gives_generic_503_and_logs_only_the_exception_class(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, postgres: Check, redis: Check, logged: str
):
    _install(monkeypatch, postgres=postgres, redis=redis)

    with caplog.at_level(logging.DEBUG):
        response = await _get_health()

    assert (response.status_code, response.json()) == (503, GENERIC_503)
    assert logged in caplog.text
    assert HOST not in caplog.text
    assert PASSWORD not in caplog.text


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("postgres", "redis", "close", "logged"),
    [
        pytest.param(_hang, _respond, _respond, "Postgres", id="postgres"),
        pytest.param(_respond, _hang, _respond, "Redis", id="redis"),
        # Closing a session whose query was cancelled talks to the same unresponsive server.
        pytest.param(_hang, _respond, _hang, "Postgres", id="postgres-and-session-close"),
    ],
)
async def test_hanging_dependency_gives_generic_503_after_the_time_limit(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    postgres: Check,
    redis: Check,
    close: Check,
    logged: str,
):
    health = importlib.import_module("lang3s.services.apps.health")
    assert 0 < health.HEALTH_CHECK_TIMEOUT_SECONDS <= 5
    monkeypatch.setattr(health, "HEALTH_CHECK_TIMEOUT_SECONDS", 0.1)
    _install(monkeypatch, postgres=postgres, redis=redis, close=close)

    started = time.monotonic()
    with caplog.at_level(logging.WARNING):
        response = await _get_health()

    assert (response.status_code, response.json()) == (503, GENERIC_503)
    assert time.monotonic() - started < 2
    assert [logged in message for message in caplog.messages if "timed out" in message] == [True]


async def _wait_for_other_tasks() -> None:
    """Wait up to 2 seconds for every task except the test itself to end."""
    if others := asyncio.all_tasks() - {asyncio.current_task()}:
        await asyncio.wait(others, timeout=2)


@pytest.mark.anyio
async def test_requests_share_a_stuck_check_until_it_ends(monkeypatch: pytest.MonkeyPatch):
    """Otherwise every unauthenticated request made during an outage would hold one more pooled connection."""
    monkeypatch.setattr("lang3s.services.apps.health.HEALTH_CHECK_TIMEOUT_SECONDS", 0.1)
    recovered = asyncio.Event()
    # An endpoint that waits for the stuck check then fails the time assertion instead of blocking the test run.
    asyncio.get_running_loop().call_later(5, recovered.set)
    queries = 0

    async def query() -> None:
        nonlocal queries
        queries += 1
        await recovered.wait()

    async def close_ignoring_cancellation() -> None:
        while not recovered.is_set():
            with suppress(asyncio.CancelledError):
                await recovered.wait()

    _install(monkeypatch, postgres=query, close=close_ignoring_cancellation)

    try:
        started = time.monotonic()
        responses = [*await asyncio.gather(*(_get_health() for _ in range(3))), await _get_health()]

        assert time.monotonic() - started < 2
        assert [(r.status_code, r.json()) for r in responses] == [(503, GENERIC_503)] * 4
        assert queries == 1
    finally:
        recovered.set()
        await _wait_for_other_tasks()

    assert (await _get_health()).status_code == 200
    assert queries == 2


@pytest.mark.anyio
async def test_request_sharing_a_check_cancelled_by_an_earlier_request_gives_generic_503(
    monkeypatch: pytest.MonkeyPatch,
):
    """The second request is still inside its own time limit when the first one gives up on the shared check."""
    monkeypatch.setattr("lang3s.services.apps.health.HEALTH_CHECK_TIMEOUT_SECONDS", 0.4)
    pings = 0

    async def hang_once() -> None:
        nonlocal pings
        pings += 1
        if pings == 1:
            await _hang()

    async def get_health_later() -> httpx.Response:
        await asyncio.sleep(0.2)
        return await _get_health()

    _install(monkeypatch, redis=hang_once)

    responses = await asyncio.gather(_get_health(), get_health_later())

    assert pings == 1
    assert [(r.status_code, r.json()) for r in responses] == [(503, GENERIC_503)] * 2
    await _wait_for_other_tasks()
    assert (await _get_health()).status_code == 200
