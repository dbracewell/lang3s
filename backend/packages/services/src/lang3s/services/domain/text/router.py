import asyncio
from typing import Annotated

from fastapi import APIRouter, Depends, status
from sqlalchemy.exc import IntegrityError

from lang3s.core import config
from lang3s.core.logger import get_logger
from lang3s.core.schema import Job, JobCreateRequest, JobStatus, JobType, JobUpdateRequest
from lang3s.nlp.schema import Document
from lang3s.services.common.deps import DBSessionDep, RedisDep
from lang3s.services.common.event import EventType, publish_event
from lang3s.services.common.exceptions import (
    ConflictException,
    ErrorDetail,
    ForbiddenException,
    NotFoundException,
)
from lang3s.services.common.permissions import Permissions
from lang3s.services.common.schemas import PaginatedQuery
from lang3s.services.common.security import AuthenticatedUserDep
from lang3s.services.domain.analytics.cleanup import clear_analytics_data
from lang3s.services.domain.analytics.rebuild import ANALYTICS_LOCK_KEY, LOCK_TIMEOUT
from lang3s.services.domain.job.repository import JobRepository
from lang3s.services.domain.job.router import get_jobs_repository
from lang3s.services.domain.topic.reset import delete_reducer_file, request_topic_reset

from .reannotation import start_reannotation
from .repository import TextRepository
from .schemas import DocumentListResponse, DocumentsDeleteAllResponse, ReannotateRequest

logger = get_logger(__name__)


def get_text_repository(session: DBSessionDep):
    return TextRepository(session)


type TextRepositoryDep = Annotated[TextRepository, Depends(get_text_repository)]
type JobRepositoryDep = Annotated[JobRepository, Depends(get_jobs_repository)]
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
    "/{document_id}",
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


REANNOTATION_JOB_NAME = "Reannotation"
"""Name of the ``Reannotation`` job that tracks a reannotation."""

SINGLE_ACTIVE_REANNOTATION_INDEX = "uq_jobs_single_active_reannotation"
"""The partial unique index allowing one queued or running reannotation job (``JobModel.__table_args__``)."""

_REANNOTATION_CONFLICT = "A reannotation job is already queued or running"

documents_router = APIRouter(
    prefix="/documents",
    tags=["documents"],
    responses={
        401: {"model": ErrorDetail, "description": "Unauthorized"},
    },
)


@documents_router.post(
    "/reannotate",
    operation_id="documentsReannotate",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=Job,
    responses={
        403: {"model": ErrorDetail, "description": "Forbidden"},
        404: {"model": ErrorDetail, "description": "A requested document does not exist"},
        409: {"model": ErrorDetail, "description": "A reannotation job is already queued or running"},
        422: {"model": ErrorDetail, "description": "Validation Error"},
    },
)
async def reannotate(
    request: ReannotateRequest,
    jobs: JobRepositoryDep,
    texts: TextRepositoryDep,
    user: AuthenticatedUserDep,
    redis: RedisDep,
) -> Job:
    """Start reannotating the selected documents, or every stored document, from their stored title and text."""
    if not user.has_permission(Permissions.document.reannotate):
        raise ForbiddenException()
    if await jobs.get_active_count(JobType.Reannotation) > 0:
        raise ConflictException(_REANNOTATION_CONFLICT)
    document_ids = request.document_ids
    if document_ids is not None and await texts.missing_document_ids(document_ids):
        raise NotFoundException("One or more documents do not exist")

    # The database clock sets documents.created_at, so `all` covers exactly the documents stored by now.
    requested_at = await texts.database_now()
    total = len(document_ids) if document_ids is not None else await texts.count_documents(created_before=requested_at)
    create = JobCreateRequest(
        name=REANNOTATION_JOB_NAME,
        type_=JobType.Reannotation,
        metadata_json={
            "reason": request.reason,
            "note": request.note,
            "selection": "all" if document_ids is None else "document_ids",
            "requested_at": requested_at.isoformat(),
        },
    )
    try:
        job = await jobs.create(create, user.user_id)
    except IntegrityError as exc:
        if _is_single_active_reannotation_violation(exc):
            # Another request created a reannotation job between the active-count check and this insert.
            raise ConflictException(_REANNOTATION_CONFLICT) from None
        raise

    try:
        job = await jobs.update(JobUpdateRequest(id=job.id, total=total))
        try:
            await publish_event(
                event_type=EventType.JOB_UPDATE,
                user_id=job.user_id,
                payload=job.model_dump(mode="json"),
                client=redis,
            )
        except Exception:
            logger.warning("Could not publish the event for reannotation job %s", job.id, exc_info=True)
        start_reannotation(job, document_ids, requested_at)
    except Exception:
        await _mark_failed(jobs, job.id)
        raise
    return job


