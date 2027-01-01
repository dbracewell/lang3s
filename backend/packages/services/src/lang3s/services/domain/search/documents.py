"""Search for documents by a list of criteria."""

import time
from collections import defaultdict
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import (
    BigInteger,
    Float,
    Row,
    Select,
    Text,
    and_,
    case,
    cast,
    distinct,
    false,
    func,
    literal,
    null,
    select,
    true,
    union_all,
)
from sqlalchemy.ext.asyncio import AsyncSession

from lang3s.core import get_logger
from lang3s.services.common.text_models import DocumentModel, TextAnnotationModel, TextModel
from lang3s.services.domain.kb.models import KBEntityMentionModel, KBEntityModel
from lang3s.services.domain.topic.models import SentenceTopicModel, TopicModel

from .query import SearchQuery, parse_query, quote_term
from .schemas import (
    DocumentCriterion,
    DocumentSearchItem,
    DocumentSearchSentence,
    KBEntityCriterion,
    SimilarDocumentCriterion,
    SimilarSentenceCriterion,
    TextCriterion,
    TopicCriterion,
)
from .statements import (
    RRF_K,
    Embedding,
    configure_search,
    fuse,
    is_searchable_sentence,
    keyword_ranges,
    keyword_statement,
    match_positions,
    nearest_sentences,
    nearest_statement,
    search_took_too_long,
    timeout_as_unavailable,
)

logger = get_logger(__name__)

_MAX_NEAREST_SENTENCES = 1000
_MAX_NEAREST_DOCUMENTS = 200
_MAX_SHOWN_SENTENCES = 3
# A word is common if more than one in this many sentences of a language has it.
_COMMON_WORD_RATIO = 10
_MIN_LANGUAGE_SENTENCES = 1000
# No lookup of a common word starts later than this after the first one. Each one also has the statement timeout.
_MAX_LOOKUP_SECONDS = 10
_MAX_INTEGER = 2**31 - 1
# The fused scores are added as integers in this unit. The sum of floats depends on their order.
_SCORE_UNITS = 1e15


@dataclass(frozen=True)
class _Hits:
    """What one criterion matches."""

    documents: Select[*tuple[Any, ...]]
    """Each ``document_id`` once, with its ``score``."""

    sentences: Select[*tuple[Any, ...]] | None = None
    """Each ``id`` once, with its ``document_id``, its ``score`` and whether it is a ``keyword_match``."""

    highlight_terms: tuple[str, ...] = ()


@dataclass(frozen=True)
class _Examples:
    """The topics, entities, documents and sentences of the criteria that exist."""

    topics: dict[str, list[int]] = field(default_factory=dict)
    """The ids of all topics with each name."""

    kb_entities: set[int] = field(default_factory=set)
    documents: dict[str, Embedding] = field(default_factory=dict)
    """The embedding of each document."""

    sentences: dict[str, tuple[str, Embedding]] = field(default_factory=dict)
    """The document and the embedding of each sentence."""

    def has(self, criterion: DocumentCriterion) -> bool:
        match criterion:
            case TextCriterion():
                return True
            case TopicCriterion():
                return criterion.name in self.topics
            case KBEntityCriterion():
                return criterion.kb_entity_id in self.kb_entities
            case SimilarDocumentCriterion():
                return criterion.document_id in self.documents
            case SimilarSentenceCriterion():
                return criterion.sentence_id in self.sentences


def fuse_documents(hits: Sequence[Select[*tuple[Any, ...]]], required: Sequence[bool]) -> Select[*tuple[Any, ...]]:
    """Merge the hits of all criteria, selects of (``document_id``, ``score``), with reciprocal rank fusion.

    Equal scores share a rank. Returns a select of each document once, with ``id``, ``score`` and ``matched``, in which
    bit n is set if the criterion at position n matched. Only documents that match all ``required`` criteria are in it.
    """
    ranked = []
    for position, select_hits in enumerate(hits):
        scored = select_hits.subquery()
        rank = func.rank().over(order_by=scored.c.score.desc())
        ranked.append(
            select(
                scored.c.document_id,
                cast(_SCORE_UNITS / cast(RRF_K + rank, Float), BigInteger).label("units"),
                literal(1 << position).label("bit"),
            )
        )
    matches = union_all(*ranked).subquery()
    fused = select(
        matches.c.document_id.label("id"),
        (cast(func.sum(matches.c.units), Float) / _SCORE_UNITS).label("score"),
        func.sum(matches.c.bit).label("matched"),
    ).group_by(matches.c.document_id)
    required_bits = [1 << position for position, is_required in enumerate(required) if is_required]
    if required_bits:
        matched_bits = func.sum(case((matches.c.bit.in_(required_bits), matches.c.bit), else_=0))
        fused = fused.having(matched_bits == sum(required_bits))
    return fused


