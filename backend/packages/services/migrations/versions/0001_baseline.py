"""Baseline: the extensions, every model table and the text_annotations partitions, as built by db:push.

Revision ID: 0001_baseline
Revises:
Create Date: 2026-11-22
"""

from collections.abc import Sequence

from alembic import op

import lang3s.services.db as services_db
from lang3s.services.common.base_model import Base

revision: str = "0001_baseline"
down_revision: str | Sequence[str] | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    services_db.create_schema(op.get_bind())


def downgrade() -> None:
    """Drop every model table (the partitions go with text_annotations). The extensions and the
    ``jsonb_array_to_text_array`` SQL function are left in place."""
    services_db.import_models()
    Base.metadata.drop_all(op.get_bind(), checkfirst=True)
