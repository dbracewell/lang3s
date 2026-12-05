import math
from typing import Annotated, Any, NamedTuple

from pydantic import BaseModel, Field, field_validator, model_validator
from pydantic.json_schema import SkipJsonSchema

from lang3s.core.constants import COLOR_NAMES
from lang3s.nlp.ontology.core import IsolatedOntologyEntry, OntologyProperty

MAX_PROPERTIES = 64
MAX_MAPPINGS = 64
MAX_PROPERTY_KEY_LENGTH = 64


class MappingNode(NamedTuple):
    """An annotation mapping with the ID and ltree path of the ontology node it is mapped to."""

    mapping: str
    node_id: int
    path: str


class OntologyNodeMapping(NamedTuple):
    """An ontology node with its ID, ltree path and name, and one of its annotation mappings (``None`` if it has none).

    A node with several mappings appears once per mapping.
    """

    node_id: int
    path: str
    name: str
    mapping: str | None


class OntologyNameExists(BaseModel):
    exists: bool


class OntologyFrontEnd(BaseModel):
    paths: list[str]
    nodes: dict[str, IsolatedOntologyEntry]


class OntologyConceptCreate(BaseModel):
    """Request body for creating a new ontology concept under an existing parent."""

    parent_id: int
    name: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")
    description: str = Field(default="", max_length=2000)


def _value_matches(prop: OntologyProperty) -> bool:
    value = prop.value
    match prop.dataType:
        case "string":
            return isinstance(value, str)
        case "boolean":
            return isinstance(value, bool)
        case "number":
            return isinstance(value, int | float) and not isinstance(value, bool)
        case "metadata":
            return isinstance(value, str) or (isinstance(value, list) and all(isinstance(v, str) for v in value))


def _omit_default(schema: dict[str, Any]) -> None:
    schema.pop("default", None)


class OntologyConceptUpdate(BaseModel):
    """Request body for updating a concept. Only the supplied fields are changed.

    Fields may be left out, but an explicit null is rejected.
    """

    # ``SkipJsonSchema[None]`` and ``_omit_default`` keep null out of the OpenAPI types; ``reject_null`` rejects it.
    color: str | SkipJsonSchema[None] = Field(default=None, json_schema_extra=_omit_default)
    properties: Annotated[dict[str, OntologyProperty], Field(max_length=MAX_PROPERTIES)] | SkipJsonSchema[None] = Field(
        default=None, json_schema_extra=_omit_default
    )
    mapping: Annotated[list[str], Field(max_length=MAX_MAPPINGS)] | SkipJsonSchema[None] = Field(
        default=None, json_schema_extra=_omit_default
    )

    @field_validator("color", "properties", "mapping", mode="before")
    @classmethod
    def reject_null(cls, v: Any) -> Any:
        if v is None:
            raise ValueError("Leave the field out instead of sending null")
        return v

    @field_validator("color")
    @classmethod
    def validate_color(cls, v: str | None) -> str | None:
        if v not in COLOR_NAMES:
            raise ValueError("Unknown color")
        return v

    @model_validator(mode="before")
    @classmethod
    def replace_non_finite_numbers(cls, data: Any) -> Any:
        # NaN and Infinity are not valid JSON. They are swapped for their text form before the fields are validated,
        # so the data type check rejects them and the 422 response stays JSON-serialisable.
        if not isinstance(data, dict) or not isinstance(data.get("properties"), dict):
            return data
        properties: dict[Any, Any] = {}
        for key, prop in data["properties"].items():
            if isinstance(prop, dict) and isinstance(prop.get("value"), float) and not math.isfinite(prop["value"]):
                prop = {**prop, "value": str(prop["value"])}
            properties[key] = prop
        return {**data, "properties": properties}

    @field_validator("properties")
    @classmethod
    def validate_properties(cls, v: dict[str, OntologyProperty] | None) -> dict[str, OntologyProperty] | None:
        for key, prop in (v or {}).items():
            if not key.strip() or len(key) > MAX_PROPERTY_KEY_LENGTH:
                raise ValueError("Property names must be 1 to 64 non-blank characters")
            if not _value_matches(prop):
                raise ValueError("Property value does not match its data type")
        return v

    @field_validator("mapping")
    @classmethod
    def validate_mapping(cls, v: list[str] | None) -> list[str] | None:
        if v is None:
            return None
        result: list[str] = []
        for item in v:
            type_, sep, value = item.lower().partition(":")
            type_, value = type_.strip(), value.strip()
            if not sep or not type_ or not value:
                raise ValueError("Mappings must have the form type:value")
            mapping = f"{type_}:{value}"
            if mapping not in result:
                result.append(mapping)
        return result
