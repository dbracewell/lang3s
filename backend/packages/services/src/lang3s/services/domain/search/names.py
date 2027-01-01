"""Search for KB entities and topics by name and by meaning."""

from collections.abc import Sequence
from typing import Any

from pgvector.sqlalchemy import HALFVEC
from sqlalchemy import (
    CTE,
    ColumnElement,
    CompoundSelect,
    Float,
    Row,
    Select,
    Subquery,
    Text,
    and_,
    case,
    cast,
    distinct,
    func,
    literal,
    null,
    or_,
    select,
    true,
    union_all,
)
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import InstrumentedAttribute

from lang3s.core import config
from lang3s.services.domain.kb.models import KBEntityModel
from lang3s.services.domain.kb.repository import ontology_name_or_fallback
from lang3s.services.domain.ontology.models import OntologyModel
from lang3s.services.domain.topic.models import SentenceTopicModel, TopicModel

from .query import SearchQuery
from .schemas import KBEntitySearchItem, SearchMode, TopicSearchItem
from .statements import configure_search, nearest_statement, timeout_as_unavailable

type _Column = ColumnElement[Any] | InstrumentedAttribute[Any]
type _Names = Select[*tuple[Any, ...]] | CompoundSelect[*tuple[Any, ...]]

_MAX_SEMANTIC_HITS = 20
# The index looks at more entities than are needed, because it misses some of the closest ones otherwise.
_NEAREST_CANDIDATES = 100
# The order of matches by meaning. Those by name have the orders 1 to 3.
_BY_MEANING = 4
# A character of a script that is written without spaces between words.
_UNSPACED_CHARACTER = (
    "["
    "\u0e00-\u0eff"  # Thai and Lao
    "\u1000-\u109f\ua9e0-\ua9ff\uaa60-\uaa7f"  # Burmese
    "\u1780-\u17ff"  # Khmer
    "\u1100-\u11ff\u3130-\u318f\ua960-\ua97f\uac00-\ud7ff\uffa0-\uffdc"  # Hangul
    "\u3040-\u30ff\u31f0-\u31ff\uff66-\uff9f"  # Japanese kana
    "\u3005-\u3007\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\U00020000-\U0003ffff"  # Chinese characters
    "]"
)


