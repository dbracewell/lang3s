from lang3s.services.common.schemas import PaginatedResponse
from pydantic import BaseModel


class DocumentInfo(BaseModel):
    id: str
    title: str
    snippet: str


class DocumentListResponse(PaginatedResponse[DocumentInfo]):
    pass
