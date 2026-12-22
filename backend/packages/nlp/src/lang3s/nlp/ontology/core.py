"""Ontology structures, hierarchical taxonomy nodes, property inheritance, and concept compatibility.

Provides hierarchical knowledge representation for entity types, verb frames,
and semantic roles:
- `OntologyMapping`: Maps external surface labels (e.g. from spaCy, GLiNER, or datasets)
  to standardized ontology paths.
- `OntologyProperty`: Typed semantic attributes with inheritance flags across the taxonomy.
- `OntologyEntry`: Node in the taxonomy tree maintaining parent/child links, Ltree paths,
  and deterministically assigned theme colors.
- `Ontology`: Root indexed tree providing rapid concept lookup, lowest common ancestor (LCA)
  resolution, property inheritance propagation, and semantic compatibility scoring.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    field_validator,
    model_validator,
)

from lang3s.core.constants import COLOR_NAMES
from lang3s.core.extra.collections import hashed_select


class OntologyMapping(BaseModel):
    """External tag or alias mapping associated with an ontology entry.

    Attributes:
        id: Optional integer database identifier.
        mapping: Lowercase string representation of the external tag (e.g. 'gpe', 'per').
    """

    model_config = ConfigDict(from_attributes=True)
    id: int | None = None
    mapping: str

    @model_validator(mode="after")
    def lower_mapping(self) -> OntologyMapping:
        """Normalize the mapping tag to lowercase for case-insensitive matching."""
        self.mapping = self.mapping.lower()
        return self


class OntologyProperty(BaseModel):
    """Typed semantic property attached to an ontology node with inheritance support.

    Attributes:
        value: Scalar or list property payload.
        dataType: Value type descriptor ('string', 'boolean', 'number', 'metadata').
        inherit: Flag indicating whether child descendant nodes inherit this property.
        display: Flag indicating whether this property should be surfaced in UI views.
        definedBy: Taxonomy path of the ancestor node that originally defined this property.
    """

    model_config = ConfigDict(from_attributes=True)
    value: str | bool | int | float | list[str]
    dataType: Literal["string", "boolean", "number", "metadata"]
    inherit: bool = False
    display: bool = False
    definedBy: str | None = None


class IsolatedOntologyEntry(BaseModel):
    """Flat representation of an ontology node decoupled from parent/child tree links.

    Attributes:
        id: Optional unique integer node ID.
        name: Short node name (e.g. 'Person', 'Corporation').
        path: Dotted Ltree path representing hierarchy (e.g. 'ALL.Entity.Person').
        description: Textual explanation of the concept.
        color: Categorical palette color name for visualization.
        parent_id: Optional ID of the parent node.
        mappings: Associated external tag mappings.
        properties: Attached semantic properties.
    """

    model_config = ConfigDict(from_attributes=True)
    id: int | None = None
    name: str
    path: str
    description: str
    color: str = ""
    parent_id: int | None = None
    mappings: list[OntologyMapping] = Field(default_factory=list)
    properties: dict[str, OntologyProperty] = Field(default_factory=dict)

    @field_validator("path", mode="before")
    @classmethod
    def stringify_ltree(cls, v: Any) -> str:
        """Convert database Ltree objects or arbitrary inputs to string paths."""
        if v is not None:
            return str(v)
        return ""

    @field_validator("color", mode="before")
    @classmethod
    def set_color(cls, v: Any, info: Any) -> str:
        """Assign explicit color or select deterministically from `COLOR_NAMES` based on name."""
        if v:
            return str(v)
        name = info.data.get("name", "") if info.data else ""
        return hashed_select(name, COLOR_NAMES)

    @field_validator("mappings", mode="before")
    @classmethod
    def convert_mappings(cls, v: Any) -> list[OntologyMapping]:
        """Convert string lists or dictionaries into validated `OntologyMapping` objects."""
        if not v:
            return []
        mappings: list[OntologyMapping] = []
        for item in v:
            if isinstance(item, str):
                if item.strip():
                    mappings.append(OntologyMapping(mapping=item.strip()))
            elif isinstance(item, dict):
                mappings.append(OntologyMapping(**item))
            elif isinstance(item, OntologyMapping):
                mappings.append(item)
            else:
                mappings.append(OntologyMapping.model_validate(item))
        seen: set[str] = set()
        deduped: list[OntologyMapping] = []
        for m in mappings:
            if m.mapping not in seen:
                seen.add(m.mapping)
                deduped.append(m)
        return deduped

    @field_validator("properties", mode="before")
    @classmethod
    def convert_properties(cls, v: Any) -> dict[str, OntologyProperty]:
        """Convert property dictionary payloads into validated `OntologyProperty` instances."""
        if v is not None:
            properties: dict[str, OntologyProperty] = {}
            for key, value in v.items():
                if isinstance(value, OntologyProperty):
                    properties[key] = value
                elif isinstance(value, dict):
                    properties[key] = OntologyProperty(**value)
            return properties
        return {}


class OntologyEntry(IsolatedOntologyEntry):
    """Hierarchical ontology node with parent and child tree references.

    Attributes:
        parent_node: Reference to the immediate parent `OntologyEntry`.
        children: List of direct child `OntologyEntry` nodes.
    """

    model_config = ConfigDict(from_attributes=True)
    parent_node: OntologyEntry | None = Field(default=None, exclude=True, repr=False)
    children: list[OntologyEntry] = Field(default_factory=list)

    def __str__(self) -> str:
        return f"OntologyEntry(path='{self.path}', n_children={len(self.children)})"

    @model_validator(mode="after")
    def wire_up_children(self) -> OntologyEntry:
        """Link direct children to reference this node as their `parent_node`."""
        for child in self.children:
            child.parent_node = self
        return self

    def add_mapping(self, mapping: str) -> None:
        """Add an external tag alias to this entry if not already present.

        Args:
            mapping: String tag (e.g. 'person', 'per').
        """
        for m in self.mappings:
            if m.mapping == mapping:
                return
        self.mappings.append(OntologyMapping(mapping=mapping))

    @staticmethod
    def root(name: str = "ALL") -> OntologyEntry:
        """Construct a new root node with default path and red styling.

        Args:
            name: Root concept identifier (defaults to "ALL").

        Returns:
            An initialized root `OntologyEntry`.
        """
        return OntologyEntry(
            name=name,
            path=name,
            color="RED",
            description=name,
        )

    @property
    def depth(self) -> int:
        """Return the depth of this node in the hierarchy based on dotted path components."""
        return len(self.path.split("."))

    @property
    def is_leaf(self) -> bool:
        """Return True if this node has no children."""
        return len(self.children) == 0

    @property
    def ancestors(self) -> list[OntologyEntry]:
        """Return all descendants reached through child links."""
        ancestors = []
        to_process: list[OntologyEntry] = self.children.copy()
        while len(to_process) > 0:
            node = to_process.pop()
            ancestors.append(node)
            to_process.extend(node.children)
        return ancestors


class Ontology(BaseModel):
    """Hierarchical ontology manager with fast indexing for paths, names, and tag mappings.

    Attributes:
        root: Root node of the taxonomy tree.
        mappings: Dictionary mapping lowercased external tags to canonical ontology paths.
        path_to_node: Internal index mapping dotted path strings to `OntologyEntry` nodes.
        name_to_node: Internal index mapping concept names to `OntologyEntry` nodes.
    """

    model_config = ConfigDict(from_attributes=True)
    root: OntologyEntry = Field(default_factory=lambda: OntologyEntry.root())
    mappings: dict[str, str] = Field(default_factory=dict)
    path_to_node: dict[str, OntologyEntry] = Field(default_factory=dict, exclude=True)
    name_to_node: dict[str, OntologyEntry] = Field(default_factory=dict, exclude=True)

    @model_validator(mode="after")
    def wire_node_mappings(self) -> Ontology:
        """Traverse the taxonomy tree, populate lookup indexes, and propagate inheritable properties.

        Returns:
            The fully indexed Ontology instance.
        """
        root_inheritable = {
            k: OntologyProperty(
                **v.model_dump(exclude_none=True, exclude={"definedBy"}),
                definedBy=self.root.path,
            )
            for k, v in self.root.properties.items()
            if v.inherit
        }
        stack = [(self.root, root_inheritable)]
        while stack:
            current, inherited = stack.pop()
            self.path_to_node[current.path] = current
            self.name_to_node[current.name] = current
            for m in current.mappings:
                self.mappings[m.mapping] = current.path

            for child in current.children:
                local_non_inheritable = {k: v for k, v in child.properties.items() if not v.inherit}
                child_inheritable = {
                    k: OntologyProperty(
                        **v.model_dump(exclude_none=True, exclude={"definedBy"}),
                        definedBy=child.path,
                    )
                    for k, v in child.properties.items()
                    if v.inherit
                }
                merged_inherited = {**inherited, **child_inheritable}
                child.properties.update(merged_inherited)
                child.properties.update(local_non_inheritable)
                stack.append((child, merged_inherited))

        return self

    def _get_node(self, ont_type: str) -> OntologyEntry:
        """Retrieve a node by its dotted path or concept name.

        Args:
            ont_type: Concept path or name.

        Returns:
            The matching `OntologyEntry`.

        Raises:
            KeyError: If no concept matches `ont_type`.
        """
        node = self.path_to_node.get(ont_type, self.name_to_node.get(ont_type, None))
        if node is None:
            raise KeyError(ont_type)
        return node

    def __getitem__(self, item: str) -> OntologyEntry:
        """Retrieve an ontology entry by path or name."""
        return self._get_node(item)

    def __contains__(self, item: str) -> bool:
        """Check whether a path or concept name exists in the ontology."""
        return item in self.path_to_node or item in self.name_to_node

    def add_node(
        self,
        name: str,
        description: str,
        parent: OntologyEntry | str,
    ) -> OntologyEntry:
        """Add and index a new concept node under a designated parent.

        Args:
            name: New concept name.
            description: Semantic description of the concept.
            parent: Parent node instance or parent path/name string.

        Returns:
            The newly created and indexed `OntologyEntry`.

        Raises:
            KeyError: If a node with `name` already exists.
        """
        if name in self.name_to_node:
            raise KeyError(name)

        if isinstance(parent, str):
            parent_node = self._get_node(parent)
        else:
            parent_node = parent

        child = OntologyEntry(
            name=name,
            path=f"{parent_node.path}.{name}",
            description=description,
            color=hashed_select(name, COLOR_NAMES),
            parent_id=parent_node.id,
            parent_node=parent_node,
            properties={k: v for k, v in parent_node.properties.items() if v.inherit},
        )
        parent_node.children.append(child)
        self.name_to_node[name] = child
        self.path_to_node[child.path] = child
        return child

    def set_property(
        self,
        entry: OntologyEntry | str,
        property_name: str,
        property_value: OntologyProperty,
    ) -> None:
        """Attach a property to an entry and propagate to descendants if marked inheritable.

        Args:
            entry: Target node or concept name/path.
            property_name: Key name of the property.
            property_value: The `OntologyProperty` instance to set.
        """
        if isinstance(entry, str):
            entry_node = self._get_node(entry)
            if entry_node is None:
                raise KeyError(entry)
        else:
            entry_node = entry
        own_property = (
            property_value.model_copy(update={"definedBy": entry_node.path})
            if property_value.inherit
            else property_value
        )
        entry_node.properties[property_name] = own_property
        if property_value.inherit:
            stack = list(entry_node.children)
            while stack:
                current = stack.pop()
                existing = current.properties.get(property_name)
                if existing is not None and (existing.definedBy is None or existing.definedBy == current.path):
                    continue
                current.properties[property_name] = own_property
                stack.extend(current.children)

    @property
    def nodes(self) -> list[OntologyEntry]:
        """Return all ontology nodes indexed across the taxonomy."""
        return list(self.path_to_node.values())

    def get_ontology_concept_for_mapping(self, mapping: str) -> str | None:
        """Resolve an external tag alias to its canonical ontology path.

        Args:
            mapping: External tag string (e.g. 'GPE', 'person').

        Returns:
            The canonical dotted path string or None.
        """
        return self.mappings.get(mapping.lower(), None)

    def get_common_ancestor(self, type_a: str, type_b: str) -> str:
        """Identify the lowest common ancestor (LCA) node name between two concepts.

        Args:
            type_a: First concept name or path.
            type_b: Second concept name or path.

        Returns:
            Name of the deepest common ancestor concept (defaults to "ALL").
        """
        path_a = self._get_node(type_a).path.split(".")
        path_b = self._get_node(type_b).path.split(".")

        last_common = "ALL"
        for p_a, p_b in zip(path_a, path_b):
            if p_a == p_b:
                last_common = p_a
            else:
                break
        return last_common

    def is_compatible(self, type_a: str, type_b: str) -> bool:
        """Determine whether two concepts share a direct lineage or common parent.

        Args:
            type_a: First concept.
            type_b: Second concept.

        Returns:
            True if nodes are identical, siblings, or in an ancestor-descendant relation.
        """
        if type_a == type_b:
            return True
        node_a = self._get_node(type_a)
        node_b = self._get_node(type_b)

        if node_a.parent_id is not None and node_a.parent_id == node_b.parent_id:
            return True

        if node_a.parent_node is not None and node_a.parent_node == node_b.parent_node:
            return True

        return node_b in node_a.ancestors or node_a in node_b.ancestors

    def compatibility_score(self, type_a: str, type_b: str) -> float:
        """Calculate a semantic compatibility score between two types in $[0.0, 1.0]$.

        Scoring:
        - Exact match: 1.0
        - Distinct top-level branches (LCA is 'ALL' or 'Entity'): 0.0
        - Shared sub-branch: $1 / \text{taxonomic\_distance}$.

        Args:
            type_a: First concept.
            type_b: Second concept.

        Returns:
            Compatibility score float between 0.0 and 1.0.
        """
        if type_a == type_b:
            return 1.0

        ancestor = self.get_common_ancestor(type_a, type_b)

        # Distinct top-level branches have zero compatibility
        if ancestor in ("ALL", "Entity"):
            return 0.0

        node_a = self._get_node(type_a)
        node_b = self._get_node(type_b)
        path_a = node_a.path.split(".")
        path_b = node_b.path.split(".")

        ancestor_idx = path_a.index(ancestor)
        dist_a = len(path_a) - 1 - ancestor_idx
        dist_b = len(path_b) - 1 - ancestor_idx
        distance = dist_a + dist_b

        if distance == 0:
            return 1.0

        return 1 / distance

    def is_kb_eligible(self, ont_type: str) -> bool:
        """Return True when ``ont_type`` has an effective boolean ``includeInKb`` property set to True.

        Args:
            ont_type: Concept path or name.

        Returns:
            True if the node exists and its effective (own or inherited) ``includeInKb`` property
            has ``dataType == "boolean"`` and ``value is True``; False otherwise.
        """
        try:
            node = self._get_node(ont_type)
        except KeyError:
            return False
        prop = node.properties.get("includeInKb")
        return prop is not None and prop.dataType == "boolean" and prop.value is True

    @staticmethod
    def is_ontology_type(ont_type: str, target: str) -> bool:
        """Check whether `target` occurs as a path segment within a dotted ontology path.

        Args:
            ont_type: Dotted ontology path (e.g. 'ALL.Entity.Person.Politician').
            target: Concept component to search for (e.g. 'Person').

        Returns:
            True if `target` is a component of `ont_type`.
        """
        ont_type = ont_type.lower()
        target = target.lower()
        if ont_type == target:
            return True
        if ont_type.endswith(f".{target}"):
            return True
        if ont_type.startswith(f"{target}."):
            return True
        if f".{target}." in ont_type:
            return True
        return False
