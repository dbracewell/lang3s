"""Request and response models for search."""

from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, Field

from lang3s.services.common.schemas import PaginatedQuery, PaginatedResponse
from lang3s.services.domain.kb.schemas import KBEntitySummary

MAX_SEARCH_QUERY_LENGTH = 500
MAX_SEARCH_CRITERIA = 20

type SearchMode = Literal["hybrid", "keyword", "semantic"]
"""Whether to search by keyword, by meaning, or both."""

type SearchMatch = Literal["keyword", "semantic"]
"""How a sentence matched."""


def _require_text(value: str) -> str:
    if not value.strip():
        raise ValueError("must not be only whitespace")
    return value


SearchText = Annotated[str, Field(min_length=1, max_length=MAX_SEARCH_QUERY_LENGTH), AfterValidator(_require_text)]


class SentenceSearchQuery(PaginatedQuery):
    """Query parameters for ``GET /search/sentences``, ``GET /search/kb-entities`` and ``GET /search/topics``."""

    q: SearchText
    mode: SearchMode = "hybrid"


class TextRange(BaseModel):
    """A part of a text, as offsets in Unicode code points. ``end`` is exclusive."""

    start: int
    end: int


class SentenceSearchItem(BaseModel):
    """A sentence that matched. ``ranges`` are its keyword matches, and empty for a match by meaning only."""

    id: str
    document_id: str
    document_title: str
    text: str
    score: float
    matched_by: list[SearchMatch]
    ranges: list[TextRange]


class SentenceSearchResponse(PaginatedResponse[SentenceSearchItem]):
    """One page of sentences, best match first, with paging totals and cursors."""


class _Criterion(BaseModel):
    """A condition on documents. If any criteria are required, only documents that match all of those are returned."""

    required: bool = False


class TextCriterion(_Criterion):
    """Matches documents with a sentence that matches ``q``, which has the syntax of ``GET /search/sentences``."""

    type: Literal["text"]
    q: SearchText
    mode: SearchMode = "hybrid"


class TopicCriterion(_Criterion):
    """Matches documents with a sentence that is assigned to a topic with exactly this name."""

    type: Literal["topic"]
    name: str


class KBEntityCriterion(_Criterion):
    """Matches documents that mention the entity."""

    type: Literal["kb_entity"]
    kb_entity_id: int


class SimilarDocumentCriterion(_Criterion):
    """Matches documents that are similar to this one."""

    type: Literal["similar_document"]
    document_id: str


class SimilarSentenceCriterion(_Criterion):
    """Matches documents with a sentence that is similar to this one."""

    type: Literal["similar_sentence"]
    sentence_id: str


DocumentCriterion = Annotated[
    TextCriterion | TopicCriterion | KBEntityCriterion | SimilarDocumentCriterion | SimilarSentenceCriterion,
    Field(discriminator="type"),
]


class DocumentSearchRequest(PaginatedQuery):
    """Body of ``POST /search/documents``."""

    criteria: Annotated[list[DocumentCriterion], Field(min_length=1, max_length=MAX_SEARCH_CRITERIA)]


class DocumentSearchSentence(BaseModel):
    """A sentence that matched ``criteria``, given by position. ``ranges`` are its keyword matches."""

    id: str
    text: str
    criteria: list[int]
    ranges: list[TextRange]


class DocumentSearchItem(BaseModel):
    """A document that matched the criteria at the positions ``matched``, with up to 3 of the matching sentences."""

    id: str
    title: str
    score: float
    matched: list[int]
    sentences: list[DocumentSearchSentence]


class DocumentSearchResponse(PaginatedResponse[DocumentSearchItem]):
    """One page of documents, best match first. ``missing`` are the positions of criteria whose example is unknown."""

    missing: list[int]


class KBEntitySearchItem(KBEntitySummary):
    """An entity that matched. ``matched_name`` is its name or alias that did, or None for a match by meaning only."""

    matched_name: str | None


class KBEntitySearchResponse(PaginatedResponse[KBEntitySearchItem]):
    """One page of entities, best match first, with paging totals and cursors."""


class TopicSearchItem(BaseModel):
    """A topic name that matched, and the number of different documents that have it."""

    name: str
    document_count: int


class TopicSearchResponse(PaginatedResponse[TopicSearchItem]):
    """One page of topic names, best match first, with paging totals and cursors."""
