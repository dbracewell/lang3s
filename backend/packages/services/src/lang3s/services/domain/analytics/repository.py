"""Read-only analytics queries over the published annotation Parquet snapshots, using Ibis with DuckDB."""

# Unused here, but test_analytics_counts patches the shared ``asyncio`` module through ``repository.asyncio`` to
# observe the runner's worker thread.
import asyncio  # noqa: F401
import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import ibis.expr.types as ir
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
    CategorySpec,
    CooccurrenceCell,
    CooccurrenceQuery,
    CooccurrenceResponse,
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
        Every path in ``query.nodes`` must name one of its nodes; the route checks this. A metadata category reads the
        snapshot rows of its source (see ``_Axis``), and the route checks that ``query.key`` names a metadata entry of
        that source. A ``topic`` category reads the sentence topic rows. See ``queries.node_units``,
        ``queries.metadata_units``, ``queries.topic_units`` and ``queries.unit_counts`` for the counting and sorting
        rules. A missing source gives no items. The total and the page are computed in one run.
        ``previous_cursor`` is clamped to ``total_pages``, so a cursor past the last page points back to the last
        page, and it is ``None`` when there are no pages.

        Raises:
            ServiceUnavailableException: If the query exceeds ``config.analytics_duckdb_memory_limit``.
        """
        axis = _Axis(query, query.unit, ontology, query.cursor, query.limit)

        def fn(con: DuckDBBackend) -> _AxisPage:
            return axis.page(axis.units(_read_sources(con, self.root, [axis])))

        page = await DuckDBRunner(logger=logger).run(fn)
        return axis.response(page)

    async def cooccurrence(
        self, query: CooccurrenceQuery, ontology: Sequence[queries.OntologyRow]
    ) -> CooccurrenceResponse:
        """Return one page of each axis and the co-occurrence cells between them, in one ``DuckDBRunner`` run.

        ``ontology`` holds the ontology rows read before the query, and every path in ``query.row_nodes`` and
        ``query.col_nodes`` must name one of its nodes; the route checks this. Each axis is counted and paged exactly
        as ``counts`` does, and each source the axes need is read once. Every category identifies sentences and
        documents by the same keys, so any two categories pair. See ``queries.cooccurrence_cells`` for the cells,
        which pair only the items of the two pages; there are none when either page is empty.

        Raises:
            ServiceUnavailableException: If the query exceeds ``config.analytics_duckdb_memory_limit``.
        """
        rows = _Axis(query.row_spec, query.unit, ontology, query.row_cursor, query.row_limit)
        cols = _Axis(query.col_spec, query.unit, ontology, query.col_cursor, query.col_limit)

        def fn(con: DuckDBBackend) -> tuple[_AxisPage, _AxisPage, list[dict[str, Any]]]:
            tables = _read_sources(con, self.root, [rows, cols])
            row_units = rows.units(tables)
            col_units = cols.units(tables)
            row_page = rows.page(row_units)
            col_page = cols.page(col_units)
            if not row_page.records or not col_page.records or row_units is None or col_units is None:
                return row_page, col_page, []
            cells = queries.cooccurrence_cells(
                row_units,
                col_units,
                [str(r["item"]) for r in row_page.records],
                [str(r["item"]) for r in col_page.records],
                query.min_count,
            )
            return row_page, col_page, cells.to_pyarrow().to_pylist()

        row_page, col_page, records = await DuckDBRunner(logger=logger).run(fn)
        return CooccurrenceResponse(
            rows=rows.response(row_page),
            columns=cols.response(col_page),
            cells=[
                CooccurrenceCell(row=str(r["row"]), column=str(r["column"]), count=int(r["count"])) for r in records
            ],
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


@dataclass(frozen=True)
class _AxisPage:
    """The total item count of an axis and the records of its current page."""

    total: int
    records: list[dict[str, Any]]

    @classmethod
    def empty(cls) -> "_AxisPage":
        return cls(0, [])


_SOURCES: dict[str, Callable[[DuckDBBackend, Path], ir.Table | None]] = {
    "annotations": sources.annotations,
    "sentences": sources.sentences,
    "documents": sources.documents,
    "sentence_topics": sources.sentence_topics,
}
"""The snapshot tables that axes read, by name."""

_CATEGORY_SOURCES = {
    "node": "annotations",
    "annotation_metadata": "annotations",
    "sentence_metadata": "sentences",
    "document_metadata": "documents",
    "topic": "sentence_topics",
}
"""The snapshot table that the items of each implemented category are read from."""


def _read_sources(con: DuckDBBackend, root: Path, axes: Sequence["_Axis"]) -> dict[str, ir.Table | None]:
    """Read each snapshot table that ``axes`` need once, by name; a missing table is ``None``."""
    return {name: _SOURCES[name](con, root) for name in dict.fromkeys(axis.source for axis in axes)}


class _Axis:
    """One paged axis of counts, shared by ``counts`` and both axes of ``cooccurrence`` so they cannot drift.

    A ``node`` axis counts the annotation rows (see ``queries.node_units``). A metadata axis counts the values of its
    ``key`` in the rows of its source (see ``queries.metadata_units``): annotation rows for ``annotation_metadata``,
    sentence rows for ``sentence_metadata`` and document rows for ``document_metadata``. A ``topic`` axis counts the
    sentence topic rows (see ``queries.topic_units``).
    """

    def __init__(
        self, spec: CategorySpec, unit: str, ontology: Sequence[queries.OntologyRow], cursor: int, limit: int
    ) -> None:
        self.category = spec.category
        self.key = spec.key
        self.source = _CATEGORY_SOURCES[spec.category]
        self.unit = unit
        self.ontology = ontology
        self.cursor = cursor
        self.limit = limit
        self.paths = list(dict.fromkeys(spec.nodes)) if spec.nodes is not None else None
        names = {path: name for _, path, name, _ in ontology}
        self.items = [(path, names[path]) for path in self.paths] if self.paths is not None else None

    def units(self, tables: dict[str, ir.Table | None]) -> ir.Table | None:
        """Return the unit table of this axis from its source in ``tables``, or ``None`` when the source is missing."""
        table = tables[self.source]
        if table is None:
            return None
        if self.category == "node":
            return queries.node_units(table, self.ontology, self.unit, self.paths)
        if self.category == "topic":
            return queries.topic_units(table, self.unit)
        # ``CategorySpec`` requires a key with every metadata category.
        assert self.key is not None
        return queries.metadata_units(table, self.key, self.unit)

    def page(self, units: ir.Table | None) -> _AxisPage:
        """Count the items of this axis in its ``units`` table and fetch the current page. Runs inside the runner.

        ``None`` units (a missing source, see ``units``) give an empty page.
        """
        if units is None:
            return _AxisPage.empty()
        counted = queries.unit_counts(units, self.items)
        total = int(counted.count().to_pyarrow().as_py())
        records = counted.limit(self.limit, offset=(self.cursor - 1) * self.limit).to_pyarrow().to_pylist()
        return _AxisPage(total, records)

    def response(self, page: _AxisPage) -> CountsResponse:
        """Build the paginated response of ``page``.

        ``previous_cursor`` is clamped to ``total_pages`` and is ``None`` when there are no pages.
        """
        total_pages = math.ceil(page.total / self.limit)
        cursor = self.cursor
        return CountsResponse(
            items=[CountItem(item=str(r["item"]), label=str(r["label"]), count=int(r["count"])) for r in page.records],
            total=page.total,
            total_pages=total_pages,
            next_cursor=cursor + 1 if cursor < total_pages else None,
            previous_cursor=min(cursor - 1, total_pages) if cursor > 1 and total_pages > 0 else None,
        )


def _cell(value: str | None) -> str | None:
    """Return a JSON-ready group value: a string, or ``None`` for a missing value."""
    if value is None:
        return None
    return str(value)


def get_analytics_repository() -> AnalyticsRepository:
    return AnalyticsRepository(config.analytics_data_dir)
