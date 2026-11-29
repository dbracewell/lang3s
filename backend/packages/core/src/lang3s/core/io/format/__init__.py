"""Unified file format enumerations and reader factories.

Defines the `FileFormat` enumeration which maps supported file types (CSV, TSV,
JSON, JSON Lines, native File records, Markdown, HTML, Plain text) to their
corresponding reader implementations.
"""

import enum
from collections.abc import Callable
from functools import partial
from typing import Any

from .core import FileReader
from .csvr import CSVReader
from .filer import Lang3sFileReader
from .jsonr import JsonReader
from .single import SingleFileReader


class FileFormat(enum.StrEnum):
    """Enumeration of supported input file formats and reader factories.

    Provides a convenience method `.reader(**kwargs)` to instantiate the configured
    reader for that format.
    """

    TEXT = enum.auto()
    MARKDOWN = enum.auto()
    HTML = enum.auto()
    CSV = enum.auto()
    TSV = enum.auto()
    JSON = enum.auto()
    FILE = enum.auto()
    JSON_LINES = enum.auto()
    FILE_LINES = enum.auto()

    def reader(self, **kwargs: Any) -> FileReader:
        """Instantiate and return a `FileReader` tailored for this file format.

        Args:
            **kwargs: Format-specific options forwarded to the reader constructor
                (e.g., custom delimiter for CSVReader, is_perline flags, etc.).

        Returns:
            An instantiated `FileReader` subclass.

        Raises:
            ValueError: If no reader factory is registered for this format.
        """
        try:
            factory = _READER_FACTORIES[self]
        except KeyError:
            raise ValueError(f"Unsupported file format: {self}") from None
        return factory(**kwargs)


# Registry mapping each FileFormat to its reader constructor (or partial constructor)
_READER_FACTORIES: dict[FileFormat, Callable[..., FileReader]] = {
    FileFormat.CSV: partial(CSVReader, delimiter=","),
    FileFormat.TSV: partial(CSVReader, delimiter="\t"),
    FileFormat.JSON: partial(JsonReader, is_perline=False),
    FileFormat.JSON_LINES: partial(JsonReader, is_perline=True),
    FileFormat.FILE: partial(Lang3sFileReader, is_perline=False),
    FileFormat.FILE_LINES: partial(Lang3sFileReader, is_perline=True),
    FileFormat.TEXT: partial(
        SingleFileReader,
        extensions=[".txt"],
        target_mime_type="text/plain",
    ),
    FileFormat.MARKDOWN: partial(
        SingleFileReader,
        extensions=[".md", ".markdown"],
        target_mime_type="text/markdown",
    ),
    FileFormat.HTML: partial(
        SingleFileReader,
        extensions=[".html", ".htm"],
        target_mime_type="text/html",
    ),
}

__all__ = ["FileFormat"]
