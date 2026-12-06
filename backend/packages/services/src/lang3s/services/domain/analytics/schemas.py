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
