"""Add jobs table and status/type enums.

Revision ID: 0002_add_jobs_table
Revises: 0001_baseline
Create Date: 2026-11-23
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import context, op
from sqlalchemy.dialects import postgresql

import lang3s.services.db as services_db
from lang3s.services.common.base_model import Base

revision: str = "0002_add_jobs_table"
down_revision: str | Sequence[str] | None = "0001_baseline"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    services_db.import_models()
    bind = op.get_bind()
    jobs_table = Base.metadata.tables["jobs"]
    if context.is_offline_mode():
        jobs_table.create(bind=bind, checkfirst=False)
        return
    if not sa.inspect(bind).has_table("jobs"):
        jobs_table.create(bind=bind, checkfirst=True)


def downgrade() -> None:
    services_db.import_models()
    bind = op.get_bind()
    offline = context.is_offline_mode()
    if offline or sa.inspect(bind).has_table("jobs"):
        Base.metadata.tables["jobs"].drop(bind=bind, checkfirst=not offline)
    postgresql.ENUM(name="job_status_enum").drop(bind, checkfirst=not offline)
    postgresql.ENUM(name="job_type_enum").drop(bind, checkfirst=not offline)
