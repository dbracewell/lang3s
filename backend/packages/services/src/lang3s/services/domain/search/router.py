"""Search API router."""

import math
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query

from lang3s.core import config
from lang3s.services.common.deps import DBSessionDep
from lang3s.services.common.exceptions import ErrorDetail, UnprocessableEntityException
from lang3s.services.common.schemas import PaginatedQuery
from lang3s.services.common.security import AuthenticatedUserDep

from .documents import DocumentSearchRepository
from .embedding import embed_query
from .names import NameSearchRepository
from .query import SearchQuery, SearchQueryError, parse_query
from .repository import SearchRepository
from .schemas import (
    DocumentSearchRequest,
    DocumentSearchResponse,
    KBEntitySearchResponse,
    SentenceSearchQuery,
    SentenceSearchResponse,
    TextCriterion,
    TopicSearchResponse,
)


def get_search_repository(session: DBSessionDep) -> SearchRepository:
    return SearchRepository(session)


def get_document_search_repository(session: DBSessionDep) -> DocumentSearchRepository:
    return DocumentSearchRepository(session)


def get_name_search_repository(session: DBSessionDep) -> NameSearchRepository:
    return NameSearchRepository(session)


type SearchRepositoryDep = Annotated[SearchRepository, Depends(get_search_repository)]
type DocumentSearchRepositoryDep = Annotated[DocumentSearchRepository, Depends(get_document_search_repository)]
type NameSearchRepositoryDep = Annotated[NameSearchRepository, Depends(get_name_search_repository)]

search_router = APIRouter(
    prefix="/search",
    tags=["Search"],
    responses={401: {"model": ErrorDetail, "description": "Unauthorized"}},
)

_UNAVAILABLE_RESPONSE: dict[int | str, dict[str, Any]] = {
    503: {"model": ErrorDetail, "description": "Search by meaning is unavailable, or the search took too long"}
}


def _paging(query: PaginatedQuery, total: int) -> dict[str, Any]:
    """The paging fields of a response."""
    total_pages = math.ceil(total / query.limit)
    return {
        "total": total,
        "total_pages": total_pages,
        "next_cursor": query.cursor + 1 if query.cursor < total_pages else None,
        "previous_cursor": min(query.cursor - 1, total_pages) if query.cursor > 1 and total_pages > 0 else None,
    }


async def _parse(query: SentenceSearchQuery) -> tuple[SearchQuery, list[float] | None]:
    """The parsed ``q``, and its embedding if the mode needs one."""
    try:
        parsed = parse_query(query.q)
    except SearchQueryError as error:
        raise UnprocessableEntityException(str(error)) from error
    return parsed, None if query.mode == "keyword" else await embed_query(parsed.semantic_text)


@search_router.get(
    "/sentences",
    operation_id="searchSentences",
    response_model=SentenceSearchResponse,
    responses=_UNAVAILABLE_RESPONSE,
)
async def search_sentences(
    query: Annotated[SentenceSearchQuery, Query()],
    repository: SearchRepositoryDep,
    _: AuthenticatedUserDep,
) -> SentenceSearchResponse:
    """Search all sentences by keyword, by meaning, or both. ``q`` may use AND, OR, NOT, "phrases" and brackets."""
    parsed, embedding = await _parse(query)
    items, total = await repository.search_sentences(
        query=parsed,
        mode=query.mode,
        embedding=embedding,
        min_similarity=config.search_min_similarity,
        offset=query.offset,
        limit=query.limit,
    )
    return SentenceSearchResponse(items=items, **_paging(query, total))


@search_router.post(
    "/documents",
    operation_id="searchDocuments",
    response_model=DocumentSearchResponse,
    responses=_UNAVAILABLE_RESPONSE,
)
async def search_documents(
    request: DocumentSearchRequest,
    repository: DocumentSearchRepositoryDep,
    _: AuthenticatedUserDep,
) -> DocumentSearchResponse:
    """Search documents by text, topics, entities and examples. Responses name criteria by their position, from 0."""
    semantic_texts: list[str] = []
    for position, criterion in enumerate(request.criteria):
        if isinstance(criterion, TextCriterion):
            try:
                parsed = parse_query(criterion.q)
            except SearchQueryError as error:
                raise UnprocessableEntityException(f"criteria[{position}]: {error}") from error
            if criterion.mode != "keyword":
                semantic_texts.append(parsed.semantic_text)

    items, total, missing = await repository.search_documents(
        criteria=request.criteria,
        embeddings={text: await embed_query(text) for text in dict.fromkeys(semantic_texts)},
        min_similarity=config.search_min_similarity,
        offset=request.offset,
        limit=request.limit,
    )
    return DocumentSearchResponse(items=items, missing=missing, **_paging(request, total))


@search_router.get(
    "/kb-entities",
    operation_id="searchKBEntities",
    response_model=KBEntitySearchResponse,
    responses=_UNAVAILABLE_RESPONSE,
)
async def search_kb_entities(
    query: Annotated[SentenceSearchQuery, Query()],
    repository: NameSearchRepositoryDep,
    _: AuthenticatedUserDep,
) -> KBEntitySearchResponse:
    """Search KB entities by name or alias, by meaning, or both. Matches by name come first."""
    parsed, embedding = await _parse(query)
    items, total = await repository.search_kb_entities(
        query=parsed,
        mode=query.mode,
        embedding=embedding,
        min_similarity=config.search_min_similarity,
        offset=query.offset,
        limit=query.limit,
    )
    return KBEntitySearchResponse(items=items, **_paging(query, total))


@search_router.get(
    "/topics",
    operation_id="searchTopics",
    response_model=TopicSearchResponse,
    responses=_UNAVAILABLE_RESPONSE,
)
async def search_topics(
    query: Annotated[SentenceSearchQuery, Query()],
    repository: NameSearchRepositoryDep,
    _: AuthenticatedUserDep,
) -> TopicSearchResponse:
    """Search topic names by word, by meaning, or both. Matches by word come first. Each name is one result."""
    parsed, embedding = await _parse(query)
    items, total = await repository.search_topics(
        query=parsed,
        mode=query.mode,
        embedding=embedding,
        min_similarity=config.search_min_similarity,
        offset=query.offset,
        limit=query.limit,
    )
    return TopicSearchResponse(items=items, **_paging(query, total))
