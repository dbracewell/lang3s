import asyncio
from collections.abc import Awaitable, Callable

from fastapi import APIRouter
from sqlalchemy import literal, select

from lang3s.core import get_logger
from lang3s.core.redis import RedisAsyncClient
from lang3s.services.common.db import async_db_session
from lang3s.services.common.exceptions import ServiceUnavailableException

logger = get_logger(__name__)

HEALTH_CHECK_TIMEOUT_SECONDS = 3

health_router = APIRouter()

# The latest check per dependency. Requests share an unfinished one, so an outage cannot pile up connections.
_checks: dict[str, asyncio.Task[bool]] = {}


async def _check_postgres() -> None:
    async with async_db_session() as session:
        await session.execute(select(literal(1)))


async def _check_redis() -> None:
    async with RedisAsyncClient() as client:
        await client.ping()


async def _responds(name: str, check: Callable[[], Awaitable[None]]) -> bool:
    try:
        await check()
    except Exception as exc:
        # Only the class: the message can contain host names or credentials.
        logger.warning("Health check failed: %s (%s)", name, type(exc).__name__)
        return False
    return True


def _shared_check(name: str, check: Callable[[], Awaitable[None]]) -> asyncio.Task[bool]:
    task = _checks.get(name)
    if task is None or task.done():
        task = _checks[name] = asyncio.create_task(_responds(name, check), name=name)
    return task


@health_router.get("/health", operation_id="getHealth", include_in_schema=False)
async def get_health() -> dict[str, str]:
    """Return 200 when Postgres and Redis respond, otherwise a 503 that does not say why. Needs no sign-in."""
    tasks = [_shared_check("Postgres", _check_postgres), _shared_check("Redis", _check_redis)]
    # If this request is cancelled, wait() leaves the checks running for the requests that share them.
    done, pending = await asyncio.wait(tasks, timeout=HEALTH_CHECK_TIMEOUT_SECONDS)
    for task in pending:
        logger.warning("Health check failed: %s (timed out)", task.get_name())
        # Not awaited: a cancelled check may hang while it closes its connection.
        task.cancel()
    # A check can be cancelled by another request that shares it.
    if pending or any(task.cancelled() or not task.result() for task in done):
        raise ServiceUnavailableException()
    return {"status": "ok"}
