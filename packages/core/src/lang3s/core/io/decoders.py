"""Binary and text decoding utilities.

Provides functions to decode raw binary or Base64-encoded content, handling
text-based MIME types with automatic UTF-8 decoding and Latin-1 fallback.
"""

import base64

# Default character encoding used when decoding text-based content
DEFAULT_ENCODING: str = "utf-8"


def base64_decoder(
    content: str | bytes,
    encoding: str | None,
    mime_type: str,
) -> str | bytes:
    """Decode raw or Base64-encoded content into text or binary based on MIME type.

    If `encoding` specifies "base64" (case-insensitive), the content is first
    base64-decoded into raw bytes.

    If the resulting content is bytes and `mime_type` starts with "text" (e.g. `text/plain`,
    `text/html`, `text/markdown`), the content is decoded into a string using the provided
    `encoding` (or UTF-8 by default). If decoding fails with `UnicodeDecodeError`, it falls
    back to `latin1` to ensure loss-free decoding of all byte values.

    Args:
        content: The input string or bytes payload to decode.
        encoding: Optional source encoding label (e.g., "base64", "utf-8", "latin1").
        mime_type: MIME type string used to determine whether string conversion is required.

    Returns:
        The decoded payload, either as a `str` (for text MIME types) or `bytes` (for binary).
    """
    # Check if base64 decoding is requested
    is_base_64: bool = encoding is not None and encoding.lower() == "base64"
    if is_base_64:
        content = base64.b64decode(content)

    # Convert bytes to string for text-based MIME types
    if isinstance(content, bytes) and mime_type.lower().startswith("text"):
        effective_encoding = DEFAULT_ENCODING
        if not is_base_64 and encoding:
            effective_encoding = encoding
        try:
            return content.decode(effective_encoding)
        except UnicodeDecodeError:
            # Fallback to Latin-1 which maps all 256 bytes directly without decode error
            return content.decode("latin1")

    return content
