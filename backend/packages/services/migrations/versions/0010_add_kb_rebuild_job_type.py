"""Add the KBRebuild job type.

Revision ID: 0010_add_kb_rebuild_job_type
Revises: 0009_add_kb_tables
Create Date: 2026-12-22
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0010_add_kb_rebuild_job_type"
down_revision: str | Sequence[str] | None = "0009_add_kb_tables"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Postgres stores JobType member names in job_type_enum, not their values.
_ADD_KB_REBUILD = "ALTER TYPE job_type_enum ADD VALUE IF NOT EXISTS 'KBRebuild'"


def upgrade() -> None:
    # Older Postgres versions refuse ALTER TYPE ... ADD VALUE inside a transaction block.
    with op.get_context().autocommit_block():
        op.execute(_ADD_KB_REBUILD)


def downgrade() -> None:
    """Leave the enum value in place: Postgres cannot drop a value from an enum type.

    The extra value is harmless to the previous revision, which never writes it.
    """
