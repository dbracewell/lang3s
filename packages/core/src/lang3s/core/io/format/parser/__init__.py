"""Document parser dispatcher and unified parsing entry point.

Directs incoming documents to appropriate parsers based on their MIME type
(e.g., plain text, markdown, HTML).
"""

from .typedefs import ParseResult


def parse[T](
    *,
    mime_type: str,
    text: str | bytes,
    encoding: str | None = None,
) -> ParseResult[T]:
    """Parse text or binary document content using the parser mapped to its MIME type.

    Dispatches to:
    - `text/plain`, `text`: `plain_text_parser`
    - `text/markdown`, `text/x-markdown`: `markdown_parser`
    - `text/html`, `text/x-html`: `html_parser`

    Args:
        mime_type: MIME media type string identifying the document format.
        text: Raw document text or byte content.
        encoding: Optional encoding descriptor (e.g., "base64", "utf-8").

    Returns:
        A `ParseResult[T]` containing parsed content and extracted metadata.

    Raises:
        NotImplementedError: If no parser is registered for the specified MIME type.
    """
    mime_type = mime_type.lower()
    if mime_type in ("text/plain", "text"):
        from .text.plain_text_parser import plain_text_parser

        return plain_text_parser(text, encoding=encoding)  # type: ignore
    elif mime_type in ("text/markdown", "text/x-markdown"):
        from .text.markdown_parser import markdown_parser

        return markdown_parser(text, encoding=encoding)  # type: ignore
    elif mime_type in ("text/html", "text/x-html"):
        from .text.html_parser import html_parser

        return html_parser(text, encoding=encoding)  # type: ignore
    else:
        raise NotImplementedError(f"Parser for mimetype '{mime_type}' is not implemented.")
