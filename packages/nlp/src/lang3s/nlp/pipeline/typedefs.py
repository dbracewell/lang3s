from collections.abc import Generator, Iterable
from dataclasses import dataclass
from typing import Protocol, runtime_checkable

from lang3s.core.schema import File

from ..embedding import EmbeddingResult
from ..schema import Document


@dataclass
class PiplelineDocument:
    """A document paired with the embeddings used by pipeline steps."""
    document: Document
    embedding: EmbeddingResult


class PipelineStep(Protocol):
    """Protocol for a step that mutates a batch of pipeline documents."""
    def __call__(
        self,
        docs: list[PiplelineDocument],
        tasks: Iterable[str] | None,
    ) -> None: ...


@runtime_checkable
class Warmupable(Protocol):
    """Protocol for a component that can preload its resources."""
    def warmup(self) -> None: ...


class Pipeline(Protocol):
    """Protocol for a batched file-processing pipeline."""
    def __call__(
        self,
        files: Iterable[File],
        tasks: Iterable[str] | None = None,
        batch_size: int = 1,
        max_workers: int = 1,
    ) -> Generator[list[Document], None, None]: ...

    def warmup(self, language: str = "en") -> None: ...
