"""Behavioral tests for `lang3s.core.io.format.file_format_catalog`."""

import pytest
from pydantic import ValidationError

from lang3s.core.io.format import FileFormat, FileFormatInfo, file_format_catalog
from lang3s.core.io.format.core import FileParameters

STRUCTURED_PARAMETERS = ["encoding", "content", "title", "doc_id", "mime_type", "metadata"]
SINGLE_PARAMETERS = ["encoding"]

EXPECTED_PARAMETERS: dict[FileFormat, list[str]] = {
    FileFormat.TEXT: SINGLE_PARAMETERS,
    FileFormat.MARKDOWN: SINGLE_PARAMETERS,
    FileFormat.HTML: SINGLE_PARAMETERS,
    FileFormat.CSV: STRUCTURED_PARAMETERS,
    FileFormat.TSV: STRUCTURED_PARAMETERS,
    FileFormat.JSON: STRUCTURED_PARAMETERS,
    FileFormat.FILE: SINGLE_PARAMETERS,
    FileFormat.JSON_LINES: STRUCTURED_PARAMETERS,
    FileFormat.FILE_LINES: SINGLE_PARAMETERS,
}


def _by_format() -> dict[FileFormat, FileFormatInfo]:
    return {info.format: info for info in file_format_catalog()}


def test_file_format_info_validates_and_coerces_format():
    info = FileFormatInfo(
        format="csv",  # pyright: ignore[reportArgumentType]
        label="CSV",
        description="d",
        extensions=[".csv"],
        parameters=["encoding"],
    )
    assert info.format is FileFormat.CSV

    with pytest.raises(ValidationError):
        FileFormatInfo(
            format="pdf",  # pyright: ignore[reportArgumentType]
            label="PDF",
            description="d",
            extensions=[".pdf"],
            parameters=[],
        )


def test_catalog_covers_every_format_in_order_and_serializes_lowercase():
    catalog = file_format_catalog()
    assert [info.format for info in catalog] == list(FileFormat)
    dumped = [info.model_dump(mode="json") for info in catalog]
    assert [d["format"] for d in dumped] == [m.value for m in FileFormat]


@pytest.mark.parametrize("member", list(FileFormat), ids=lambda m: m.name)
def test_catalog_entry_has_valid_metadata_extensions_and_parameters(member: FileFormat):
    info = _by_format()[member]
    assert info.label.strip() != ""
    assert info.description.strip() != ""
    assert info.extensions == member.reader().extensions
    assert info.extensions
    assert all(ext.startswith(".") and len(ext) > 1 and ext == ext.lower() for ext in info.extensions)
    assert info.parameters == EXPECTED_PARAMETERS[member]
    assert all(name in FileParameters.model_fields for name in info.parameters)
