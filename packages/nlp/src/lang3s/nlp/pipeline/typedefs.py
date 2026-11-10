"""Pipeline type definitions, protocols, and intermediate container schemas.

Defines the core protocols structuring the multi-stage document processing pipeline:
- `PiplelineDocument`: Bundles a `Document` with its precomputed token and sentence embeddings.
- `PipelineStep`: Protocol for pipeline components operating on batches of documents.
- `Warmupable`: Protocol for components that can preload neural network weights.
- `Pipeline`: Protocol for end-to-end callable pipelines converting `File` inputs to `Document` outputs.
"""

from collections.abc import Generator, Iterable
from dataclasses import dataclass
from typing import Protocol, runtime_checkable

from lang3s.core.schema import File

from ..embedding import EmbeddingResult
from ..schema import Document


@dataclass
class PiplelineDocument:
    """Intermediate pipeline container pairing a Document with its contextualized embeddings.

    Attributes:
        document: The `Document` being enriched with annotations and metadata.
        embedding: Dense token and sentence embeddings computed for the document.
    """

    document: Document
    embedding: EmbeddingResult


class PipelineStep(Protocol):
    """Protocol for a modular pipeline stage mutating a batch of pipeline documents in place."""

    def __call__(
        self,
        docs: list[PiplelineDocument],
        tasks: Iterable[str] | None,
    ) -> None:
        """Execute the pipeline stage across the batch of documents.

        Args:
            docs: Batch of `PiplelineDocument` instances to mutate.
            tasks: Optional subset of sub-task identifiers to execute.
        """
        ...


@runtime_checkable
class Warmupable(Protocol):
    """Protocol for pipeline components that support preloading neural models and caches into memory."""

    def warmup(self) -> None:
        """Preload models, weights, and caches into memory."""
        ...


class Pipeline(Protocol):
    """Protocol for an end-to-end executable document processing pipeline."""

    def __call__(
        self,
        files: Iterable[File],
        tasks: Iterable[str] | None = None,
        batch_size: int = 1,
        max_workers: int = 1,
    ) -> Generator[list[Document], None, None]:
        """Process an iterable stream of raw files and yield enriched `Document` batches.

        Args:
            files: Ingested file objects to process.
            tasks: Optional sub-task filters passed to pipeline steps.
            batch_size: Number of documents to group into each processing batch.
            max_workers: Concurrency level (threads or subprocesses).

        Yields:
            Batches of fully processed `Document` objects.
        """
        ...

    def warmup(self, language: str = "en") -> None:
        """Preload core models and pipeline step weights for a given language.

        Args:
            language: ISO language code (defaults to 'en').
        """
        ...
