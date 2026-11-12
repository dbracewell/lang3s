import json

import pytest

from lang3s.core.io.format import FileFormat
from lang3s.core.io.format.core import FileParameters
from lang3s.core.io.format.parser import parse


def test_json_reader_yields_a_document(tmp_path):
    path = tmp_path / "article.json"
    path.write_text(json.dumps({"body": "  Hello &amp; goodbye  ", "headline": "News"}))
    result = list(FileFormat.JSON.reader()(path, FileParameters(content="body", title="headline")))
    assert len(result) == 1
    assert result[0].content == "Hello & goodbye"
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
    assert [item.content for item in result] == ["First", "Second & third"]
    assert [item.doc_id for item in result] == [f"{path.absolute()}-0", f"{path.absolute()}-1"]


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
    assert item.content == "Heading Important"
    assert item.metadata["title"] == "note"


def test_saved_file_lines_and_invalid_record(tmp_path):
    path = tmp_path / "records.jsonl"
    path.write_text('{"content":"one","doc_id":"1"}\n{"content":"two","doc_id":"2"}\n')
    assert [item.doc_id for item in FileFormat.FILE_LINES.reader()(path)] == ["1", "2"]
    path.write_text('{"doc_id":"missing content"}\n')
    with pytest.raises(ValueError):
        list(FileFormat.FILE_LINES.reader()(path))
