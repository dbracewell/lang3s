"""Rebuild the keyword index on annotations with TokenBigram, which keeps runs of letters and of digits whole.

Revision ID: 0014_word_tokenizer
Revises: 0013_add_annotation_batches
Create Date: 2026-12-31
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0014_word_tokenizer"
down_revision: str | Sequence[str] | None = "0013_add_annotation_batches"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

INDEX_NAME = "idx_text_annotations_content_fts"
TABLE_NAME = "text_annotations"


def upgrade() -> None:
    # In a new database, the baseline has created the index from the current models. Rebuilding it there is harmless.
    _rebuild_index("TokenBigram")


def downgrade() -> None:
    _rebuild_index("TokenBigramSplitSymbolAlphaDigit")


def _rebuild_index(tokenizer: str) -> None:
    op.drop_index(INDEX_NAME, table_name=TABLE_NAME)
    op.create_index(
        INDEX_NAME,
        TABLE_NAME,
        ["content"],
        postgresql_using="pgroonga",
        postgresql_with={"tokenizer": f"'{tokenizer}'"},
    )
