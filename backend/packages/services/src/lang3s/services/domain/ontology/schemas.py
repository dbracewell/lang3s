from pydantic import BaseModel, Field

from lang3s.nlp.ontology.core import IsolatedOntologyEntry


class OntologyNameExists(BaseModel):
    exists: bool


class OntologyFrontEnd(BaseModel):
    paths: list[str]
    nodes: dict[str, IsolatedOntologyEntry]


class OntologyConceptCreate(BaseModel):
    """Request body for creating a new ontology concept under an existing parent."""

    parent_id: int
    name: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")
    description: str = Field(default="", max_length=2000)
