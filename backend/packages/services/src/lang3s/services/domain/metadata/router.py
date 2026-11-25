import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, status

from lang3s.services.common.deps import DBSessionDep
from lang3s.services.common.exceptions import ErrorDetail, ForbiddenException
from lang3s.services.common.permissions import Permissions
from lang3s.services.common.security import AuthenticatedUserDep

from .repository import MetadataRepository
from .schemas import (
    GlobalMetadata,
    GlobalMetadataAvailableList,
    GlobalMetadataBySource,
    GlobalMetadataUpdate,
)


def get_metadata_repository(session: DBSessionDep) -> MetadataRepository:
    return MetadataRepository(session)


type MetadataRepositoryDep = Annotated[MetadataRepository, Depends(get_metadata_repository)]

metadata_router = APIRouter(
    prefix="/metadata",
    tags=["Metadata"],
    responses={
        400: {"model": ErrorDetail, "description": "Bad Request"},
        401: {"model": ErrorDetail, "description": "Unauthorized"},
        403: {"model": ErrorDetail, "description": "Forbidden"},
        404: {"description": "Not found", "model": ErrorDetail},
    },
)


@metadata_router.post(
    "/",
    operation_id="metadataCreate",
    status_code=status.HTTP_201_CREATED,
    response_model=GlobalMetadata,
)
async def metadata_create(
    item: GlobalMetadata,
    repository: MetadataRepositoryDep,
    user: AuthenticatedUserDep,
) -> GlobalMetadata:
    if not user.has_permission(Permissions.metadata.edit):
        raise ForbiddenException()
    return await repository.add(item)


@metadata_router.get(
    "",
    operation_id="metadataGetBySource",
    response_model=GlobalMetadataBySource,
)
async def get_all_by_source(
    repository: MetadataRepositoryDep,
    _: AuthenticatedUserDep,
) -> GlobalMetadataBySource:
    return await repository.get_all_by_source()


@metadata_router.get(
    "/probe",
    operation_id="metadataProbe",
    response_model=GlobalMetadataAvailableList,
)
async def get_available(
    repository: MetadataRepositoryDep,
    user: AuthenticatedUserDep,
) -> GlobalMetadataAvailableList:
    if not user.has_permission(Permissions.job.create):
        raise ForbiddenException()
    return await repository.probe()


@metadata_router.delete(
    "/{metadata_id}",
    operation_id="metadataDelete",
    response_model=bool,
)
async def metadata_delete(
    metadata_id: uuid.UUID,
    repository: MetadataRepositoryDep,
    user: AuthenticatedUserDep,
) -> bool:
    if not user.has_permission(Permissions.metadata.edit):
        raise ForbiddenException()
    return await repository.delete_by_id(metadata_id)


@metadata_router.put(
    "/{metadata_id}",
    operation_id="metadataUpdate",
    response_model=bool,
)
async def metadata_update(
    metadata_id: uuid.UUID,
    update: GlobalMetadataUpdate,
    repository: MetadataRepositoryDep,
    user: AuthenticatedUserDep,
) -> bool:
    if not user.has_permission(Permissions.metadata.edit):
        raise ForbiddenException()
    return await repository.update(metadata_id, update)
