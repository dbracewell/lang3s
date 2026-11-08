from typing import Protocol

from .core import Ontology


class OntologyProvider(Protocol):
    """Protocol for a callable that constructs an ontology."""
    def __call__(self) -> Ontology: ...
