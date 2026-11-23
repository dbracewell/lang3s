"""Core data models and schema definitions for the Lang3s framework.

Defines fundamental representations of documents, files, content kinds, and associated metadata
used throughout text ingestion, parsing, embedding, and downstream NLP pipelines.
"""

from ._file import File, FileKind
from ._job import (
    Job,
    JobAnnotateRequest,
    JobCreateRequest,
    JobListResponse,
    JobMessage,
    JobStatus,
    JobType,
    JobUpdateRequest,
)

__all__ = [
    "File",
    "FileKind",
    "Job",
    "JobAnnotateRequest",
    "JobCreateRequest",
    "JobMessage",
    "JobUpdateRequest",
    "JobStatus",
    "JobType",
    "JobListResponse",
]
