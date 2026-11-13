import abc
from dataclasses import dataclass
from typing import Literal

import numpy as np


@dataclass
class SearchResult:
    id: str
    score: float
    content: str


class AnnotationSearch(abc.ABC):
    @abc.abstractmethod
    async def search(
        self,
        query: str,
        annotation_type: str,
        mode: Literal["exact", "iexact", "fuzzy"] = "exact",
    ) -> list[SearchResult]:
        """Search for annotations matching the given query.

        Args:
            query: The query string to search for.
            annotation_type: The type of annotation to search for.
            mode: The search mode to use. "exact" for exact matches, "fuzzy" for (ilike) fuzzy matches.

        Returns:
            A list of search results.
        """
        ...

    @abc.abstractmethod
    async def embedding_search(
        self,
        embedding: np.ndarray | list[float],
        annotation_type: str,
        limit: int = 50,
        min_similarity: float = 0.35,
        randomize: bool = False,
    ) -> list[SearchResult]:
        """Search for annotations matching the given embedding.

        Args:
            embedding: The embedding vector to search for.
            annotation_type: The type of annotation to search for.
            limit: The maximum number of results to return.
            min_similarity: The minimum similarity score for a match. Defaults to 0.35.
            randomize: Whether to randomize the results. Defaults to False.

        Returns:
            A list of search results.
        """
        ...

    @abc.abstractmethod
    async def embedding_document_search(
        self,
        embedding: np.ndarray | list[float],
        limit: int = 50,
        annotation_type: str | None = None,
        min_similarity: float = 0.35,
    ) -> list[str]:
        """Search for documents whose annotation matches the given embedding.

        Args:
            embedding: The embedding vector to search for.
            limit: The maximum number of results to return.
            annotation_type: The type of annotation to search for. If None, all types are searched.
            min_similarity: The minimum similarity score for a match. Defaults to 0.35.
            randomize: Whether to randomize the results. Defaults to False.

        Returns:
            A list of document IDs that match the given embedding.
        """
        ...
