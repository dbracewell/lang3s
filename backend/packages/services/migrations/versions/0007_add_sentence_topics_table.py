"""Add sentence_topics table and its topic_id index.

Revision ID: 0007_add_sentence_topics_table
Revises: 0006_add_topics_table
Create Date: 2026-12-05
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import context, op

import lang3s.services.db as services_db
from lang3s.services.common.base_model import Base

revision: str = "0007_add_sentence_topics_table"
down_revision: str | Sequence[str] | None = "0006_add_topics_table"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE_NAME = "sentence_topics"


def upgrade() -> None:
    services_db.import_models()
    bind = op.get_bind()
    table = Base.metadata.tables[TABLE_NAME]
    if context.is_offline_mode():
        table.create(bind=bind, checkfirst=False)
        return
    if not sa.inspect(bind).has_table(TABLE_NAME):
        table.create(bind=bind, checkfirst=True)


def downgrade() -> None:
    if context.is_offline_mode() or sa.inspect(op.get_bind()).has_table(TABLE_NAME):
        op.drop_table(TABLE_NAME)
