from typing import Annotated

from fastapi import APIRouter, Depends
from lang3s.services.common.deps import DBSessionDep
from lang3s.services.common.exceptions import ErrorDetail
from lang3s.services.common.security import AuthenticatedUserDep

from lang3s.nlp.ontology.core import IsolatedOntologyEntry

from .repository import OntologyRepository
from .schemas import OntologyFrontEnd, OntologyNameExists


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
