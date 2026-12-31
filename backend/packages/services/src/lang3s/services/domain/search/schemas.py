"""Request and response models for search."""

from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, Field

from lang3s.services.common.schemas import PaginatedQuery, PaginatedResponse

MAX_SEARCH_QUERY_LENGTH = 500

type SearchMode = Literal["hybrid", "keyword", "semantic"]
"""Whether to search by keyword, by meaning, or both."""

type SearchMatch = Literal["keyword", "semantic"]
"""How a sentence matched."""


def _require_text(value: str) -> str:
    if not value.strip():
        raise ValueError("must not be only whitespace")
    return value


class SentenceSearchQuery(PaginatedQuery):
    """Query parameters for ``GET /search/sentences``."""

    q: Annotated[str, Field(min_length=1, max_length=MAX_SEARCH_QUERY_LENGTH), AfterValidator(_require_text)]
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
