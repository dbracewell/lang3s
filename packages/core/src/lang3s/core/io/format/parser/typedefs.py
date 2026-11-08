from dataclasses import dataclass, field
from typing import Any, Protocol


@dataclass(kw_only=True)
class ParseResult[T]:
    """Parsed content and its associated metadata."""
    content: T
    metadata: dict[str, Any] = field(default_factory=dict)


class Parser(Protocol):
    """Protocol for functions that parse encoded text."""
    def __call__[T](self, text: str | bytes, encoding: str | None = None) -> ParseResult[T]: ...
