from typing import Annotated

from fastapi import APIRouter, Depends, Query

from lang3s.services.common.exceptions import ErrorDetail
from lang3s.services.common.security import AuthenticatedUserDep

from .repository import AnalyticsRepository, get_analytics_repository
from .schemas import AnnotationCountsQuery, AnnotationCountsResponse

type AnalyticsRepositoryDep = Annotated[AnalyticsRepository, Depends(get_analytics_repository)]

analytics_router = APIRouter(
    prefix="/analytics",
    tags=["Analytics"],
    responses={
        401: {"model": ErrorDetail, "description": "Unauthorized"},
        400: {"model": ErrorDetail, "description": "Bad Request"},
    },
)


@analytics_router.get(
    "/annotations/counts",
    operation_id="analyticsAnnotationCounts",
    response_model=AnnotationCountsResponse,
)
async def annotation_counts(
    query: Annotated[AnnotationCountsQuery, Query()],
    repository: AnalyticsRepositoryDep,
    _: AuthenticatedUserDep,
) -> AnnotationCountsResponse:
    # Documents are shared by all account holders, so any authenticated user may read the counts.
    return await repository.annotation_counts(query)
