"""Add annotation_batches, which records each saved annotation batch together with its job's counts.

Revision ID: 0013_add_annotation_batches
Revises: 0012_add_kb_entity_alias_counts
Create Date: 2026-12-29
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import context, op
from sqlalchemy.dialects import postgresql

revision: str = "0013_add_annotation_batches"
down_revision: str | Sequence[str] | None = "0012_add_kb_entity_alias_counts"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE_NAME = "annotation_batches"


def upgrade() -> None:
    # In a new database, the baseline has created the table from the current models.
    if not context.is_offline_mode() and sa.inspect(op.get_bind()).has_table(TABLE_NAME):
        return
    op.create_table(
        TABLE_NAME,
        sa.Column("batch_id", sa.String(), nullable=False),
        sa.Column("job_id", sa.Integer(), nullable=False),
        sa.Column("saved_ids", postgresql.JSONB(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["job_id"], ["jobs.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("batch_id"),
    )


def downgrade() -> None:
    op.drop_table(TABLE_NAME)
