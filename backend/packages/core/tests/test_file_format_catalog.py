"""Story 150-file-format-catalog-api: the file format catalog in ``lang3s.core.io.format``.

Covers criteria 1-5: the ``FileFormatInfo`` model, ``file_format_catalog()`` order and completeness, extensions that
match each format's reader, the ``FileParameters`` fields each format reads, and the exact labels and descriptions.
"""

import pytest
from pydantic import ValidationError

from lang3s.core.io.format import FileFormat, FileFormatInfo, file_format_catalog
from lang3s.core.io.format.core import FileParameters

STRUCTURED_PARAMETERS = ["encoding", "content", "title", "doc_id", "mime_type", "metadata"]
SINGLE_PARAMETERS = ["encoding"]

EXPECTED_EXTENSIONS: dict[FileFormat, list[str]] = {
    FileFormat.TEXT: [".txt"],
    FileFormat.MARKDOWN: [".md", ".markdown"],
    FileFormat.HTML: [".html", ".htm"],
    FileFormat.CSV: [".csv", ".tsv"],
    FileFormat.TSV: [".csv", ".tsv"],
    FileFormat.JSON: [".json", ".jsonl"],
    FileFormat.FILE: [".json", ".jsonl"],
    FileFormat.JSON_LINES: [".json", ".jsonl"],
    FileFormat.FILE_LINES: [".json", ".jsonl"],
}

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

EXPECTED_TEXT: dict[FileFormat, tuple[str, str]] = {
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


def _by_format() -> dict[FileFormat, FileFormatInfo]:
    return {info.format: info for info in file_format_catalog()}


# --------------------------------------------------------------------------------------------------------------------
# Criterion 1: model and catalog shape
# --------------------------------------------------------------------------------------------------------------------


def test_file_format_info_is_exported_from_the_public_package():
    import lang3s.core.io.format as fmt_pkg

    assert "FileFormatInfo" in fmt_pkg.__all__
    assert "file_format_catalog" in fmt_pkg.__all__
    assert "FileFormat" in fmt_pkg.__all__


def test_file_format_info_has_the_story_fields():
    assert set(FileFormatInfo.model_fields) == {"format", "label", "description", "extensions", "parameters"}


def test_file_format_info_coerces_format_to_the_enum():
    info = FileFormatInfo(
        format="csv",  # pyright: ignore[reportArgumentType]
        label="CSV",
        description="d",
        extensions=[".csv"],
        parameters=["encoding"],
    )
    assert info.format is FileFormat.CSV


def test_file_format_info_rejects_an_unknown_format():
    with pytest.raises(ValidationError):
        FileFormatInfo(
            format="pdf",  # pyright: ignore[reportArgumentType]
            label="PDF",
            description="d",
            extensions=[".pdf"],
            parameters=[],
        )


def test_catalog_serializes_format_as_its_lowercase_value():
    dumped = [info.model_dump(mode="json") for info in file_format_catalog()]
    assert [d["format"] for d in dumped] == [m.value for m in FileFormat]
    assert all(isinstance(d["extensions"], list) and isinstance(d["parameters"], list) for d in dumped)


def test_catalog_returns_file_format_info_instances():
    catalog = file_format_catalog()
    assert isinstance(catalog, list)
    assert all(isinstance(info, FileFormatInfo) for info in catalog)


def test_catalog_has_one_entry_per_member_in_declaration_order():
    assert [info.format for info in file_format_catalog()] == list(FileFormat)


# --------------------------------------------------------------------------------------------------------------------
# Criterion 2: completeness guard
# --------------------------------------------------------------------------------------------------------------------


def test_every_file_format_member_has_a_catalog_entry():
    catalog = file_format_catalog()
    covered = [info.format for info in catalog]
    missing = [member for member in FileFormat if member not in covered]
    assert missing == [], f"FileFormat members without a catalog entry: {missing}"
    assert len(covered) == len(set(covered)), "catalog has duplicate formats"


@pytest.mark.parametrize("member", list(FileFormat), ids=lambda m: m.name)
def test_every_entry_has_a_non_empty_label_and_description(member: FileFormat):
    info = _by_format()[member]
    assert info.label.strip() != ""
    assert info.description.strip() != ""


# --------------------------------------------------------------------------------------------------------------------
# Criterion 3: extensions follow the reader
# --------------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("member", list(FileFormat), ids=lambda m: m.name)
def test_extensions_match_the_story(member: FileFormat):
    assert _by_format()[member].extensions == EXPECTED_EXTENSIONS[member]


@pytest.mark.parametrize("member", list(FileFormat), ids=lambda m: m.name)
def test_extensions_equal_the_reader_extensions(member: FileFormat):
    assert _by_format()[member].extensions == member.reader().extensions


@pytest.mark.parametrize("member", list(FileFormat), ids=lambda m: m.name)
def test_extensions_are_lowercase_with_a_leading_dot(member: FileFormat):
    extensions = _by_format()[member].extensions
    assert extensions, "a format must list at least one extension"
    for ext in extensions:
        assert ext.startswith(".")
        assert len(ext) > 1
        assert ext == ext.lower()


# --------------------------------------------------------------------------------------------------------------------
# Criterion 4: parameters each format reads
# --------------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("member", list(FileFormat), ids=lambda m: m.name)
def test_parameters_match_the_story(member: FileFormat):
    assert _by_format()[member].parameters == EXPECTED_PARAMETERS[member]


@pytest.mark.parametrize("member", list(FileFormat), ids=lambda m: m.name)
def test_parameters_are_file_parameters_field_names(member: FileFormat):
    for name in _by_format()[member].parameters:
        assert name in FileParameters.model_fields


# --------------------------------------------------------------------------------------------------------------------
# Criterion 5: labels and descriptions
# --------------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("member", list(FileFormat), ids=lambda m: m.name)
def test_label_and_description_match_the_story_table(member: FileFormat):
    info = _by_format()[member]
    assert (info.label, info.description) == EXPECTED_TEXT[member]
