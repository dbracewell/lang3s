"""Knowledge Base API router."""

from typing import Annotated

from fastapi import APIRouter, Depends, Query, status

from lang3s.core import get_logger
from lang3s.core.schema import Job, JobCreateRequest, JobType
from lang3s.services.common.deps import DBSessionDep, RedisDep
from lang3s.services.common.event import EventType, publish_event
from lang3s.services.common.exceptions import ConflictException, ErrorDetail, ForbiddenException
from lang3s.services.common.permissions import Permissions
from lang3s.services.common.schemas import PaginatedQuery
from lang3s.services.common.security import AuthenticatedUserDep
from lang3s.services.domain.job.repository import JobRepository
from lang3s.services.domain.job.router import get_jobs_repository

from .rebuild import KB_LOCK_KEY, KB_LOCK_TIMEOUT, KB_REBUILD_JOB_NAME, start_kb_rebuild
from .repository import KBRepository
from .schemas import (
    KBEntityEventListResponse,
    KBEntityListQuery,
    KBEntityListResponse,
    KBEntityProfile,
)

logger = get_logger(__name__)


def get_kb_repository(session: DBSessionDep) -> KBRepository:
    return KBRepository(session)


type KBRepositoryDep = Annotated[KBRepository, Depends(get_kb_repository)]
type JobRepositoryDep = Annotated[JobRepository, Depends(get_jobs_repository)]

kb_router = APIRouter(
    prefix="/kb",
    tags=["Knowledge Base"],
    responses={
        401: {"model": ErrorDetail, "description": "Unauthorized"},
        400: {"model": ErrorDetail, "description": "Bad Request"},
    },
)


@kb_router.get(
    "/entities",
    operation_id="kbListEntities",
    response_model=KBEntityListResponse,
)
async def list_kb_entities(
    query: Annotated[KBEntityListQuery, Query()],
    repository: KBRepositoryDep,
    _: AuthenticatedUserDep,
) -> KBEntityListResponse:
    """Return a paginated, filtered, sorted list of Knowledge Base entities."""
    return await repository.list_entities(query)


@kb_router.get(
    "/entities/{kb_id}",
    operation_id="kbGetEntity",
    response_model=KBEntityProfile,
    responses={404: {"model": ErrorDetail, "description": "KB entity not found"}},
)
async def get_kb_entity(
    kb_id: int,
    repository: KBRepositoryDep,
    _: AuthenticatedUserDep,
) -> KBEntityProfile:
    """Return the detailed profile of a Knowledge Base entity."""
    return await repository.get_entity_profile(kb_id)


@kb_router.get(
    "/entities/{kb_id}/events",
    operation_id="kbGetEntityEvents",
    response_model=KBEntityEventListResponse,
    responses={404: {"model": ErrorDetail, "description": "KB entity not found"}},
)
async def get_kb_entity_events(
    kb_id: int,
    query: Annotated[PaginatedQuery, Query()],
    repository: KBRepositoryDep,
    _: AuthenticatedUserDep,
) -> KBEntityEventListResponse:
    """Return a paginated list of events in which the Knowledge Base entity participates."""
    return await repository.get_entity_events(kb_id, query)


@kb_router.post(
    "/rebuild",
    operation_id="kbRebuild",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=Job,
    responses={
        403: {"model": ErrorDetail, "description": "Forbidden"},
        409: {"model": ErrorDetail, "description": "A KB rebuild or incremental resolution holds the KB lock"},
    },
)
async def rebuild_kb(
    repository: JobRepositoryDep,
    user: AuthenticatedUserDep,
    redis: RedisDep,
) -> Job:
    """Start rebuilding the Knowledge Base from Postgres as a ``kbrebuild`` job in the background."""
    if not user.has_permission(Permissions.kb.rebuild):
        raise ForbiddenException()
    # The lock is built on the request-scoped RedisDep client and the background task keeps using it after the
    # request ends. This works because RedisAsyncClient uses the shared connection pool, which closing the client
    # does not disconnect.
    lock = redis.lock(KB_LOCK_KEY, timeout=KB_LOCK_TIMEOUT, blocking_timeout=0)
    if not await lock.acquire(blocking=False):
        raise ConflictException("A KB rebuild is already running")
    try:
        request = JobCreateRequest(name=KB_REBUILD_JOB_NAME, type_=JobType.KBRebuild)
        job = await repository.create(request, user.user_id)
        try:
            await publish_event(
                event_type=EventType.JOB_UPDATE,
                user_id=job.user_id,
                payload=job.model_dump(mode="json"),
                client=redis,
            )
        except Exception:
            logger.warning("Could not publish the event for KB rebuild job %s", job.id, exc_info=True)
        start_kb_rebuild(job, lock)
    except BaseException:
        await lock.release()
        raise
    return job
