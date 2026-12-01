"""Read-only analytics queries over the published annotation Parquet snapshots, using Ibis with DuckDB."""

# Unused here, but test_analytics_counts patches the shared ``asyncio`` module through ``repository.asyncio`` to
# observe the runner's worker thread.
import asyncio  # noqa: F401
from pathlib import Path
from typing import Any

import ibis
from ibis.backends.duckdb import Backend as DuckDBBackend

from lang3s.core import get_logger
from lang3s.core.config import config

from . import queries, sources
from .runner import DuckDBRunner
from .schemas import AnnotationCountsQuery, AnnotationCountsResponse

logger = get_logger(__name__)


class AnalyticsRepository:
    """Runs analytics queries against the Parquet files under ``<root>/annotations/job_id=N/``."""

    def __init__(self, root: Path) -> None:
        self.root = root

    async def annotation_counts(self, query: AnnotationCountsQuery) -> AnnotationCountsResponse:
        """Count annotations grouped by ``query.group_by``, through the shared ``DuckDBRunner``.

        Raises:
            ServiceUnavailableException: If the query exceeds ``config.analytics_duckdb_memory_limit``.
        """
        columns: list[str] = list(query.group_by)

        def fn(con: DuckDBBackend) -> list[dict[str, Any]]:
            t = sources.annotations(con, self.root)
            if t is None:
                return []
            if query.type is not None:
                t = t.filter(t["type"] == ibis.literal(query.type))
            if query.job_id is not None:
                t = t.filter(t["job_id"] == ibis.literal(query.job_id))
            return queries.counts(t, columns, query.limit).to_pyarrow().to_pylist()

        records = await DuckDBRunner(logger=logger).run(fn)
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
