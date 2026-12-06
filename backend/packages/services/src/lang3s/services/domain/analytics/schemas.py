"""Request and response models for the analytics endpoints (plain Pydantic, no Ibis or DuckDB)."""

from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from lang3s.services.common.schemas import PaginatedQuery, PaginatedResponse

type AnnotationGroupBy = Literal["type", "mapping", "value", "source", "node"]
"""Annotation columns that counts may be grouped by. Only these names ever reach the query as column names.

``node`` is not stored in the snapshots: it is the ontology path of the node that the annotation's ``mapping`` is mapped
to, joined in at query time (see ``queries.with_node``).
"""

NODE_PATH_PATTERN = r"^[A-Za-z0-9_-]+(\.[A-Za-z0-9_-]+)*$"
"""An ontology path: labels of letters, digits, ``_`` and ``-``, separated by ``.``."""

NODE_PATH_MAX_LENGTH = 255
"""The longest ontology path accepted in a query."""


class AnnotationFilter(BaseModel):
    """Optional filters shared by every annotation analytics query.

    Every field except ``node`` must name an annotation column: ``sources.annotations`` applies each non-``None`` field
    as an equality filter and rejects a field with no matching column, so a new filter cannot be silently ignored.

    ``node`` is the one field with no column. It holds an ontology path, such as ``ALL.Entity.Person``, and matches the
    annotations mapped to that node or to any of its descendants. Its labels use the characters that ontology node names
    allow (letters, digits, ``_`` and ``-``), separated by ``.``, and the whole path is at most 255 characters. The
    route resolves it to those mappings before the query runs (see ``sources.annotations``).
    """

    type: str | None = None
    node: str | None = Field(default=None, max_length=NODE_PATH_MAX_LENGTH, pattern=NODE_PATH_PATTERN)

    def annotation_filter(self) -> "AnnotationFilter":
        """Return only the base filter fields, as a plain ``AnnotationFilter``.

        Query schemas that extend ``AnnotationFilter`` inherit this, so each can hand its shared filters to
        ``sources.annotations`` without passing along its own query-specific fields.
        """
        return AnnotationFilter.model_validate(self.model_dump(include=set(AnnotationFilter.model_fields)))


class _AnnotationGrouping(BaseModel):
    """The required ``group_by`` field, in a base listed last so it comes first in the query's fields and OpenAPI."""

    group_by: list[AnnotationGroupBy] = Field(min_length=1, max_length=3)

    @field_validator("group_by")
    @classmethod
    def _distinct_group_by(cls, value: list[AnnotationGroupBy]) -> list[AnnotationGroupBy]:
        if len(set(value)) != len(value):
            raise ValueError("group_by values must not repeat")
        return value


class AnnotationCountsQuery(AnnotationFilter, _AnnotationGrouping):
    """Query parameters of ``GET /analytics/annotations/counts``; unknown parameters such as ``job_id`` are rejected.

    ``node_depth`` rolls the ``node`` group up to its first ``node_depth`` path labels (see ``queries.rollup_node``).
    It is allowed only when ``node`` is in ``group_by``.
    """

    model_config = ConfigDict(extra="forbid")

    limit: int = Field(default=100, ge=1, le=1000)
    node_depth: int | None = Field(default=None, ge=1, le=10)

    @model_validator(mode="after")
    def _node_depth_needs_node_group(self) -> Self:
        if self.node_depth is not None and "node" not in self.group_by:
            raise ValueError("node_depth requires node in group_by")
        return self


class AnnotationCountsResponse(BaseModel):
    rows: list[dict[str, str | int | None]]


INT64_MAX = 2**63 - 1
"""The largest value of the int64 ``count`` columns that analytics queries compare against."""

type AnnotationCooccurrenceBy = Literal["type", "mapping", "value"]
"""Annotation columns whose values may be paired by co-occurrence. Only these names ever reach the query."""


class _AnnotationCooccurrenceItem(BaseModel):
    """The required ``by`` field, in a base listed last so it comes first in the query's fields and OpenAPI."""

    by: AnnotationCooccurrenceBy


class AnnotationCooccurrenceQuery(AnnotationFilter, _AnnotationCooccurrenceItem):
    """Query parameters of ``GET /analytics/annotations/cooccurrence``; unknown parameters are rejected.

    Only the ``top`` most frequent items are paired, and pairs seen in fewer than ``min_count`` sentences are dropped
    (see ``queries.cooccurrence``).
    """

    model_config = ConfigDict(extra="forbid")

    top: int = Field(default=50, ge=1, le=200)
    # Capped at the int64 maximum: Ibis cannot compare the int64 ``count`` column with a larger Python int.
    min_count: int = Field(default=1, ge=1, le=INT64_MAX)


