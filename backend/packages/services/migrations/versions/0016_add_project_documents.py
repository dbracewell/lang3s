"""Add the documents that were selected or rejected for a project.

Revision ID: 0016_add_project_documents
Revises: 0015_add_projects
Create Date: 2027-01-02
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import context, op

revision: str = "0016_add_project_documents"
down_revision: str | Sequence[str] | None = "0015_add_projects"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE_NAME = "project_documents"


def upgrade() -> None:
    # In a new database, the baseline has created the table from the current models.
    if not context.is_offline_mode() and sa.inspect(op.get_bind()).has_table(TABLE_NAME):
        return
    op.create_table(
        TABLE_NAME,
        sa.Column("project_id", sa.UUID(), nullable=False),
        sa.Column("document_id", sa.String(length=255), nullable=False),
        sa.Column("state", sa.String(), nullable=False),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["document_id"], ["documents.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("project_id", "document_id"),
    )
    op.create_index("ix_project_documents_document_id", TABLE_NAME, ["document_id"])


def downgrade() -> None:
    op.drop_table(TABLE_NAME)
