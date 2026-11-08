from __future__ import annotations

from typing import Annotated, Any, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    WithJsonSchema,
    field_validator,
    model_validator,
)

from lang3s.core.constants import COLOR_NAMES
from lang3s.core.extra.collections import hashed_select


class OntologyMapping(BaseModel):
    """A text mapping associated with an ontology entry."""
    model_config = ConfigDict(from_attributes=True)
    id: Annotated[int | None, WithJsonSchema({"type": "integer", "nullable": True})] = None
    mapping: str

    @model_validator(mode="after")
    def lower_mapping(self):
        """Normalize the mapping to lowercase."""
        self.mapping = self.mapping.lower()
        return self


class OntologyProperty(BaseModel):
    """Typed ontology property with inheritance and display flags."""
    model_config = ConfigDict(from_attributes=True)
    value: str | bool | int | float | list[str]
    dataType: Literal["string", "boolean", "number", "metadata"]
    inherit: bool = False
    display: bool = False
    definedBy: Annotated[str | None, WithJsonSchema({"type": "string", "nullable": True})] = None


class IsolatedOntologyEntry(BaseModel):
    """Ontology entry data without parent or child links."""
    model_config = ConfigDict(from_attributes=True)
    id: Annotated[int | None, WithJsonSchema({"type": "integer", "nullable": True})] = None
    name: str
    path: str
    description: str
    color: str = ""
    parent_id: Annotated[int | None, WithJsonSchema({"type": "integer", "nullable": True})] = None
    mappings: list[OntologyMapping] = Field(default_factory=list)
    properties: dict[str, OntologyProperty] = Field(default_factory=dict)

    @field_validator("path", mode="before")
    @classmethod
    def stringify_ltree(cls, v: Any) -> str:
        """
        Converts the Ltree object to a standard string.
        """
        if v is not None:
            return str(v)
        return ""

    @field_validator("color", mode="before")
    @classmethod
    def set_color(cls, v: Any, info) -> str:
        """Use the supplied color or select one deterministically from the name."""
        if v:
            return str(v)
        name = info.data.get("name", "") if info.data else ""
        return hashed_select(name, COLOR_NAMES)

    @field_validator("mappings", mode="before")
    @classmethod
    def convert_mappings(cls, v: Any) -> list[OntologyMapping]:
        """Convert supported input forms to ontology mappings."""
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
        return mappings

    @field_validator("properties", mode="before")
    @classmethod
    def convert_properties(cls, v: Any) -> dict[str, OntologyProperty]:
        """
        Converts properties to OntologyProperty objects.
        """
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
    """Ontology entry with parent and child links."""
    model_config = ConfigDict(from_attributes=True)
    parent_node: OntologyEntry | None = Field(default=None, exclude=True, repr=False)
    children: list[OntologyEntry] = Field(default_factory=list)

    def __str__(self):
        return f"OntologyEntry(path='{self.path}', n_children={len(self.children)})"

    @model_validator(mode="after")
    def wire_up_children(self) -> OntologyEntry:
        """Set the parent link on each direct child."""
        for child in self.children:
            child.parent_node = self
        return self

    def add_mapping(self, mapping: str) -> None:
        """Add a mapping unless it is already present."""
        for m in self.mappings:
            if m.mapping == mapping:
                return
        self.mappings.append(OntologyMapping(mapping=mapping))

    @staticmethod
    def root(name: str = "ALL") -> OntologyEntry:
        """Create a root entry with the given name."""
        return OntologyEntry(
            name=name,
            path=name,
            color="RED",
            description=name,
        )

    @property
    def depth(self):
        """Return the number of components in the entry path."""
        return len(self.path.split("."))

    @property
    def is_leaf(self) -> bool:
        """Return whether the entry has no children."""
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
    """Tree of ontology entries with indexes for names, paths, and mappings."""
    model_config = ConfigDict(from_attributes=True)
    root: OntologyEntry = Field(default_factory=lambda: OntologyEntry.root())
    mappings: dict[str, str] = Field(default_factory=dict)
    path_to_node: dict[str, OntologyEntry] = Field(default_factory=dict, exclude=True)
    name_to_node: dict[str, OntologyEntry] = Field(default_factory=dict, exclude=True)

    @model_validator(mode="after")
    def wire_node_mappings(self) -> Ontology:
        """Index the tree and propagate inheritable properties to descendants."""
        stack = [
            (
                self.root,
                {k: v for k, v in self.root.properties.items() if v.inherit},
            )
        ]
        while stack:
            current, inherited = stack.pop()
            self.path_to_node[current.path] = current
            self.name_to_node[current.name] = current
            for m in current.mappings:
                self.mappings[m.mapping] = current.path

            for child in current.children:
                child_inheritable = {k: v for k, v in child.properties.items() if v.inherit}
                merged = {**inherited, **child_inheritable}
                child.properties.update(merged)
                merged = {
                    **inherited,
                    **{
                        k: OntologyProperty(
                            **v.model_dump(exclude_none=True, exclude={"definedBy"}),
                            definedBy=child.path,
                        )
                        for k, v in child_inheritable.items()
                    },
                }
                stack.append((child, merged))

        return self

    def _get_node(self, ont_type: str) -> OntologyEntry:
        node = self.path_to_node.get(ont_type, self.name_to_node.get(ont_type, None))
        if node is None:
            raise KeyError(ont_type)
        return node

    def __getitem__(self, item) -> OntologyEntry:
        return self._get_node(item)

    def __contains__(self, item) -> bool:
        return item in self.path_to_node or item in self.name_to_node

    def add_node(
        self,
        name: str,
        description: str,
        parent: OntologyEntry | str,
    ) -> OntologyEntry:
        """Add and index a child under an existing parent."""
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
    ):
        """Set a property and propagate inheritable values to descendants lacking it."""
        if isinstance(entry, str):
            entry_node = self._get_node(entry)
            if entry_node is None:
                raise KeyError(entry)
        else:
            entry_node = entry
        entry_node.properties[property_name] = property_value
        if property_value.inherit:
            new_property = property_value.model_copy()
            new_property.definedBy = entry_node.path
            stack = list(entry_node.children)
            while stack:
                current = stack.pop()
                stack.extend(current.children)
                if property_name not in current.properties:
                    current.properties[property_name] = new_property

    @property
    def nodes(self) -> list[OntologyEntry]:
        """Return the entries currently indexed by path."""
        return list(self.path_to_node.values())

    def get_ontology_concept_for_mapping(self, mapping: str) -> str | None:
        """Look up a mapping case-insensitively and return its ontology path."""
        return self.mappings.get(mapping.lower(), None)

    def get_common_ancestor(self, type_a: str, type_b: str) -> str:
        """Finds the lowest common ancestor to determine compatibility."""
        path_a = self._get_node(type_a).path.split(".")
        path_b = self._get_node(type_b).path.split(".")

        # Traverse paths to find divergence point
        last_common = "ALL"
        for p_a, p_b in zip(path_a, path_b):
            if p_a == p_b:
                last_common = p_a
            else:
                break
        return last_common

    def is_compatible(self, type_a: str, type_b: str) -> bool:
        """Check whether two entries are equal, siblings, or in the same lineage."""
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
        """
        Returns 1.0 for perfect match, 0.5 for sibling match,
        0.0 for distinct top-level branches (e.g. Person vs Org).
        """
        if type_a == type_b:
            return 1.0

        ancestor = self.get_common_ancestor(type_a, type_b)

        # Hard constraint: If ancestor is the root 'Entity' or 'ALL', they are distinct
        # (e.g. Person vs Org).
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

        # Soft constraint: They share a branch (e.g. Politician vs Artist)
        return 1 / distance

    @staticmethod
    def is_ontology_type(ont_type: str, target: str) -> bool:
        """Check whether target appears as a component of a dotted ontology path.

        An exact match without a dot returns False."""
        ont_type = ont_type.lower()
        target = target.lower()
        if ont_type.endswith(f".{target}"):
            return True
        if ont_type.startswith(f"{target}."):
            return True
        if f".{target}." in ont_type:
            return True
        return False
