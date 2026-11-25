from pydantic import BaseModel

from lang3s.services.common.schemas import PaginatedResponse


class DocumentInfo(BaseModel):
    id: str
    title: str
    snippet: str


class DocumentListResponse(PaginatedResponse[DocumentInfo]):
    pass
