"""Request and response models for listing jobs."""

from typing import Literal

from pydantic import ConfigDict, Field

from lang3s.core.schema import Job, JobStatus
from lang3s.services.common.schemas import PaginatedQuery, PaginatedResponse

type JobOrderBy = Literal["id", "name", "status", "started_at", "elapsed", "progress"]
"""Column that ``GET /job`` sorts by."""

type SortOrder = Literal["asc", "desc"]
"""Sort direction."""


class JobListQuery(PaginatedQuery):
    """Query parameters for ``GET /job``: one page of jobs, sorted and filtered."""

    model_config = ConfigDict(extra="forbid")

    order_by: JobOrderBy = "id"
    order: SortOrder = "desc"
    name: str | None = Field(default=None, max_length=200)
    status: JobStatus | None = None


class JobListResponse(PaginatedResponse[Job]):
    """One page of jobs with paging totals and cursors."""