@documents_router.delete(
    "",
    operation_id="documentsDeleteAll",
    status_code=status.HTTP_200_OK,
    response_model=DocumentsDeleteAllResponse,
    responses={
        403: {"model": ErrorDetail, "description": "Forbidden"},
        409: {"model": ErrorDetail, "description": "A job is queued or running, or the analytics lock is held"},
    },
)
async def delete_all_documents(
    jobs: JobRepositoryDep,
    texts: TextRepositoryDep,
    user: AuthenticatedUserDep,
    redis: RedisDep,
) -> DocumentsDeleteAllResponse:
    """Delete every document with its texts, annotations, topics and analytics data, and reset the topic model."""
    if not user.has_permission(Permissions.document.delete_all):
        raise ForbiddenException()
    # Holding the analytics lock keeps rebuilds and job publishes from starting while rows and files are deleted.
    lock = redis.lock(ANALYTICS_LOCK_KEY, timeout=LOCK_TIMEOUT, blocking_timeout=0)
    if not await lock.acquire(blocking=False):
        raise ConflictException("Another analytics update or document delete is running")
    try:
        if await jobs.count_active() > 0:
            raise ConflictException("A job is queued or running")
        deleted = await texts.delete_all_documents()
        try:
            await asyncio.to_thread(clear_analytics_data, config.analytics_data_dir)
        except Exception:
            logger.exception("Deleted %s documents but could not clear the analytics data", deleted)
            raise
        try:
            await asyncio.to_thread(delete_reducer_file)
        except Exception:
            logger.exception("Deleted %s documents but could not delete the topic reducer file", deleted)
            raise
        try:
            await request_topic_reset(redis)
        except Exception:
            logger.exception("Deleted %s documents but could not ask the topic worker to reset", deleted)
    finally:
        try:
            await lock.release()
        except Exception:
            logger.exception("Failed to release the analytics lock after deleting all documents")
    return DocumentsDeleteAllResponse(deleted=deleted)


def _is_single_active_reannotation_violation(exc: IntegrityError) -> bool:
    """Whether ``exc`` comes from the partial unique index that allows one queued or running reannotation job."""
    diag = getattr(exc.orig, "diag", None)
    constraint_name = getattr(diag, "constraint_name", None)
    if constraint_name is not None:
        return constraint_name == SINGLE_ACTIVE_REANNOTATION_INDEX
    return SINGLE_ACTIVE_REANNOTATION_INDEX in str(exc.orig)


async def _mark_failed(jobs: JobRepository, job_id: int) -> None:
    """Best effort: mark a reannotation job Failed after the request failed past its creation.

    The failure may have left the request session needing a rollback, so it is rolled back first.
    """
    try:
        await jobs.rollback()
    except Exception:
        logger.exception("Could not roll back the session before marking reannotation job %s failed", job_id)
    try:
        await jobs.update(JobUpdateRequest(id=job_id, status=JobStatus.Failed))
    except Exception:
        logger.exception("Reannotation job %s could not be marked failed", job_id)
