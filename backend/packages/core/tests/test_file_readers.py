import base64
import json

import pytest

import lang3s.core.schema as core_schema
from lang3s.core.config import config
from lang3s.core.io.format import FileFormat
from lang3s.core.io.format.core import FileParameters
from lang3s.core.io.format.jsonr import JsonReader
from lang3s.core.io.format.single import SingleFileReader
from lang3s.core.io.parser import parse
from lang3s.core.schema import File


def test_json_reader_yields_a_document(tmp_path):
    path = tmp_path / "article.json"
    path.write_text(json.dumps({"body": "  Hello &amp; goodbye  ", "headline": "News"}))
    result = list(FileFormat.JSON.reader()(path, FileParameters(content="body", title="headline")))
    assert len(result) == 1
    assert result[0].content == "  Hello &amp; goodbye  "
    assert result[0].mime_type == "text/plain"
    assert result[0].is_text is True
    assert result[0].metadata["title"] == "News"
    assert result[0].doc_id == str(path.absolute())


def test_csv_directory_reader_selects_csv_files(tmp_path):
    (tmp_path / "one.csv").write_text('content,title\n"Hello, world",First\n')
    (tmp_path / "ignore.txt").write_text("content,title\nWrong,Wrong\n")
    result = list(FileFormat.CSV.reader()(tmp_path, FileParameters(title="title")))
    assert [(item.content, item.metadata["title"]) for item in result] == [("Hello, world", "First")]


def test_json_lines_reader_processes_each_record(tmp_path):
    path = tmp_path / "records.jsonl"
    path.write_text('{"content":" First "}\n{"content":"Second &amp; third"}\n')
    result = list(FileFormat.JSON_LINES.reader()(path))
    assert [item.content for item in result] == [" First ", "Second &amp; third"]
    assert [item.mime_type for item in result] == ["text/plain", "text/plain"]
    assert [item.doc_id for item in result] == [f"{path.absolute()}-0", f"{path.absolute()}-1"]


@pytest.mark.parametrize("line", ['["not", "an", "object"]', '"a string"', "123", "null"])
def test_json_lines_reader_rejects_a_line_that_is_not_an_object(tmp_path, line):
    # Story 151 (M1): mirrors the JSON reader's array branch, which raises ValueError on a non-object element.
    path = tmp_path / "records.jsonl"
    path.write_text('{"content": "ok"}\n' + line + "\n")
    with pytest.raises(ValueError):
        list(FileFormat.JSON_LINES.reader()(path))


def test_html_parser_extracts_content_and_metadata():
    result = parse(
        mime_type="text/html",
        text='<title>News</title><meta name="author" content="Ada"><p>Hi <a href="/x">there</a></p>',
    )
    assert result.content == "NewsHi there"
    assert result.metadata == {"title": "News", "author": "Ada", "urls": ["/x"]}


def test_unknown_parser_rejects_mime_type():
    with pytest.raises(NotImplementedError, match="application/pdf"):
        parse(mime_type="application/pdf", text="data")


def test_lang3s_file_reader_reads_document_from_directory(tmp_path):
    path = tmp_path / "record.json"
    path.write_text(json.dumps({"content": "Existing document", "doc_id": "doc-1"}))
    result = list(FileFormat.FILE.reader()(tmp_path))
    assert len(result) == 1
    assert (result[0].content, result[0].doc_id) == ("Existing document", "doc-1")


def test_tsv_reader_and_markdown_file(tmp_path):
    tsv = tmp_path / "input.tsv"
    tsv.write_text("content\ttitle\nHello\tGreeting\n")
    records = list(FileFormat.TSV.reader()(tsv, FileParameters(title="title")))
    assert [(item.content, item.metadata["title"]) for item in records] == [("Hello", "Greeting")]
    markdown = tmp_path / "note.md"
    markdown.write_text("# Heading\n\n**Important**")
    item = list(FileFormat.MARKDOWN.reader()(markdown))[0]
    assert item.content == "# Heading\n\n**Important**"
    assert item.mime_type == "text/markdown"
    assert item.metadata["title"] == "note"


def test_saved_file_lines_and_invalid_record(tmp_path):
    path = tmp_path / "records.jsonl"
    path.write_text('{"content":"one","doc_id":"1"}\n{"content":"two","doc_id":"2"}\n')
    assert [item.doc_id for item in FileFormat.FILE_LINES.reader()(path)] == ["1", "2"]
    path.write_text('{"doc_id":"missing content"}\n')
    with pytest.raises(ValueError):
        list(FileFormat.FILE_LINES.reader()(path))


def test_file_schema_defaults_and_no_file_kind():
    assert not hasattr(core_schema, "FileKind")
    text_file = File(content="hello")
    assert text_file.mime_type == "text/plain"
    assert text_file.is_text is True

    param_html = File(content="<p>hi</p>", mime_type="TEXT/HTML; charset=utf-8")
    assert param_html.is_text is True

    binary_file = File(content="AAAA", mime_type="image/png")
    assert binary_file.is_text is False


