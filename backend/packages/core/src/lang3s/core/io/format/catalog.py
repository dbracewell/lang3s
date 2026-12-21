"""A client-facing catalog describing each supported input file format.

`file_format_catalog()` returns one `FileFormatInfo` per `FileFormat` member with a
plain-language label and description, the file extensions its reader accepts, and the
`FileParameters` fields the format reads.
"""

from pydantic import BaseModel, Field

from .fileformat import FileFormat

_STRUCTURED_PARAMETERS = ["encoding", "content", "title", "doc_id", "mime_type", "metadata"]
_SINGLE_PARAMETERS = ["encoding"]

_STRUCTURED_FORMATS = frozenset({FileFormat.CSV, FileFormat.TSV, FileFormat.JSON, FileFormat.JSON_LINES})

_TEXT: dict[FileFormat, tuple[str, str]] = {
    FileFormat.TEXT: ("Plain text", "Each .txt file becomes one document."),
    FileFormat.MARKDOWN: ("Markdown", "Each Markdown file becomes one document."),
    FileFormat.HTML: ("HTML", "Each HTML page becomes one document; markup is parsed during annotation."),
    FileFormat.CSV: (
        "CSV",
        "Each row of a comma-separated file becomes one document; choose the column that holds the text.",
    ),
    FileFormat.TSV: (
        "TSV",
        "Each row of a tab-separated file becomes one document; choose the column that holds the text.",
    ),
    FileFormat.JSON: (
        "JSON",
        "A single object becomes one document, and an array of objects becomes one document per object; "
        "choose the key that holds the text.",
    ),
    FileFormat.JSON_LINES: (
        "JSON Lines",
        "Each line is a JSON object that becomes one document; choose the key that holds the text.",
    ),
    FileFormat.FILE: (
        "Lang3s file (JSON)",
        "One serialized Lang3s File record, for example exported from another Lang3s instance.",
    ),
    FileFormat.FILE_LINES: ("Lang3s files (JSON Lines)", "One serialized Lang3s File record per line."),
}


class FileFormatInfo(BaseModel):
    """Describes one supported input file format for clients choosing how to upload files."""

    format: FileFormat = Field(description="The file format identifier")
    label: str = Field(description="Short human-readable name of the format")
    description: str = Field(description="Plain-language explanation of how files become documents")
    extensions: list[str] = Field(description="Lowercase file extensions, with a leading dot, the reader accepts")
    parameters: list[str] = Field(description="Names of the FileParameters fields this format reads")


def file_format_catalog() -> list[FileFormatInfo]:
    """Return one `FileFormatInfo` per `FileFormat` member, in enum declaration order."""
    catalog: list[FileFormatInfo] = []
    for fmt in FileFormat:
        label, description = _TEXT[fmt]
        catalog.append(
            FileFormatInfo(
                format=fmt,
                label=label,
                description=description,
                extensions=list(fmt.reader().extensions),
                parameters=list(_STRUCTURED_PARAMETERS if fmt in _STRUCTURED_FORMATS else _SINGLE_PARAMETERS),
            )
        )
    return catalog