class DocumentSearchRepository:
    def __init__(self, session: AsyncSession):
        self.session = session

    async def search_documents(
        self,
        criteria: Sequence[DocumentCriterion],
        embeddings: Mapping[str, list[float]],
        min_similarity: float,
        offset: int,
        limit: int,
    ) -> tuple[list[DocumentSearchItem], int, list[int]]:
        """Return a page of the documents that match ``criteria``, best first, the number of all matches, and the
        positions of the criteria whose topic, entity, document or sentence does not exist.

        ``embeddings`` has the embedding of the ``semantic_text`` of each text that is searched by meaning.

        Raises:
            SearchQueryError: If a text has a syntax error.
            ServiceUnavailableException: If a statement, or all lookups of common words together, exceed the time limit.
        """
        texts = [(each, parse_query(each.q)) for each in criteria if isinstance(each, TextCriterion)]
        needs_nearest = any(
            isinstance(each, SimilarDocumentCriterion | SimilarSentenceCriterion)
            or (isinstance(each, TextCriterion) and each.mode != "keyword")
            for each in criteria
        )
        await configure_search(
            self.session,
            uses_keyword_index=any(each.mode != "semantic" or query.excluded is not None for each, query in texts),
            nearest=_MAX_NEAREST_SENTENCES if needs_nearest else None,
        )
        with timeout_as_unavailable():
            examples = await self._find_examples(criteria)
            missing = [position for position, each in enumerate(criteria) if not examples.has(each)]
            if len(missing) == len(criteria) or any(criteria[position].required for position in missing):
                return [], 0, missing

            common = await self._common_words(
                {word for each, query in texts if each.mode != "semantic" for word in query.loose_words}
            )
            hits = [_hits(each, examples, common, embeddings, min_similarity) for each in criteria]
            rows, total = await self._page(hits, [each.required for each in criteria], offset, limit)
            sentences = await self._sentences(hits, rows)
        items = [
            DocumentSearchItem(
                id=row.id,
                title=row.title,
                score=row.score,
                matched=_positions(row.matched),
                sentences=sentences.get(row.id, []),
            )
            for row in rows
        ]
        return items, total, missing

    async def _find_examples(self, criteria: Sequence[DocumentCriterion]) -> _Examples:
        names = _storable(each.name for each in criteria if isinstance(each, TopicCriterion))
        document_ids = _storable(each.document_id for each in criteria if isinstance(each, SimilarDocumentCriterion))
        sentence_ids = _storable(each.sentence_id for each in criteria if isinstance(each, SimilarSentenceCriterion))
        entity_ids = {
            each.kb_entity_id
            for each in criteria
            if isinstance(each, KBEntityCriterion) and abs(each.kb_entity_id) <= _MAX_INTEGER
        }
        examples = _Examples()
        if names:
            topics = await self.session.execute(
                select(TopicModel.name, TopicModel.id).where(TopicModel.name.in_(names))
            )
            for name, topic_id in topics.all():
                examples.topics.setdefault(name, []).append(topic_id)
        if entity_ids:
            found = await self.session.scalars(select(KBEntityModel.id).where(KBEntityModel.id.in_(entity_ids)))
            examples.kb_entities.update(found.all())
        if document_ids:
            documents = await self.session.execute(
                select(TextModel.document_id, TextModel.embedding).where(TextModel.document_id.in_(document_ids))
            )
            examples.documents.update({document_id: embedding for document_id, embedding in documents.all()})
        if sentence_ids:
            sentences = await self.session.execute(
                select(TextAnnotationModel.id, TextAnnotationModel.document_id, TextAnnotationModel.embedding).where(
                    TextAnnotationModel.id.in_(sentence_ids), TextAnnotationModel.type_ == "sentence"
                )
            )
            examples.sentences.update(
                (id_, (document_id, embedding)) for id_, document_id, embedding in sentences.all()
            )
        return examples

    async def _common_words(self, words: Collection[str]) -> set[str]:
        """Return those of ``words`` that occur in many of the sentences of any one language."""
        if not words:
            return set()
        is_searchable = and_(*is_searchable_sentence())
        # Documents without a language count as one more language.
        language_or_empty = func.coalesce(DocumentModel.metadata_json["language"].astext, "")
        documents = select(DocumentModel.id, language_or_empty.label("language")).subquery()
        languages = await self.session.execute(
            select(documents.c.language, func.count())
            .join(TextAnnotationModel, TextAnnotationModel.document_id == documents.c.id)
            .where(is_searchable)
            .group_by(documents.c.language)
            .having(func.count() >= _MIN_LANGUAGE_SENTENCES)
        )
        sentences = {language: count for language, count in languages.all()}
        if not sentences:
            return set()

        # The keyword index ignores case, so all spellings of a word share one lookup.
        spellings: defaultdict[str, set[str]] = defaultdict(set)
        for word in words:
            spellings[word.lower()].add(word)

        common: set[str] = set()
        started = time.monotonic()
        # One statement for each word: a single one for all words made Postgres run out of memory.
        for word in sorted(spellings):
            if time.monotonic() - started > _MAX_LOOKUP_SECONDS:
                logger.warning("A search was cancelled: its common word lookups took over %ss", _MAX_LOOKUP_SECONDS)
                raise search_took_too_long()
            # The lookup has no other condition, and its result is materialized, so that Postgres cannot choose another
            # index for it. Outside the keyword index, PGroonga matches by other rules.
            matches = (
                select(TextAnnotationModel.document_id, is_searchable.label("is_searchable"))
                .where(TextAnnotationModel.content.bool_op("&@~")(cast(quote_term(word), Text)))
                .cte()
                .prefix_with("MATERIALIZED")
            )
            counts = await self.session.execute(
                select(documents.c.language, func.count())
                .join(matches, matches.c.document_id == documents.c.id)
                .where(matches.c.is_searchable)
                .group_by(documents.c.language)
            )
            if any(
                language in sentences and count * _COMMON_WORD_RATIO > sentences[language]
                for language, count in counts.all()
            ):
                common |= spellings[word]
        return common

    async def _page(
        self, hits: Sequence[_Hits], required: Sequence[bool], offset: int, limit: int
    ) -> tuple[list[Row[Any]], int]:
        """Return the ``id``, ``title``, ``score`` and ``matched`` of a page of documents, and the number of all."""
        documents = fuse_documents([each.documents for each in hits], required).cte("matching_documents")
        total = select(func.count().label("total")).select_from(documents).subquery("total")
        page = (
            select(documents)
            .order_by(documents.c.score.desc(), documents.c.id)
            .offset(offset)
            .limit(limit)
            .subquery("page")
        )
        # One statement, so that all criteria are searched only once. The total is there even if the page is empty.
        result = await self.session.execute(
            select(total.c.total, page, DocumentModel.title)
            .select_from(total.outerjoin(page, true()).outerjoin(DocumentModel, DocumentModel.id == page.c.id))
            .order_by(page.c.score.desc(), page.c.id)
        )
        rows = list(result.all())
        return [row for row in rows if row.id is not None], rows[0].total

    async def _sentences(
        self, hits: Sequence[_Hits], documents: Sequence[Row[Any]]
    ) -> dict[str, list[DocumentSearchSentence]]:
        """Return the sentences to show for each of ``documents``, which are rows of ``_page``."""
        matched = {position for document in documents for position in _positions(document.matched)}
        document_ids = [document.id for document in documents]
        selects = []
        for position in sorted(matched):
            if (statement := hits[position].sentences) is not None:
                found = statement.subquery()
                selects.append(
                    select(
                        literal(1 << position).label("bit"),
                        found.c.id,
                        found.c.document_id,
                        found.c.score,
                        found.c.keyword_match,
                    ).where(found.c.document_id.in_(document_ids))
                )
        if not selects:
            return {}

        matches = union_all(*selects).subquery()
        in_document = (matches.c.bit, matches.c.document_id)
        best_first = matches.c.score.desc()
        ranked = select(
            matches,
            func.rank().over(partition_by=in_document, order_by=best_first).label("rank"),
            func.row_number().over(partition_by=in_document, order_by=(best_first, matches.c.id)).label("number"),
        ).subquery()
        # The best sentences of each criterion, with all criteria that they match.
        candidates = (
            select(
                ranked.c.id,
                ranked.c.document_id,
                func.min(ranked.c.rank).label("rank"),
                func.sum(ranked.c.bit).label("matched"),
                func.sum(case((ranked.c.keyword_match, ranked.c.bit), else_=0)).label("matched_by_keyword"),
            )
            .group_by(ranked.c.id, ranked.c.document_id)
            .having(func.min(ranked.c.number) <= _MAX_SHOWN_SENTENCES)
            .subquery()
        )
        highlights = [
            case(
                (candidates.c.matched_by_keyword.bitwise_and(1 << position) != 0, match_positions(terms)),
                else_=null(),
            ).label(f"highlights_{position}")
            for position in sorted(matched)
            if (terms := hits[position].highlight_terms)
        ]
        result = await self.session.execute(
            select(candidates, TextAnnotationModel.content, *highlights).join(
                TextAnnotationModel, TextAnnotationModel.id == candidates.c.id
            )
        )
        by_document: dict[str, list[Row[Any]]] = {}
        for row in result.all():
            by_document.setdefault(row.document_id, []).append(row)
        return {
            document_id: [
                DocumentSearchSentence(
                    id=row.id,
                    text=row.content,
                    criteria=_positions(row.matched),
                    ranges=keyword_ranges(
                        row.content,
                        tuple(
                            term
                            for position in _positions(row.matched_by_keyword)
                            for term in hits[position].highlight_terms
                        ),
                        [
                            span
                            for position in _positions(row.matched_by_keyword)
                            for span in getattr(row, f"highlights_{position}")
                        ],
                    ),
                )
                for row in _choose_sentences(rows)
            ]
            for document_id, rows in by_document.items()
        }


