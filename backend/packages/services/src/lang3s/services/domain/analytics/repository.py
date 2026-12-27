"""Read-only analytics queries over the published annotation Parquet snapshots, using Ibis with DuckDB."""

import math
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any, Protocol

import ibis.expr.types as ir
from ibis.backends.duckdb import Backend as DuckDBBackend

from lang3s.core import get_logger
from lang3s.core.config import config

from . import generations, queries, sources
from .runner import DuckDBRunner
from .schemas import (
    MAX_NETWORK_EDGES,
    METADATA_CATEGORIES,
    MIN_SHARED_SENTENCES,
    AnalyticsItem,
    AnalyticsOverview,
    AnalyticsQuery,
    AnalyticsResponse,
    EntityCoOccurrenceItem,
    EntityCoOccurrenceQuery,
    EntityCoOccurrenceResponse,
    EntityCountItem,
    EntityCountQuery,
    EntityCountResponse,
    KbNetwork,
    KbNetworkEdge,
    KbNetworkNode,
    TopicEntityMatrix,
    TopicEntityMatrixCell,
    TopicEntityMatrixEntity,
    TypeBreakdownKind,
)

logger = get_logger(__name__)


class _Source(Protocol):
    """A snapshot table reader of ``sources``."""

    def __call__(self, con: DuckDBBackend, root: Path, *, generation: Path | None = None) -> ir.Table | None: ...


