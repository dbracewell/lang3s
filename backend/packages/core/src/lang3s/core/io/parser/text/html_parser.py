"""HTML document parser using BeautifulSoup.

Extracts visible plain text content (ignoring `script`, `style`, `noscript`, and `template`),
hyperlinks, document title, and `<meta>` tag attributes (such as description, keywords,
Open Graph metadata) from HTML markup.
"""

from lang3s.core.io.decoders import base64_decoder
from lang3s.core.normalizers import normalize_text

from ..typedefs import ParseResult
from ._html import drop_hidden_elements

# Metadata keys the parser derives itself; `<meta>` tags may not overwrite them.
_RESERVED_META_NAMES = frozenset({"title", "urls"})


def html_parser(text: str | bytes, encoding: str | None = None) -> ParseResult[str]:
    """Parse HTML markup, extracting plain text, anchor links, title, and metadata tags.

    Processing pipeline:
    1. Returns empty ParseResult if text is empty or None.
    2. Base64-decodes text if encoded.
    3. Parses markup into a BeautifulSoup DOM tree and removes `script`, `style`, `noscript`,
       and `template` elements.
    4. Extracts and normalizes visible inner text. BeautifulSoup decodes entities once, so
       normalization does not unescape them again.
    5. Discovers all anchor tags (`<a>`) and records non-empty `href` URLs in `metadata["urls"]`.
    6. Extracts document `<title>` into `metadata["title"]`.
    7. Traverses `<meta>` tags, recording their `name` or `property` and `content` attributes.
       Tags named `title` or `urls` (case-insensitive) are skipped so they never overwrite
       parser-owned metadata.

    Args:
        text: Raw HTML string or Base64-encoded bytes.
        encoding: Optional encoding descriptor (e.g., "base64", "utf-8").

    Returns:
        `ParseResult[str]` containing normalized plain text and extracted metadata.
    """
    from bs4 import BeautifulSoup

    if not text:
        return ParseResult(content="")

    # Decode base64 if needed
    html = base64_decoder(text, encoding=encoding, mime_type="text/html")
    soup = BeautifulSoup(
        html,
        "html.parser",
    )
    drop_hidden_elements(soup)

    # Extract clean text and normalize whitespace/unicode (get_text() already decoded entities)
    text = normalize_text(soup.get_text(), unescape_html=False)

    # Extract all hyperlink destinations
    urls = [a.get("href") for a in soup.find_all("a") if a.get("href") is not None]

    # Extract page title
    title = soup.title.string if soup.title is not None else None

    metadata = dict()
    if urls:
        metadata["urls"] = urls
    if title:
        metadata["title"] = title

    # Extract meta tags (name/property -> content)
    for meta in soup.find_all("meta"):
        name = meta.get("name", meta.get("property", ""))
        content = meta.get("content", "")
        if name and content:
            key = name if isinstance(name, str) else name[0]
            if key.lower() in _RESERVED_META_NAMES:
                continue
            metadata[key] = content

    return ParseResult(content=text, metadata=metadata)
