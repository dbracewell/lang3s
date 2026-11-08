from .typedefs import ParseResult


def parse[T](
    *,
    mime_type: str,
    text: str | bytes,
    encoding: str | None = None,
) -> ParseResult[T]:
    """Parse text using the parser registered for its MIME type."""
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
