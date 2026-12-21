"""Unified file format enumerations, reader factories and the file format catalog.

Defines the `FileFormat` enumeration which maps supported file types (CSV, TSV,
JSON, JSON Lines, native File records, Markdown, HTML, Plain text) to their
corresponding reader implementations, and `file_format_catalog()` which describes
each format for clients choosing an input format.
"""

from .catalog import FileFormatInfo, file_format_catalog
from .fileformat import FileFormat

__all__ = ["FileFormat", "FileFormatInfo", "file_format_catalog"]
