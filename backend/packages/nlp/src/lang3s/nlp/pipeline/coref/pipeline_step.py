"""In-document coreference resolution pipeline step.

Delegates every document to the shared ``HybridCorefPipeline``: the deterministic Stanford sieves, the ``fastcoref``
neural coreference backend (``biu-nlp/f-coref`` by default) and Cluster-Aware Hobbs run over one shared cluster state.
"""

from collections.abc import Iterable

from ..typedefs import PipelineDocument
from .hybrid import get_hybrid_coref_pipeline


def coref_pipeline_step(
    docs: list[PipelineDocument],
    tasks: Iterable[str] | None = None,
) -> None:
    """Run in-document coreference resolution on each supplied document.

    Args:
        docs: List of pipeline documents or core documents to process.
        tasks: Optional filter for specific downstream tasks.
    """
    pipeline = get_hybrid_coref_pipeline()
    for doc in docs:
        pipeline.run(doc.document)


def warmup_coref() -> None:
    """Preload the hybrid coreference pipeline (and its neural backend) into memory."""
    get_hybrid_coref_pipeline()


coref_pipeline_step.warmup = warmup_coref  # type: ignore


__all__ = [
    "coref_pipeline_step",
]
