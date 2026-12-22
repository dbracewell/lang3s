"""Add alias_counts column to kb_entities for frequency-aware canonical name selection.

Revision ID: 0012_add_kb_entity_alias_counts
Revises: 0011_add_kb_entity_genders
Create Date: 2026-12-22
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0012_add_kb_entity_alias_counts"
down_revision: str | Sequence[str] | None = "0011_add_kb_entity_genders"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "kb_entities",
        sa.Column(
            "alias_counts",
            postgresql.JSONB(),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
    )


def downgrade() -> None:
    op.drop_column("kb_entities", "alias_counts")