class AnnotationCooccurrenceRow(BaseModel):
    item_a: str
    item_b: str
    count: int


class AnnotationCooccurrenceResponse(BaseModel):
    rows: list[AnnotationCooccurrenceRow]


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

METADATA_CATEGORIES: frozenset[str] = frozenset({"annotation_metadata", "sentence_metadata", "document_metadata"})
"""The categories whose items are the values of a metadata ``key``."""

IMPLEMENTED_CATEGORIES: frozenset[str] = frozenset({"node", "topic", *METADATA_CATEGORIES})
"""The categories that the analytics queries support so far. Requests for the others are rejected."""

MAX_NODES = 50
"""The most ontology paths that one request may list in ``nodes``."""

type NodePath = Annotated[str, Field(max_length=NODE_PATH_MAX_LENGTH, pattern=NODE_PATH_PATTERN)]


class CategorySpec(BaseModel):
    """The items of an analytics query: a ``category``, with a metadata ``key`` or a list of ontology ``nodes``.

    ``key`` names the metadata field of a metadata category, is required with one (see ``METADATA_CATEGORIES``) and is
    not allowed with ``node`` or ``topic``. ``nodes`` lists the ontology paths to return and is allowed only with
    ``node``; without it, every node with a count above 0 is returned. Categories outside ``IMPLEMENTED_CATEGORIES``
    are rejected after the ``key`` and ``nodes`` checks.
    """

    category: AnalyticsCategory
    key: str | None = Field(default=None, min_length=1, max_length=255)
    nodes: list[NodePath] | None = Field(default=None, max_length=MAX_NODES)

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
        return self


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
    """

    item: str
    label: str
    count: int


class CountsResponse(PaginatedResponse[CountItem]):
    pass


class CooccurrenceQuery(BaseModel):
    """Query parameters of ``GET /analytics/cooccurrence``; unknown parameters are rejected.

    The row axis (``row_category``, ``row_key``, ``row_nodes``) and the column axis (``col_category``, ``col_key``,
    ``col_nodes``) are each validated as a ``CategorySpec`` (see ``row_spec`` and ``col_spec``), and ``unit`` must be
    one of the ``CATEGORY_UNITS`` of both categories. Each axis is paged on its own, with the bounds of
    ``PaginatedQuery``.
    """

    model_config = ConfigDict(extra="forbid")

    row_category: AnalyticsCategory
    row_key: str | None = Field(default=None, min_length=1, max_length=255)
    row_nodes: list[NodePath] | None = Field(default=None, max_length=MAX_NODES)
    col_category: AnalyticsCategory
    col_key: str | None = Field(default=None, min_length=1, max_length=255)
    col_nodes: list[NodePath] | None = Field(default=None, max_length=MAX_NODES)
    unit: AnalyticsUnit
    row_cursor: int = Field(default=1, ge=1, le=1_000_000)
    row_limit: int = Field(default=25, ge=5, le=100)
    col_cursor: int = Field(default=1, ge=1, le=1_000_000)
    col_limit: int = Field(default=25, ge=5, le=100)
    # Capped at the int64 maximum: Ibis cannot compare the int64 ``count`` column with a larger Python int.
    min_count: int = Field(default=1, ge=1, le=INT64_MAX)

    @model_validator(mode="after")
    def _check_axes(self) -> Self:
        for axis, category in (("row", self.row_category), ("col", self.col_category)):
            try:
                self._spec(axis)
            except ValidationError as error:
                messages = "; ".join(str(e["msg"]).removeprefix("Value error, ") for e in error.errors())
                raise ValueError(f"{axis} axis: {messages}") from None
            if self.unit not in CATEGORY_UNITS[category]:
                raise ValueError(f"unit {self.unit} is not allowed with {axis}_category {category}")
        return self

    def _spec(self, axis: str) -> CategorySpec:
        return CategorySpec(
            category=getattr(self, f"{axis}_category"),
            key=getattr(self, f"{axis}_key"),
            nodes=getattr(self, f"{axis}_nodes"),
        )

    @property
    def row_spec(self) -> CategorySpec:
        """The row axis as a ``CategorySpec``."""
        return self._spec("row")

    @property
    def col_spec(self) -> CategorySpec:
        """The column axis as a ``CategorySpec``."""
        return self._spec("col")


class CooccurrenceCell(BaseModel):
    """The number of units that contain both the ``row`` item and the ``column`` item."""

    row: str
    column: str
    count: int


class CooccurrenceResponse(BaseModel):
    rows: CountsResponse
    columns: CountsResponse
    cells: list[CooccurrenceCell]