def test_single_file_reader_base64_encodes_binary_files(tmp_path):
    raw_png = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\xff\xfe"
    png_path = tmp_path / "sample.png"
    png_path.write_bytes(raw_png)

    files = list(SingleFileReader(extensions=[".png"])(png_path))
    assert len(files) == 1
    assert files[0].mime_type == "image/png"
    assert files[0].is_text is False
    assert files[0].content == base64.b64encode(raw_png).decode("ascii")
    assert files[0].path == str(png_path)
    assert files[0].doc_id == str(png_path.absolute())
    assert files[0].metadata == {"title": "sample"}


def test_single_file_reader_target_mime_type_overrides_detection(tmp_path):
    path = tmp_path / "page.txt"
    path.write_text("<p>Hi</p>")
    files = list(SingleFileReader(extensions=[".txt"], target_mime_type="text/html")(path))
    assert [(item.content, item.mime_type) for item in files] == [("<p>Hi</p>", "text/html")]


def test_single_file_reader_rejects_unlisted_extension_when_mime_type_is_fixed(tmp_path):
    path = tmp_path / "report.pdf"
    path.write_bytes(b"%PDF-1.4\xff\xfe")
    with pytest.raises(ValueError, match=r"'\.pdf'.*text/html"):
        list(FileFormat.HTML.reader()(path))


def test_single_file_reader_accepts_listed_extension_in_any_case(tmp_path):
    path = tmp_path / "PAGE.HTML"
    path.write_text("<p>Hi</p>")
    assert [item.mime_type for item in FileFormat.HTML.reader()(path)] == ["text/html"]


def test_single_file_reader_without_fixed_mime_type_accepts_any_extension(tmp_path):
    path = tmp_path / "page.html"
    path.write_text("<p>Hi</p>")
    assert [item.mime_type for item in SingleFileReader(extensions=[".txt"])(path)] == ["text/html"]


def test_single_file_reader_falls_back_to_parameter_mime_type(tmp_path):
    path = tmp_path / "notes.unknownext"
    path.write_text("plain words")
    files = list(SingleFileReader(extensions=[".unknownext"])(path, FileParameters(mime_type="text/x-custom")))
    assert [(item.content, item.mime_type) for item in files] == [("plain words", "text/x-custom")]


def test_single_file_reader_decodes_text_with_parameter_encoding(tmp_path):
    path = tmp_path / "latin.txt"
    path.write_bytes("café".encode("latin-1"))
    files = list(FileFormat.TEXT.reader()(path, FileParameters(encoding="latin-1")))
    assert [(item.content, item.mime_type) for item in files] == [("café", "text/plain")]


def test_single_file_formats_filter_directories_by_extension(tmp_path):
    (tmp_path / "a.html").write_text("<p>a</p>")
    (tmp_path / "b.HTM").write_text("<p>b</p>")
    (tmp_path / "c.txt").write_text("ignored")
    files = sorted(FileFormat.HTML.reader()(tmp_path), key=lambda item: item.path)
    assert [item.content for item in files] == ["<p>a</p>", "<p>b</p>"]
    assert {item.mime_type for item in files} == {"text/html"}
    assert [item.content for item in FileFormat.TEXT.reader()(tmp_path)] == ["ignored"]


def test_structured_reader_preserves_mime_type_and_encodes_binary_bytes(tmp_path):
    path = tmp_path / "html.json"
    path.write_text(json.dumps({"body": "<b>hi</b>", "ct": "text/html"}))
    files = list(JsonReader()(path, FileParameters(content="body", mime_type="ct")))
    assert len(files) == 1
    assert files[0].mime_type == "text/html"
    assert files[0].content == "<b>hi</b>"

    reader = JsonReader()
    raw_bytes = b"\x00\x01\xff\xfe"
    binary_file = reader._create_file(
        doc={"content": raw_bytes, "ct": "application/octet-stream"},
        parameters=FileParameters(mime_type="ct"),
        path="bin.dat",
        doc_id="bin-1",
    )
    assert binary_file.mime_type == "application/octet-stream"
    assert binary_file.content == base64.b64encode(raw_bytes).decode("ascii")

    text_bytes_file = reader._create_file(
        doc={"content": "café".encode("utf-8"), "ct": "text/plain"},
        parameters=FileParameters(mime_type="ct"),
        path="txt.txt",
        doc_id="txt-1",
    )
    assert text_bytes_file.content == "café"


def test_parse_parameterized_and_unknown_text_mime_types(monkeypatch):
    html_result = parse(mime_type="text/html; charset=utf-8", text="<p>Hello</p>")
    assert html_result.content == "Hello"

    monkeypatch.setattr(config, "fallback_unknown_text_mime_to_plain", True)
    yaml_result = parse(mime_type="text/yaml", text="  key: &amp;val  ")
    assert yaml_result.content == "key: &val"

    monkeypatch.setattr(config, "fallback_unknown_text_mime_to_plain", False)
    with pytest.raises(NotImplementedError, match="text/yaml"):
        parse(mime_type="text/yaml", text="key: val")

    monkeypatch.setattr(config, "fallback_unknown_text_mime_to_plain", True)
    with pytest.raises(NotImplementedError, match="application/pdf"):
        parse(mime_type="application/pdf", text="data")
