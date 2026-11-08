from enum import StrEnum
from typing import Any

from pydantic import BaseModel, Field


class FileKind(StrEnum):
    """Kinds of content represented by a file record."""
    Text = "text"
    Image = "image"
    Audio = "audio"


class File(BaseModel):
    """Content, identity, kind, and metadata for an input file."""
    content: str
    path: str | None = Field(default=None)
    doc_id: str | None = Field(default=None)
    kind: FileKind = Field(default=FileKind.Text)
    metadata: dict[str, Any] = Field(default_factory=dict)
