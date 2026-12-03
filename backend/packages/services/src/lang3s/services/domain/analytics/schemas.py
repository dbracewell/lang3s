"""Request and response models for the analytics endpoints (plain Pydantic, no Ibis or DuckDB)."""

from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

type AnnotationGroupBy = Literal["type", "mapping", "value", "source", "node"]
"""Annotation columns that counts may be grouped by. Only these names ever reach the query as column names.

``node`` is not stored in the snapshots: it is the ontology path of the node that the annotation's ``mapping`` is mapped
to, joined in at query time (see ``queries.with_node``).
"""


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
    node: str | None = Field(default=None, max_length=255, pattern=r"^[A-Za-z0-9_-]+(\.[A-Za-z0-9_-]+)*$")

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
