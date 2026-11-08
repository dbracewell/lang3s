from lang3s.nlp.schema.text import TextAnnotation


def print_dependency_tree(annotation: TextAnnotation) -> None:
    """Print the dependency subtree rooted at an annotation's head token.

    Passing a sentence prints the tree rooted at its head; passing a token
    prints that token and its descendants.
    """
    root = annotation.head
    visited: set[str] = set()

    def print_node(token: TextAnnotation, prefix: str, branch: str) -> None:
        """Print a dependency tree node."""
        print(f"{prefix}{branch}{token.content} ({token.dep})")
        if token.id in visited:
            return
        visited.add(token.id)
        children = sorted(token.children, key=lambda child: child.start)
        child_prefix = prefix + ("    " if branch == "└── " else "│   " if branch else "")
        for index, child in enumerate(children):
            print_node(child, child_prefix, "└── " if index == len(children) - 1 else "├── ")

    print_node(root, "", "")
