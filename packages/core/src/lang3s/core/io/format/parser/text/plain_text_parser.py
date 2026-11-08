from lang3s.core.io.decoders import base64_decoder
from lang3s.core.normalizers import normalize_text

from ..typedefs import ParseResult


def plain_text_parser(
    text: str | bytes,
    encoding: str | None = None,
) -> ParseResult[str]:
    """Decode and normalize plain text."""
    if not text:
        return ParseResult(content="")
    text = base64_decoder(text, encoding=encoding, mime_type="text/plain")
    if isinstance(text, bytes):
        text = text.decode(encoding or "utf-8", errors="replace")
    text = normalize_text(text)
    return ParseResult(content=text)
