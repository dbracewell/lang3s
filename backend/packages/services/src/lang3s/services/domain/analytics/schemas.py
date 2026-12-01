"""Request and response models for the analytics endpoints (plain Pydantic, no Ibis or DuckDB)."""

from typing import Literal

from pydantic import BaseModel, Field, field_validator

type AnnotationGroupBy = Literal["type", "mapping", "value", "job_id"]
"""Annotation columns that counts may be grouped by. Only these names ever reach the query as column names."""


class AnnotationFilter(BaseModel):
    """Optional filters shared by every annotation analytics query.

    Every field must name an annotation column: ``sources.annotations`` applies each non-``None`` field as an equality
    filter and rejects a field with no matching column, so a new filter cannot be silently ignored.
    """

    type: str | None = None
    job_id: int | None = Field(default=None, ge=1, le=2**31 - 1)

    def annotation_filter(self) -> "AnnotationFilter":
        """Return only the base filter fields, as a plain ``AnnotationFilter``.

        Query schemas that extend ``AnnotationFilter`` inherit this, so each can hand its shared filters to
        ``sources.annotations`` without passing along its own query-specific fields.
        """
        return AnnotationFilter.model_validate(self.model_dump(include=set(AnnotationFilter.model_fields)))


class AnnotationCountsQuery(AnnotationFilter):
    group_by: list[AnnotationGroupBy] = Field(min_length=1, max_length=3)
    limit: int = Field(default=100, ge=1, le=1000)

    @field_validator("group_by")
    @classmethod
    def _distinct_group_by(cls, value: list[AnnotationGroupBy]) -> list[AnnotationGroupBy]:
        if len(set(value)) != len(value):
            raise ValueError("group_by values must not repeat")
        return value


class AnnotationCountsResponse(BaseModel):
    rows: list[dict[str, str | int | None]]
