"""The single place where analytics queries open DuckDB: concurrency slots, worker threads and resource limits."""

import asyncio
import logging
import weakref
from collections.abc import Callable
from typing import Any

import duckdb
import ibis
from ibis.backends.duckdb import Backend as DuckDBBackend

from lang3s.core import get_logger
from lang3s.core.config import config
from lang3s.services.common.exceptions import ServiceUnavailableException

_logger = get_logger(__name__)

# One query semaphore per running event loop, with the limit it was sized for.
_SLOTS: weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, tuple[int, asyncio.Semaphore]] = (
    weakref.WeakKeyDictionary()
)

# Strong references to running query tasks, so a task whose caller was cancelled is not garbage collected.
_IN_FLIGHT: set[asyncio.Task[Any]] = set()


def _query_slots() -> asyncio.Semaphore:
    """Return the process-wide semaphore that caps concurrent analytics queries on the running event loop.

    It holds ``config.analytics_max_concurrent_queries`` slots and is replaced when that setting changes.
    """
    loop = asyncio.get_running_loop()
    limit = config.analytics_max_concurrent_queries
    cached = _SLOTS.get(loop)
    if cached is None or cached[0] != limit:
        cached = (limit, asyncio.Semaphore(limit))
        _SLOTS[loop] = cached
    return cached[1]


class DuckDBRunner:
    """Runs a function against a fresh Ibis DuckDB connection in a worker thread, within the analytics limits."""

    def __init__(self, logger: logging.Logger | None = None) -> None:
        self._logger = logger if logger is not None else _logger

    async def run[T](self, fn: Callable[[DuckDBBackend], T]) -> T:
        """Return ``fn(con)`` for a new DuckDB connection ``con``, run in a worker thread.

        At most ``config.analytics_max_concurrent_queries`` runs happen at once; extra runs wait for a slot. A slot is
        released only when the worker thread finishes. If the caller is cancelled, it returns immediately, but ``fn``
        is not cancelled: it keeps running and holds its slot until its thread ends.

        Raises:
            ServiceUnavailableException: If the query exceeds ``config.analytics_duckdb_memory_limit``.
        """
        slots = _query_slots()
        await slots.acquire()
        try:
            task: asyncio.Task[T] = asyncio.create_task(asyncio.to_thread(self._run_sync, fn))
        except BaseException:
            slots.release()
            raise
        _IN_FLIGHT.add(task)

        def _release_slot(done: asyncio.Task[T]) -> None:
            _IN_FLIGHT.discard(done)
            slots.release()
            if not done.cancelled():
                done.exception()  # Mark it retrieved, so a detached failure does not log "never retrieved".

        task.add_done_callback(_release_slot)
        return await asyncio.shield(task)

    def _run_sync[T](self, fn: Callable[[DuckDBBackend], T]) -> T:
        con = ibis.duckdb.connect(
            threads=config.analytics_duckdb_threads, memory_limit=config.analytics_duckdb_memory_limit
        )
        try:
            return fn(con)
        except duckdb.OutOfMemoryException:
            self._logger.warning("Analytics query exceeded the DuckDB memory limit", exc_info=True)
            raise ServiceUnavailableException() from None
        finally:
            con.disconnect()
