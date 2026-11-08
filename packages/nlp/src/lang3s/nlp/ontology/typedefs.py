from typing import Protocol

from .core import Ontology


class OntologyProvider(Protocol):
    def __call__(self) -> Ontology: ...
