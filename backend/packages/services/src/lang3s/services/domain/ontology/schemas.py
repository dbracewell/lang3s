from pydantic import BaseModel

from lang3s.nlp.ontology.core import IsolatedOntologyEntry


class OntologyNameExists(BaseModel):
    exists: bool


class OntologyFrontEnd(BaseModel):
    paths: list[str]
    nodes: dict[str, IsolatedOntologyEntry]
