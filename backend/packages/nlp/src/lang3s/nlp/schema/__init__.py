"""Core NLP data models, document structures, annotation types, and metadata schemas.

Provides foundational schemas for text representation:
- `Document`: Top-level document container holding text, metadata, and weak references.
- `Text`: Root text container indexing tokens, sentences, entities, and semantic embeddings.
- `TextAnnotation`: Typed span annotations (tokens, sentences, named entities, noun chunks).
- `AnnotationTypes`: Standard annotation type identifier strings.
- `Metadata`: Enumeration of recognized metadata keys (POS, lemma, dependency relations, coref).
- `Event`: Semantic event structure with trigger, agent, patient, time, and location roles.
- `format_source` / `source_component`: Build and split annotation sources of the form ``component@version``.
- `mean_token_embedding`: The plain mean of a span's token embeddings.
"""

from ._embedding import mean_token_embedding
from ._source import format_source, source_component
from .annotation_types import AnnotationTypes
from .metadata import Metadata
from .text import Document, Event, Text, TextAnnotation

__all__ = [
    "AnnotationTypes",
    "Metadata",
    "Text",
    "TextAnnotation",
    "Document",
    "Event",
    "format_source",
    "source_component",
    "mean_token_embedding",
]
