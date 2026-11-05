from dataclasses import dataclass, field
from typing import Any, Protocol


@dataclass(kw_only=True)
class ParseResult[T]:
    content: T
    metadata: dict[str, Any] = field(default_factory=dict)


class Parser(Protocol):
    def __call__[T](self, text: str | bytes, encoding: str | None = None) -> ParseResult[T]: ...
