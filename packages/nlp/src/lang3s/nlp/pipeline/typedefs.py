from collections.abc import Generator
from typing import Protocol

from lang3s.core.schema import File

from ..schema import Document


class PipelineStep(Protocol):
    def __call__(self, doc: Document) -> None: ...


class Pipeline(Protocol):
    def __call__(
        self,
        files: list[File],
        batch_size: int = 1,
        max_workers: int = 1,
    ) -> Generator[list[Document], None, None]: ...
