"""Allow at most one waiting or running Reannotation job.

Revision ID: 0005_single_active_reannotation
Revises: 0004_add_reannotation_job_type
Create Date: 2026-12-02
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0005_single_active_reannotation"
down_revision: str | Sequence[str] | None = "0004_add_reannotation_job_type"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_INDEX_NAME = "uq_jobs_single_active_reannotation"

# Postgres stores the JobType and JobStatus member names in their enum types, not their values.
_ACTIVE_REANNOTATION = "type = 'Reannotation' AND status IN ('Waiting', 'Running')"


def upgrade() -> None:
    # 0001/0002 build the jobs table from the current model metadata, which already declares this index.
    op.create_index(
        _INDEX_NAME,
        "jobs",
        ["type"],
        unique=True,
        postgresql_where=sa.text(_ACTIVE_REANNOTATION),
        if_not_exists=True,
    )


def downgrade() -> None:
    op.drop_index(_INDEX_NAME, table_name="jobs", if_exists=True)
