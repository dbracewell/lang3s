"""Story 082-topics-persisted, AC1: ``TopicModel`` (table ``topics``) and the Alembic migration that adds it.

The model and the new revision are looked up inside each test, so every test fails on its own while they don't exist.
No database is needed: the column/index checks read the SQLAlchemy table metadata, and the migration runs in Alembic's
offline (``--sql``) mode with the PostgreSQL dialect, the same way the 0004/0005 migration tests do.
"""

import importlib
import io
import re
from pathlib import Path
from typing import Any

import alembic.context
import pytest
from alembic.config import Config
from alembic.operations import Operations
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from pgvector.sqlalchemy import HALFVEC
from sqlalchemy import Boolean, DateTime, Integer, Text
from sqlalchemy.dialects import postgresql
from sqlalchemy.schema import CreateIndex, CreateTable

from lang3s.core import config

SERVICES_DIR = Path(__file__).resolve().parents[1]
ALEMBIC_INI = SERVICES_DIR / "alembic.ini"
NEW_REVISION = "0006_add_topics_table"
PREVIOUS_REVISION = "0005_single_active_reannotation"
TABLE = "topics"
INDEX_NAME = "idx_topics_embedding_hnsw"
COLUMNS = ("id", "name", "is_fixed", "embedding", "sentence_count", "document_count", "created_at", "updated_at")


def _topic_model() -> Any:
    """Import TopicModel inside each test so each one fails on its own while it doesn't exist."""
    return importlib.import_module("lang3s.services.domain.topic.models").TopicModel


def _table() -> Any:
    return _topic_model().__table__


def _script() -> ScriptDirectory:
    return ScriptDirectory.from_config(Config(str(ALEMBIC_INI)))


# ====================================================================================================================
# AC1: TopicModel columns and index
# ====================================================================================================================


def test_ac1_topic_model_maps_the_topics_table():
    from lang3s.services.common.base_model import Base

    model = _topic_model()
    assert issubclass(model, Base)
    assert model.__tablename__ == TABLE
    assert Base.metadata.tables[TABLE] is _table()


def test_ac1_topic_model_has_exactly_the_story_columns():
    assert set(_table().columns.keys()) == set(COLUMNS)


@pytest.mark.parametrize("name", COLUMNS)
def test_ac1_every_topic_column_is_not_null(name: str):
    column = _table().columns[name]
    assert column.nullable is False, f"{name} must be NOT NULL"


def test_ac1_id_is_an_autoincrement_integer_primary_key():
    column = _table().columns["id"]
    assert isinstance(column.type, Integer)
    assert column.primary_key is True
    assert [c.name for c in _table().primary_key.columns] == ["id"]
    assert column.autoincrement in (True, "auto")
    ddl = " ".join(str(CreateTable(_table()).compile(dialect=postgresql.dialect())).split())
    assert re.search(r"\bid SERIAL NOT NULL\b", ddl), ddl


def test_ac1_name_is_text():
    assert isinstance(_table().columns["name"].type, Text)


def test_ac1_is_fixed_is_boolean():
    assert isinstance(_table().columns["is_fixed"].type, Boolean)


@pytest.mark.parametrize("name", ["sentence_count", "document_count"])
def test_ac1_counts_are_integers(name: str):
    assert isinstance(_table().columns[name].type, Integer)


def test_ac1_embedding_is_a_halfvec_of_the_semantic_embedding_dimension():
    column_type = _table().columns["embedding"].type
    assert isinstance(column_type, HALFVEC)
    assert column_type.dim == config.semantic_embedding_dimension


@pytest.mark.parametrize("name", ["created_at", "updated_at"])
def test_ac1_timestamps_are_timezone_aware_and_set_by_the_server(name: str):
    column = _table().columns[name]
    assert isinstance(column.type, DateTime)
    assert column.type.timezone is True
    assert column.server_default is not None, f"{name} must have a server default"


def test_ac1_embedding_has_the_hnsw_cosine_index():
    indexes = {index.name: index for index in _table().indexes}
    assert INDEX_NAME in indexes, sorted(str(n) for n in indexes)
    index = indexes[INDEX_NAME]
    assert [c.name for c in index.columns] == ["embedding"]
    assert index.dialect_options["postgresql"]["using"] == "hnsw"
    assert index.dialect_options["postgresql"]["ops"] == {"embedding": "halfvec_cosine_ops"}
    ddl = " ".join(str(CreateIndex(index).compile(dialect=postgresql.dialect())).split())
    assert re.search(rf"CREATE INDEX {INDEX_NAME} ON {TABLE} USING hnsw \(embedding halfvec_cosine_ops\)", ddl), ddl


