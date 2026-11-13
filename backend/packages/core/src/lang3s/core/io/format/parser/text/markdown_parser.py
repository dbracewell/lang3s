"""Markdown document parser with HTML rendering, URL extraction, and text normalization.

Converts Markdown syntax into HTML via Python-Markdown, strips HTML tags using BeautifulSoup,
extracts and records embedded URLs in document metadata, and cleans the resulting text.
"""

import re

import markdown
from bs4 import BeautifulSoup

from lang3s.core.io.decoders import base64_decoder
from lang3s.core.normalizers import normalize_text

from ..typedefs import ParseResult

# Regex matching HTTP and HTTPS URLs embedded within the content
_url_regex = re.compile(r"http\S+")

# Regex pattern targeting malformed closing HTML tags like `</1>` that break markdown parsing
_clean_malformed_html_for_markdown = re.compile(r"</(?=\d)")


def markdown_parser(text: str | bytes, encoding: str | None = None) -> ParseResult[str]:
    """Parse a Markdown document into clean text and extracted URL metadata.

    Workflow:
    1. Base64-decodes text if encoded. (Raises Exception if binary bytes remain).
    2. Strips malformed closing tags (e.g., `</123>`).
    3. Renders Markdown into HTML using `markdown.markdown` with the "extra" extension.
    4. Parses HTML with BeautifulSoup to extract pure text content.
    5. Discovers all HTTP/HTTPS links and adds them to `metadata["urls"]`.
    6. Strips URLs from the body text and normalizes Unicode and whitespace.

    Args:
        text: Raw Markdown text string or Base64-encoded string/bytes.
        encoding: Optional encoding descriptor (e.g., "base64", "utf-8").

    Returns:
        `ParseResult[str]` containing normalized plain text and metadata with extracted URLs.

    Raises:
        Exception: If the decoded input is still raw `bytes` rather than a `str`.
    """
    if not text:
        return ParseResult(content="")

    # Decode base64 if needed
    text = base64_decoder(text, encoding=encoding, mime_type="text/markdown")
    if isinstance(text, bytes):
        raise Exception("Markdown parser does not support bytes")

    # Sanitize malformed HTML patterns that disrupt Python-Markdown
    cleaned = _clean_malformed_html_for_markdown.sub("", text)
    try:
        html = markdown.markdown(cleaned, extensions=["extra"])
    except (UnicodeDecodeError, ValueError):
        html = cleaned

    # Extract clean text from HTML output
    soup = BeautifulSoup(html, "html.parser")
    text = soup.get_text()

    # Extract all embedded URLs into metadata (hyperlinks and bare text URLs)
    urls: list[str] = []
    seen: set[str] = set()
    for a in soup.find_all("a"):
        href = a.get("href")
        if isinstance(href, list):
            href = " ".join(str(item) for item in href)
        if href is not None and href not in seen:
            urls.append(href)
            seen.add(href)

    for url in _url_regex.findall(text):
        if url not in seen:
            urls.append(url)
            seen.add(url)

    metadata = {}
    if urls:
        metadata["urls"] = urls

    # Remove URLs from plain text body to leave clean prose
    text = _url_regex.sub("", text)
    text = re.sub(r"\s+", " ", text).strip()
    text = normalize_text(text)
    return ParseResult(metadata=metadata, content=text)
