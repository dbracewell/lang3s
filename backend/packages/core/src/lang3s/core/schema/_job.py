import datetime
import enum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from ._file import File

MAX_ANNOTATE_FILES_PER_REQUEST = 500
MAX_ANNOTATE_TOTAL_CHARS = 50_000_000


class JobStatus(enum.StrEnum):
    Waiting = enum.auto()
    Running = enum.auto()
    Completed = enum.auto()
    Cancelled = enum.auto()
    Failed = enum.auto()

    def is_completed(self):
        return self not in (JobStatus.Running, JobStatus.Waiting)


class JobType(enum.StrEnum):
    Annotation = enum.auto()
    Update = enum.auto()
    AnalyticsUpdate = enum.auto()
    Reannotation = enum.auto()
    KBRebuild = enum.auto()
    Other = enum.auto()


class Job(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    name: str
    status: JobStatus
    type_: JobType
    user_id: str
    total: int
    completed: int
    failed: int
    created_at: datetime.datetime
    started_at: datetime.datetime | None = None
    completed_at: datetime.datetime | None = None
    metadata_json: dict[str, Any] = Field(default_factory=dict)
    deleting: bool = False

    @field_validator("created_at", "started_at", "completed_at", mode="after")
    @classmethod
    def _to_utc(cls, value: datetime.datetime | None) -> datetime.datetime | None:
        """Normalise timestamps to UTC: naive values are read as UTC, aware values are converted."""
        if value is None:
            return None
        if value.tzinfo is None:
            return value.replace(tzinfo=datetime.timezone.utc)
        return value.astimezone(datetime.timezone.utc)

    @property
    def progress(self) -> float:
        if self.total:
            return (self.completed + self.failed) / self.total * 100
        return 0


class JobCreateRequest(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    type_: JobType
    metadata_json: dict[str, Any] = Field(default_factory=dict)


class JobUpdateRequest(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    status: JobStatus | None = None
    total: int = Field(default=0, ge=0)
    completed: int = Field(default=0, ge=0)
    failed: int = Field(default=0, ge=0)
    metadata_json: dict[str, Any] | None = None


class JobAnnotateRequest(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    files: list[File] = Field(default_factory=list, max_length=MAX_ANNOTATE_FILES_PER_REQUEST)
    complete: bool = False

    @model_validator(mode="after")
    def validate_batch(self) -> "JobAnnotateRequest":
        if not self.files and not self.complete:
            raise ValueError("Either files or complete=True must be provided")
        total_chars = sum(len(f.content) for f in self.files)
        if total_chars > MAX_ANNOTATE_TOTAL_CHARS:
            raise ValueError(f"Total file content exceeds maximum of {MAX_ANNOTATE_TOTAL_CHARS} characters")
        return self


class JobMessage(BaseModel):
    job_id: int
    content: dict[str, Any] = Field(default_factory=dict)
    status: JobStatus = Field(default=JobStatus.Running)