class AnalyticsRepository:
    """Runs analytics queries against the published Parquet files under ``<root>/<gen>/annotations/``.

    ``<root>/CURRENT`` names the generation and is read once per query (see ``generations``).
    """

    def __init__(self, root: Path) -> None:
        self.root = root

    async def overview(
        self,
        entity_mappings: Sequence[str],
        kb_eligible_mappings: Sequence[str],
    ) -> AnalyticsOverview:
        """Return the corpus totals of one snapshot generation. Counts whose files are missing are ``0``.

        Args:
            entity_mappings: Lower-case mappings of the entity nodes of the ontology.
            kb_eligible_mappings: The ``entity_mappings`` whose node is KB-eligible.
        """

        def fn(con: DuckDBBackend) -> AnalyticsOverview:
            # Resolved once and passed to every source, so all counts are of one generation. This is the root itself
            # for the layout without ``CURRENT``.
            annotations_dir = generations.current_annotations_dir(self.root)
            generation = annotations_dir.parent if annotations_dir is not None else None

            def read(source: _Source) -> ir.Table | None:
                return source(con, self.root, generation=generation) if generation is not None else None

            def count(unit: str, *tables: ir.Table | None) -> int:
                present = [t for t in tables if t is not None]
                return int(queries.distinct_unit_count(present, unit).to_pyarrow().as_py()) if present else 0

            annotations = read(sources.annotations)
            kb_mentions = read(sources.kb_mentions)
            kb_entities = read(sources.kb_entities)
            entities = events = eligible = linked = None
            if annotations is not None:
                entities = queries.mentions_with_mapping(annotations, entity_mappings)
                events = queries.event_mentions(annotations)
                eligible = queries.mentions_with_mapping(annotations, kb_eligible_mappings)
                if kb_mentions is not None:
                    linked = queries.kb_linked_mentions(eligible, kb_mentions)
            return AnalyticsOverview(
                document_count=count("document", read(sources.documents), annotations),
                sentence_count=count("sentence", read(sources.sentences), annotations),
                entity_mention_count=count("mention", entities),
                event_mention_count=count("mention", events),
                kb_entity_count=(
                    int(queries.kb_entity_count(kb_entities).to_pyarrow().as_py()) if kb_entities is not None else 0
                ),
                topic_sentence_count=count("sentence", read(sources.sentence_topics)),
                kb_eligible_mention_count=count("mention", eligible),
                kb_linked_mention_count=count("mention", linked),
            )

        return await DuckDBRunner(logger=logger).run(fn)

    async def type_counts(self, kind: TypeBreakdownKind, mappings: Mapping[str, str]) -> dict[str, int]:
        """Return the number of mentions mapped directly to each ontology node, by node path. Zeros are left out.

        Args:
            kind: ``event`` counts only annotations of type ``event``, and ``entity`` those of any type.
            mappings: The node path of each lower-case mapping to count.
        """

        def fn(con: DuckDBBackend) -> dict[str, int]:
            annotations = sources.annotations(con, self.root)
            if annotations is None:
                return {}
            mentions = queries.event_mentions(annotations) if kind == "event" else annotations
            records = queries.mention_counts_by_path(mentions, mappings).to_pyarrow().to_pylist()
            return {str(r["path"]): int(r["mention_count"]) for r in records}

        return await DuckDBRunner(logger=logger).run(fn)

    async def kb_network(self, limit: int, types: Mapping[str, tuple[str, str]]) -> KbNetwork:
        """Return the most mentioned KB entities of one snapshot generation and the edges between them.

        Args:
            limit: The most entities to return.
            types: The name and colour of each ontology node, by path.
        """

        def fn(con: DuckDBBackend) -> KbNetwork:
            # Resolved once, so that nodes and edges are of one generation.
            generation = generations.current_generation_dir(self.root)
            if generation is None:
                return KbNetwork(nodes=[], edges=[])
            kb_mentions = sources.kb_mentions(con, self.root, generation=generation)
            kb_entities = sources.kb_entities(con, self.root, generation=generation)
            if kb_mentions is None or kb_entities is None:
                return KbNetwork(nodes=[], edges=[])
            nodes: list[KbNetworkNode] = []
            for r in queries.most_mentioned_kb_entities(kb_mentions, kb_entities, limit).to_pyarrow().to_pylist():
                path = str(r["ontology_path"])
                type_name, color = types.get(path, (path.rpartition(".")[2], None))
                nodes.append(
                    KbNetworkNode(
                        kb_id=int(r["kb_entity_id"]),
                        name=str(r["canonical_name"]),
                        ontology_name=type_name,
                        color=color,
                        mention_count=int(r["mention_count"]),
                    )
                )
            if not nodes:
                return KbNetwork(nodes=[], edges=[])
            pairs = queries.kb_entity_pairs(
                kb_mentions, [node.kb_id for node in nodes], MIN_SHARED_SENTENCES, MAX_NETWORK_EDGES
            )
            return KbNetwork(nodes=nodes, edges=[KbNetworkEdge(**r) for r in pairs.to_pyarrow().to_pylist()])

        return await DuckDBRunner(logger=logger).run(fn)

    async def topic_entity_matrix(self, topic_limit: int, entity_limit: int) -> TopicEntityMatrix:
        """Return the top topics and KB entities of one snapshot generation and the sentences that each pair shares.

        Args:
            topic_limit: The most topics to return.
            entity_limit: The most entities to return.
        """

        def fn(con: DuckDBBackend) -> TopicEntityMatrix:
            empty = TopicEntityMatrix(topics=[], entities=[], cells=[])
            # Resolved once, so that both axes and the cells are of one generation.
            generation = generations.current_generation_dir(self.root)
            if generation is None:
                return empty
            sentence_topics = sources.sentence_topics(con, self.root, generation=generation)
            kb_mentions = sources.kb_mentions(con, self.root, generation=generation)
            kb_entities = sources.kb_entities(con, self.root, generation=generation)
            if sentence_topics is None or kb_mentions is None or kb_entities is None:
                return empty
            top_topics = queries.topic_series(sentence_topics, "sentence_count").limit(topic_limit)
            topics = [str(r["display"]) for r in top_topics.to_pyarrow().to_pylist()]
            top_entities = queries.most_mentioned_kb_entities(kb_mentions, kb_entities, entity_limit)
            entities = [
                TopicEntityMatrixEntity(kb_id=int(r["kb_entity_id"]), name=str(r["canonical_name"]))
                for r in top_entities.to_pyarrow().to_pylist()
            ]
            if not topics or not entities:
                return empty
            counts = queries.topic_entity_counts(
                sentence_topics, kb_mentions, topics, [entity.kb_id for entity in entities]
            )
            cells = [TopicEntityMatrixCell(**r) for r in counts.to_pyarrow().to_pylist()]
            return TopicEntityMatrix(topics=topics, entities=entities, cells=cells)

        return await DuckDBRunner(logger=logger).run(fn)

    async def entity_co_occurrence(
        self,
        query: EntityCoOccurrenceQuery,
        ontology: Sequence[queries.OntologyRow],
    ) -> EntityCoOccurrenceResponse:
        def fn(con: DuckDBBackend) -> tuple[int, list[dict[str, Any]]]:
            generation = generations.current_generation_dir(self.root)
            table = sources.annotations(con, self.root, generation=generation)
            if table is None:
                return 0, []
            kb_mentions = (
                sources.kb_mentions(con, self.root, generation=generation)
                if query.use_kb and generation is not None
                else None
            )
            kb_entities = (
                sources.kb_entities(con, self.root, generation=generation)
                if query.use_kb and generation is not None
                else None
            )
            series = queries.entity_cooccurrence(
                table,
                ontology,
                kb_mentions=kb_mentions,
                kb_entities=kb_entities,
            )
            total = int(series.count().to_pyarrow().as_py())
            records = series.limit(query.limit, offset=query.offset).to_pyarrow().to_pylist()
            return total, records

        total, records = await DuckDBRunner(logger=logger).run(fn)
        total_pages = math.ceil(total / query.limit) if query.limit > 0 else 0
        cursor = query.cursor
        return EntityCoOccurrenceResponse(
            items=[
                EntityCoOccurrenceItem(
                    term_a=str(r["term_a"]),
                    value_a=str(r["value_a"]),
                    term_b=str(r["term_b"]),
                    value_b=str(r["value_b"]),
                    count=int(r["cooc_count"]),
                    npmi=float(r["npmi"]),
                )
                for r in records
            ],
            total=total,
            total_pages=total_pages,
            next_cursor=cursor + 1 if cursor < total_pages else None,
            previous_cursor=min(cursor - 1, total_pages) if cursor > 1 and total_pages > 0 else None,
        )

    async def entity_counts(
        self,
        query: EntityCountQuery,
        ontology: Sequence[queries.OntologyRow],
    ) -> EntityCountResponse:
        """Return one page of entity count rows ordered by ``query.order_by``, through ``DuckDBRunner``."""

        def fn(con: DuckDBBackend) -> tuple[int, list[dict[str, Any]]]:
            generation = generations.current_generation_dir(self.root)
            table = sources.annotations(con, self.root, generation=generation)
            if table is None:
                return 0, []
            kb_mentions = (
                sources.kb_mentions(con, self.root, generation=generation)
                if query.use_kb and generation is not None
                else None
            )
            kb_entities = (
                sources.kb_entities(con, self.root, generation=generation)
                if query.use_kb and generation is not None
                else None
            )
            series = queries.entity_counts(
                table,
                ontology,
                query.order_by,
                kb_mentions=kb_mentions,
                kb_entities=kb_entities,
            )
            total = int(series.count().to_pyarrow().as_py())
            records = series.limit(query.limit, offset=query.offset).to_pyarrow().to_pylist()
            return total, records

        total, records = await DuckDBRunner(logger=logger).run(fn)
        total_pages = math.ceil(total / query.limit) if query.limit > 0 else 0
        cursor = query.cursor
        return EntityCountResponse(
            items=[
                EntityCountItem(
                    entity=str(r["normalized"]),
                    entity_type=str(r["leaf"]),
                    mentions_per_document=float(r["mentions_per_document"]),
                    sentence_count=int(r["sentence_count"]),
                    document_count=int(r["document_count"]),
                    mention_count=int(r["mention_count"]),
                    kb_id=int(r["kb_entity_id"]) if r.get("kb_entity_id") is not None else None,
                )
                for r in records
            ],
            total=total,
            total_pages=total_pages,
            next_cursor=cursor + 1 if cursor < total_pages else None,
            previous_cursor=min(cursor - 1, total_pages) if cursor > 1 and total_pages > 0 else None,
        )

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


_SOURCES: dict[str, Callable[[DuckDBBackend, Path], ir.Table | None]] = {
    "annotations": sources.annotations,
    "sentences": sources.sentences,
    "documents": sources.documents,
    "sentence_topics": sources.sentence_topics,
}
"""The snapshot tables that analytics queries read, by name."""

_QUERY_CATEGORY_SOURCES = {
    "annotation": "annotations",
    "topic": "sentence_topics",
    "annotation_metadata": "annotations",
    "sentence_metadata": "sentences",
    "document_metadata": "documents",
}
"""The snapshot table that each simplified query category reads from."""


def get_analytics_repository() -> AnalyticsRepository:
    return AnalyticsRepository(config.analytics_data_dir)
