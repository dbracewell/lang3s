from typing import Literal

import numpy as np
from lang3s.services.common.text_models import TextAnnotationModel
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from lang3s.nlp.schema.search import AnnotationSearch, SearchResult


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
