import datetime
from typing import Any

from sqlalchemy import DateTime, Enum, ForeignKey, Index, Integer, String, and_, func, or_
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.mutable import MutableDict
from sqlalchemy.orm import Mapped, mapped_column

from lang3s.core.schema import JobStatus, JobType
from lang3s.services.common.base_model import Base


class JobModel(Base):
    __tablename__ = "jobs"
    id: Mapped[int] = mapped_column(
        Integer,
        autoincrement=True,
        primary_key=True,
    )
    name: Mapped[str] = mapped_column(
        "name",
        String,
        index=True,
        nullable=False,
    )
    status: Mapped[JobStatus] = mapped_column(
        "status",
        Enum(JobStatus, name="job_status_enum"),
        index=True,
        default=JobStatus.Waiting,
    )
    type_: Mapped[JobType] = mapped_column(
        "type",
        Enum(JobType, name="job_type_enum"),
        index=True,
    )
    user_id: Mapped[str] = mapped_column(
        String,
        nullable=False,
        index=True,
    )
    total: Mapped[int] = mapped_column(
        "total",
        Integer,
        default=0,
    )
    completed: Mapped[int] = mapped_column(
        "completed",
        Integer,
        default=0,
    )
    failed: Mapped[int] = mapped_column(
        "failed",
        Integer,
        default=0,
    )
    metadata_json: Mapped[dict[str, Any]] = mapped_column(
        "metadata",
        MutableDict.as_mutable(JSONB),
        nullable=False,
        server_default="{}",
    )
    started_at: Mapped[datetime.datetime | None] = mapped_column(
        "started_at",
        DateTime(timezone=True),
        nullable=True,
    )
    completed_at: Mapped[datetime.datetime | None] = mapped_column(
        "completed_at",
        DateTime(timezone=True),
        nullable=True,
    )
    created_at: Mapped[datetime.datetime] = mapped_column(
        "created_at",
        DateTime(timezone=True),
        server_default=func.now(),
    )
    updated_at: Mapped[datetime.datetime] = mapped_column(
        "updated_at",
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
    )

    __table_args__ = (
        Index(
            "uq_jobs_single_running_annotation",
            "type",
            unique=True,
            postgresql_where=and_(
                type_ == JobType.Annotation,
                status == JobStatus.Running,
            ),
        ),
        Index(
            "uq_jobs_single_active_reannotation",
            "type",
            unique=True,
            postgresql_where=and_(
                type_ == JobType.Reannotation,
                or_(status == JobStatus.Waiting, status == JobStatus.Running),
            ),
        ),
    )

    def __repr__(self) -> str:
        return f"<{self.__class__.__name__} id={self.id}>"


class AnnotationBatchModel(Base):
    """A batch of a running annotation job whose documents are saved and counted.

    The row is committed together with the job's counts, so a batch that is repeated after a restart is neither saved
    nor counted twice. The rows are deleted when the job is completed.
    """

    __tablename__ = "annotation_batches"
    batch_id: Mapped[str] = mapped_column(String, primary_key=True)
    job_id: Mapped[int] = mapped_column(ForeignKey("jobs.id", ondelete="CASCADE"), nullable=False)
    saved_ids: Mapped[list[str]] = mapped_column(JSONB, nullable=False)
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
