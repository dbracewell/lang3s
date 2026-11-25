"""Plain text parser with Base64 decoding and Unicode normalization.

Handles decoding of raw bytes or Base64-encoded strings, falls back to UTF-8
with replacement characters, and applies standard text normalization.
"""

from lang3s.core.io.decoders import base64_decoder
from lang3s.core.normalizers import normalize_text

from ..typedefs import ParseResult


def plain_text_parser(
    text: str | bytes,
    encoding: str | None = None,
) -> ParseResult[str]:
    """Decode, normalize, and wrap plain text into a ParseResult.

    Steps:
    1. Returns empty `ParseResult` if input is empty or None.
    2. Decodes Base64 payloads if `encoding="base64"`.
    3. Decodes binary bytes to UTF-8 string (with replacement chars on errors).
    4. Applies `normalize_text` to unescape HTML entities, strip zero-width chars,
       normalize Unicode NFC, and collapse whitespace.

    Args:
        text: Raw or Base64-encoded string or bytes.
        encoding: Optional encoding descriptor (e.g., "base64", "utf-8").

    Returns:
        `ParseResult[str]` containing the cleaned string content.
    """
    if not text:
        return ParseResult(content="")

    # Decode base64 if specified
    text = base64_decoder(text, encoding=encoding, mime_type="text/plain")

    # Ensure bytes are decoded to a valid string
    if isinstance(text, bytes):
        text = text.decode(encoding or "utf-8", errors="replace")

    # Normalize text representation
    text = normalize_text(text)
    return ParseResult(content=text)
