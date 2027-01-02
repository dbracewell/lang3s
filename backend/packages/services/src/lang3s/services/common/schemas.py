import math
from typing import Any

from pydantic import BaseModel, Field


class PaginatedQuery(BaseModel):
    cursor: int = Field(default=1, ge=1, le=1_000_000)
    limit: int = Field(default=25, ge=5, le=100)

    @property
    def offset(self) -> int:
        return (self.cursor - 1) * self.limit

    def paging_fields(self, total: int) -> dict[str, Any]:
        """Return the fields of a ``PaginatedResponse`` other than its items, for ``total`` items on all pages."""
        total_pages = math.ceil(total / self.limit)
        return {
            "total": total,
            "total_pages": total_pages,
            "next_cursor": self.cursor + 1 if self.cursor < total_pages else None,
            "previous_cursor": min(self.cursor - 1, total_pages) if self.cursor > 1 and total_pages > 0 else None,
        }

    def generate_page(self, r: list) -> tuple[int | None, list]:
        if len(r) > self.limit:
            return self.cursor + 1, r[:-1]
        return None, r


class PaginatedResponse[T](BaseModel):
    items: list[T]
    total: int = 0
    total_pages: int = 0
    next_cursor: int | None = None
    previous_cursor: int | None = None
