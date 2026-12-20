from typing import Annotated

from fastapi import APIRouter, Depends, Response, status

from lang3s.nlp.ontology.core import IsolatedOntologyEntry
from lang3s.services.common.deps import DBSessionDep
from lang3s.services.common.exceptions import ErrorDetail, ForbiddenException
from lang3s.services.common.permissions import Permissions
from lang3s.services.common.security import AuthenticatedUserDep

from .repository import OntologyRepository
from .schemas import OntologyConceptCreate, OntologyConceptUpdate, OntologyFrontEnd, OntologyMapping, OntologyNameExists


def get_ontology_repository(session: DBSessionDep):
    return OntologyRepository(session)


type OntologyRepositoryDep = Annotated[
    OntologyRepository,
    Depends(get_ontology_repository),
]

ontology_router = APIRouter(
    tags=["Ontology"],
    prefix="/ontology",
    responses={
        400: {"model": ErrorDetail, "description": "Bad Request"},
        401: {"model": ErrorDetail, "description": "Unauthorized"},
        403: {"model": ErrorDetail, "description": "Forbidden"},
        404: {"description": "Not found", "model": ErrorDetail},
    },
)


@ontology_router.get(
    "/exists/{name}",
    response_model=OntologyNameExists,
    operation_id="ontologyNameExists",
    responses={
        200: {"model": OntologyNameExists},
    },
)
async def name_exists(
    name: str,
    repository: OntologyRepositoryDep,
    _: AuthenticatedUserDep,
) -> OntologyNameExists:
    """Check if an ontology with the given name exists.

    Args:
        name: The name of the ontology to check.
        repository: The OntologyRepository dependency.
        user: The authenticated user making the request.

    Returns:
        An OntologyNameExists object indicating whether the ontology exists.
    """
    exists = await repository.name_exists(name)
    return OntologyNameExists(exists=exists)


@ontology_router.get(
    "",
    response_model=OntologyFrontEnd,
    operation_id="ontologyGet",
    responses={
        200: {"model": OntologyFrontEnd},
        401: {"model": ErrorDetail},
        400: {"model": ErrorDetail},
        404: {"model": ErrorDetail},
    },
)
async def get_ontology(
    repository: OntologyRepositoryDep,
    _: AuthenticatedUserDep,
) -> OntologyFrontEnd:
    """Get the ontology.

    Args:
        repository: The OntologyRepository dependency.
        user: The authenticated user making the request.

    Returns:
        An OntologyFrontEnd object containing the ontology data.
    """
    ontology = await repository.get_ontology()
    return OntologyFrontEnd(
        paths=list(ontology.path_to_node.keys()),
        nodes={o.path: IsolatedOntologyEntry(**o.model_dump(exclude={"children"})) for o in ontology.nodes},
    )


@ontology_router.get(
    "/mappings",
    response_model=OntologyMapping,
    operation_id="ontologyGetMapping",
    responses={
        200: {"model": OntologyMapping},
        401: {"model": ErrorDetail},
        400: {"model": ErrorDetail},
        404: {"model": ErrorDetail},
    },
)
async def get_mappings(
    repository: OntologyRepositoryDep,
    _: AuthenticatedUserDep,
) -> OntologyMapping:
    """
    Get the ontology mappings.
    """
    return await repository.get_mappings()


@ontology_router.post(
    "/concepts",
    response_model=IsolatedOntologyEntry,
    operation_id="ontologyCreateConcept",
    status_code=status.HTTP_201_CREATED,
    responses={
        409: {"model": ErrorDetail, "description": "Conflict"},
    },
)
async def create_concept(
    item: OntologyConceptCreate,
    repository: OntologyRepositoryDep,
    user: AuthenticatedUserDep,
) -> IsolatedOntologyEntry:
    """Create a new ontology concept under an existing parent.

    Args:
        item: The parent id, name and description of the new concept.
        repository: The OntologyRepository dependency.
        user: The authenticated user making the request.

    Returns:
        The created concept.
    """
    if not user.has_permission(Permissions.ontology.edit):
        raise ForbiddenException()
    return await repository.create_concept(item)


@ontology_router.delete(
    "/concepts/{concept_id}",
    operation_id="ontologyDeleteConcept",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
    responses={
        409: {"model": ErrorDetail, "description": "Conflict"},
    },
)
async def delete_concept(
    concept_id: int,
    repository: OntologyRepositoryDep,
    user: AuthenticatedUserDep,
) -> None:
    """Delete a leaf ontology concept.

    Args:
        concept_id: The id of the concept to delete.
        repository: The OntologyRepository dependency.
        user: The authenticated user making the request.
    """
    if not user.has_permission(Permissions.ontology.edit):
        raise ForbiddenException()
    await repository.delete_concept(concept_id)


@ontology_router.patch(
    "/concepts/{concept_id}",
    response_model=IsolatedOntologyEntry,
    operation_id="ontologyUpdateConcept",
    status_code=status.HTTP_200_OK,
    responses={
        409: {"model": ErrorDetail, "description": "Conflict"},
        422: {"model": ErrorDetail, "description": "Validation Error"},
    },
)
async def update_concept(
    concept_id: int,
    item: OntologyConceptUpdate,
    repository: OntologyRepositoryDep,
    user: AuthenticatedUserDep,
) -> IsolatedOntologyEntry:
    """Update a concept's color, properties and mappings. Fields left out are unchanged.

    Args:
        concept_id: The id of the concept to update.
        item: The fields to update.
        repository: The OntologyRepository dependency.
        user: The authenticated user making the request.

    Returns:
        The updated concept.
    """
    if not user.has_permission(Permissions.ontology.edit):
        raise ForbiddenException()
    return await repository.update_concept(concept_id, item)
