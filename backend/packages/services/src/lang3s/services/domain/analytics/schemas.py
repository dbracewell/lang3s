"""Request and response models for the analytics endpoints (plain Pydantic, no Ibis or DuckDB)."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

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
    annotations mapped to that node or to any of its descendants. The route resolves it to those mappings before the
    query runs (see ``sources.annotations``).
    """

    type: str | None = None
    node: str | None = Field(default=None, max_length=255, pattern=r"^[A-Za-z0-9_]+(\.[A-Za-z0-9_]+)*$")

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
    """Query parameters of ``GET /analytics/annotations/counts``; unknown parameters such as ``job_id`` are rejected."""

    model_config = ConfigDict(extra="forbid")

    limit: int = Field(default=100, ge=1, le=1000)


class AnnotationCountsResponse(BaseModel):
    rows: list[dict[str, str | int | None]]
