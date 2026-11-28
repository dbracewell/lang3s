from typing import Any

from pydantic import BaseModel, Field

from lang3s.core.io.mime_type import is_text_mime_type

MAX_DOC_ID_LENGTH = 255
"""Maximum length of a document ID; matches the ``documents.id`` column."""


class File(BaseModel):
    """Core domain model representing an unparsed ingested document or file asset.

    Attributes:
        content: Raw text content for text-based MIME types, or Base64-encoded ASCII text for binary files.
        path: Optional relative or absolute path indicating the file's source location.
        doc_id: Unique document identifier (e.g. absolute file path, URI, or database ID).
        mime_type: MIME media type of the file content (defaults to `'text/plain'`).
        metadata: Arbitrary dictionary storing document metadata (e.g., extracted URLs,
            page titles, author, timestamps, HTTP headers).
    """

    content: str = Field(
        description="Raw text content for text-based MIME types, or Base64-encoded ASCII content for binary files"
    )
    path: str | None = Field(default=None, description="Original source path or filename")
    doc_id: str | None = Field(
        default=None, max_length=MAX_DOC_ID_LENGTH, description="Unique identifier for the document"
    )
    mime_type: str = Field(
        default="text/plain",
        description="MIME media type of the file content (e.g., 'text/plain', 'text/html', 'application/pdf')",
    )
    metadata: dict[str, Any] = Field(
        default_factory=dict,
        description="Structured key-value metadata attributes associated with the document",
    )

    @property
    def is_text(self) -> bool:
        """Return True when this file has a text-based MIME type."""
        return is_text_mime_type(self.mime_type)
