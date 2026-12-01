"""Read-only analytics queries over the published annotation Parquet snapshots, using Ibis with DuckDB."""

import asyncio
from pathlib import Path

import ibis

from lang3s.core.config import config

from .schemas import AnnotationCountsQuery, AnnotationCountsResponse

_ANNOTATIONS_GLOB = "annotations/job_id=*/*.parquet"


class AnalyticsRepository:
    """Runs analytics queries against the Parquet files under ``<root>/annotations/job_id=N/``."""

    def __init__(self, root: Path) -> None:
        self.root = root

    async def annotation_counts(self, query: AnnotationCountsQuery) -> AnnotationCountsResponse:
        """Count annotations grouped by ``query.group_by``. DuckDB runs in a worker thread."""
        return await asyncio.to_thread(self._annotation_counts, query)

    def _annotation_counts(self, query: AnnotationCountsQuery) -> AnnotationCountsResponse:
        if not any(self.root.glob(_ANNOTATIONS_GLOB)):
            return AnnotationCountsResponse(rows=[])

        con = ibis.duckdb.connect()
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
