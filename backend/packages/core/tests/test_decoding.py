import base64

import pytest

from lang3s.core.io.decoders import base64_decoder
from lang3s.core.io.format.parser import parse
from lang3s.core.io.mime_type import detect_mime_type


def test_decode_base64_text_and_binary():
    payload = base64.b64encode("café".encode())
    assert base64_decoder(payload, "BASE64", "text/plain") == "café"
    assert base64_decoder(payload, "base64", "application/octet-stream") == "café".encode()
    assert base64_decoder("café".encode("latin1"), "latin1", "text/plain") == "café"


def test_decode_invalid_utf8():
    assert base64_decoder(b"\xff", None, "text/plain") == "ÿ"


def test_detect_mime_extension_content_and_fallback():
    assert detect_mime_type(extension=".HTML", content="", default="unknown") == "text/html"
    assert detect_mime_type(extension="", content=b"\x89PNG\r\n\x1a\n" + b"\x00" * 16, default="unknown") == "image/png"
    assert detect_mime_type(extension=".unknown", content="ordinary text", default="fallback") == "fallback"


def test_markdown_parser_removes_visible_urls():
    result = parse(mime_type="text/markdown", text="**Hello** https://example.com")
    assert result.content == "Hello"
    assert result.metadata["urls"] == ["https://example.com"]

    # Test Markdown hyperlinks [text](url) and mixed URLs
    link_result = parse(
        mime_type="text/markdown",
        text="Check [Google](https://google.com) and bare https://example.com now.",
    )
    assert link_result.content == "Check Google and bare now."
    assert link_result.metadata["urls"] == ["https://google.com", "https://example.com"]


def test_unknown_encoding_is_not_silently_accepted():
    with pytest.raises(LookupError):
        base64_decoder(b"hello", "unknown-encoding", "text/plain")
