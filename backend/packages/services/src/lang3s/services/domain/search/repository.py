from typing import Any, Literal

import numpy as np
from sqlalchemy import Select, case, false, func, null, select, true
from sqlalchemy.ext.asyncio import AsyncSession

from lang3s.nlp.schema.search import AnnotationSearch, SearchResult
from lang3s.services.common.text_models import DocumentModel, TextAnnotationModel

from .common_words import find_common_words
from .query import SearchQuery, parse_query
from .schemas import SearchMatch, SearchMode, SentenceSearchItem
from .statements import (
    configure_search,
    fuse,
    keyword_ranges,
    keyword_statement,
    match_positions,
    nearest_sentences,
    timeout_as_unavailable,
)

_MAX_SEMANTIC_HITS = 200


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
        return keyword_statement(query.pgroonga)

    def semantic_statement(
        self, query: SearchQuery, embedding: list[float], min_similarity: float
    ) -> Select[*tuple[Any, ...]]:
        """Select the ``id`` and cosine similarity (``score``) of the sentences nearest to ``embedding``.

        If ``query`` excludes something, sequential scans must be off.
        """
        return nearest_sentences(
            [TextAnnotationModel.id],
            embedding,
            excluded=query.excluded,
            limit=_MAX_SEMANTIC_HITS,
            min_similarity=min_similarity,
        )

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

        Common words in ``query`` are looked up here, and ignored for matching by keyword.
        ``embedding`` is that of the query's ``semantic_text``. Only ``keyword`` mode works without it.

        Raises:
            ServiceUnavailableException: If a statement, or all lookups of common words together, exceed the time limit.
        """
        await configure_search(
            self.session,
            uses_keyword_index=mode != "semantic" or query.excluded is not None,
            nearest=None if mode == "keyword" else _MAX_SEMANTIC_HITS,
        )
        if mode != "semantic":
            with timeout_as_unavailable():
                common = await find_common_words(self.session, query.loose_words)
            query = parse_query(query.q, common)
        hits = self._hits_statement(query, mode, embedding, min_similarity).subquery("hits")
        with timeout_as_unavailable():
            total = await self.session.scalar(select(func.count()).select_from(hits)) or 0

        page = select(hits).order_by(hits.c.score.desc(), hits.c.id).offset(offset).limit(limit).subquery("page")
        statement = (
            select(
                page,
                TextAnnotationModel.content,
                TextAnnotationModel.document_id,
                DocumentModel.title,
                case((page.c.keyword_match, match_positions(query.highlight_terms)), else_=null()).label("positions"),
            )
            .join(TextAnnotationModel, TextAnnotationModel.id == page.c.id)
            .join(DocumentModel, DocumentModel.id == TextAnnotationModel.document_id)
            .order_by(page.c.score.desc(), page.c.id)
        )
        with timeout_as_unavailable():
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
                    ranges=keyword_ranges(row.content, query.highlight_terms, row.positions or [])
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