class NameSearchRepository:
    def __init__(self, session: AsyncSession):
        self.session = session

    async def search_kb_entities(
        self,
        query: SearchQuery,
        mode: SearchMode,
        embedding: list[float] | None,
        min_similarity: float,
        offset: int,
        limit: int,
    ) -> tuple[list[KBEntitySearchItem], int]:
        """Return a page of the entities that match ``query``, best first, and the number of all matches.

        ``embedding`` is that of the query's ``semantic_text``. Only ``keyword`` mode works without it.

        Raises:
            ServiceUnavailableException: If a statement exceeds the time limit.
        """
        alias = func.jsonb_array_elements_text(KBEntityModel.aliases).table_valued("value").alias("kb_alias")
        names = union_all(
            select(KBEntityModel.id.label("key"), KBEntityModel.canonical_name.label("name")),
            select(KBEntityModel.id, alias.c.value).select_from(KBEntityModel).join(alias, true()),
        )
        nearest = None
        if mode != "keyword":
            closest = nearest_statement(
                [KBEntityModel.id],
                KBEntityModel.embedding,
                _required(embedding, mode),
                limit=_MAX_SEMANTIC_HITS,
                min_similarity=min_similarity,
            ).subquery()
            nearest = select(closest.c.id.label("key"), closest.c.score)

        await configure_search(
            self.session, uses_keyword_index=False, nearest=None if mode == "keyword" else _NEAREST_CANDIDATES
        )
        with timeout_as_unavailable():
            words = [] if mode == "semantic" else await self._words(query)
            if not words and nearest is None:
                return [], 0
            hits = _hits(names, words, nearest).subquery("hits")
            position = _position(hits, KBEntityModel.document_count, KBEntityModel.canonical_name, KBEntityModel.id)
            ranked = select(hits.c.key, hits.c.names, position).join(KBEntityModel, KBEntityModel.id == hits.c.key)
            page = _page(ranked, offset, limit)
            rows, total = await self._fetch(
                select(
                    page,
                    KBEntityModel.canonical_name,
                    KBEntityModel.ontology_path,
                    OntologyModel.name.label("ontology_name"),
                    OntologyModel.color,
                    KBEntityModel.aliases,
                    KBEntityModel.mention_count,
                    KBEntityModel.document_count,
                )
                .outerjoin(KBEntityModel, KBEntityModel.id == page.c.key)
                .outerjoin(OntologyModel, OntologyModel.id == KBEntityModel.ontology_id)
                .order_by(page.c.position)
            )
        items = []
        for row in rows:
            aliases = [str(each) for each in row.aliases or []]
            items.append(
                KBEntitySearchItem(
                    id=row.key,
                    canonical_name=row.canonical_name,
                    ontology_path=str(row.ontology_path),
                    ontology_name=ontology_name_or_fallback(row.ontology_name, str(row.ontology_path)),
                    color=row.color,
                    aliases=aliases,
                    mention_count=row.mention_count,
                    document_count=row.document_count,
                    matched_name=next((name for name in [row.canonical_name, *aliases] if name in row.names), None),
                )
            )
        return items, total

    async def search_topics(
        self,
        query: SearchQuery,
        mode: SearchMode,
        embedding: list[float] | None,
        min_similarity: float,
        offset: int,
        limit: int,
    ) -> tuple[list[TopicSearchItem], int]:
        """Like ``search_kb_entities``, for the names of topics. Topics that share a name are one result."""
        names = select(TopicModel.name.label("key"), TopicModel.name.label("name")).distinct()
        nearest = None if mode == "keyword" else _nearest_topic_names(_required(embedding, mode), min_similarity)

        # The search for the nearest names reads all topics, and not the index.
        await configure_search(self.session, uses_keyword_index=False, nearest=None)
        with timeout_as_unavailable():
            words = [] if mode == "semantic" else await self._words(query)
            if not words and nearest is None:
                return [], 0
            hits = _hits(names, words, nearest).cte("hits")
            # Counted here, because the stored counts are for single topics, which can share documents.
            counts = (
                select(TopicModel.name, func.count(distinct(SentenceTopicModel.document_id)).label("documents"))
                .join(SentenceTopicModel, SentenceTopicModel.topic_id == TopicModel.id)
                .where(TopicModel.name.in_(select(hits.c.key)))
                .group_by(TopicModel.name)
                .subquery("counts")
            )
            document_count = func.coalesce(counts.c.documents, 0)
            ranked = select(
                hits.c.key, document_count.label("document_count"), _position(hits, document_count, hits.c.key)
            ).outerjoin(counts, counts.c.name == hits.c.key)
            page = _page(ranked, offset, limit)
            rows, total = await self._fetch(select(page).order_by(page.c.position))
        return [TopicSearchItem(name=row.key, document_count=row.document_count) for row in rows], total

    async def _words(self, query: SearchQuery) -> list[str]:
        """Return the normal form of each word to search for. A word with punctuation in it can have several parts."""
        # Postgres normalizes the words as well as the names, because Python has other rules for letters and lower case.
        statement = select(*(_normalized(func.lower(word)) for word in query.semantic_text.split()))
        return [word for word in (await self.session.execute(statement)).one() if word]

    async def _fetch(self, statement: Select[*tuple[Any, ...]]) -> tuple[list[Row[Any]], int]:
        """Return the rows of a statement on a ``_page``, and the number of all matches."""
        rows = list((await self.session.execute(statement)).all())
        return [row for row in rows if row.position is not None], rows[0].total


def _required(embedding: list[float] | None, mode: SearchMode) -> list[float]:
    if embedding is None:
        raise ValueError(f"A {mode} search needs an embedding")
    return embedding


def _normalized(lower_case: ColumnElement[str]) -> ColumnElement[str]:
    """Reduce a text to its words, with one space between them. Characters of unspaced scripts are words."""
    spaced = func.regexp_replace(lower_case, _UNSPACED_CHARACTER, r" \& ", "g")
    return func.trim(func.regexp_replace(spaced, "[^[:alnum:]]+", " ", "g"), type_=Text)


