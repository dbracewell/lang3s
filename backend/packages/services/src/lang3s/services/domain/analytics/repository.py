"""Read-only analytics queries over the published annotation Parquet snapshots, using Ibis with DuckDB."""

# Unused here, but test_analytics_counts patches the shared ``asyncio`` module through ``repository.asyncio`` to
# observe the runner's worker thread.
import asyncio  # noqa: F401
import math
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from ibis.backends.duckdb import Backend as DuckDBBackend

from lang3s.core import get_logger
from lang3s.core.config import config

from . import queries, sources
from .runner import DuckDBRunner
from .schemas import (
    AnnotationCooccurrenceQuery,
    AnnotationCooccurrenceResponse,
    AnnotationCooccurrenceRow,
    AnnotationCountsQuery,
    AnnotationCountsResponse,
    CountItem,
    CountsQuery,
    CountsResponse,
)

logger = get_logger(__name__)


class AnalyticsRepository:
    """Runs analytics queries against the published Parquet files under ``<root>/<gen>/annotations/``.

    ``<root>/CURRENT`` names the generation and is read once per query (see ``generations``).
    """

    def __init__(self, root: Path) -> None:
        self.root = root

    async def annotation_counts(
        self,
        query: AnnotationCountsQuery,
        mapping_nodes: Sequence[tuple[str, int, str]] = (),
        node_mappings: Sequence[str] | None = None,
    ) -> AnnotationCountsResponse:
        """Count annotations grouped by ``query.group_by``, through the shared ``DuckDBRunner``.

        ``mapping_nodes`` holds ``(mapping, node_id, path)`` rows from the ontology. They are used only when ``node`` is
        in ``query.group_by`` (see ``queries.with_node``, which drops unmapped annotations), and
        ``query.node_depth`` rolls each path up to its first labels (see ``queries.rollup_node``). ``node_mappings``
        holds the mappings of the ``query.node`` subtree and is passed on to ``sources.annotations``; it is required
        when ``query.node`` is set.

        Each row holds the group columns then ``mention_count``, ``sentence_count`` and ``document_count``.

        Raises:
            ServiceUnavailableException: If the query exceeds ``config.analytics_duckdb_memory_limit``.
        """
        columns: list[str] = list(query.group_by)

        def fn(con: DuckDBBackend) -> list[dict[str, Any]]:
            t = sources.annotations(con, self.root, query.annotation_filter(), node_mappings)
            if t is None:
                return []
            if "node" in columns:
                t = queries.with_node(t, mapping_nodes)
                if query.node_depth is not None:
                    t = queries.rollup_node(t, query.node_depth)
            return queries.counts(t, columns, query.limit).to_pyarrow().to_pylist()

        records = await DuckDBRunner(logger=logger).run(fn)
        rows = [
            {
                **{column: _cell(record[column]) for column in columns},
                "mention_count": int(record["mention_count"]),
                "sentence_count": int(record["sentence_count"]),
                "document_count": int(record["document_count"]),
            }
            for record in records
        ]
        return AnnotationCountsResponse(rows=rows)

    async def counts(self, query: CountsQuery, ontology: Sequence[queries.OntologyRow]) -> CountsResponse:
        """Return one page of ``query.unit`` counts per ``query.category`` item, through the shared ``DuckDBRunner``.

        ``ontology`` holds the ontology rows read before the query (see ``OntologyRepository.nodes_with_mappings``).
        Every path in ``query.nodes`` must name one of its nodes; the route checks this. See ``queries.node_units``
        and ``queries.unit_counts`` for the counting and sorting rules. The total and the page are computed in one run.
        ``previous_cursor`` is clamped to ``total_pages``, so a cursor past the last page points back to the last
        page, and it is ``None`` when there are no pages.

        Raises:
            ServiceUnavailableException: If the query exceeds ``config.analytics_duckdb_memory_limit``.
        """
        paths = list(dict.fromkeys(query.nodes)) if query.nodes is not None else None
        names = {path: name for _, path, name, _ in ontology}
        items = [(path, names[path]) for path in paths] if paths is not None else None

        def fn(con: DuckDBBackend) -> tuple[int, list[dict[str, Any]]]:
            t = sources.annotations(con, self.root)
            if t is None:
                return 0, []
            counted = queries.unit_counts(queries.node_units(t, ontology, query.unit, paths), items)
            total = int(counted.count().to_pyarrow().as_py())
            page = counted.limit(query.limit, offset=query.offset).to_pyarrow().to_pylist()
            return total, page

        total, records = await DuckDBRunner(logger=logger).run(fn)
        total_pages = math.ceil(total / query.limit)
        return CountsResponse(
            items=[CountItem(item=str(r["item"]), label=str(r["label"]), count=int(r["count"])) for r in records],
            total=total,
            total_pages=total_pages,
            next_cursor=query.cursor + 1 if query.cursor < total_pages else None,
            previous_cursor=min(query.cursor - 1, total_pages) if query.cursor > 1 and total_pages > 0 else None,
        )

    async def annotation_cooccurrence(
        self,
        query: AnnotationCooccurrenceQuery,
        node_mappings: Sequence[str] | None = None,
    ) -> AnnotationCooccurrenceResponse:
        """Count how often pairs of ``query.by`` items share a sentence, through the shared ``DuckDBRunner``.

        ``node_mappings`` holds the mappings of the ``query.node`` subtree and is passed on to ``sources.annotations``;
        it is required when ``query.node`` is set. See ``queries.cooccurrence`` for the pairing rules.

        Raises:
            ServiceUnavailableException: If the query exceeds ``config.analytics_duckdb_memory_limit``.
        """

        def fn(con: DuckDBBackend) -> list[dict[str, Any]]:
            t = sources.annotations(con, self.root, query.annotation_filter(), node_mappings)
            if t is None:
                return []
            expr = queries.cooccurrence(t, query.by, query.top, query.min_count)
            return expr.to_pyarrow().to_pylist()

        records = await DuckDBRunner(logger=logger).run(fn)
        rows = [
            AnnotationCooccurrenceRow(item_a=str(r["item_a"]), item_b=str(r["item_b"]), count=int(r["count"]))
            for r in records
        ]
        return AnnotationCooccurrenceResponse(rows=rows)


def _cell(value: str | None) -> str | None:
    """Return a JSON-ready group value: a string, or ``None`` for a missing value."""
    if value is None:
        return None
    return str(value)


def get_analytics_repository() -> AnalyticsRepository:
    return AnalyticsRepository(config.analytics_data_dir)
