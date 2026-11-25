"""Load an ontology (by default the bundled entity and verb JSON files) into the ``ontology`` tables.

Nodes are matched by name. Existing rows are never updated; only missing nodes and missing mappings are inserted.
"""

import re
from dataclasses import dataclass
from typing import Any

from sqlalchemy import Connection, insert, select
from sqlalchemy_utils import Ltree

from lang3s.nlp.ontology.core import Ontology, OntologyEntry
from lang3s.nlp.ontology.json_provider import json_ontology_provider
from lang3s.services.domain.ontology.models import AnnotationOntologyMappingModel, OntologyModel


class OntologySeedError(ValueError):
    """The ontology can't be loaded. The message names the offending node."""


@dataclass(frozen=True)
class SeedResult:
    nodes_inserted: int
    mappings_inserted: int


def _walk(root: OntologyEntry) -> list[tuple[OntologyEntry, OntologyEntry | None]]:
    """Every (node, tree parent) pair, parents before children."""
    out: list[tuple[OntologyEntry, OntologyEntry | None]] = []
    stack: list[tuple[OntologyEntry, OntologyEntry | None]] = [(root, None)]
    while stack:
        node, parent = stack.pop()
        out.append((node, parent))
        stack.extend((child, node) for child in reversed(node.children))
    return out


_NAME_PATTERN = re.compile(r"[A-Za-z0-9_-]+")


def _validate(nodes: list[tuple[OntologyEntry, OntologyEntry | None]]) -> None:
    """Reject the ontology before any SQL runs; every message names the offending node."""
    seen: set[str] = set()
    for node, parent in nodes:
        if _NAME_PATTERN.fullmatch(node.name) is None:
            raise OntologySeedError(f"ontology node name {node.name!r} must contain only letters, digits, '_' and '-'")
        if node.name in seen:
            raise OntologySeedError(f"duplicate ontology node name: {node.name!r}")
        seen.add(node.name)
        if parent is None:
            if node.parent_id is not None:
                raise OntologySeedError(f"root ontology node {node.name!r} must not have a parent_id")
        elif parent.id is None or node.parent_id != parent.id:
            raise OntologySeedError(f"parent of ontology node {node.name!r} can't be found")


def _own_properties(node: OntologyEntry) -> dict[str, Any]:
    return {
        key: prop.model_dump(mode="json", exclude_none=True, exclude={"definedBy"})
        for key, prop in node.properties.items()
        if prop.definedBy is None or prop.definedBy == node.path
    }


def seed_ontology(conn: Connection, ontology: Ontology | None = None) -> SeedResult:
    """Insert the missing nodes and mappings of ``ontology`` inside the caller's transaction."""
    if ontology is None:
        ontology = json_ontology_provider()
    nodes = _walk(ontology.root)
    _validate(nodes)

    rows: dict[str, tuple[int, str]] = {
        name: (row_id, str(path))
        for name, row_id, path in conn.execute(select(OntologyModel.name, OntologyModel.id, OntologyModel.path))
    }
    existing_mappings: set[tuple[int, str]] = {
        (ontology_id, mapping)
        for ontology_id, mapping in conn.execute(
            select(AnnotationOntologyMappingModel.ontology_id, AnnotationOntologyMappingModel.mapping)
        )
    }

    nodes_inserted = 0
    mappings_inserted = 0
    for node, parent in nodes:
        if node.name not in rows:
            parent_id, path = None, node.name
            if parent is not None:
                parent_id, parent_path = rows[parent.name]
                path = f"{parent_path}.{node.name}"
            row_id = conn.execute(
                insert(OntologyModel)
                .values(
                    name=node.name,
                    description=node.description,
                    color=node.color,
                    properties=_own_properties(node),
                    parent_id=parent_id,
                    path=Ltree(path),
                )
                .returning(OntologyModel.id)
            ).scalar_one()
            rows[node.name] = (row_id, path)
            nodes_inserted += 1

        row_id = rows[node.name][0]
        missing: list[dict[str, Any]] = []
        for mapping in (m.mapping.strip() for m in node.mappings):
            if mapping and (row_id, mapping) not in existing_mappings:
                existing_mappings.add((row_id, mapping))
                missing.append({"ontology_id": row_id, "mapping": mapping})
        if missing:
            conn.execute(insert(AnnotationOntologyMappingModel), missing)
            mappings_inserted += len(missing)

    return SeedResult(nodes_inserted=nodes_inserted, mappings_inserted=mappings_inserted)
