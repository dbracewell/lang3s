from typing import Annotated, Any, Literal, Self

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, model_validator

from lang3s.core.schema import MAX_DOC_ID_LENGTH
from lang3s.services.common.schemas import PaginatedQuery, PaginatedResponse

MAX_REANNOTATE_DOCUMENT_IDS = 10_000
MAX_REANNOTATE_NOTE_LENGTH = 500
MAX_TOPIC_FILTER_LENGTH = 255

type ReannotateDocumentId = Annotated[str, Field(min_length=1, max_length=MAX_DOC_ID_LENGTH)]



def _require_json_true(value: Any) -> Any:
    # Literal[True] alone would also accept 1 and 1.0, since they compare equal to True.
    if value is not True:
        raise ValueError("must be true")
    return value


type ReannotateReason = Literal["model_upgrade", "new_model", "ontology_change", "other"]


class DocumentInfo(BaseModel):
    id: str
    title: str
    snippet: str


class DocumentListQuery(PaginatedQuery):
    """Query parameters for ``GET /doc``. A document must match every filter given."""

    topic: str | None = Field(default=None, min_length=1, max_length=MAX_TOPIC_FILTER_LENGTH)
    kb_id: int | None = Field(default=None, ge=1)


class DocumentListResponse(PaginatedResponse[DocumentInfo]):
    pass


class DocumentsDeleteAllResponse(BaseModel):
    """The number of documents ``DELETE /documents`` deleted."""

    deleted: int


class ReannotateRequest(BaseModel):
    """Start a reannotation of either the listed documents or (``all: true``) every stored document."""

    model_config = ConfigDict(extra="forbid")

    document_ids: (
        Annotated[list[ReannotateDocumentId], Field(min_length=1, max_length=MAX_REANNOTATE_DOCUMENT_IDS)] | None
    ) = None
    # Only the JSON literal ``true``: no coercion from strings or numbers.
    all: Annotated[Literal[True], BeforeValidator(_require_json_true)] | None = None
    reason: ReannotateReason
    note: Annotated[str, Field(max_length=MAX_REANNOTATE_NOTE_LENGTH)] | None = None

    @model_validator(mode="after")
    def _check_selection(self) -> Self:
        if (self.document_ids is None) == (self.all is None):
            raise ValueError("give exactly one of document_ids or all")
        if self.document_ids is not None and len(set(self.document_ids)) != len(self.document_ids):
            raise ValueError("document_ids must be unique")
        return self