# ====================================================================================================================
# AC1: the new Alembic revision creates the table and index; its downgrade drops them
# ====================================================================================================================


def test_ac1_topics_revision_is_the_single_head_after_0005():
    script = _script()
    # Story 083 adds 0007_add_sentence_topics_table on top, so 0006 is in the single linear history, not the head.
    heads = script.get_heads()
    assert len(heads) == 1, heads
    assert NEW_REVISION in {r.revision for r in script.walk_revisions("base", heads[0])}
    rev = script.get_revision(NEW_REVISION)
    assert rev is not None
    assert rev.down_revision == PREVIOUS_REVISION


def _offline_sql(monkeypatch: pytest.MonkeyPatch, direction: str) -> str:
    script = _script()
    assert NEW_REVISION in {r.revision for r in script.walk_revisions()}, f"revision {NEW_REVISION} missing"
    rev = script.get_revision(NEW_REVISION)
    assert rev is not None
    monkeypatch.setattr(alembic.context, "is_offline_mode", lambda: True)
    buf = io.StringIO()
    ctx = MigrationContext.configure(
        dialect_name="postgresql",
        opts={"as_sql": True, "output_buffer": buf, "literal_binds": True},
    )
    with Operations.context(ctx):
        getattr(rev.module, direction)()
    return " ".join(buf.getvalue().split())


def test_ac1_upgrade_creates_the_topics_table(monkeypatch: pytest.MonkeyPatch):
    sql = _offline_sql(monkeypatch, "upgrade")

    match = re.search(rf"CREATE TABLE (?:IF NOT EXISTS )?\"?{TABLE}\"? \((?P<body>.+?)\)\s*;", sql, re.IGNORECASE)
    assert match, sql
    body = match.group("body")
    for column in COLUMNS:
        assert re.search(rf"\b{column}\b", body), f"{column} missing from CREATE TABLE: {body}"
    assert re.search(rf"\bembedding HALFVEC\({config.semantic_embedding_dimension}\) NOT NULL", body), body
    assert re.search(r"PRIMARY KEY \(id\)", body), body


def test_ac1_upgrade_creates_the_hnsw_index(monkeypatch: pytest.MonkeyPatch):
    sql = _offline_sql(monkeypatch, "upgrade")

    assert re.search(
        rf"CREATE INDEX (?:IF NOT EXISTS )?\"?{INDEX_NAME}\"? ON \"?{TABLE}\"? "
        r"USING hnsw \(embedding halfvec_cosine_ops\)",
        sql,
        re.IGNORECASE,
    ), sql


def test_ac1_upgrade_touches_no_other_table(monkeypatch: pytest.MonkeyPatch):
    sql = _offline_sql(monkeypatch, "upgrade")

    created = re.findall(r"CREATE TABLE (?:IF NOT EXISTS )?\"?(\w+)\"?", sql, re.IGNORECASE)
    assert created == [TABLE], created
    assert not re.search(r"\b(?:DROP|ALTER)\s+TABLE\b", sql, re.IGNORECASE), sql


def test_ac1_downgrade_drops_the_topics_table_and_index(monkeypatch: pytest.MonkeyPatch):
    sql = _offline_sql(monkeypatch, "downgrade")

    assert re.search(rf"DROP TABLE (?:IF EXISTS )?\"?{TABLE}\"?", sql, re.IGNORECASE), sql
    # Dropping the table drops its index too; an explicit DROP INDEX, if present, must come before the table drop.
    index_drop = re.search(rf"DROP INDEX (?:IF EXISTS )?\"?{INDEX_NAME}\"?", sql, re.IGNORECASE)
    table_drop = re.search(rf"DROP TABLE (?:IF EXISTS )?\"?{TABLE}\"?", sql, re.IGNORECASE)
    assert table_drop is not None
    if index_drop is not None:
        assert index_drop.start() < table_drop.start(), sql
    dropped = re.findall(r"DROP TABLE (?:IF EXISTS )?\"?(\w+)\"?", sql, re.IGNORECASE)
    assert dropped == [TABLE], dropped
    assert not re.search(r"\bCREATE\s+(?:TABLE|INDEX)\b", sql, re.IGNORECASE), sql