def _hits(names: _Names, words: Sequence[str], nearest: Select[*tuple[Any, ...]] | None) -> Select[*tuple[Any, ...]]:
    """Select each ``key`` that matches once, with its best ``match_order`` and the ``names`` that match in that order.

    ``names`` has each ``key`` with its names. ``nearest`` has the ``key`` and ``score`` of the matches by meaning.
    The ``score`` of a match by name is 0.
    """
    matches = []
    if words:
        matches.append(_name_matches(names, words))
    if nearest is not None:
        closest = nearest.subquery("closest")
        matches.append(
            select(
                closest.c.key,
                cast(null(), Text).label("name"),
                literal(_BY_MEANING).label("match_order"),
                closest.c.score,
            )
        )
    found = union_all(*matches).subquery("found")
    best = func.min(found.c.match_order).over(partition_by=found.c.key).label("best_order")
    compared = select(found, best).subquery("compared")
    return (
        select(
            compared.c.key,
            compared.c.match_order,
            func.max(compared.c.score).label("score"),
            func.array_agg(compared.c.name, type_=ARRAY(Text)).label("names"),
        )
        .where(compared.c.match_order == compared.c.best_order)
        .group_by(compared.c.key, compared.c.match_order)
    )


def _name_matches(names: _Names, words: Sequence[str]) -> Select[*tuple[Any, ...]]:
    """Select the ``key``, ``name``, ``match_order`` and ``score`` of every name that matches ``words``."""
    phrase = " ".join(words)
    every = names.subquery("names")
    # OFFSET keeps Postgres from computing the lower case again for each word.
    lowered = select(every.c.key, every.c.name, func.lower(every.c.name).label("lowered")).offset(0).subquery("lowered")
    # Regular expressions are slow, so only names that contain one of the words are normalized. Materialized, so that
    # this happens once for each name and not once for each use of the result.
    normalized = (
        select(lowered.c.key, lowered.c.name, _normalized(lowered.c.lowered).label("normalized"))
        .where(or_(*(func.strpos(lowered.c.lowered, word) > 0 for word in dict.fromkeys(phrase.split()))))
        .cte("normalized")
        .prefix_with("MATERIALIZED")
    )
    name = normalized.c.normalized
    # A space before a word makes it match only at the start of a word.
    starts = and_(*(func.strpos(literal(" ") + name, f" {word}") > 0 for word in dict.fromkeys(words)))
    match_order = case(
        (name == phrase, 1),
        (starts, 2),
        (func.strpos(f" {phrase} ", literal(" ") + name + literal(" ")) > 0, 3),
        else_=null(),
    )
    matched = select(normalized.c.key, normalized.c.name, match_order.label("match_order")).subquery("matched")
    return select(matched, literal(0.0).label("score")).where(matched.c.match_order.is_not(None))


def _nearest_topic_names(embedding: list[float], min_similarity: float) -> Select[*tuple[Any, ...]]:
    """Select the topic names closest to ``embedding`` (``key``), with the similarity of their closest topic."""
    distance = TopicModel.embedding.cosine_distance(cast(embedding, HALFVEC(config.semantic_embedding_dimension)))
    smallest = func.min(distance, type_=Float)
    return (
        select(TopicModel.name.label("key"), (1.0 - smallest).label("score"))
        # Before the grouping, because the distance to a zero vector is NaN, which Postgres sorts above every number.
        .where(distance <= 1.0 - min_similarity)
        .group_by(TopicModel.name)
        .order_by(smallest, TopicModel.name)
        .limit(_MAX_SEMANTIC_HITS)
    )


def _position(hits: Subquery | CTE, document_count: _Column, *names_and_ids: _Column) -> ColumnElement[int]:
    """The place of a hit among all ``hits``, from 1."""
    is_by_name = hits.c.match_order < _BY_MEANING
    order = (
        hits.c.match_order,
        # The number of documents orders only matches by name. Their scores are all 0.
        case((is_by_name, document_count), else_=0).desc(),
        hits.c.score.desc(),
        *names_and_ids,
    )
    return func.row_number().over(order_by=order).label("position")


def _page(ranked: Select[*tuple[Any, ...]], offset: int, limit: int) -> Subquery:
    """Select a page of ``ranked``, which has a ``position``, with the number of all its rows as ``total``.

    An empty page has one row, with the total and nothing else.
    """
    everything = ranked.cte("ranked")
    total = select(func.count().label("total")).select_from(everything).subquery("total")
    rows = select(everything).order_by(everything.c.position).offset(offset).limit(limit).subquery("rows_of_page")
    return select(total.c.total, rows).select_from(total.outerjoin(rows, true())).subquery("page")
