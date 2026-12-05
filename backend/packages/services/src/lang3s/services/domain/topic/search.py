from collections.abc import Callable
from contextlib import AbstractAsyncContextManager
from typing import Literal

import numpy as np
from sqlalchemy.ext.asyncio import AsyncSession

from lang3s.nlp.schema.search import AnnotationSearch, SearchResult
from lang3s.services.common.db import async_db_session
from lang3s.services.domain.search.repository import SearchRepository

SessionFactory = Callable[[], AbstractAsyncContextManager[AsyncSession]]


class SessionPerCallSearch(AnnotationSearch):
    """An AnnotationSearch that runs every call on its own short-lived session.

    Topic naming runs several searches concurrently, and one AsyncSession cannot run concurrent operations.
    """

    def __init__(self, session_factory: SessionFactory | None = None):
        self._session_factory = session_factory

    def _session(self) -> AbstractAsyncContextManager[AsyncSession]:
        # Look up async_db_session at call time so the module-level factory can be swapped.
        factory = async_db_session if self._session_factory is None else self._session_factory
        return factory()

    async def search(
        self,
        query: str,
        annotation_type: str,
        mode: Literal["exact", "iexact", "fuzzy"] = "exact",
    ) -> list[SearchResult]:
        async with self._session() as session:
            return await SearchRepository(session).search(query=query, annotation_type=annotation_type, mode=mode)

    async def embedding_search(
        self,
        embedding: np.ndarray | list[float],
        annotation_type: str,
        limit: int = 50,
        min_similarity: float = 0.35,
        randomize: bool = False,
    ) -> list[SearchResult]:
        async with self._session() as session:
            return await SearchRepository(session).embedding_search(
                embedding=embedding,
                annotation_type=annotation_type,
                limit=limit,
                min_similarity=min_similarity,
                randomize=randomize,
            )

    async def embedding_document_search(
        self,
        embedding: np.ndarray | list[float],
        limit: int = 50,
        annotation_type: str | None = None,
        min_similarity: float = 0.35,
    ) -> list[str]:
        async with self._session() as session:
            return await SearchRepository(session).embedding_document_search(
                embedding=embedding,
                limit=limit,
                annotation_type=annotation_type,
                min_similarity=min_similarity,
            )
