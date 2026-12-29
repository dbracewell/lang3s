"""Story 195: the ``annotation_batches`` table, which records each saved batch together with its job's counts."""

import io
import re
from pathlib import Path
from types import SimpleNamespace

import alembic.context
import pytest
import sqlalchemy
from alembic.config import Config
from alembic.operations import Operations
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory

ALEMBIC_INI = Path(__file__).resolve().parents[1] / "alembic.ini"
REVISION_ID = "0013_add_annotation_batches"
TABLE = "annotation_batches"


def _script() -> ScriptDirectory:
    return ScriptDirectory.from_config(Config(str(ALEMBIC_INI)))


def _run(monkeypatch: pytest.MonkeyPatch, direction: str, *, offline: bool = True, has_table: bool = False) -> str:
    """The SQL that the migration emits, offline or on a database with or without the table."""
    script = _script()
    assert REVISION_ID in {r.revision for r in script.walk_revisions()}, f"missing migration revision {REVISION_ID}"
    monkeypatch.setattr(alembic.context, "is_offline_mode", lambda: offline)
    inspector = SimpleNamespace(has_table=lambda _name, *_args, **_kwargs: has_table)
    monkeypatch.setattr(sqlalchemy, "inspect", lambda _bind: inspector)
    buffer = io.StringIO()
    context = MigrationContext.configure(
        dialect_name="postgresql", opts={"as_sql": True, "output_buffer": buffer, "literal_binds": True}
    )
    with Operations.context(context):
        getattr(script.get_revision(REVISION_ID).module, direction)()
    return " ".join(buffer.getvalue().split())


def test_migration_0013_follows_0012_and_is_the_single_head():
    script = _script()
    assert len(script.get_heads()) == 1
    assert REVISION_ID in {r.revision for r in script.walk_revisions()}
    assert script.get_revision(REVISION_ID).down_revision == "0012_add_kb_entity_alias_counts"


@pytest.mark.parametrize("offline", [True, False])
def test_migration_0013_upgrade_creates_the_table_that_is_deleted_with_its_job(
    monkeypatch: pytest.MonkeyPatch, offline: bool
):
    sql = _run(monkeypatch, "upgrade", offline=offline)

    assert re.findall(r"CREATE TABLE (\w+)", sql) == [TABLE], sql
    assert re.search(r"PRIMARY KEY \(batch_id\)", sql), sql
    assert re.search(r"FOREIGN KEY ?\(job_id\) REFERENCES jobs ?\(id\) ON DELETE CASCADE", sql), sql
    assert re.search(r"\bsaved_ids JSONB\b", sql), sql
    assert re.search(r"\bcreated_at TIMESTAMP", sql), sql


def test_migration_0013_upgrade_accepts_a_new_database_where_0001_created_every_table(
    monkeypatch: pytest.MonkeyPatch,
):
    assert "CREATE" not in _run(monkeypatch, "upgrade", offline=False, has_table=True)


def test_migration_0013_downgrade_removes_only_the_table(monkeypatch: pytest.MonkeyPatch):
    sql = _run(monkeypatch, "downgrade")

    assert re.findall(r"DROP TABLE (\w+)", sql) == [TABLE], sql
