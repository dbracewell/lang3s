import threading

from lang3s.nlp.ontology.json_provider import json_ontology_provider

from .core import Ontology, OntologyEntry, OntologyMapping, OntologyProperty
from .typedefs import OntologyProvider

_ontology: Ontology | None = None
_lock = threading.Lock()

_ontology_provider: OntologyProvider = json_ontology_provider


def register_ontology_provider(provider: OntologyProvider):
    """Set the provider used when the ontology is next loaded or refreshed."""
    with _lock:
        global _ontology_provider
        _ontology_provider = provider


def get_ontology(refresh: bool = False) -> Ontology:
    """Return the cached ontology, loading or refreshing it under a lock."""
    global _ontology
    with _lock:
        if refresh or _ontology is None:
            _ontology = _ontology_provider()
    return _ontology


__all__ = [
    "Ontology",
    "OntologyEntry",
    "OntologyMapping",
    "OntologyProperty",
    "get_ontology",
    "register_ontology_provider",
]
