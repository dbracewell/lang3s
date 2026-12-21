from typing import Annotated

from fastapi import APIRouter, Depends, Query, status

from lang3s.core.io.format import FileFormatInfo, file_format_catalog
from lang3s.core.schema import (
    Job,
    JobAnnotateRequest,
    JobCreateRequest,
    JobStatus,
    JobType,
    JobUpdateRequest,
)
from lang3s.services.common.deps import DBSessionDep, RedisDep
from lang3s.services.common.event import EventType, publish_event
from lang3s.services.common.exceptions import ErrorDetail, ForbiddenException
from lang3s.services.common.permissions import PermissionAction, Permissions
from lang3s.services.common.security import AuthedUser, AuthenticatedUserDep

from .repository import JobRepository
from .schemas import JobListQuery, JobListResponse

jobs_router = APIRouter(
    prefix="/job",
    tags=["Jobs"],
    responses={
        400: {"model": ErrorDetail, "description": "Bad Request"},
        401: {"model": ErrorDetail, "description": "Unauthorized"},
        403: {"model": ErrorDetail, "description": "Forbidden"},
        404: {"model": ErrorDetail, "description": "Not found"},
    },
)


def get_jobs_repository(session: DBSessionDep) -> JobRepository:
    return JobRepository(session)


type JobRepositoryDep = Annotated[JobRepository, Depends(get_jobs_repository)]


def _require_permission(user: AuthedUser, action: PermissionAction) -> None:
    if not user.has_permission(action):
        raise ForbiddenException()


def _require_job_access(user: AuthedUser, job: Job) -> None:
    if user.role != "admin" and job.user_id != user.user_id:
        raise ForbiddenException()


@jobs_router.get(
    "/id/{job_id}",
    response_model=Job,
    status_code=status.HTTP_200_OK,
    operation_id="jobsGetJob",
    responses={200: {"model": Job}},
)
async def get_job(
    job_id: int,
    repository: JobRepositoryDep,
    user: AuthenticatedUserDep,
) -> Job:
    _require_permission(user, Permissions.job.get)
    job = await repository.get(job_id)
    _require_job_access(user, job)
    return job


@jobs_router.get(
    "/running/{job_type}",
    response_model=int,
    operation_id="jobsGetRunningCount",
    responses={200: {"model": int}},
)
async def get_running_count(
    job_type: JobType,
    repository: JobRepositoryDep,
    user: AuthenticatedUserDep,
) -> int:
    _require_permission(user, Permissions.job.list)
    return await repository.get_running_count(job_type)


@jobs_router.delete(
    "/id/{job_id}",
    response_model=Job,
    status_code=status.HTTP_200_OK,
    operation_id="jobsDeleteJob",
    responses={200: {"model": Job}},
)
async def delete_job(
    job_id: int,
    repository: JobRepositoryDep,
    user: AuthenticatedUserDep,
    redis: RedisDep,
) -> Job:
    _require_permission(user, Permissions.job.delete)
    existing = await repository.get(job_id)
    _require_job_access(user, existing)
    job = await repository.delete(job_id)
    job.deleting = True
    await publish_event(
        event_type=EventType.JOB_UPDATE,
        user_id=job.user_id,
        payload=job.model_dump(mode="json"),
        client=redis,
    )
    return job


@jobs_router.get(
    "",
    response_model=JobListResponse,
    status_code=status.HTTP_200_OK,
    operation_id="jobsListJobs",
    responses={200: {"model": JobListResponse}},
)
async def list_jobs(
    query: Annotated[JobListQuery, Query()],
    repository: JobRepositoryDep,
    user: AuthenticatedUserDep,
) -> JobListResponse:
    _require_permission(user, Permissions.job.list)
    owner_id = None if user.role == "admin" else user.user_id
    return await repository.list_jobs(query, user_id=owner_id)


@jobs_router.post(
    "",
    response_model=Job,
    status_code=status.HTTP_201_CREATED,
    operation_id="jobsCreateJob",
    responses={
        201: {"model": Job},
        422: {"model": ErrorDetail},
    },
)
async def create_job(
    payload: JobCreateRequest,
    repository: JobRepositoryDep,
    user: AuthenticatedUserDep,
    redis: RedisDep,
) -> Job:
    _require_permission(user, Permissions.job.create)
    if payload.type_ == JobType.Reannotation:
        # Reannotation jobs only come from POST /documents/reannotate, which checks document:reannotate.
        raise ForbiddenException()
    new_job = await repository.create(payload, user.user_id)
    await publish_event(
        event_type=EventType.JOB_UPDATE,
        user_id=new_job.user_id,
        payload=new_job.model_dump(mode="json"),
        client=redis,
    )
    return new_job


@jobs_router.put(
    "",
    response_model=Job,
    operation_id="jobsUpdateJob",
    responses={
        200: {"model": Job},
        429: {"model": ErrorDetail},
    },
)
async def update_job(
    payload: JobUpdateRequest,
    repository: JobRepositoryDep,
    user: AuthenticatedUserDep,
    redis: RedisDep,
) -> Job:
    _require_permission(user, Permissions.job.create)
    job = await repository.get(payload.id)
    _require_job_access(user, job)
    if user.role != "admin" and job.type_ in (JobType.Annotation, JobType.Reannotation):
        if (
            payload.total > 0
            or payload.completed > 0
            or payload.failed > 0
            or (payload.status is not None and payload.status != JobStatus.Cancelled)
        ):
            raise ForbiddenException()
    updated_job = await repository.update(payload)
    await publish_event(
        event_type=EventType.JOB_UPDATE,
        user_id=updated_job.user_id,
        payload=updated_job.model_dump(mode="json"),
        client=redis,
    )
    return updated_job


@jobs_router.get(
    "/annotate/formats",
    response_model=list[FileFormatInfo],
    status_code=status.HTTP_200_OK,
    operation_id="jobsListFileFormats",
    responses={200: {"model": list[FileFormatInfo]}},
)
async def list_file_formats(user: AuthenticatedUserDep) -> list[FileFormatInfo]:
    _require_permission(user, Permissions.job.create)
    return file_format_catalog()


@jobs_router.post(
    "/annotate",
    response_model=Job,
    operation_id="jobsAnnotate",
    responses={
        200: {"model": Job},
        429: {"model": ErrorDetail},
    },
)
async def annotate(
    payload: JobAnnotateRequest,
    repository: JobRepositoryDep,
    user: AuthenticatedUserDep,
    redis: RedisDep,
) -> Job:
    _require_permission(user, Permissions.job.create)
    job = await repository.get(payload.id)
    _require_job_access(user, job)
    updated_job = await repository.annotate(payload, redis_client=redis)
    await publish_event(
        event_type=EventType.JOB_UPDATE,
        user_id=updated_job.user_id,
        payload=updated_job.model_dump(mode="json"),
        client=redis,
    )
    return updated_job
