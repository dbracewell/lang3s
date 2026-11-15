from typing import Annotated

from fastapi import APIRouter, Depends
from lang3s.services.common.deps import DBSessionDep
from lang3s.services.common.exceptions import ErrorDetail
from lang3s.services.common.schemas import PaginatedQuery
from lang3s.services.common.security import AuthenticatedUserDep

from lang3s.core.logger import get_logger
from lang3s.nlp.schema import Document

from .repository import TextRepository
from .schemas import DocumentListResponse

logger = get_logger(__name__)


def get_text_repository(session: DBSessionDep):
    return TextRepository(session)


type TextRepositoryDep = Annotated[TextRepository, Depends(get_text_repository)]
type PaginatedQueryDep = Annotated[PaginatedQuery, Depends(PaginatedQuery)]

document_router = APIRouter(
    prefix="/doc",
    tags=["documents"],
    responses={
        401: {"model": ErrorDetail},
        400: {"model": ErrorDetail},
        404: {"model": ErrorDetail},
    },
)


@document_router.get(
    "",
    operation_id="documentsGetAll",
    response_model=DocumentListResponse,
    responses={
        200: {"model": DocumentListResponse},
    },
)
async def list_documents(
    query: PaginatedQueryDep,
    repository: TextRepositoryDep,
    _: AuthenticatedUserDep,
) -> DocumentListResponse:
    return await repository.list_documents(query)


@document_router.get(
    "/doc/{document_id}",
    operation_id="documentsGetOne",
    responses={
        200: {"model": Document},
    },
)
async def get_document(
    document_id: str,
    repository: TextRepositoryDep,
    _: AuthenticatedUserDep,
) -> Document:
    return await repository.get_document(document_id)
