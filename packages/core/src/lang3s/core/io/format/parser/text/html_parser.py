from lang3s.core.io.decoders import base64_decoder
from lang3s.core.normalizers import normalize_text

from ..typedefs import ParseResult


def html_parser(text: str | bytes, encoding: str | None = None) -> ParseResult[str]:
    """Extract normalized text, links, title, and metadata from HTML."""
    from bs4 import BeautifulSoup

    if not text:
        return ParseResult(content="")

    html = base64_decoder(text, encoding=encoding, mime_type="text/html")
    soup = BeautifulSoup(
        html,
        "html.parser",
    )
    text = normalize_text(soup.get_text())
    urls = [a.get("href") for a in soup.find_all("a") if a.get("href") is not None]
    title = soup.title.string if soup.title is not None else None

    metadata = dict()
    if urls:
        metadata["urls"] = urls
    if title:
        metadata["title"] = title

    for meta in soup.find_all("meta"):
        name = meta.get("name", meta.get("property", ""))
        content = meta.get("content", "")
        if name and content:
            if isinstance(name, str):
                metadata[name] = content
            else:
                metadata[name[0]] = content

    return ParseResult(content=text, metadata=metadata)
