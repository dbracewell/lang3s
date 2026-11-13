"""Type definitions and protocol specifications for ontology providers.

Defines the `OntologyProvider` callable protocol for loading, constructing,
or dynamically refreshing domain ontology hierarchies.
"""

from typing import Protocol

from .core import Ontology


class OntologyProvider(Protocol):
    """Protocol for a callable factory that builds or loads an `Ontology` hierarchy."""

    def __call__(self, refresh: bool = False) -> Ontology:
        """Construct or load an initialized Ontology instance.

        Returns:
            An indexed `Ontology` object.
        """
        ...
