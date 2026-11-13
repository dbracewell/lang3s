"""Type definitions and protocols for text and document parsers.

Defines the generic `ParseResult` dataclass that bundles extracted content
with extracted metadata (e.g., page titles, hyperlinks, meta tags), and
specifies the `Parser` protocol.
"""

from dataclasses import dataclass, field
from typing import Any, Protocol


@dataclass(kw_only=True)
class ParseResult[T]:
    """Container holding parsed content alongside extracted metadata.

    Attributes:
        content: The cleaned, normalized content extracted from the document.
        metadata: Key-value dictionary containing document metadata (e.g. titles, URLs, tags).
    """

    content: T
    metadata: dict[str, Any] = field(default_factory=dict)


class Parser(Protocol):
    """Structural typing protocol for document parser functions.

    Parsers take raw or encoded text/bytes and return a `ParseResult` holding
    the parsed output and any associated metadata.
    """

    def __call__[T](self, text: str | bytes, encoding: str | None = None) -> ParseResult[T]:
        """Parse raw or encoded text.

        Args:
            text: Raw string or binary content of the document.
            encoding: Optional character encoding if `text` is bytes or base64.

        Returns:
            A `ParseResult` containing the extracted content and metadata.
        """
        ...
