"""Add topics table and its HNSW embedding index.

Revision ID: 0006_add_topics_table
Revises: 0005_single_active_reannotation
Create Date: 2026-12-05
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import context, op

import lang3s.services.db as services_db
from lang3s.services.common.base_model import Base

revision: str = "0006_add_topics_table"
down_revision: str | Sequence[str] | None = "0005_single_active_reannotation"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

INDEX_NAME = "idx_topics_embedding_hnsw"


def upgrade() -> None:
    services_db.import_models()
    bind = op.get_bind()
    topics_table = Base.metadata.tables["topics"]
    if context.is_offline_mode():
        topics_table.create(bind=bind, checkfirst=False)
        return
    if not sa.inspect(bind).has_table("topics"):
        topics_table.create(bind=bind, checkfirst=True)


def downgrade() -> None:
    offline = context.is_offline_mode()
    if offline or sa.inspect(op.get_bind()).has_table("topics"):
        op.drop_index(INDEX_NAME, table_name="topics", if_exists=not offline)
        op.drop_table("topics")
