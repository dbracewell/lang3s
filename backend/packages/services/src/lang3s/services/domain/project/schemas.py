"""Request and response models for projects, and the format in which their criteria are saved."""

import datetime
import uuid
from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field

from lang3s.services.common.schemas import PaginatedQuery, PaginatedResponse
from lang3s.services.domain.search.schemas import (
    MAX_SEARCH_CRITERIA,
    DocumentCriterion,
    KBEntityCriterion,
    SimilarDocumentCriterion,
    SimilarSentenceCriterion,
    TextCriterion,
    TopicCriterion,
)

MAX_PROJECT_NAME_LENGTH = 100
MAX_PROJECT_DESCRIPTION_LENGTH = 2000
MAX_DOCUMENTS_PER_REQUEST = 1000

type DecidedState = Literal["selected", "rejected"]
"""Whether a document is part of a project, or is not and is not offered again. All others are undecided."""

_MIN_INTEGER = -(2**31)
_MAX_INTEGER = 2**31 - 1


def _require_text(value: str) -> str:
    if not value.strip():
        raise ValueError("must not be only whitespace")
    return value


def _require_no_nul(value: str) -> str:
    if "\x00" in value:
        raise ValueError("must not contain NUL characters")
    return value


def _require_storable(criterion: DocumentCriterion) -> DocumentCriterion:
    """Refuse values that Postgres does not accept. Search treats them as examples that do not exist."""
    for value in criterion.model_dump().values():
        if isinstance(value, str):
            _require_no_nul(value)
    if isinstance(criterion, KBEntityCriterion) and not _MIN_INTEGER <= criterion.kb_entity_id <= _MAX_INTEGER:
        raise ValueError("kb_entity_id is out of range")
    return criterion


ProjectName = Annotated[
    str,
    Field(min_length=1, max_length=MAX_PROJECT_NAME_LENGTH),
    AfterValidator(_require_text),
    AfterValidator(_require_no_nul),
]
ProjectDescription = Annotated[str, Field(max_length=MAX_PROJECT_DESCRIPTION_LENGTH), AfterValidator(_require_no_nul)]
ProjectCriteria = Annotated[
    list[Annotated[DocumentCriterion, AfterValidator(_require_storable)]],
    Field(min_length=1, max_length=MAX_SEARCH_CRITERIA),
]


class ProjectCreateRequest(BaseModel):
    """Body of ``POST /projects``."""

    name: ProjectName
    description: ProjectDescription = ""
    criteria: ProjectCriteria


class ProjectUpdateRequest(BaseModel):
    """Body of ``PATCH /projects/{project_id}``. Fields that are not in it stay as they are."""

    # The defaults only make the fields optional, and are never saved. As factories they are not in the API schema.
    # Otherwise the generated client would send them in place of omitted fields.
    name: ProjectName = Field(default_factory=str)
    description: ProjectDescription = Field(default_factory=str)
    criteria: ProjectCriteria = Field(default_factory=list)


class SavedKBEntityCriterion(KBEntityCriterion):
    """An entity, with what finds it again after a KB rebuild."""

    name: str
    ontology_path: str


class SavedDocumentCriterion(SimilarDocumentCriterion):
    """A document, with the title to show after it is deleted."""

    name: str


class SavedSentenceCriterion(SimilarSentenceCriterion):
    """A sentence, with what finds it again after its document is annotated again. ``name`` is its text."""

    document_id: str
    name: str


SavedCriterion = Annotated[
    TextCriterion | TopicCriterion | SavedKBEntityCriterion | SavedDocumentCriterion | SavedSentenceCriterion,
    Field(discriminator="type"),
]
"""A criterion as it is stored in ``projects.criteria``."""


class _ProjectCriterion(BaseModel):
    """What a project returns for every criterion: ``name`` is its name, title or text.

    If its example no longer exists, it is ``missing``, and has the id and name that were saved.
    """

    # Responses always have all fields, so clients need not handle absent ones.
    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    name: str
    missing: bool


class ProjectTextCriterion(_ProjectCriterion, TextCriterion):
    """A text to search for. It is never missing."""


class ProjectTopicCriterion(_ProjectCriterion, TopicCriterion):
    """A topic of a project."""


class ProjectKBEntityCriterion(_ProjectCriterion, KBEntityCriterion):
    """An entity of a project, with its current id."""


class ProjectSimilarDocumentCriterion(_ProjectCriterion, SimilarDocumentCriterion):
    """An example document of a project."""


class ProjectSimilarSentenceCriterion(_ProjectCriterion, SimilarSentenceCriterion):
    """An example sentence of a project, with its current id."""

    document_id: str


ProjectCriterion = Annotated[
    ProjectTextCriterion
    | ProjectTopicCriterion
    | ProjectKBEntityCriterion
    | ProjectSimilarDocumentCriterion
    | ProjectSimilarSentenceCriterion,
    Field(discriminator="type"),
]


class ProjectSummary(BaseModel):
    """A project in a list."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    description: str
    created_at: datetime.datetime
    updated_at: datetime.datetime
    criteria_count: int
    selected_count: int
    rejected_count: int


class Project(ProjectSummary):
    """A project with its criteria, in the order in which they were saved."""

    criteria: list[ProjectCriterion]


class ProjectListResponse(PaginatedResponse[ProjectSummary]):
    """One page of projects, most recently changed first, with paging totals and cursors."""


class ProjectDocumentsUpdateRequest(BaseModel):
    """Body of ``PUT /projects/{project_id}/documents``."""

    document_ids: Annotated[list[str], Field(min_length=1, max_length=MAX_DOCUMENTS_PER_REQUEST)]
    state: DecidedState | Literal["undecided"]


class ProjectMatchesUpdateRequest(BaseModel):
    """Body of ``PUT /projects/{project_id}/matches``."""

    state: DecidedState


class ProjectDocumentsUpdateResponse(BaseModel):
    """The number of documents whose state changed."""

    changed: int


class ProjectDocumentListQuery(PaginatedQuery):
    """Query parameters for ``GET /projects/{project_id}/documents``."""

    state: DecidedState


class ProjectDocument(BaseModel):
    """A document that was selected or rejected for a project, and when it got this state."""

    model_config = ConfigDict(from_attributes=True)

    id: str
    title: str
    decided_at: datetime.datetime


class ProjectDocumentListResponse(PaginatedResponse[ProjectDocument]):
    """One page of documents, most recently decided first, with paging totals and cursors."""