def _storable(values: Iterable[str]) -> set[str]:
    """Leave out values that Postgres cannot store, and therefore does not accept."""
    return {value for value in values if "\x00" not in value}


def _positions(bits: int) -> list[int]:
    return [position for position in range(int(bits).bit_length()) if int(bits) >> position & 1]


def _choose_sentences(candidates: Sequence[Row[Any]]) -> list[Row[Any]]:
    """Choose the sentences to show: each next one adds the most criteria that the ones before it do not match."""
    remaining = list(candidates)
    chosen: list[Row[Any]] = []
    shown: set[int] = set()
    while remaining and len(chosen) < _MAX_SHOWN_SENTENCES:
        best = min(remaining, key=lambda row: (-len(set(_positions(row.matched)) - shown), row.rank, row.id))
        remaining.remove(best)
        chosen.append(best)
        shown.update(_positions(best.matched))
    return chosen


def _hits(
    criterion: DocumentCriterion,
    examples: _Examples,
    common_words: Collection[str],
    embeddings: Mapping[str, list[float]],
    min_similarity: float,
) -> _Hits:
    """Select what ``criterion`` matches, which is nothing if its example does not exist."""
    if not examples.has(criterion):
        return _Hits(select(literal("").label("document_id"), literal(0.0).label("score")).where(false()))
    match criterion:
        case TextCriterion():
            query = parse_query(criterion.q, common_words)
            return _text_hits(query, criterion, embeddings.get(query.semantic_text), min_similarity)
        case TopicCriterion():
            return _topic_hits(examples.topics[criterion.name])
        case KBEntityCriterion():
            return _kb_entity_hits(criterion.kb_entity_id)
        case SimilarDocumentCriterion():
            return _Hits(
                nearest_statement(
                    [TextModel.document_id],
                    TextModel.embedding,
                    examples.documents[criterion.document_id],
                    TextModel.document_id != criterion.document_id,
                    limit=_MAX_NEAREST_DOCUMENTS,
                    min_similarity=min_similarity,
                )
            )
        case SimilarSentenceCriterion():
            document_id, embedding = examples.sentences[criterion.sentence_id]
            nearest = nearest_sentences(
                [TextAnnotationModel.id, TextAnnotationModel.document_id],
                embedding,
                TextAnnotationModel.document_id != document_id,
                limit=_MAX_NEAREST_SENTENCES,
                min_similarity=min_similarity,
            )
            return _by_best_sentence(_without_keyword_match(_in_closest_documents(nearest)))


