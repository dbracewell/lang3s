"""Syntactic tree conversion and visualization utilities.

Provides:
- `print_dependency_tree`: Formats and prints terminal tree graphs of syntactic dependency relations.
- `build_constituent_tree`: Reconstructs Penn Treebank-style constituent parse trees from dependency graphs.
- `ConstituentNode`: Node structure for phrase structure grammars (S, VP, NP, PP, etc.).
"""

from .constituent_tree import ConstituentNode, build_constituent_tree
from .dependency_tree import print_dependency_tree

__all__ = [
    "ConstituentNode",
    "build_constituent_tree",
    "print_dependency_tree",
]
