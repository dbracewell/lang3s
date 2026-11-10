"""Core data models and schema definitions for the Lang3s framework.

Defines fundamental representations of documents, files, content kinds, and associated metadata
used throughout text ingestion, parsing, embedding, and downstream NLP pipelines.
"""

from enum import StrEnum
from typing import Any

from pydantic import BaseModel, Field


class FileKind(StrEnum):
    """Enumeration of content modalities represented by a `File` record."""

    Text = "text"
    Image = "image"
    Audio = "audio"


class File(BaseModel):
    """Core domain model representing an ingested document or file asset.

    Attributes:
        content: The primary text payload or serialized content of the file.
        path: Optional relative or absolute path indicating the file's source location.
        doc_id: Unique document identifier (e.g. absolute file path, URI, or database ID).
        kind: The modality of the content (defaults to `FileKind.Text`).
        metadata: Arbitrary dictionary storing document metadata (e.g., extracted URLs,
            page titles, author, timestamps, HTTP headers).
    """

    content: str = Field(description="Extracted or raw text content of the file")
    path: str | None = Field(default=None, description="Original source path or filename")
    doc_id: str | None = Field(default=None, description="Unique identifier for the document")
    kind: FileKind = Field(default=FileKind.Text, description="Modality of the file content")
    metadata: dict[str, Any] = Field(
        default_factory=dict,
        description="Structured key-value metadata attributes associated with the document",
    )
