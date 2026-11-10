"""In-document coreference resolution pipeline step.

Coordinates neural candidate ranking for nominal and proper noun mentions
with Hobbs' syntactic constituent algorithm for pronominal resolution.
"""

from collections.abc import Iterable

from lang3s.nlp.schema import Document

from ..typedefs import PiplelineDocument
from .hobbs import get_hobbs_coref_model
from .indoc_coref import get_in_document_coref_model


def coref_pipeline_step(
    docs: list[PiplelineDocument] | list[Document],
    tasks: Iterable[str] | None = None,
) -> None:
    """Run in-document coreference resolution on each supplied document.

    Applies the neural pairwise ranker and nominal sieve followed by Hobbs'
    algorithm to resolve pronoun references.

    Args:
        docs: List of pipeline documents or core documents to process.
        tasks: Optional filter for specific downstream tasks.
    """
    model = get_in_document_coref_model()
    for doc in docs:
        actual_doc = doc.document if isinstance(doc, PiplelineDocument) else doc
        model.perform_coref(actual_doc)


def warmup_coref() -> None:
    """Preload the neural coreference ranker and Hobbs model into memory."""
    get_in_document_coref_model()
    get_hobbs_coref_model()


coref_pipeline_step.warmup = warmup_coref  # type: ignore


__all__ = [
    "coref_pipeline_step",
]