def _text_hits(
    query: SearchQuery, criterion: TextCriterion, embedding: list[float] | None, min_similarity: float
) -> _Hits:
    # Materialized, so that no condition or grouping around it makes Postgres leave the keyword index.
    by_keyword = select(
        keyword_statement(query.pgroonga, TextAnnotationModel.document_id).cte().prefix_with("MATERIALIZED")
    )
    if criterion.mode == "keyword":
        hits = by_keyword.subquery()
        return _by_best_sentence(select(hits, true().label("keyword_match")), query.highlight_terms)

    if embedding is None:
        raise ValueError(f"A {criterion.mode} search needs an embedding")
    nearest = nearest_sentences(
        [TextAnnotationModel.id, TextAnnotationModel.document_id],
        embedding,
        excluded=query.excluded,
        limit=_MAX_NEAREST_SENTENCES,
        min_similarity=min_similarity,
    )
    by_meaning = _in_closest_documents(nearest)
    if criterion.mode == "hybrid":
        return _by_best_sentence(fuse(by_keyword, by_meaning), query.highlight_terms)
    return _by_best_sentence(_without_keyword_match(by_meaning))


def _topic_hits(topic_ids: Sequence[int]) -> _Hits:
    has_topic = SentenceTopicModel.topic_id.in_(topic_ids)
    return _Hits(
        documents=select(
            SentenceTopicModel.document_id, func.count(distinct(SentenceTopicModel.sentence_id)).label("score")
        )
        .where(has_topic)
        .group_by(SentenceTopicModel.document_id),
        sentences=_without_keyword_match(
            select(
                SentenceTopicModel.sentence_id.label("id"),
                SentenceTopicModel.document_id,
                func.max(SentenceTopicModel.similarity).label("score"),
            )
            .where(has_topic)
            .group_by(SentenceTopicModel.sentence_id, SentenceTopicModel.document_id)
        ),
    )


