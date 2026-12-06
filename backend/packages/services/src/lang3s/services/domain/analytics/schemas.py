"""Request and response models for the analytics endpoints (plain Pydantic, no Ibis or DuckDB)."""

from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from lang3s.services.common.schemas import PaginatedQuery, PaginatedResponse

NODE_PATH_PATTERN = r"^[A-Za-z0-9_-]+(\.[A-Za-z0-9_-]+)*$"
"""An ontology path: labels of letters, digits, ``_`` and ``-``, separated by ``.``."""

NODE_PATH_MAX_LENGTH = 255
"""The longest ontology path accepted in a query."""

type AnalyticsCategory = Literal["node", "annotation_metadata", "sentence_metadata", "topic", "document_metadata"]
"""What the analytics items are: ontology nodes, metadata values of annotations, sentences or documents, or topics."""

type AnalyticsUnit = Literal["mention", "sentence", "document"]
"""What is counted per item: annotations, distinct sentences or distinct documents (see ``queries.unit_id``)."""

CATEGORY_UNITS: dict[str, frozenset[str]] = {
    "node": frozenset({"mention", "sentence", "document"}),
    "annotation_metadata": frozenset({"mention", "sentence", "document"}),
    "topic": frozenset({"sentence", "document"}),
    "sentence_metadata": frozenset({"sentence", "document"}),
    "document_metadata": frozenset({"document"}),
}
"""The units that may be counted for each category. A sentence or document category has no mentions to count."""

type AnalyticsShow = Literal["node", "content", "node_content", "value", "key", "key_value", "name"]
"""Which parts of an item are shown: for nodes the ``node``, the mention ``content`` or both (``node_content``); for
metadata the ``value``, the ``key`` or both (``key_value``) as the label; for topics the topic ``name``."""

CATEGORY_SHOWS: dict[str, tuple[str, ...]] = {
    "node": ("node", "content", "node_content"),
    "annotation_metadata": ("value", "key", "key_value"),
    "sentence_metadata": ("value", "key", "key_value"),
    "document_metadata": ("value", "key", "key_value"),
    "topic": ("name",),
}
"""The ``show`` values allowed for each category; the first one is the default."""

METADATA_CATEGORIES: frozenset[str] = frozenset({"annotation_metadata", "sentence_metadata", "document_metadata"})
"""The categories whose items are the values of a metadata ``key``."""

IMPLEMENTED_CATEGORIES: frozenset[str] = frozenset({"node", "topic", *METADATA_CATEGORIES})
"""The categories that the analytics queries support so far. Requests for the others are rejected."""

MAX_NODES = 50
"""The most ontology paths that one request may list in ``nodes``."""

type NodePath = Annotated[str, Field(max_length=NODE_PATH_MAX_LENGTH, pattern=NODE_PATH_PATTERN)]


class CategorySpec(BaseModel):
    """The items of an analytics query: a ``category``, with a metadata ``key`` or a list of ontology ``nodes``.

    ``show`` must be one of the ``CATEGORY_SHOWS`` of the category; without it, ``resolved_show`` is the default.

    ``key`` names the metadata field of a metadata category, is required with one (see ``METADATA_CATEGORIES``) and is
    not allowed with ``node`` or ``topic``. ``nodes`` lists the ontology paths to return, and each path also returns
    the nodes below it: a named node is always listed, and a node below it only when it has counted units. ``nodes`` is
    allowed only with ``node``; without it, every node with a count above 0 is returned. Categories outside
    ``IMPLEMENTED_CATEGORIES`` are rejected after the ``key`` and ``nodes`` checks.
    """

    category: AnalyticsCategory
    key: str | None = Field(default=None, min_length=1, max_length=255)
    nodes: list[NodePath] | None = Field(default=None, max_length=MAX_NODES)
    show: AnalyticsShow | None = None

    @model_validator(mode="after")
    def _check_category(self) -> Self:
        if self.category not in METADATA_CATEGORIES and self.key is not None:
            raise ValueError(f"key is not allowed with category {self.category}")
        if self.category != "node" and self.nodes is not None:
            raise ValueError("nodes is allowed only with category node")
        if self.category in METADATA_CATEGORIES and self.key is None:
            raise ValueError(f"key is required with category {self.category}")
        if self.category not in IMPLEMENTED_CATEGORIES:
            raise ValueError(f"category {self.category} is not supported yet")
        if self.show is not None and self.show not in CATEGORY_SHOWS[self.category]:
            raise ValueError(f"show {self.show} is not allowed with category {self.category}")
        return self

    @property
    def resolved_show(self) -> str:
        """``show``, or the default ``show`` of the category when it is not given."""
        return self.show if self.show is not None else CATEGORY_SHOWS[self.category][0]


class CountsQuery(CategorySpec, PaginatedQuery):
    """Query parameters of ``GET /analytics/counts``; unknown parameters are rejected.

    ``unit`` must be one of the ``CATEGORY_UNITS`` of the category.
    """

    model_config = ConfigDict(extra="forbid")

    unit: AnalyticsUnit

    @model_validator(mode="after")
    def _check_unit(self) -> Self:
        if self.unit not in CATEGORY_UNITS[self.category]:
            raise ValueError(f"unit {self.unit} is not allowed with category {self.category}")
        return self


