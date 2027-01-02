"""Add projects, which are saved search criteria with an owner.

Revision ID: 0015_add_projects
Revises: 0014_word_tokenizer
Create Date: 2027-01-02
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import context, op
from sqlalchemy.dialects import postgresql

revision: str = "0015_add_projects"
down_revision: str | Sequence[str] | None = "0014_word_tokenizer"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE_NAME = "projects"


def upgrade() -> None:
    # In a new database, the baseline has created the table from the current models.
    if not context.is_offline_mode() and sa.inspect(op.get_bind()).has_table(TABLE_NAME):
        return
    op.create_table(
        TABLE_NAME,
        sa.Column("id", sa.UUID(), server_default=sa.func.gen_random_uuid(), nullable=False),
        sa.Column("user_id", sa.String(), nullable=False),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("criteria", postgresql.JSONB(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_projects_user_id_updated_at_id",
        TABLE_NAME,
        ["user_id", sa.column("updated_at").desc(), "id"],
    )


def downgrade() -> None:
    op.drop_table(TABLE_NAME)
