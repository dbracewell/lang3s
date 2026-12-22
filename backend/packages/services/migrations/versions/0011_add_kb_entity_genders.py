"""Add genders column to kb_entities for cross-document coreference gender constraints.

Revision ID: 0011_add_kb_entity_genders
Revises: 0010_add_kb_rebuild_job_type
Create Date: 2026-12-22
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0011_add_kb_entity_genders"
down_revision: str | Sequence[str] | None = "0010_add_kb_rebuild_job_type"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "kb_entities",
        sa.Column(
            "genders",
            postgresql.JSONB(),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
    )


def downgrade() -> None:
    op.drop_column("kb_entities", "genders")
