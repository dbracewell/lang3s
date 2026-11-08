import enum
from collections.abc import Callable
from functools import partial
from typing import Any

from .core import FileReader
from .csvr import CSVReader
from .filer import Lang3sFileReader
from .jsonr import JsonReader
from .text import TextReader


class FileFormat(enum.StrEnum):
    """Supported input formats and their reader factories."""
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
        """Create a reader for this format using the supplied options."""
        try:
            factory = _READER_FACTORIES[self]
        except KeyError:
            raise ValueError(f"Unsupported file format: {self}") from None
        return factory(**kwargs)


_READER_FACTORIES: dict[FileFormat, Callable[..., FileReader]] = {
    FileFormat.CSV: partial(CSVReader, delimiter=","),
    FileFormat.TSV: partial(CSVReader, delimiter="\t"),
    FileFormat.JSON: partial(JsonReader, is_perline=False),
    FileFormat.JSON_LINES: partial(JsonReader, is_perline=True),
    FileFormat.FILE: partial(Lang3sFileReader, is_perline=False),
    FileFormat.FILE_LINES: partial(Lang3sFileReader, is_perline=True),
    FileFormat.TEXT: partial(TextReader, extensions=[".txt"]),
    FileFormat.MARKDOWN: partial(TextReader, extensions=[".md"]),
    FileFormat.HTML: partial(TextReader, extensions=[".html", ".htm"]),
}

__all__ = ["FileFormat"]
