from collections.abc import Generator, Iterable
from dataclasses import dataclass
from typing import Protocol, runtime_checkable

from lang3s.core.schema import File

from ..embedding import EmbeddingResult
from ..schema import Document


@dataclass
class PiplelineDocument:
    document: Document
    embedding: EmbeddingResult


class PipelineStep(Protocol):
    def __call__(
        self,
        docs: list[PiplelineDocument],
        tasks: Iterable[str] | None,
    ) -> None: ...


@runtime_checkable
class Warmupable(Protocol):
    def warmup(self) -> None: ...


class Pipeline(Protocol):
    def __call__(
        self,
        files: Iterable[File],
        tasks: Iterable[str] | None = None,
        batch_size: int = 1,
        max_workers: int = 1,
    ) -> Generator[list[Document], None, None]: ...

    def warmup(self, language: str = "en") -> None: ...
