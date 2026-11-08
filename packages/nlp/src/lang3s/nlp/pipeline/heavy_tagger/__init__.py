from collections.abc import Iterable

from ..typedefs import PiplelineDocument
from .multi_task_transformer import MultiTaskTransformer
from .tagger import heavy_tagger


def heavy_tagger_step(
    docs: list[PiplelineDocument],
    tasks: Iterable[str] | None = None,
) -> None:
    """Apply the heavy tagger to each document and its embeddings."""
    for pdoc in docs:
        heavy_tagger.tag(
            doc=pdoc.document,
            embeddings=pdoc.embedding,
            tasks=tasks,
        )


def warmup_heavy_tagger() -> None:
    """Preloads the MultiTaskTransformer singleton into memory."""
    MultiTaskTransformer()


heavy_tagger_step.warmup = warmup_heavy_tagger  # type: ignore
