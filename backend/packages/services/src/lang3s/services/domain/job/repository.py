import datetime
import math
from collections.abc import Sequence
from typing import Any

from sqlalchemy import Float, SQLColumnExpression, case, cast, delete, func, select
from sqlalchemy import update as sa_update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from lang3s.core import config
from lang3s.core.redis import RedisAsyncClient
from lang3s.core.schema import (
    Job,
    JobAnnotateRequest,
    JobCreateRequest,
    JobMessage,
    JobStatus,
    JobType,
    JobUpdateRequest,
)
from lang3s.services.common.exceptions import (
    BadDataException,
    NotFoundException,
    TooManyRequestsException,
)

from .models import AnnotationBatchModel, JobModel
from .schemas import JobListQuery, JobListResponse, JobOrderBy

_STATUS_SORT_RANK: dict[JobStatus, int] = {
    JobStatus.Running: 0,
    JobStatus.Waiting: 1,
    JobStatus.Failed: 2,
    JobStatus.Cancelled: 3,
    JobStatus.Completed: 4,
}
"""Rank of each status when sorting by ``status``: active jobs first, finished jobs last."""


def _sort_column(order_by: JobOrderBy) -> SQLColumnExpression[Any]:
    """Return the SQL expression that ``GET /job`` sorts by for ``order_by``."""
    match order_by:
        case "id":
            return JobModel.id
        case "name":
            return func.lower(JobModel.name)
        case "status":
            return case(*((JobModel.status == status, rank) for status, rank in _STATUS_SORT_RANK.items()))
        case "started_at":
            return JobModel.started_at
        case "elapsed":
            # Unfinished jobs have been running until now; finished jobs stop at completed_at.
            end = func.coalesce(
                JobModel.completed_at,
                case((JobModel.status.in_([JobStatus.Waiting, JobStatus.Running]), func.now())),
            )
            return end - JobModel.started_at
        case "progress":
            return case(
                (JobModel.total > 0, cast(JobModel.completed + JobModel.failed, Float) / JobModel.total),
                (JobModel.status == JobStatus.Completed, 1.0),
                else_=0.0,
            )


class JobRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get(self, job_id: int) -> Job:
        job = await self._session.get(JobModel, job_id)
        if job is None:
            raise NotFoundException()
        return Job.model_validate(job)

    async def rollback(self) -> None:
        """Roll back the session's current transaction, so it can be used again after a failed statement."""
        await self._session.rollback()

    async def get_running_count(self, job_type: JobType) -> int:
        stmt = select(func.count(JobModel.id)).where(
            JobModel.type_ == job_type,
            JobModel.status == JobStatus.Running,
        )
        return await self._session.scalar(stmt) or 0

    async def get_active_count(self, job_type: JobType) -> int:
        """Return the number of ``job_type`` jobs that are waiting or running."""
        stmt = select(func.count(JobModel.id)).where(
            JobModel.type_ == job_type,
            JobModel.status.in_([JobStatus.Waiting, JobStatus.Running]),
        )
        return await self._session.scalar(stmt) or 0

    async def count_active(self) -> int:
        """Return the number of jobs of any type that are waiting or running."""
        stmt = select(func.count(JobModel.id)).where(JobModel.status.in_([JobStatus.Waiting, JobStatus.Running]))
        return await self._session.scalar(stmt) or 0

    async def delete(self, job_id: int) -> Job:
        job = await self._session.get(JobModel, job_id)
        if job is None:
            raise NotFoundException()
        snapshot = Job.model_validate(job)
        await self._session.delete(job)
        await self._session.commit()
        return snapshot

    async def list_jobs(self, query: JobListQuery, *, user_id: str | None = None) -> JobListResponse:
        """Return one page of jobs sorted and filtered by ``query``, scoped to ``user_id`` when given."""
        conditions: list[SQLColumnExpression[bool]] = []
        if user_id is not None:
            conditions.append(JobModel.user_id == user_id)
        if query.name:
            conditions.append(JobModel.name.icontains(query.name, autoescape=True))
        if query.status is not None:
            conditions.append(JobModel.status == query.status)

        total = await self._session.scalar(select(func.count(JobModel.id)).where(*conditions)) or 0

        column = _sort_column(query.order_by)
        direction = column.asc() if query.order == "asc" else column.desc()
        # ``id`` is unique, so it needs no null handling or tiebreak.
        order_by = [direction] if query.order_by == "id" else [direction.nulls_last(), JobModel.id.desc()]
        stmt = select(JobModel).where(*conditions).order_by(*order_by).offset(query.offset).limit(query.limit)
        result = await self._session.scalars(stmt)

        total_pages = math.ceil(total / query.limit) if query.limit > 0 else 0
        cursor = query.cursor
        return JobListResponse(
            items=[Job.model_validate(job) for job in result.all()],
            total=total,
            total_pages=total_pages,
            next_cursor=cursor + 1 if cursor < total_pages else None,
            previous_cursor=min(cursor - 1, total_pages) if cursor > 1 and total_pages > 0 else None,
        )

    async def create(self, create_request: JobCreateRequest, user_id: str) -> Job:
        job = JobModel(
            name=create_request.name,
            type_=create_request.type_,
            total=0,
            completed=0,
            failed=0,
            user_id=user_id,
            metadata_json=dict(create_request.metadata_json),
            status=JobStatus.Waiting,
            started_at=None,
        )
        self._session.add(job)
        try:
            await self._session.commit()
        except IntegrityError:
            await self._session.rollback()
            raise
        await self._session.refresh(job)
        return Job.model_validate(job)

    async def update(self, job_update: JobUpdateRequest) -> Job:
        existing_job = await self._session.scalar(
            select(JobModel).where(JobModel.id == job_update.id).with_for_update()
        )
        if existing_job is None:
            raise NotFoundException()

        if (
            job_update.status is not None
            and existing_job.status.is_completed()
            and job_update.status != existing_job.status
        ):
            raise BadDataException("Cannot change status of a completed job")

        values: dict[str, Any] = {}
        if job_update.total > 0:
            values["total"] = JobModel.total + job_update.total
        if job_update.completed > 0:
            values["completed"] = JobModel.completed + job_update.completed
        if job_update.failed > 0:
            values["failed"] = JobModel.failed + job_update.failed
        if job_update.status is not None:
            now = datetime.datetime.now(tz=datetime.timezone.utc)
            values["status"] = job_update.status
            if (
                existing_job.status != JobStatus.Running
                and job_update.status == JobStatus.Running
                and existing_job.started_at is None
            ):
                values["started_at"] = now
            if job_update.status.is_completed() and existing_job.completed_at is None:
                values["completed_at"] = now
        if job_update.metadata_json is not None:
            values["metadata_json"] = {**(existing_job.metadata_json or {}), **job_update.metadata_json}

        if values:
            try:
                await self._session.execute(sa_update(JobModel).where(JobModel.id == job_update.id).values(**values))
                await self._session.commit()
            except IntegrityError:
                await self._session.rollback()
                raise TooManyRequestsException() from None
            await self._session.refresh(existing_job)

        return Job.model_validate(existing_job)

    async def saved_batch_ids(self, batch_id: str) -> list[str] | None:
        """Return the IDs of the documents that the batch saved, or ``None`` if it is not recorded as saved."""
        batch = await self._session.get(AnnotationBatchModel, batch_id)
        return None if batch is None else batch.saved_ids

    async def record_batch(
        self, job_id: int, batch_id: str, *, saved_ids: Sequence[str], completed: int, failed: int
    ) -> Job:
        """Record a batch as saved and add its counts to the job, and commit them with all else in the session.

        Raises:
            NotFoundException: If the job was deleted. Nothing is committed.
        """
        # The lock keeps the job from being deleted before the commit, which would break the batch's foreign key.
        job = await self._session.scalar(select(JobModel).where(JobModel.id == job_id).with_for_update())
        if job is None:
            raise NotFoundException()
        await self._session.execute(
            sa_update(JobModel)
            .where(JobModel.id == job_id)
            .values(completed=JobModel.completed + completed, failed=JobModel.failed + failed)
        )
        self._session.add(AnnotationBatchModel(batch_id=batch_id, job_id=job_id, saved_ids=list(saved_ids)))
        await self._session.commit()
        await self._session.refresh(job)
        return Job.model_validate(job)

    async def delete_batches(self, job_id: int) -> None:
        """Delete the records of the job's saved batches. Only a job that is not finished needs them."""
        await self._session.execute(delete(AnnotationBatchModel).where(AnnotationBatchModel.job_id == job_id))
        await self._session.commit()

    async def annotate(
        self,
        payload: JobAnnotateRequest,
        redis_client: RedisAsyncClient | None = None,
    ) -> Job:
        job = await self._session.scalar(select(JobModel).where(JobModel.id == payload.id).with_for_update())
        if job is None:
            raise NotFoundException()
        if job.type_ != JobType.Annotation:
            raise BadDataException("Job is not an annotation job")
        if job.status not in (JobStatus.Waiting, JobStatus.Running):
            raise BadDataException("Job is not accepting annotation files")

        running_id = await self._session.scalar(
            select(JobModel.id)
            .where(
                JobModel.type_ == JobType.Annotation,
                JobModel.status == JobStatus.Running,
                JobModel.id != payload.id,
            )
            .limit(1)
        )
        if running_id is not None:
            raise TooManyRequestsException()

        values: dict[str, Any] = {"status": JobStatus.Running}
        if len(payload.files) > 0:
            values["total"] = JobModel.total + len(payload.files)
        if job.status != JobStatus.Running and job.started_at is None:
            values["started_at"] = datetime.datetime.now(tz=datetime.timezone.utc)

        try:
            await self._session.execute(sa_update(JobModel).where(JobModel.id == payload.id).values(**values))
            await self._session.flush()
        except IntegrityError:
            await self._session.rollback()
            raise TooManyRequestsException() from None

        messages: list[JobMessage] = [
            JobMessage(job_id=payload.id, content=file.model_dump()) for file in payload.files
        ]
        if payload.complete:
            messages.append(JobMessage(job_id=payload.id, status=JobStatus.Completed))

        try:
            if redis_client is not None:
                await redis_client.enqueue_many(config.annotation_queue_name, messages)
            else:
                async with RedisAsyncClient() as client:
                    await client.enqueue_many(config.annotation_queue_name, messages)
        except Exception:
            await self._session.rollback()
            raise

        await self._session.commit()
        await self._session.refresh(job)
        return Job.model_validate(job)
