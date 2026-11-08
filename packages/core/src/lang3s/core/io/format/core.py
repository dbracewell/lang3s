from __future__ import annotations

import abc
import json
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from lang3s.core.schema import File, FileKind

from .parser import parse


class FileParameters(BaseModel):
    """
    Parameters specifying values or keys in a document for reading a File.
    Not all parameters are applicable for every file format.
    """

    encoding: str = Field(default="utf-8")
    content: str = Field(default="content")
    title: str | None = Field(default=None)
    doc_id: str | None = Field(default=None)
    mime_type: str = Field(default="text/plain")
    metadata: list[str] = Field(default_factory=list)

    @staticmethod
    def from_file(file: Path | str) -> FileParameters:
        """Load and validate reader parameters from a UTF-8 JSON file."""
        if isinstance(file, str):
            file = Path(file)
        with file.open("r", encoding="utf-8") as f:
            return FileParameters.model_validate(json.load(f))

    @staticmethod
    def from_dict(parameters: dict[str, Any]) -> FileParameters:
        """Validate reader parameters from a dictionary."""
        return FileParameters.model_validate(parameters)


class FileReader(abc.ABC):
    """
    Abstract base class for reading files and producing File objects.
    """

    def __init__(self, extensions: list[str]) -> None:
        self.extensions = extensions

    @abc.abstractmethod
    def _read_file(
        self,
        file_path: Path,
        parameters: FileParameters,
    ) -> Iterable[File]: ...

    def __call__(
        self,
        file_path: Path,
        parameters: FileParameters | None = None,
    ) -> Iterable[File]:
        """
        Read files from the given file path and yield File objects.
        If the file path is a directory, it will read all files in the directory
        that match the specified extensions. If the file path is a file, it will read
        that file directly.
        """
        if parameters is None:
            parameters = FileParameters()
        if file_path.is_dir():
            matching_files = (p for p in file_path.glob("*") if p.suffix.lower() in self.extensions)
            for child in matching_files:
                yield from self._read_file(child, parameters)
        else:
            yield from self._read_file(file_path, parameters)


class StructuredFileReader(FileReader):
    """
    Abstract base class for reading structured files (e.g., JSON, CSV) and producing File objects.
    """

    def _create_file(
        self,
        *,
        doc: dict[str, Any],
        parameters: FileParameters,
        path: str,
        doc_id: str,
    ) -> File:
        mime_type = doc.get(parameters.mime_type, parameters.mime_type)

        result = parse(
            text=doc.get(parameters.content, ""),
            mime_type=mime_type,
        )

        metadata = {}
        if parameters.title:
            metadata["title"] = doc.get(parameters.title, path)
        for key in parameters.metadata or []:
            doc_metadata = doc.get(key, {})
            metadata.update(doc_metadata)

        metadata.update(result.metadata)
        return File(
            path=path,
            content=result.content,
            kind=FileKind.Text,
            doc_id=doc_id,
            metadata=metadata,
        )
