from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from lang3s.core.constants import COLOR_NAMES
from lang3s.core.extra.collections import hashed_select

from .core import Ontology, OntologyEntry, OntologyMapping, OntologyProperty

_DEFAULT_DIR = Path(__file__).parent


def _parse_node(
    data: dict[str, Any],
    parent_path: str,
    parent_id: int | None,
    counter: list[int],
) -> OntologyEntry:
    node_id = counter[0]
    counter[0] += 1

    name = data["name"]
    path = f"{parent_path}.{name}"
    description = data.get("description", "")
    color = data.get("color") or hashed_select(name, COLOR_NAMES)

    raw_mappings = data.get("mappings", [])
    mappings = [OntologyMapping(mapping=m.strip()) for m in raw_mappings if isinstance(m, str) and m.strip()]

    properties: dict[str, OntologyProperty] = {}
    for p_name, p_val in data.get("properties", {}).items():
        if isinstance(p_val, OntologyProperty):
            properties[p_name] = p_val
        elif isinstance(p_val, dict):
            properties[p_name] = OntologyProperty(**p_val)

    children = [_parse_node(child, path, node_id, counter) for child in data.get("children", [])]

    return OntologyEntry(
        id=node_id,
        name=name,
        path=path,
        description=description,
        color=color,
        parent_id=parent_id,
        mappings=mappings,
        properties=properties,
        children=children,
    )


def json_ontology_provider(
    entity_path: str | Path | None = None,
    verb_path: str | Path | None = None,
) -> Ontology:
    """Load entity and verb ontology trees from JSON files under a common root."""
    if entity_path is None:
        entity_path = _DEFAULT_DIR / "entity_ontology.json"
    else:
        entity_path = Path(entity_path)

    if verb_path is None:
        verb_path = _DEFAULT_DIR / "verb_ontology.json"
    else:
        verb_path = Path(verb_path)

    with open(entity_path, "r", encoding="utf-8") as f:
        entity_data: dict[str, Any] = json.load(f)

    with open(verb_path, "r", encoding="utf-8") as f:
        verb_data: dict[str, Any] = json.load(f)

    root = OntologyEntry.root(name="ALL")
    root.id = 0

    counter = [1]
    top_children: list[OntologyEntry] = []
    for _key, node_data in entity_data.items():
        top_children.append(_parse_node(node_data, root.path, root.id, counter))

    for _key, node_data in verb_data.items():
        top_children.append(_parse_node(node_data, root.path, root.id, counter))

    root.children = top_children
    for child in root.children:
        child.parent_node = root

    return Ontology(root=root)
