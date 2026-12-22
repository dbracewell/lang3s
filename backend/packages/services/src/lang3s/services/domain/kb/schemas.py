"""Request and response schemas for Knowledge Base browse, profile, and event endpoints."""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, Field

from lang3s.services.common.schemas import PaginatedQuery, PaginatedResponse

MAX_KB_NODES = 25
_ONTOLOGY_NODE_PATH_PATTERN = r"^[A-Za-z0-9_-]+(\.[A-Za-z0-9_-]+)*$"
_ONTOLOGY_NODE_PATH_MAX_LENGTH = 255

type KBOntologyNodePath = Annotated[
    str,
    Field(min_length=1, max_length=_ONTOLOGY_NODE_PATH_MAX_LENGTH, pattern=_ONTOLOGY_NODE_PATH_PATTERN),
]

type KBEntityOrderBy = Literal["mention_count", "document_count", "canonical_name"]
type KBEventRole = Literal["agent", "patient", "complement", "location", "time"]


class KBEntityListQuery(PaginatedQuery):
    """Query parameters for ``GET /kb/entities``."""

    search: str | None = Field(default=None, max_length=255)
    nodes: list[KBOntologyNodePath] | None = Field(default=None, max_length=MAX_KB_NODES)
    order_by: KBEntityOrderBy = "mention_count"


class KBEntitySummary(BaseModel):
    """Summary representation of a Knowledge Base entity returned in list views."""

    id: int
    canonical_name: str
    ontology_path: str
    ontology_name: str
    color: str | None = None
    aliases: list[str] = Field(default_factory=list)
    mention_count: int
    document_count: int


class KBEntityListResponse(PaginatedResponse[KBEntitySummary]):
    """Paginated response for ``GET /kb/entities``."""


class KBCoOccurringEntity(BaseModel):
    """A KB entity that co-occurs in sentences with the inspected entity."""

    id: int
    canonical_name: str
    ontology_path: str
    ontology_name: str
    color: str | None = None
    shared_sentence_count: int


class KBLinkedDocument(BaseModel):
    """A document containing mentions of the inspected KB entity."""

    document_id: str
    title: str
    mention_count: int


class KBSampleSentence(BaseModel):
    """A sample sentence containing a mention of the inspected KB entity."""

    sentence_id: str
    document_id: str
    document_title: str
    content: str


class KBEntityProfile(KBEntitySummary):
    """Detailed Knowledge Base entity profile returned by ``GET /kb/entities/{kb_id}``."""

    type_counts: dict[str, int] = Field(default_factory=dict)
    co_occurring_entities: list[KBCoOccurringEntity] = Field(default_factory=list)
    linked_documents: list[KBLinkedDocument] = Field(default_factory=list)
    sample_sentences: list[KBSampleSentence] = Field(default_factory=list)


class KBEntityEventItem(BaseModel):
    """An event in which a mention linked to a KB entity participates as an argument."""

    event_id: str
    predicate: str
    event_type: str
    role: KBEventRole
    mention_id: str
    mention_text: str
    sentence_id: str
    sentence_content: str
    document_id: str


class KBEntityEventListResponse(PaginatedResponse[KBEntityEventItem]):
    """Paginated response for ``GET /kb/entities/{kb_id}/events``."""