class CountItem(BaseModel):
    """One counted item. For nodes, ``item`` is the ontology path and ``label`` is the node name. For topics, ``item``
    is the topic id as a string and ``label`` is the topic name, so topics with the same name stay separate items.
    ``show`` changes these (see ``queries.node_units`` and ``queries.metadata_units``).
    """

    item: str
    label: str
    count: int


class CountsResponse(PaginatedResponse[CountItem]):
    pass


MAX_METADATA_KEYS = 50
"""The most metadata keys that one analytics query may list in ``keys``."""

type MetadataKey = Annotated[str, Field(min_length=1, max_length=255)]

type QueryCategory = Literal["annotation", "topic", "annotation_metadata", "sentence_metadata", "document_metadata"]
"""Categories supported by the simplified analytics query model."""

type AnalyticsDisplay = Literal[
    "ontology_node",
    "ontology_node_content",
    "normalized_content",
    "topic_name",
    "metadata_name",
    "metadata_value",
    "metadata_name_value",
]
"""What is displayed as each item's label in ``GET /analytics/query``."""

type AnalyticsValue = Literal["mention_count", "sentence_count", "document_count", "metadata_value"]
"""What metric is computed per displayed item in ``GET /analytics/query``."""

type MetadataAggregation = Literal["mean", "sum"]
"""How numeric or boolean metadata values are aggregated per display bucket."""

QUERY_CATEGORY_DISPLAYS: dict[str, tuple[str, ...]] = {
    "annotation": ("ontology_node", "ontology_node_content", "normalized_content"),
    "topic": ("topic_name",),
    "annotation_metadata": ("metadata_value", "metadata_name", "metadata_name_value"),
    "sentence_metadata": ("metadata_value", "metadata_name", "metadata_name_value"),
    "document_metadata": ("metadata_value", "metadata_name", "metadata_name_value"),
}
"""Allowed ``display`` values per category; the first is the default."""

QUERY_CATEGORY_VALUES: dict[str, frozenset[str]] = {
    "annotation": frozenset({"mention_count", "sentence_count", "document_count"}),
    "topic": frozenset({"sentence_count", "document_count"}),
    "annotation_metadata": frozenset({"mention_count", "sentence_count", "document_count", "metadata_value"}),
    "sentence_metadata": frozenset({"sentence_count", "document_count", "metadata_value"}),
    "document_metadata": frozenset({"document_count", "metadata_value"}),
}
"""Allowed ``value`` metrics per category."""

QUERY_IMPLEMENTED_CATEGORIES: frozenset[str] = frozenset({"annotation", "topic", *METADATA_CATEGORIES})
"""Categories implemented in ``GET /analytics/query`` so far."""

QUERY_IMPLEMENTED_VALUES: frozenset[str] = frozenset(
    {"mention_count", "sentence_count", "document_count", "metadata_value"}
)
"""Values implemented in ``GET /analytics/query`` so far."""


class AnalyticsQuery(PaginatedQuery):
    """Query parameters of ``GET /analytics/query``; unknown parameters are rejected."""

    model_config = ConfigDict(extra="forbid")

    category: QueryCategory
    display: AnalyticsDisplay | None = None
    value: AnalyticsValue
    keys: list[MetadataKey] | None = Field(default=None, max_length=MAX_METADATA_KEYS)
    aggregation: MetadataAggregation | None = None

    @model_validator(mode="after")
    def _validate_query(self) -> Self:
        if self.category not in METADATA_CATEGORIES and self.keys is not None:
            raise ValueError(f"keys is not allowed with category {self.category}")
        if self.value != "metadata_value" and self.aggregation is not None:
            raise ValueError("aggregation is allowed only when value is metadata_value")
        if self.display is not None and self.display not in QUERY_CATEGORY_DISPLAYS[self.category]:
            raise ValueError(f"display {self.display} is not allowed with category {self.category}")
        if self.value not in QUERY_CATEGORY_VALUES[self.category]:
            raise ValueError(f"value {self.value} is not allowed with category {self.category}")
        if self.value not in QUERY_IMPLEMENTED_VALUES:
            raise ValueError(f"value {self.value} is not supported yet")
        if self.category not in QUERY_IMPLEMENTED_CATEGORIES:
            raise ValueError(f"category {self.category} is not supported yet")
        return self

    @property
    def resolved_display(self) -> str:
        """``display``, or the default ``display`` of the category when omitted."""
        return self.display if self.display is not None else QUERY_CATEGORY_DISPLAYS[self.category][0]

    @property
    def resolved_aggregation(self) -> MetadataAggregation:
        """``aggregation``, or ``mean`` when omitted."""
        return self.aggregation if self.aggregation is not None else "mean"


class AnalyticsItem(BaseModel):
    """One simplified analytics result row."""

    display: str
    value: int | float


class AnalyticsResponse(PaginatedResponse[AnalyticsItem]):
    pass
