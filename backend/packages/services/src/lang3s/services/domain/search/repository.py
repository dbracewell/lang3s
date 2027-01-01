import re
import unicodedata
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any, Literal

import numpy as np
from pgvector.sqlalchemy import HALFVEC
from sqlalchemy import (
    ColumnElement,
    Float,
    Integer,
    Select,
    String,
    Subquery,
    Text,
    case,
    cast,
    column,
    false,
    func,
    literal,
    null,
    select,
    true,
)
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from lang3s.core import config, get_logger
from lang3s.nlp.schema.search import AnnotationSearch, SearchResult
from lang3s.services.common.exceptions import ServiceUnavailableException
from lang3s.services.common.text_models import DocumentModel, TextAnnotationModel

from .query import SearchQuery
from .schemas import SearchMatch, SearchMode, SentenceSearchItem, TextRange

logger = get_logger(__name__)

_CONTENT_INDEX = "idx_text_annotations_content_fts"
_MAX_SEMANTIC_HITS = 200
_RRF_K = 60
_STATEMENT_TIMEOUT = "10s"
_QUERY_CANCELED = "57014"
# Starts of the Unicode names of letters in scripts that the keyword index splits into pairs or single characters.
_PAIRED_SCRIPTS = (
    "CJK",
    "IDEOGRAPHIC",
    "HIRAGANA",
    "KATAKANA",
    "HALFWIDTH KATAKANA",
    "HANGUL",
    "HALFWIDTH HANGUL",
    "KHMER",
    "MYANMAR",
)


def fuse(keyword: Select[*tuple[Any, ...]], semantic: Select[*tuple[Any, ...]]) -> Select[*tuple[Any, ...]]:
    """Merge two selects of (``id``, ``score``) with reciprocal rank fusion.

    Returns a select of each id once, with ``id``, ``score``, ``keyword_match`` and ``semantic_match``.
    """
    by_keyword, by_meaning = _ranked(keyword, "keyword"), _ranked(semantic, "semantic")
    return select(
        func.coalesce(by_keyword.c.id, by_meaning.c.id).label("id"),
        (func.coalesce(by_keyword.c.rrf, 0.0) + func.coalesce(by_meaning.c.rrf, 0.0)).label("score"),
        by_keyword.c.id.is_not(None).label("keyword_match"),
        by_meaning.c.id.is_not(None).label("semantic_match"),
    ).select_from(by_keyword.join(by_meaning, by_keyword.c.id == by_meaning.c.id, full=True))


def _ranked(hits: Select[*tuple[Any, ...]], name: str) -> Subquery:
    scored = hits.subquery()
    rank = func.row_number().over(order_by=(scored.c.score.desc(), scored.c.id))
    return select(scored.c.id, (1.0 / cast(_RRF_K + rank, Float)).label("rrf")).subquery(name)


def _is_searchable_sentence() -> tuple[ColumnElement[bool], ColumnElement[bool]]:
    # The type is part of the SQL, because Postgres cannot match a bound value to the condition of a partial index.
    return (
        TextAnnotationModel.type_ == literal("sentence", String, literal_execute=True),
        TextAnnotationModel.is_stopword.is_(False),
    )


@contextmanager
def _timeout_as_unavailable() -> Iterator[None]:
    """Turn the error of a statement that Postgres cancelled at the time limit into a 503."""
    try:
        yield
    except DBAPIError as error:
        if getattr(error.orig, "sqlstate", None) != _QUERY_CANCELED:
            raise
        # The error is neither logged nor chained, because it contains the search query.
        logger.warning("A sentence search was cancelled after %s", _STATEMENT_TIMEOUT)
        raise ServiceUnavailableException("The search took too long. Try a simpler query") from None


def _splits_word(text: str, index: int) -> bool:
    """Whether ``index`` is inside a run of letters or of digits, which the keyword index keeps whole.

    Scripts that it splits into pairs or single characters, like Japanese and Korean, have no such runs.
    """
    if not 0 < index < len(text):
        return False
    before, after = text[index - 1], text[index]
    return (before.isdigit() and after.isdigit()) or (_is_unpaired_letter(before) and _is_unpaired_letter(after))


def _is_unpaired_letter(char: str) -> bool:
    # Combining marks (M) belong to the letter before them.
    return unicodedata.category(char)[0] in "LM" and not unicodedata.name(char, "").startswith(_PAIRED_SCRIPTS)


