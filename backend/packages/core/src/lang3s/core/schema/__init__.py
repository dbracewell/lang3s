"""Core data models and schema definitions for the Lang3s framework.

Defines fundamental representations of documents, files, and job payloads
used throughout text ingestion, parsing, embedding, and downstream NLP pipelines.
"""

from ._file import MAX_DOC_ID_LENGTH, File
from ._job import (
    MAX_ANNOTATE_FILES_PER_REQUEST,
    MAX_ANNOTATE_TOTAL_CHARS,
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
    "MAX_ANNOTATE_FILES_PER_REQUEST",
    "MAX_ANNOTATE_TOTAL_CHARS",
    "MAX_DOC_ID_LENGTH",
    "File",
    "Job",
    "JobAnnotateRequest",
    "JobCreateRequest",
    "JobMessage",
    "JobUpdateRequest",
    "JobStatus",
    "JobType",
    "JobListResponse",
]
