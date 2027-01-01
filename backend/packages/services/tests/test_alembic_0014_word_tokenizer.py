"""Story 220-keyword-matching: the migration that rebuilds the keyword index on sentences with ``TokenBigram``."""

import io
import re
from pathlib import Path

from alembic.config import Config
from alembic.operations import Operations
from alembic.runtime.migration import MigrationContext
from alembic.script import Script, ScriptDirectory
from sqlalchemy import Table
from sqlalchemy.dialects import postgresql
from sqlalchemy.schema import CreateIndex

from lang3s.services.common.text_models import TextAnnotationModel

ALEMBIC_INI = Path(__file__).resolve().parents[1] / "alembic.ini"
PREVIOUS_REVISION = "0013_add_annotation_batches"
INDEX = "idx_text_annotations_content_fts"


def _script() -> ScriptDirectory:
    return ScriptDirectory.from_config(Config(str(ALEMBIC_INI)))


def _migration() -> Script:
    following = [script for script in _script().walk_revisions() if script.down_revision == PREVIOUS_REVISION]
    assert len(following) == 1, f"expected one migration after {PREVIOUS_REVISION}, found {following}"
    return following[0]


def _run(direction: str) -> str:
    """The SQL that the migration emits."""
    buffer = io.StringIO()
    context = MigrationContext.configure(
        dialect_name="postgresql", opts={"as_sql": True, "output_buffer": buffer, "literal_binds": True}
    )
    migration = _migration()
    with Operations.context(context):
        getattr(migration.module, direction)()
    return " ".join(buffer.getvalue().split())


def _created_index(sql: str) -> tuple[str, ...]:
    """The table, method, column and tokenizer of the one index that ``sql`` creates."""
    created = re.findall(
        rf"CREATE INDEX (?:IF NOT EXISTS )?{INDEX} ON (\w+) USING (\w+) \((\w+)\) WITH \(tokenizer ?= ?'(\w+)'\)",
        sql.replace('"', ""),
        re.IGNORECASE,
    )
    assert len(created) == 1, sql
    return created[0]


def _assert_rebuilds_only_the_keyword_index(sql: str) -> None:
    changes = re.findall(r"\b(CREATE|DROP|ALTER|REINDEX)\b", sql, re.IGNORECASE)
    assert [change.upper() for change in changes] == ["DROP", "CREATE"], sql
    assert set(re.findall(r"\bidx_\w+", sql)) == {INDEX}, sql


def test_migration_follows_0013_and_is_the_single_head():
    migration = _migration()

    assert _script().get_heads() == [migration.revision]
    # The column that stores the revision in the database is no longer than this.
    assert len(migration.revision) <= 32


def test_upgrade_rebuilds_the_index_as_the_model_defines_it():
    sql = _run("upgrade")

    _assert_rebuilds_only_the_keyword_index(sql)
    assert _created_index(sql) == ("text_annotations", "pgroonga", "content", "TokenBigram")
    # A new database gets the index from the model, so both have to be the same.
    table = TextAnnotationModel.__table__
    assert isinstance(table, Table)
    index = next(index for index in table.indexes if index.name == INDEX)
    assert _created_index(str(CreateIndex(index).compile(dialect=postgresql.dialect()))) == _created_index(sql)


def test_downgrade_restores_the_previous_tokenizer():
    sql = _run("downgrade")

    _assert_rebuilds_only_the_keyword_index(sql)
    assert _created_index(sql) == ("text_annotations", "pgroonga", "content", "TokenBigramSplitSymbolAlphaDigit")
