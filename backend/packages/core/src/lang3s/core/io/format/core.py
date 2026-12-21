"""Base reader interfaces, parameters, and structured document mapping.

Defines `FileParameters` for configuring field mappings and encoding when reading
structured or unstructured files, and abstract base classes `FileReader` and
`StructuredFileReader` for producing unparsed `File` domain models with `mime_type`.
"""

from __future__ import annotations

import abc
import base64
import json
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from lang3s.core.schema import File

from ..mime_type import is_text_mime_type


class FileParameters(BaseModel):
    """Configuration parameters for extracting fields and metadata from document files.

    Specifies which keys in tabular/structured files (like CSV or JSON) map to standard
    `File` properties such as body content, title, document ID, and metadata.
    """

    encoding: str = Field(
        default="utf-8",
        description="Text character encoding (e.g., 'utf-8', 'latin1')",
    )
    content: str = Field(
        default="content",
        description="Key or column name containing the primary document text",
    )
    title: str | None = Field(
        default=None,
        description="Optional key or column name containing the document title",
    )
    doc_id: str | None = Field(
        default=None,
        description="Optional key or column name containing the unique document identifier",
    )
    mime_type: str = Field(
        default="text/plain",
        description="Default MIME type or dictionary key providing the MIME type",
    )
    metadata: list[str] = Field(
        default_factory=list,
        description="List of keys or columns whose contents should be merged into File.metadata",
    )

    @staticmethod
    def from_file(file: Path | str) -> FileParameters:
        """Load and validate reader parameters from a UTF-8 encoded JSON configuration file.

        Args:
            file: Path or string filename pointing to the JSON parameter file.

        Returns:
            Validated `FileParameters` instance.
        """
        if isinstance(file, str):
            file = Path(file)
        with file.open("r", encoding="utf-8") as f:
            return FileParameters.model_validate(json.load(f))

    @staticmethod
    def from_dict(parameters: dict[str, Any]) -> FileParameters:
        """Instantiate and validate reader parameters from a dictionary.

        Args:
            parameters: Key-value dictionary containing parameter configuration.

        Returns:
            Validated `FileParameters` instance.
        """
        return FileParameters.model_validate(parameters)


class FileReader(abc.ABC):
    """Abstract base class for reading files from disk and generating `File` objects.

    Subclasses implement format-specific reading (CSV, JSON, Plain text, etc.).
    Supports reading individual files directly or recursively walking directories.
    """

    def __init__(self, extensions: list[str]) -> None:
        """Initialize the reader with recognized file extensions.

        Args:
            extensions: List of lowercase file extensions (e.g. `['.csv', '.tsv']`).
        """
        self.extensions = [ext.lower() for ext in extensions]

    @abc.abstractmethod
    def _read_file(
        self,
        file_path: Path,
        parameters: FileParameters,
    ) -> Iterable[File]:
        """Read a single file path and yield or return `File` domain objects.

        Args:
            file_path: Absolute or relative Path pointing to the target file.
            parameters: Extraction and encoding configuration settings.

        Returns:
            Iterable of unparsed `File` objects.
        """
        ...

    def __call__(
        self,
        file_path: Path,
        parameters: FileParameters | None = None,
    ) -> Iterable[File]:
        """Read files from the given path and yield `File` objects.

        If `file_path` is a directory, searches all child files matching `self.extensions`.
        If `file_path` is a file, reads it directly.

        Args:
            file_path: Path to a file or directory of files to read.
            parameters: Optional parameter configuration. Defaults to `FileParameters()`.

        Yields:
            `File` objects extracted from matching files.
        """
        if parameters is None:
            parameters = FileParameters()
        if file_path.is_dir():
            matching_files = (p for p in file_path.glob("*") if p.suffix.lower() in self.extensions)
            for child in matching_files:
                if child.is_file():
                    yield from self._read_file(child, parameters)
        else:
            yield from self._read_file(file_path, parameters)


class StructuredFileReader(FileReader):
    """Abstract base class for structured record readers (e.g. JSON, JSON Lines, CSV).

    Provides the common `_create_file` helper to extract raw content, resolve MIME types,
    and aggregate metadata from record dictionaries without parsing markup.
    """

    def _create_file(
        self,
        *,
        doc: dict[str, Any],
        parameters: FileParameters,
        path: str,
        doc_id: str,
    ) -> File:
        """Construct an unparsed `File` instance from a structured dictionary record.

        Extracts content using `parameters.content`, determines MIME type, Base64-encodes
        binary byte payloads if needed, extracts title and metadata keys, and builds a `File`.

        Args:
            doc: Dictionary representing a single record or row.
            parameters: Reader configuration specifying key names and encodings.
            path: Relative or display path descriptor for the document.
            doc_id: Path-based identifier for the document, used unless `parameters.doc_id` names a key
                whose value is present and non-empty.

        Returns:
            A populated unparsed `File` instance.
        """
        # Retrieve MIME type from document field or fallback to parameter default
        mime_type = str(doc.get(parameters.mime_type) or parameters.mime_type)

        raw_content = doc.get(parameters.content, "")
        if raw_content is None:
            content = ""
        elif isinstance(raw_content, bytes):
            if is_text_mime_type(mime_type):
                content = raw_content.decode(parameters.encoding)
            else:
                content = base64.b64encode(raw_content).decode("ascii")
        elif isinstance(raw_content, str):
            content = raw_content
        else:
            content = str(raw_content)

        metadata: dict[str, Any] = {}
        if parameters.title:
            metadata["title"] = doc.get(parameters.title, path)
        for key in parameters.metadata or []:
            doc_metadata = doc.get(key, {})
            if isinstance(doc_metadata, dict):
                metadata.update(doc_metadata)

        if parameters.doc_id:
            column_doc_id = doc.get(parameters.doc_id)
            if column_doc_id is not None and str(column_doc_id) != "":
                doc_id = str(column_doc_id)

        return File(
            path=path,
            content=content,
            mime_type=mime_type,
            doc_id=doc_id,
            metadata=metadata,
        )
