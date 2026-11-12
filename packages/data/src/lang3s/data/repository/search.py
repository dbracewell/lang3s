from typing import Literal

import numpy as np
from sqlalchemy import Boolean, cast, distinct, func, not_, select
from sqlalchemy.ext.asyncio import AsyncSession

from lang3s.nlp.schema.search import AnnotationSearch, SearchResult

from ..models import TextAnnotationModel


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
            match = TextAnnotationModel.content.ilike(f"%{query}%")

        stmt = (
            select(TextAnnotationModel)
            .where(
                func.lower(TextAnnotationModel.type_) == annotation_type.lower().strip(),
                match,
            )
            .where()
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
            select(TextAnnotationModel)
            .where(
                TextAnnotationModel.type_ == annotation_type,
                distance_score <= (1 - min_similarity),
                not_(cast(TextAnnotationModel.metadata_json["is_stopword"], Boolean)),
            )
            .order_by(func.random() if randomize else distance_score.asc())
            .limit(limit)
        )
        result = await self.session.scalars(stmt)
        return [
            SearchResult(
                id=annotation.id,
                score=1 - distance_score.eval(annotation),
                content=annotation.content,
            )
            for annotation in result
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
        stmt = (
            select(distinct(TextAnnotationModel.document_id))
            .where(
                distance_score <= (1 - min_similarity),
                not_(cast(TextAnnotationModel.metadata_json["is_stopword"], Boolean)),
                TextAnnotationModel.type_ == annotation_type if annotation_type else True,
            )
            .order_by(distance_score.asc())
            .limit(limit)
        )
        return list(await self.session.scalars(stmt))