# ====================================================================================================================
# AC1 (review T1): online mode. On a database already at 0005 the upgrade creates the table and index; on a fresh
# database (0001_baseline already created ``topics`` from the model metadata) it creates nothing. The downgrade drops
# the index and table when the table exists and does nothing when it doesn't. ``sqlalchemy.inspect`` is replaced with
# a fake inspector; the DDL is captured through Alembic's SQL output instead of a live connection.
# ====================================================================================================================


class _FakeInspector:
    def __init__(self, has_topics: bool):
        self.has_topics = has_topics
        self.asked: list[str] = []

    def has_table(self, name: str, *args: Any, **kwargs: Any) -> bool:
        self.asked.append(name)
        return self.has_topics if name == TABLE else False


def _online_sql(monkeypatch: pytest.MonkeyPatch, direction: str, *, has_topics: bool) -> tuple[str, _FakeInspector]:
    import sqlalchemy

    script = _script()
    rev = script.get_revision(NEW_REVISION)
    assert rev is not None
    inspector = _FakeInspector(has_topics)
    monkeypatch.setattr(alembic.context, "is_offline_mode", lambda: False)
    monkeypatch.setattr(sqlalchemy, "inspect", lambda bind, *a, **k: inspector)
    if hasattr(rev.module, "inspect"):
        monkeypatch.setattr(rev.module, "inspect", lambda bind, *a, **k: inspector)
    buf = io.StringIO()
    ctx = MigrationContext.configure(
        dialect_name="postgresql",
        opts={"as_sql": True, "output_buffer": buf, "literal_binds": True},
    )
    with Operations.context(ctx):
        getattr(rev.module, direction)()
    return " ".join(buf.getvalue().split()), inspector


def test_t1_online_upgrade_on_an_existing_database_creates_the_table_and_index(monkeypatch: pytest.MonkeyPatch):
    sql, inspector = _online_sql(monkeypatch, "upgrade", has_topics=False)

    assert TABLE in inspector.asked
    created = re.findall(r"CREATE TABLE (?:IF NOT EXISTS )?\"?(\w+)\"?", sql, re.IGNORECASE)
    assert created == [TABLE], sql
    assert re.search(
        rf"CREATE INDEX (?:IF NOT EXISTS )?\"?{INDEX_NAME}\"? ON \"?{TABLE}\"? "
        r"USING hnsw \(embedding halfvec_cosine_ops\)",
        sql,
        re.IGNORECASE,
    ), sql
    assert not re.search(r"\bDROP\b", sql, re.IGNORECASE), sql


def test_t1_online_upgrade_after_the_baseline_created_topics_creates_nothing(monkeypatch: pytest.MonkeyPatch):
    sql, inspector = _online_sql(monkeypatch, "upgrade", has_topics=True)

    assert TABLE in inspector.asked
    assert not re.search(r"\b(?:CREATE|DROP|ALTER)\b", sql, re.IGNORECASE), sql


def test_t1_online_downgrade_drops_the_index_and_table_when_present(monkeypatch: pytest.MonkeyPatch):
    sql, _ = _online_sql(monkeypatch, "downgrade", has_topics=True)

    table_drop = re.search(rf"DROP TABLE (?:IF EXISTS )?\"?{TABLE}\"?", sql, re.IGNORECASE)
    assert table_drop is not None, sql
    index_drop = re.search(rf"DROP INDEX (?:IF EXISTS )?\"?{INDEX_NAME}\"?", sql, re.IGNORECASE)
    if index_drop is not None:
        assert index_drop.start() < table_drop.start(), sql
    assert re.findall(r"DROP TABLE (?:IF EXISTS )?\"?(\w+)\"?", sql, re.IGNORECASE) == [TABLE]
    assert not re.search(r"\bCREATE\b", sql, re.IGNORECASE), sql


def test_t1_online_downgrade_without_the_table_does_nothing(monkeypatch: pytest.MonkeyPatch):
    sql, inspector = _online_sql(monkeypatch, "downgrade", has_topics=False)

    assert TABLE in inspector.asked
    assert sql == "", sql
