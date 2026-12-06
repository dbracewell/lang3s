"""Read-only analytics queries over the published annotation Parquet snapshots, using Ibis with DuckDB."""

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
    METADATA_CATEGORIES,
    AnalyticsItem,
    AnalyticsQuery,
    AnalyticsResponse,
    CategorySpec,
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

    async def counts(self, query: CountsQuery, ontology: Sequence[queries.OntologyRow]) -> CountsResponse:
        """Return one page of ``query.unit`` counts per ``query.category`` item, through the shared ``DuckDBRunner``.

        ``ontology`` holds the ontology rows read before the query (see ``OntologyRepository.nodes_with_mappings``).
        Every path in ``query.nodes`` must name one of its nodes; the route checks this. Each path also gives the nodes
        below it (see ``_Axis``). A metadata category reads the snapshot rows of its source (see ``_Axis``), and the
        route checks that ``query.key`` names a metadata entry of that source. A ``topic`` category reads the sentence
        topic rows. See ``queries.node_units``, ``queries.metadata_units``, ``queries.topic_units`` and
        ``queries.unit_counts`` for the counting and sorting rules. A missing source gives no items. The total and the
        page are computed in one run. ``previous_cursor`` is clamped to ``total_pages``, so a cursor past the last page
        points back to the last page, and it is ``None`` when there are no pages.

        Raises:
            ServiceUnavailableException: If the query exceeds ``config.analytics_duckdb_memory_limit``.
        """
        axis = _Axis(query, query.unit, ontology, query.cursor, query.limit)

        def fn(con: DuckDBBackend) -> _AxisPage:
            return axis.page(axis.units(_read_sources(con, self.root, [axis])))

        page = await DuckDBRunner(logger=logger).run(fn)
        return axis.response(page)

    async def query(
        self,
        query: AnalyticsQuery,
        ontology: Sequence[queries.OntologyRow],
        metadata_keys: Sequence[str] = (),
    ) -> AnalyticsResponse:
        """Return one page of ``(display, value)`` rows for ``query.category``, through ``DuckDBRunner``.

        Raises:
            ServiceUnavailableException: If the query exceeds ``config.analytics_duckdb_memory_limit``.
        """
        if query.category in METADATA_CATEGORIES and not metadata_keys:
            return AnalyticsResponse(items=[], total=0, total_pages=0, next_cursor=None, previous_cursor=None)
        source_name = _QUERY_CATEGORY_SOURCES[query.category]

        def fn(con: DuckDBBackend) -> tuple[int, list[dict[str, Any]]]:
            table = _SOURCES[source_name](con, self.root)
            if table is None:
                return 0, []
            if query.category == "annotation":
                series = queries.annotation_series(table, ontology, query.resolved_display, query.value)
            elif query.category == "topic":
                series = queries.topic_series(table, query.value)
            elif query.value == "metadata_value":
                series = queries.metadata_value_series(
                    table, metadata_keys, query.resolved_display, query.resolved_aggregation
                )
            else:
                series = queries.metadata_count_series(table, metadata_keys, query.resolved_display, query.value)
            total = int(series.count().to_pyarrow().as_py())
            records = series.limit(query.limit, offset=query.offset).to_pyarrow().to_pylist()
            return total, records

        total, records = await DuckDBRunner(logger=logger).run(fn)
        total_pages = math.ceil(total / query.limit)
        cursor = query.cursor
        cast_value = float if query.value == "metadata_value" else int
        return AnalyticsResponse(
            items=[AnalyticsItem(display=str(r["display"]), value=cast_value(r["value"])) for r in records],
            total=total,
            total_pages=total_pages,
            next_cursor=cursor + 1 if cursor < total_pages else None,
            previous_cursor=min(cursor - 1, total_pages) if cursor > 1 and total_pages > 0 else None,
        )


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

_QUERY_CATEGORY_SOURCES = {
    "annotation": "annotations",
    "topic": "sentence_topics",
    "annotation_metadata": "annotations",
    "sentence_metadata": "sentences",
    "document_metadata": "documents",
}
"""The snapshot table that each simplified query category reads from."""


def _read_sources(con: DuckDBBackend, root: Path, axes: Sequence["_Axis"]) -> dict[str, ir.Table | None]:
    """Read each snapshot table that ``axes`` need once, by name; a missing table is ``None``."""
    return {name: _SOURCES[name](con, root) for name in dict.fromkeys(axis.source for axis in axes)}


class _Axis:
    """One paged axis of counts used by ``counts``.

    A ``node`` axis counts the annotation rows (see ``queries.node_units``). When it names ``nodes``, each named path
    also brings in every node below it (see ``queries.expand_paths``): with ``show`` ``node``, a named node is always
    listed, with a count of 0 when it has no units, and a node below it that is not named is listed only when it has
    units. With another ``show``, only items with units are listed.

    A metadata axis counts the values of its ``key`` in the rows of its source (see ``queries.metadata_units``):
    annotation rows for ``annotation_metadata``, sentence rows for ``sentence_metadata`` and document rows for
    ``document_metadata``. A ``topic`` axis counts the sentence topic rows (see ``queries.topic_units``).
    """

    def __init__(
        self, spec: CategorySpec, unit: str, ontology: Sequence[queries.OntologyRow], cursor: int, limit: int
    ) -> None:
        self.category = spec.category
        self.key = spec.key
        self.show = spec.resolved_show
        self.source = _CATEGORY_SOURCES[spec.category]
        self.unit = unit
        self.ontology = ontology
        self.cursor = cursor
        self.limit = limit
        paths = list(dict.fromkeys(spec.nodes)) if spec.nodes is not None else None
        names = {path: name for _, path, name, _ in ontology}
        # The named nodes are always listed; their descendants are counted too, but listed only when they have units.
        # Only node items are listed with no units: a content item exists only where a mention has its value.
        listed = paths if self.show == "node" else None
        self.items = [(path, names[path]) for path in listed] if listed is not None else None
        self.paths = queries.expand_paths(ontology, paths) if paths is not None else None

    def units(self, tables: dict[str, ir.Table | None]) -> ir.Table | None:
        """Return the unit table of this axis from its source in ``tables``, or ``None`` when the source is missing."""
        table = tables[self.source]
        if table is None:
            return None
        if self.category == "node":
            return queries.node_units(table, self.ontology, self.unit, self.paths, self.show)
        if self.category == "topic":
            return queries.topic_units(table, self.unit)
        # ``CategorySpec`` requires a key with every metadata category.
        assert self.key is not None
        return queries.metadata_units(table, self.key, self.unit, self.show)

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


def get_analytics_repository() -> AnalyticsRepository:
    return AnalyticsRepository(config.analytics_data_dir)
