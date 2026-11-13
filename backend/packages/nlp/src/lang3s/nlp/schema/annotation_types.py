"""Annotation type enumerations for linguistic and semantic spans.

Defines standardized string constants used to categorize `TextAnnotation` objects
throughout parsing, entity tagging, chunking, and semantic analysis pipelines.
"""

from enum import StrEnum


class AnnotationTypes(StrEnum):
    """Names of the supported linguistic and semantic annotation types.

    Attributes:
        TOKEN: Individual word or punctuation token.
        SENTENCE: Sentence-level span.
        ENTITY: Named entity recognition (NER) mention span.
        PHRASE_CHUNK: Syntactic phrase chunk (e.g. VP, PP).
        NOUN_CHUNK: Base noun phrase chunk (NP).
        EVENT: Semantic event predicate / trigger span.
        SENSE: Word sense disambiguation tag.
    """

    TOKEN = "token"
    SENTENCE = "sentence"
    ENTITY = "entity"
    PHRASE_CHUNK = "phrase_chunk"
    NOUN_CHUNK = "noun_chunk"
    EVENT = "event"
    SENSE = "sense"