def _kb_entity_hits(kb_entity_id: int) -> _Hits:
    is_mention = KBEntityMentionModel.kb_entity_id == kb_entity_id
    return _Hits(
        documents=select(KBEntityMentionModel.document_id, func.count().label("score"))
        .where(is_mention)
        .group_by(KBEntityMentionModel.document_id),
        sentences=_without_keyword_match(
            select(
                TextAnnotationModel.sentence_id.label("id"),
                KBEntityMentionModel.document_id,
                cast(func.count(), Float).label("score"),
            )
            .join(TextAnnotationModel, TextAnnotationModel.id == KBEntityMentionModel.annotation_id)
            .where(is_mention)
            .group_by(TextAnnotationModel.sentence_id, KBEntityMentionModel.document_id)
        ),
    )


def _in_closest_documents(sentences: Select[*tuple[Any, ...]]) -> Select[*tuple[Any, ...]]:
    """Keep only the sentences of the documents whose best sentences are the closest."""
    hits = sentences.subquery()
    with_best = select(hits, func.max(hits.c.score).over(partition_by=hits.c.document_id).label("best")).subquery()
    position = func.dense_rank().over(order_by=(with_best.c.best.desc(), with_best.c.document_id))
    ranked = select(with_best, position.label("position")).subquery()
    return select(ranked.c.id, ranked.c.document_id, ranked.c.score).where(ranked.c.position <= _MAX_NEAREST_DOCUMENTS)


def _without_keyword_match(sentences: Select[*tuple[Any, ...]]) -> Select[*tuple[Any, ...]]:
    return select(sentences.subquery(), false().label("keyword_match"))


def _by_best_sentence(sentences: Select[*tuple[Any, ...]], highlight_terms: tuple[str, ...] = ()) -> _Hits:
    """Score each document by its best sentence."""
    hits = sentences.subquery()
    documents = select(hits.c.document_id, func.max(hits.c.score).label("score")).group_by(hits.c.document_id)
    return _Hits(documents, sentences, highlight_terms)
