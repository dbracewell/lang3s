"""Widen document ID columns to 255 characters.

Revision ID: 0003_widen_document_id
Revises: 0002_add_jobs_table
Create Date: 2026-11-28
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0003_widen_document_id"
down_revision: str | Sequence[str] | None = "0002_add_jobs_table"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# text_annotations is HASH-partitioned; altering the parent table propagates to every partition.
_DOCUMENT_ID_COLUMNS: tuple[tuple[str, str], ...] = (
    ("documents", "id"),
    ("texts", "document_id"),
    ("text_annotations", "document_id"),
)


def _alter_length(old: int, new: int) -> None:
    for table, column in _DOCUMENT_ID_COLUMNS:
        op.alter_column(table, column, type_=sa.String(new), existing_type=sa.String(old))


def upgrade() -> None:
    _alter_length(22, 255)


def downgrade() -> None:
    _alter_length(255, 22)
