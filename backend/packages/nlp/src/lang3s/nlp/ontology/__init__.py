"""Ontology access, thread-safe caching, and provider registration.

Exports `get_ontology` to access the globally cached ontology instance,
`register_ontology_provider` to customize the ontology source (e.g., database or remote API),
and primary ontology data classes.
"""

import threading

from lang3s.nlp.ontology.json_provider import json_ontology_provider

from .core import Ontology, OntologyEntry, OntologyMapping, OntologyProperty
from .typedefs import OntologyProvider

# Process-wide cached ontology singleton protected by reentrant lock
_ontology: Ontology | None = None
_lock = threading.Lock()

# Default provider loading bundled JSON taxonomy files
_ontology_provider: OntologyProvider = json_ontology_provider


def register_ontology_provider(provider: OntologyProvider) -> None:
    """Register a custom ontology provider callable to replace or refresh the default ontology.

    Args:
        provider: Callable adhering to the `OntologyProvider` protocol returning an `Ontology`.
    """
    with _lock:
        global _ontology, _ontology_provider
        _ontology_provider = provider
        _ontology = None


def get_ontology(refresh: bool = False) -> Ontology:
    """Return the shared global ontology instance, lazily loading it under a thread lock.

    Args:
        refresh: If True, forces reloading the ontology from the registered provider.

    Returns:
        The shared process-wide `Ontology` instance.
    """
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
