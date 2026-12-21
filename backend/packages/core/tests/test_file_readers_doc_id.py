"""Story 151-annotate-upload-api, criterion 3: structured readers honour ``FileParameters.doc_id``.

When ``parameters.doc_id`` names a column (CSV, TSV) or key (JSON array, JSON Lines), each record's ``doc_id`` comes
from that value. A missing or empty value falls back to the path-based ID ``f"{file_path.absolute()}-{index}"``. The
record ``path`` stays path-based either way.
"""

import json
from pathlib import Path

import pytest

from lang3s.core.io.format import FileFormat
from lang3s.core.io.format.core import FileParameters

STRUCTURED = [FileFormat.CSV, FileFormat.TSV, FileFormat.JSON, FileFormat.JSON_LINES]


def _write(tmp_path: Path, fmt: FileFormat, rows: list[dict[str, str]]) -> Path:
    """Write ``rows`` in ``fmt``. CSV/TSV rows must share the same keys; a missing value is written as an empty cell."""
    if fmt in (FileFormat.CSV, FileFormat.TSV):
        delimiter = "," if fmt == FileFormat.CSV else "\t"
        columns = ["id", "content"]
        lines = [delimiter.join(columns)]
        lines += [delimiter.join(row.get(col, "") for col in columns) for row in rows]
        path = tmp_path / ("rows.csv" if fmt == FileFormat.CSV else "rows.tsv")
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return path
    if fmt == FileFormat.JSON:
        path = tmp_path / "rows.json"
        path.write_text(json.dumps(rows), encoding="utf-8")
        return path
    path = tmp_path / "rows.jsonl"
    path.write_text("\n".join(json.dumps(row) for row in rows) + "\n", encoding="utf-8")
    return path


def _read(path: Path, fmt: FileFormat, parameters: FileParameters) -> list:
    return list(fmt.reader()(path, parameters=parameters))


@pytest.mark.parametrize("fmt", STRUCTURED, ids=lambda f: f.value)
def test_doc_id_comes_from_the_configured_column(tmp_path: Path, fmt: FileFormat):
    path = _write(tmp_path, fmt, [{"id": "alpha", "content": "one"}, {"id": "beta", "content": "two"}])

    files = _read(path, fmt, FileParameters(doc_id="id"))

    assert [f.doc_id for f in files] == ["alpha", "beta"]
    assert [f.content for f in files] == ["one", "two"]
    assert [f.path for f in files] == [f"{path}-0", f"{path}-1"]


@pytest.mark.parametrize("fmt", STRUCTURED, ids=lambda f: f.value)
def test_empty_doc_id_value_falls_back_to_the_path_based_id(tmp_path: Path, fmt: FileFormat):
    path = _write(tmp_path, fmt, [{"id": "alpha", "content": "one"}, {"id": "", "content": "two"}])

    files = _read(path, fmt, FileParameters(doc_id="id"))

    assert [f.doc_id for f in files] == ["alpha", f"{path.absolute()}-1"]


@pytest.mark.parametrize("fmt", [FileFormat.JSON, FileFormat.JSON_LINES], ids=lambda f: f.value)
def test_missing_doc_id_key_falls_back_to_the_path_based_id(tmp_path: Path, fmt: FileFormat):
    path = _write(tmp_path, fmt, [{"content": "one"}, {"id": "beta", "content": "two"}])

    files = _read(path, fmt, FileParameters(doc_id="id"))

    assert [f.doc_id for f in files] == [f"{path.absolute()}-0", "beta"]


@pytest.mark.parametrize("fmt", [FileFormat.CSV, FileFormat.TSV], ids=lambda f: f.value)
def test_missing_doc_id_column_falls_back_to_the_path_based_id(tmp_path: Path, fmt: FileFormat):
    path = _write(tmp_path, fmt, [{"id": "alpha", "content": "one"}, {"id": "beta", "content": "two"}])

    files = _read(path, fmt, FileParameters(doc_id="not_a_column"))

    assert [f.doc_id for f in files] == [f"{path.absolute()}-0", f"{path.absolute()}-1"]


@pytest.mark.parametrize("fmt", STRUCTURED, ids=lambda f: f.value)
def test_without_doc_id_parameter_the_id_is_path_based(tmp_path: Path, fmt: FileFormat):
    path = _write(tmp_path, fmt, [{"id": "alpha", "content": "one"}])

    files = _read(path, fmt, FileParameters())

    assert [f.doc_id for f in files] == [f"{path.absolute()}-0"]
