"""Projects API router."""

import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, status

from lang3s.services.common.deps import DBSessionDep
from lang3s.services.common.exceptions import ErrorDetail, ForbiddenException
from lang3s.services.common.permissions import PermissionAction, Permissions
from lang3s.services.common.schemas import PaginatedQuery
from lang3s.services.common.security import AuthedUser, AuthenticatedUserDep
from lang3s.services.domain.search.schemas import DocumentSearchResponse

from .repository import ProjectRepository
from .schemas import (
    Project,
    ProjectCreateRequest,
    ProjectDocumentListQuery,
    ProjectDocumentListResponse,
    ProjectDocumentsUpdateRequest,
    ProjectDocumentsUpdateResponse,
    ProjectListResponse,
    ProjectMatchesUpdateRequest,
    ProjectUpdateRequest,
)


def get_project_repository(session: DBSessionDep) -> ProjectRepository:
    return ProjectRepository(session)


type ProjectRepositoryDep = Annotated[ProjectRepository, Depends(get_project_repository)]

project_router = APIRouter(
    prefix="/projects",
    tags=["Projects"],
    responses={401: {"model": ErrorDetail, "description": "Unauthorized"}},
)

_FORBIDDEN_RESPONSE: dict[int | str, dict[str, Any]] = {403: {"model": ErrorDetail, "description": "Forbidden"}}
_NOT_FOUND_RESPONSE: dict[int | str, dict[str, Any]] = {
    404: {"model": ErrorDetail, "description": "The user has no such project"}
}
_INVALID_RESPONSE: dict[int | str, dict[str, Any]] = {
    422: {"model": ErrorDetail, "description": "A field or criterion is invalid, or the example of one is unknown"}
}
_UNAVAILABLE_RESPONSE: dict[int | str, dict[str, Any]] = {
    503: {"model": ErrorDetail, "description": "Search by meaning is unavailable, or the search took too long"}
}


def _require_permission(user: AuthedUser, action: PermissionAction) -> None:
    if not user.has_permission(action):
        raise ForbiddenException()


@project_router.post(
    "",
    operation_id="projectsCreate",
    status_code=status.HTTP_201_CREATED,
    response_model=Project,
    responses=_FORBIDDEN_RESPONSE | _INVALID_RESPONSE,
)
async def create_project(
    request: ProjectCreateRequest,
    repository: ProjectRepositoryDep,
    user: AuthenticatedUserDep,
) -> Project:
    """Save search criteria as a project of the user. Errors name criteria by their position, from 0."""
    _require_permission(user, Permissions.project.create)
    return await repository.create(request, user.user_id)


@project_router.get(
    "",
    operation_id="projectsList",
    response_model=ProjectListResponse,
)
async def list_projects(
    query: Annotated[PaginatedQuery, Query()],
    repository: ProjectRepositoryDep,
    user: AuthenticatedUserDep,
) -> ProjectListResponse:
    """List the user's projects, most recently changed first."""
    return await repository.list_projects(query, user.user_id)


@project_router.get(
    "/{project_id}",
    operation_id="projectsGet",
    response_model=Project,
    responses=_NOT_FOUND_RESPONSE,
)
async def get_project(
    project_id: uuid.UUID,
    repository: ProjectRepositoryDep,
    user: AuthenticatedUserDep,
) -> Project:
    """Return a project of the user. Its criteria have their current ids, or are marked as missing."""
    return await repository.get(project_id, user.user_id)


@project_router.patch(
    "/{project_id}",
    operation_id="projectsUpdate",
    response_model=Project,
    responses=_FORBIDDEN_RESPONSE | _NOT_FOUND_RESPONSE | _INVALID_RESPONSE,
)
async def update_project(
    project_id: uuid.UUID,
    request: ProjectUpdateRequest,
    repository: ProjectRepositoryDep,
    user: AuthenticatedUserDep,
) -> Project:
    """Change a project of the user. Criteria that are missing but already in the project can be saved again."""
    _require_permission(user, Permissions.project.update)
    return await repository.update(project_id, user.user_id, request)


@project_router.delete(
    "/{project_id}",
    operation_id="projectsDelete",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=_FORBIDDEN_RESPONSE | _NOT_FOUND_RESPONSE,
)
async def delete_project(
    project_id: uuid.UUID,
    repository: ProjectRepositoryDep,
    user: AuthenticatedUserDep,
) -> None:
    """Delete a project of the user."""
    _require_permission(user, Permissions.project.delete)
    await repository.delete(project_id, user.user_id)


@project_router.put(
    "/{project_id}/documents",
    operation_id="projectsSetDocuments",
    response_model=ProjectDocumentsUpdateResponse,
    responses=_FORBIDDEN_RESPONSE
    | {404: {"model": ErrorDetail, "description": "The user has no such project, or a document does not exist"}},
)
async def set_project_documents(
    project_id: uuid.UUID,
    request: ProjectDocumentsUpdateRequest,
    repository: ProjectRepositoryDep,
    user: AuthenticatedUserDep,
) -> ProjectDocumentsUpdateResponse:
    """Select or reject documents for a project of the user, or make them undecided. They need not match it."""
    _require_permission(user, Permissions.project.update)
    changed = await repository.set_documents(project_id, user.user_id, request)
    return ProjectDocumentsUpdateResponse(changed=changed)


@project_router.get(
    "/{project_id}/documents",
    operation_id="projectsListDocuments",
    response_model=ProjectDocumentListResponse,
    responses=_NOT_FOUND_RESPONSE,
)
async def list_project_documents(
    project_id: uuid.UUID,
    query: Annotated[ProjectDocumentListQuery, Query()],
    repository: ProjectRepositoryDep,
    user: AuthenticatedUserDep,
) -> ProjectDocumentListResponse:
    """List the selected or the rejected documents of a project of the user, most recently decided first."""
    return await repository.list_documents(project_id, user.user_id, query)


@project_router.get(
    "/{project_id}/matches",
    operation_id="projectsListMatches",
    response_model=DocumentSearchResponse,
    responses=_NOT_FOUND_RESPONSE | _UNAVAILABLE_RESPONSE,
)
async def list_project_matches(
    project_id: uuid.UUID,
    query: Annotated[PaginatedQuery, Query()],
    repository: ProjectRepositoryDep,
    user: AuthenticatedUserDep,
) -> DocumentSearchResponse:
    """Search by the criteria of a project of the user. Selected and rejected documents are left out."""
    return await repository.list_matches(project_id, user.user_id, query)


@project_router.put(
    "/{project_id}/matches",
    operation_id="projectsSetMatches",
    response_model=ProjectDocumentsUpdateResponse,
    responses=_FORBIDDEN_RESPONSE | _NOT_FOUND_RESPONSE | _UNAVAILABLE_RESPONSE,
)
async def set_project_matches(
    project_id: uuid.UUID,
    request: ProjectMatchesUpdateRequest,
    repository: ProjectRepositoryDep,
    user: AuthenticatedUserDep,
) -> ProjectDocumentsUpdateResponse:
    """Select or reject all documents that match a project of the user now and are undecided."""
    _require_permission(user, Permissions.project.update)
    changed = await repository.set_matches(project_id, user.user_id, request.state)
    return ProjectDocumentsUpdateResponse(changed=changed)
