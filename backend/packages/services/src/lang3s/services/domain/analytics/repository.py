"""Read-only analytics queries over the published annotation Parquet snapshots, using Ibis with DuckDB."""

import asyncio
import weakref
from pathlib import Path

import duckdb
import ibis

from lang3s.core import get_logger
from lang3s.core.config import config
from lang3s.services.common.exceptions import ServiceUnavailableException

from .schemas import AnnotationCountsQuery, AnnotationCountsResponse

logger = get_logger(__name__)

_ANNOTATIONS_GLOB = "annotations/job_id=*/*.parquet"

# One query semaphore per running event loop, with the limit it was sized for.
_SLOTS: weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, tuple[int, asyncio.Semaphore]] = (
    weakref.WeakKeyDictionary()
)

# Strong references to running query tasks, so a task whose caller was cancelled is not garbage collected.
_IN_FLIGHT: set[asyncio.Task[AnnotationCountsResponse]] = set()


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


class AnalyticsRepository:
    """Runs analytics queries against the Parquet files under ``<root>/annotations/job_id=N/``."""

    def __init__(self, root: Path) -> None:
        self.root = root

    async def annotation_counts(self, query: AnnotationCountsQuery) -> AnnotationCountsResponse:
        """Count annotations grouped by ``query.group_by``. DuckDB runs in a worker thread.

        At most ``config.analytics_max_concurrent_queries`` queries run at once; extra queries wait for a slot.
        A slot is released only when the DuckDB worker thread finishes. If the caller is cancelled, it returns
        immediately, but the query is not cancelled: it keeps running and holds its slot until its thread ends.

        Raises:
            ServiceUnavailableException: If the query exceeds ``config.analytics_duckdb_memory_limit``.
        """
        slots = _query_slots()
        await slots.acquire()
        try:
            task = asyncio.create_task(asyncio.to_thread(self._annotation_counts, query))
        except BaseException:
            slots.release()
            raise
        _IN_FLIGHT.add(task)

        def _release_slot(done: asyncio.Task[AnnotationCountsResponse]) -> None:
            _IN_FLIGHT.discard(done)
            slots.release()
            if not done.cancelled():
                done.exception()  # Mark it retrieved, so a detached failure does not log "never retrieved".

        task.add_done_callback(_release_slot)
        return await asyncio.shield(task)

    def _annotation_counts(self, query: AnnotationCountsQuery) -> AnnotationCountsResponse:
        if not any(self.root.glob(_ANNOTATIONS_GLOB)):
            return AnnotationCountsResponse(rows=[])

        con = ibis.duckdb.connect(
            threads=config.analytics_duckdb_threads, memory_limit=config.analytics_duckdb_memory_limit
        )
        try:
            t = con.read_parquet(str(self.root / _ANNOTATIONS_GLOB), hive_partitioning=True)
            if query.type is not None:
                t = t.filter(t["type"] == ibis.literal(query.type))
            if query.job_id is not None:
                t = t.filter(t["job_id"] == ibis.literal(query.job_id))
            columns: list[str] = list(query.group_by)
            counts = t.group_by(columns).aggregate(count=t.count())
            ordered = counts.order_by(
                [ibis.desc("count"), *(ibis.asc(column, nulls_first=False) for column in columns)]
            ).limit(query.limit)
            records = ordered.to_pyarrow().to_pylist()
        except duckdb.OutOfMemoryException:
            logger.warning("Analytics query exceeded the DuckDB memory limit", exc_info=True)
            raise ServiceUnavailableException() from None
        finally:
            con.disconnect()

        rows = [
            {**{column: _cell(column, record[column]) for column in columns}, "count": int(record["count"])}
            for record in records
        ]
        return AnnotationCountsResponse(rows=rows)


def _cell(column: str, value: str | int | None) -> str | int | None:
    """Return a JSON-ready group value: ``job_id`` as a Python ``int``, other columns as strings."""
    if value is None:
        return None
    if column == "job_id":
        return int(value)
    return str(value)


def get_analytics_repository() -> AnalyticsRepository:
    return AnalyticsRepository(config.analytics_data_dir)
