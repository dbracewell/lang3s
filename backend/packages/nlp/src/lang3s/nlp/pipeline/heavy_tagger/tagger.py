"""Heavy tagger application service converting multitask outputs into Document annotations."""

from __future__ import annotations

from typing import TYPE_CHECKING, Iterable

from lang3s.core.extra.typing import SingletonMeta
from lang3s.nlp.schema import format_source, mean_token_embedding

from ..versioning import package_version
from .multi_task_transformer import MultiTaskTransformer

if TYPE_CHECKING:
    from lang3s.nlp.embedding import EmbeddingResult
    from lang3s.nlp.schema import Document, TextAnnotation

    from .typedefs import TokenLabelResult


class HeavyTagger(metaclass=SingletonMeta):
    """Apply multitask predictions as document annotations.

    Runs MultiTaskTransformer inference using precomputed sentence/token
    embeddings, adding sentence-level metadata (value, source, confidence)
    or span TextAnnotations to the Document.
    """

    def __init__(self) -> None:
        """Initialize the underlying MultiTaskTransformer."""
        self.transformer = MultiTaskTransformer()

    def tag(
        self,
        doc: Document,
        embeddings: EmbeddingResult,
        tasks: Iterable[str] | None,
    ) -> None:
        """Add sentence metadata and token-span annotations for selected tasks.

        Args:
            doc: Target Document to annotate.
            embeddings: Precomputed EmbeddingResult corresponding to the document text.
            tasks: Optional collection of task names to run.
        """
        tagger = MultiTaskTransformer()
        outputs = tagger.forward(
            embeddings,
            language=doc.language,
            tasks=tasks,
        )

        for source_name, output in outputs.items():
            if output.task_type.is_sentence_level():
                for label_tuple, sentence in zip(output.labels, doc.text.sentences):
                    label, prob = label_tuple
                    if label and len(label) > 0:
                        sentence[output.annotation_type] = {
                            "value": label,
                            "source": source_name,
                            "confidence": prob,
                        }

            else:
                all_labels: TokenLabelResult = output.labels  # type: ignore
                for sentence, sentence_labels in zip(doc.text.sentences, all_labels):
                    for label, start, end in sentence_labels:
                        self._add_token_span(
                            start=start,
                            end=end,
                            sentence=sentence,
                            annotation_type=output.annotation_type,
                            source_name=source_name,
                            label=label,
                            doc=doc,
                        )

    def _add_token_span(
        self,
        start: int | None,
        end: int,
        doc: Document,
        sentence: TextAnnotation,
        annotation_type: str,
        source_name: str,
        label: str | None,
    ) -> None:
        """Helper to create and attach a span TextAnnotation to document text."""
        if start is not None and label:
            span_tokens = sentence.tokens[start:end]
            doc.text.add_annotation(
                content=" ".join([t.content for t in span_tokens]),
                start=start + sentence.start,
                end=end + sentence.start,
                sentence_index=sentence.sentence_index,
                type_=annotation_type,
                source=format_source(source_name, package_version()),
                value=label,
                embedding=mean_token_embedding(span_tokens),
            )


heavy_tagger = HeavyTagger()
