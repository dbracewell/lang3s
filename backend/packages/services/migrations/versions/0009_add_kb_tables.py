"""Add kb_entities, kb_entity_aliases, and kb_entity_mentions tables.

Revision ID: 0009_add_kb_tables
Revises: 0008_backfill_ontology_include_in_kb
Create Date: 2026-12-22
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import context, op

import lang3s.services.db as services_db
from lang3s.services.common.base_model import Base

revision: str = "0009_add_kb_tables"
down_revision: str | Sequence[str] | None = "0008_backfill_ontology_include_in_kb"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE_NAMES: tuple[str, ...] = ("kb_entities", "kb_entity_aliases", "kb_entity_mentions")


def upgrade() -> None:
    services_db.import_models()
    bind = op.get_bind()
    if context.is_offline_mode():
        for name in TABLE_NAMES:
            Base.metadata.tables[name].create(bind=bind, checkfirst=False)
        return
    inspector = sa.inspect(bind)
    for name in TABLE_NAMES:
        if not inspector.has_table(name):
            Base.metadata.tables[name].create(bind=bind, checkfirst=True)


def downgrade() -> None:
    offline = context.is_offline_mode()
    inspector = None if offline else sa.inspect(op.get_bind())
    for name in reversed(TABLE_NAMES):
        if offline or (inspector is not None and inspector.has_table(name)):
            op.drop_table(name)