def _keyword_ranges(text: str, terms: tuple[str, ...], positions: list[list[int]]) -> list[TextRange]:
    """Return the sorted ranges of ``terms`` in ``text``, with overlapping ones merged.

    ``positions`` are the [offset, length] pairs from PGroonga. It never finds a term that contains whitespace, so
    phrases are matched here as the keyword query matches them: in any case, with any or no whitespace between words.
    Both ways also find a term inside a longer word. The index does not, so those ranges are left out.
    """
    spans = [(start, start + length) for start, length in positions]
    for words in map(str.split, terms):
        if len(words) > 1:
            phrase = r"\s*".join(map(re.escape, words))
            spans += [match.span() for match in re.finditer(phrase, text, re.IGNORECASE)]

    ranges: list[TextRange] = []
    for start, end in sorted(spans):
        if _splits_word(text, start) or _splits_word(text, end):
            continue
        if ranges and start < ranges[-1].end:
            ranges[-1].end = max(ranges[-1].end, end)
        else:
            ranges.append(TextRange(start=start, end=end))
    return ranges


class SearchRepository(AnnotationSearch):
    def __init__(self, db_session: AsyncSession):
        self.session = db_session

    async def search(
        self,
        query: str,
        annotation_type: str,
        mode: Literal["exact", "iexact", "fuzzy"] = "exact",
    ) -> list[SearchResult]:
        match = TextAnnotationModel.content == query
        if mode == "iexact":
            match = func.lower(TextAnnotationModel.content) == query.lower()
        elif mode == "fuzzy":
            escaped = query.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            match = TextAnnotationModel.content.ilike(f"%{escaped}%", escape="\\")

        stmt = select(TextAnnotationModel).where(
            func.lower(TextAnnotationModel.type_) == annotation_type.lower().strip(),
            match,
        )
        result = await self.session.stream_scalars(stmt)

        search_results = []
        async for batch in result.partitions(100):
            for annotation in batch:
                search_results.append(
                    SearchResult(
                        id=annotation.id,
                        score=1.0,
                        content=annotation.content,
                    )
                )

        return search_results

    async def embedding_search(
        self,
        embedding: np.ndarray | list[float],
        annotation_type: str,
        limit: int = 50,
        min_similarity: float = 0.35,
        randomize: bool = False,
    ) -> list[SearchResult]:
        embedding_list = embedding if isinstance(embedding, list) else embedding.tolist()
        distance_score = TextAnnotationModel.embedding.cosine_distance(embedding_list)
        stmt = (
            select(TextAnnotationModel, distance_score.label("distance"))
            .where(
                func.lower(TextAnnotationModel.type_) == annotation_type.lower().strip(),
                distance_score <= (1 - min_similarity),
                TextAnnotationModel.is_stopword.is_(False),
            )
            .order_by(func.random() if randomize else distance_score.asc())
            .limit(limit)
        )
        result = await self.session.execute(stmt)
        return [
            SearchResult(
                id=annotation.id,
                score=float(1.0 - distance),
                content=annotation.content,
            )
            for annotation, distance in result.all()
        ]

    async def embedding_document_search(
        self,
        embedding: np.ndarray | list[float],
        limit: int = 50,
        annotation_type: str | None = None,
        min_similarity: float = 0.35,
    ) -> list[str]:
        embedding_list = embedding if isinstance(embedding, list) else embedding.tolist()
        distance_score = TextAnnotationModel.embedding.cosine_distance(embedding_list)
        min_distance = func.min(distance_score)
        stmt = select(TextAnnotationModel.document_id).where(
            distance_score <= (1 - min_similarity),
            TextAnnotationModel.is_stopword.is_(False),
        )
        if annotation_type:
            stmt = stmt.where(func.lower(TextAnnotationModel.type_) == annotation_type.lower().strip())
        stmt = stmt.group_by(TextAnnotationModel.document_id).order_by(min_distance.asc()).limit(limit)
        return list(await self.session.scalars(stmt))

    def keyword_statement(self, query: SearchQuery) -> Select[*tuple[Any, ...]]:
        """Select the ``id`` and TF-IDF ``score`` of every sentence that matches ``query``.

        PGroonga can apply this condition only in an index scan, so sequential scans must be off.
        """
        condition = func.pgroonga_condition(
            cast(query.pgroonga, Text),
            column("scorers").op("=>")(cast(["scorer_tf_idf($index)"], ARRAY(Text))),
            column("index_name").op("=>")(cast(_CONTENT_INDEX, Text)),
        )
        return select(
            TextAnnotationModel.id,
            func.pgroonga_score(column("tableoid"), column("ctid"), type_=Float).label("score"),
        ).where(*_is_searchable_sentence(), TextAnnotationModel.content.bool_op("&@~")(condition))

    def semantic_statement(
        self, query: SearchQuery, embedding: list[float], min_similarity: float
    ) -> Select[*tuple[Any, ...]]:
        """Select the ``id`` and cosine similarity (``score``) of the sentences nearest to ``embedding``.

        If ``query`` excludes something, sequential scans must be off.
        """
        vector = cast(embedding, HALFVEC(config.semantic_embedding_dimension))
        distance = TextAnnotationModel.embedding.cosine_distance(vector).label("distance")
        nearest = select(TextAnnotationModel.id, distance).where(*_is_searchable_sentence())
        if query.excluded is not None:
            # Outside a scan of the keyword index, PGroonga matches by other rules: "art" would exclude "party". The
            # lookup has no other condition, so that Postgres cannot choose another index for it. It is materialized,
            # because Postgres would otherwise repeat it for every partition.
            annotation = aliased(TextAnnotationModel)
            excluded = (
                select(annotation.id)
                .where(annotation.content.bool_op("&@~")(cast(query.excluded, Text)))
                .cte("excluded")
                .prefix_with("MATERIALIZED")
            )
            nearest = nearest.where(TextAnnotationModel.id.not_in(select(excluded.c.id)))
        # The index gives the nearest sentences only for this exact order and limit, so the minimum is applied outside.
        hits = nearest.order_by(distance).limit(_MAX_SEMANTIC_HITS).subquery("nearest")
        # Compares the distance and not the similarity: Postgres sorts NaN above every number.
        return select(hits.c.id, (1.0 - hits.c.distance).label("score")).where(hits.c.distance <= 1.0 - min_similarity)

    async def search_sentences(
        self,
        query: SearchQuery,
        mode: SearchMode,
        embedding: list[float] | None,
        min_similarity: float,
        offset: int,
        limit: int,
    ) -> tuple[list[SentenceSearchItem], int]:
        """Return a page of the sentences that match ``query``, best first, and the number of all matches.

        ``embedding`` is that of the query's ``semantic_text``. Only ``keyword`` mode works without it.

        Raises:
            ServiceUnavailableException: If a statement exceeds the time limit.
        """
        settings = {"statement_timeout": _STATEMENT_TIMEOUT}
        if mode != "semantic" or query.excluded is not None:
            settings["enable_seqscan"] = "off"
        if mode != "keyword":
            settings |= {"hnsw.ef_search": str(_MAX_SEMANTIC_HITS), "hnsw.iterative_scan": "strict_order"}
        # True limits the settings to this transaction.
        await self.session.execute(select(*(func.set_config(name, value, True) for name, value in settings.items())))

        hits = self._hits_statement(query, mode, embedding, min_similarity).subquery("hits")
        with _timeout_as_unavailable():
            total = await self.session.scalar(select(func.count()).select_from(hits)) or 0

        page = select(hits).order_by(hits.c.score.desc(), hits.c.id).offset(offset).limit(limit).subquery("page")
        positions = func.pgroonga_match_positions_character(
            TextAnnotationModel.content,
            cast(list(query.highlight_terms), ARRAY(Text)),
            type_=ARRAY(Integer, dimensions=2),
        )
        statement = (
            select(
                page,
                TextAnnotationModel.content,
                TextAnnotationModel.document_id,
                DocumentModel.title,
                case((page.c.keyword_match, positions), else_=null()).label("positions"),
            )
            .join(TextAnnotationModel, TextAnnotationModel.id == page.c.id)
            .join(DocumentModel, DocumentModel.id == TextAnnotationModel.document_id)
            .order_by(page.c.score.desc(), page.c.id)
        )
        with _timeout_as_unavailable():
            result = await self.session.execute(statement)
        items = []
        for row in result.all():
            matched_by: list[SearchMatch] = []
            if row.keyword_match:
                matched_by.append("keyword")
            if row.semantic_match:
                matched_by.append("semantic")
            items.append(
                SentenceSearchItem(
                    id=row.id,
                    document_id=row.document_id,
                    document_title=row.title,
                    text=row.content,
                    score=row.score,
                    matched_by=matched_by,
                    ranges=_keyword_ranges(row.content, query.highlight_terms, row.positions or [])
                    if row.keyword_match
                    else [],
                )
            )
        return items, total

    def _hits_statement(
        self, query: SearchQuery, mode: SearchMode, embedding: list[float] | None, min_similarity: float
    ) -> Select[*tuple[Any, ...]]:
        """Select all matches in ``mode``, with the columns of ``fuse``."""
        if mode == "keyword":
            hits = self.keyword_statement(query).subquery()
            return select(hits, true().label("keyword_match"), false().label("semantic_match"))
        if embedding is None:
            raise ValueError(f"A {mode} search needs an embedding")
        semantic = self.semantic_statement(query, embedding, min_similarity)
        if mode == "hybrid":
            return fuse(self.keyword_statement(query), semantic)
        hits = semantic.subquery()
        return select(hits, false().label("keyword_match"), true().label("semantic_match"))
