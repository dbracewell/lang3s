"""Dependency parse tree visualization utilities.

Formats and prints ASCII tree representations of syntactic dependency graphs
rooted at sentence heads or individual tokens.
"""

from lang3s.nlp.schema.text import TextAnnotation


def print_dependency_tree(annotation: TextAnnotation) -> None:
    """Print an ASCII tree of the syntactic dependency subtree rooted at an annotation's head token.

    When given a sentence annotation, prints the entire sentence dependency tree from the ROOT.
    When given an individual token, prints that token and all its recursive dependency descendants.

    Args:
        annotation: A sentence or token `TextAnnotation` instance.
    """
    root = annotation.head
    visited: set[str] = set()

    def print_node(token: TextAnnotation, prefix: str, branch: str) -> None:
        """Recursively render a dependency tree node with child branches."""
        print(f"{prefix}{branch}{token.content} ({token.dep})")
        if token.id in visited:
            return
        visited.add(token.id)
        children = sorted(token.children, key=lambda child: child.start)
        child_prefix = prefix + ("    " if branch == "└── " else "│   " if branch else "")
        for index, child in enumerate(children):
            print_node(child, child_prefix, "└── " if index == len(children) - 1 else "├── ")

    print_node(root, "", "")
