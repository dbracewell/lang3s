"""Core NLP data models, document structures, annotation types, and metadata schemas.

Provides foundational schemas for text representation:
- `Document`: Top-level document container holding text, metadata, and weak references.
- `Text`: Root text container indexing tokens, sentences, entities, and semantic embeddings.
- `TextAnnotation`: Typed span annotations (tokens, sentences, named entities, noun chunks).
- `AnnotationTypes`: Standard annotation type identifier strings.
- `Metadata`: Enumeration of recognized metadata keys (POS, lemma, dependency relations, coref).
- `Event`: Semantic event structure with trigger, agent, patient, time, and location roles.
"""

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
]
