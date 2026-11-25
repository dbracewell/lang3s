import base64
import logging

import pytest

from lang3s.core import config
from lang3s.core.schema import File
from lang3s.nlp.pipeline import core as pipeline_core
from lang3s.nlp.pipeline.core import _doc_builder, build_pipeline
from lang3s.nlp.schema import Metadata


def test_metadata_enum_uses_mime_type_not_kind():
    assert not hasattr(Metadata, "KIND")
    assert Metadata.MIME_TYPE == "mime_type"


def test_doc_builder_parses_and_normalizes_text_formats():
    plain = File(
        content="  Hello   &amp;  world  ",
        mime_type="text/plain",
        doc_id="doc-plain",
        path="/tmp/hello.txt",
    )
    plain_doc = _doc_builder(plain)
    assert plain_doc is not None
    assert plain_doc.text.content == "Hello & world"
    assert plain_doc.metadata_json[Metadata.MIME_TYPE.value] == "text/plain"
    assert "kind" not in plain_doc.metadata_json
    assert plain_doc.title == "hello.txt"

    md = File(
        content="# Title\n\nCheck [Link](https://example.com) today.",
        mime_type="text/markdown",
        doc_id="doc-md",
    )
    md_doc = _doc_builder(md)
    assert md_doc is not None
    assert md_doc.text.content == "Title Check Link today."
    assert md_doc.metadata_json["urls"] == ["https://example.com"]
    assert md_doc.metadata_json[Metadata.MIME_TYPE.value] == "text/markdown"

    html = File(
        content=(
            "<title>Nouvelles</title>"
            '<meta name="author" content="Ada">'
            "<p>Ceci est une phrase en français avec beaucoup de mots simples.</p>"
            '<a href="/article">lire</a>'
        ),
        mime_type="text/html; charset=utf-8",
        doc_id="doc-html",
    )
    html_doc = _doc_builder(html)
    assert html_doc is not None
    assert html_doc.title == "Nouvelles"
    assert html_doc.metadata_json["author"] == "Ada"
    assert html_doc.metadata_json["urls"] == ["/article"]
    assert html_doc.metadata_json[Metadata.MIME_TYPE.value] == "text/html; charset=utf-8"
    assert html_doc.language == "fr"


@pytest.mark.parametrize(
    ("mime_type", "raw_bytes"),
    [
        ("image/png", b"\x89PNG\r\n\x1a\n\x00\x00"),
        ("application/pdf", b"%PDF-1.4 binary"),
    ],
)
def test_doc_builder_ignores_non_textual_files_with_warning(
    caplog: pytest.LogCaptureFixture,
    mime_type: str,
    raw_bytes: bytes,
):
    binary_file = File(
        content=base64.b64encode(raw_bytes).decode("ascii"),
        mime_type=mime_type,
        doc_id="bin-1",
        path="/tmp/blob.bin",
    )
    with caplog.at_level(logging.WARNING):
        result = _doc_builder(binary_file)

    assert result is None
    assert any(r.levelno == logging.WARNING and mime_type in r.getMessage() for r in caplog.records)


def test_doc_builder_respects_fallback_unknown_text_mime_setting(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
):
    csv_file = File(
        content="  col1,col2  ",
        mime_type="text/csv",
        doc_id="csv-1",
        path="/tmp/data.csv",
    )

    monkeypatch.setattr(config, "fallback_unknown_text_mime_to_plain", True)
    doc = _doc_builder(csv_file)
    assert doc is not None
    assert doc.text.content == "col1,col2"
    assert doc.metadata_json[Metadata.MIME_TYPE.value] == "text/csv"

    monkeypatch.setattr(config, "fallback_unknown_text_mime_to_plain", False)
    caplog.clear()
    with caplog.at_level(logging.WARNING):
        skipped = _doc_builder(csv_file)
    assert skipped is None
    assert any(r.levelno == logging.WARNING and "text/csv" in r.getMessage() for r in caplog.records)


def test_pipeline_skips_non_textual_files(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(pipeline_core, "_processor", lambda _steps, batch, _tasks: batch)
    pipeline = build_pipeline(steps=[], warmup=False)

    files = [
        File(content="First plain text.", mime_type="text/plain", doc_id="txt-1"),
        File(
            content=base64.b64encode(b"\x89PNG\r\n\x1a\n").decode("ascii"),
            mime_type="image/png",
            doc_id="img-1",
        ),
        File(content="**Second** markdown.", mime_type="text/markdown", doc_id="md-1"),
    ]

    docs = [doc for batch in pipeline(files, batch_size=2, max_workers=1) for doc in batch]
    assert [doc.id for doc in docs] == ["txt-1", "md-1"]
    assert docs[1].text.content == "Second markdown."
