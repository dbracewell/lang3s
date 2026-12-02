import datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy import update as sa_update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from lang3s.core import config
from lang3s.core.redis import RedisAsyncClient
from lang3s.core.schema import (
    Job,
    JobAnnotateRequest,
    JobCreateRequest,
    JobListResponse,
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

from .models import JobModel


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

    async def delete(self, job_id: int) -> Job:
        job = await self._session.get(JobModel, job_id)
        if job is None:
            raise NotFoundException()
        snapshot = Job.model_validate(job)
        await self._session.delete(job)
        await self._session.commit()
        return snapshot

    async def list_jobs(
        self,
        *,
        limit: int = 50,
        offset: int = 0,
        user_id: str | None = None,
    ) -> JobListResponse:
        stmt = select(JobModel).order_by(JobModel.created_at.desc(), JobModel.id.desc()).offset(offset).limit(limit)
        if user_id is not None:
            stmt = stmt.where(JobModel.user_id == user_id)
        result = await self._session.scalars(stmt)
        return JobListResponse.model_validate([Job.model_validate(job) for job in result.all()])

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
