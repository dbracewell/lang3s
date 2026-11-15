from __future__ import annotations

import uuid

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    RootModel,
)

from .models import DataType, MetadataSource


class _GlobalMetadataBase(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    source: MetadataSource
    name: str
    data_type: DataType
    formatter: str | None = None
    links_to_document_id: bool = False
    links_to_metadata_id: uuid.UUID | None = None
    linked_to: GlobalMetadata | None = None


class GlobalMetadata(_GlobalMetadataBase):
    id: uuid.UUID | None = None


class GlobalMetadataList(BaseModel):
    items: list[GlobalMetadata] = Field(default_factory=list)


class GlobalMetadataLinkedSource(_GlobalMetadataBase):
    id: uuid.UUID
    linked_name: str | None = None
    linked_source: MetadataSource | None = None


class GlobalMetadataBySource(BaseModel):
    documents: dict[str, GlobalMetadataLinkedSource]
    annotations: dict[str, GlobalMetadataLinkedSource]
    sentences: dict[str, GlobalMetadataLinkedSource]


class GlobalMetadataAvailable(BaseModel):
    source: MetadataSource
    key: str


class GlobalMetadataAvailableList(RootModel[list[GlobalMetadataAvailable]]):
    pass


class GlobalMetadataUpdate(BaseModel):
    id: uuid.UUID | None = None
    source: MetadataSource | None = None
    name: str | None = None
    data_type: DataType | None = None
    formatter: str | None = None
    links_to_document_id: bool | None = None
    links_to_metadata_id: uuid.UUID | None = None
