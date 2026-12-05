"""Story 083-sentence-topic-assignments, AC1: ``SentenceTopicModel`` (table ``sentence_topics``) and the Alembic
migration ``0007_add_sentence_topics_table`` that adds it.

The model and the new revision are looked up inside each test, so every test fails on its own while they don't exist.
No database is needed: the column/key/index checks read the SQLAlchemy table metadata and its compiled PostgreSQL DDL,
and the migration runs in Alembic's offline (``--sql``) mode with the PostgreSQL dialect, as in
``test_topic_migration.py``. The online mode replaces ``sqlalchemy.inspect`` with a fake inspector.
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
from sqlalchemy import Float, Integer, String
from sqlalchemy.dialects import postgresql
from sqlalchemy.schema import CreateIndex, CreateTable

SERVICES_DIR = Path(__file__).resolve().parents[1]
ALEMBIC_INI = SERVICES_DIR / "alembic.ini"
NEW_REVISION = "0007_add_sentence_topics_table"
PREVIOUS_REVISION = "0006_add_topics_table"
TABLE = "sentence_topics"
COLUMNS = ("document_id", "sentence_id", "topic_id", "similarity")
# column -> (referenced table, referenced column)
FOREIGN_KEYS = {
    "document_id": ("documents", "id"),
    "sentence_id": ("text_annotations", "id"),
    "topic_id": ("topics", "id"),
}


def _model() -> Any:
    """Import SentenceTopicModel inside each test so each one fails on its own while it doesn't exist."""
    return importlib.import_module("lang3s.services.domain.topic.models").SentenceTopicModel


def _table() -> Any:
    return _model().__table__


def _ddl() -> str:
    return " ".join(str(CreateTable(_table()).compile(dialect=postgresql.dialect())).split())


def _script() -> ScriptDirectory:
    return ScriptDirectory.from_config(Config(str(ALEMBIC_INI)))


# ====================================================================================================================
# AC1: SentenceTopicModel columns, primary key, foreign keys and index
# ====================================================================================================================


def test_ac1_sentence_topic_model_maps_the_sentence_topics_table():
    from lang3s.services.common.base_model import Base

    model = _model()
    assert issubclass(model, Base)
    assert model.__tablename__ == TABLE
    assert Base.metadata.tables[TABLE] is _table()


def test_ac1_sentence_topic_model_has_exactly_the_story_columns():
    assert set(_table().columns.keys()) == set(COLUMNS)


@pytest.mark.parametrize("name", COLUMNS)
def test_ac1_every_sentence_topic_column_is_not_null(name: str):
    assert _table().columns[name].nullable is False, f"{name} must be NOT NULL"


def test_ac1_column_types():
    columns = _table().columns
    assert isinstance(columns["similarity"].type, Float)
    assert isinstance(columns["topic_id"].type, Integer)
    assert isinstance(columns["sentence_id"].type, String)
    assert columns["sentence_id"].type.length == 22
    assert isinstance(columns["document_id"].type, String)


def test_ac1_document_id_matches_the_documents_id_type():
    from lang3s.services.common.text_models import DocumentModel

    doc_type = DocumentModel.__table__.columns["id"].type
    column_type = _table().columns["document_id"].type
    assert isinstance(column_type, type(doc_type))
    assert getattr(column_type, "length", None) == getattr(doc_type, "length", None)


def test_ac1_primary_key_is_sentence_id_then_topic_id():
    assert [c.name for c in _table().primary_key.columns] == ["sentence_id", "topic_id"]
    assert re.search(r"PRIMARY KEY \(sentence_id, topic_id\)", _ddl()), _ddl()


@pytest.mark.parametrize("column", sorted(FOREIGN_KEYS))
def test_ac1_foreign_keys_reference_their_tables_and_cascade_on_delete(column: str):
    target_table, target_column = FOREIGN_KEYS[column]
    fks = list(_table().columns[column].foreign_keys)
    assert len(fks) == 1, fks
    (fk,) = fks
    assert fk.column.table.name == target_table
    assert fk.column.name == target_column
    assert (fk.ondelete or "").upper() == "CASCADE"
    ddl = _ddl()
    assert re.search(
        rf"FOREIGN KEY ?\({column}\) REFERENCES {target_table} ?\({target_column}\) ON DELETE CASCADE", ddl
    ), ddl


def test_ac1_topic_id_is_indexed():
    indexes = [index for index in _table().indexes if [c.name for c in index.columns] == ["topic_id"]]
    assert len(indexes) == 1, [(i.name, [c.name for c in i.columns]) for i in _table().indexes]
    ddl = " ".join(str(CreateIndex(indexes[0]).compile(dialect=postgresql.dialect())).split())
    assert re.search(rf"CREATE INDEX \S+ ON {TABLE} \(topic_id\)", ddl), ddl


def test_d1_document_id_is_indexed():
    """Deleting or re-ingesting a document cascades to ``sentence_topics`` by ``document_id``, and per-document topic
    lookups filter on it, so it needs its own single-column index (besides the ``topic_id`` one)."""
    indexes = [index for index in _table().indexes if [c.name for c in index.columns] == ["document_id"]]
    assert len(indexes) == 1, [(i.name, [c.name for c in i.columns]) for i in _table().indexes]
    ddl = " ".join(str(CreateIndex(indexes[0]).compile(dialect=postgresql.dialect())).split())
    assert re.search(rf"CREATE INDEX \S+ ON {TABLE} \(document_id\)", ddl), ddl


def test_d1_sentence_topics_indexes_are_exactly_topic_id_and_document_id():
    columns = sorted(tuple(c.name for c in index.columns) for index in _table().indexes)
    assert columns == [("document_id",), ("topic_id",)], columns


# ====================================================================================================================
# AC1: the new Alembic revision creates the table and its topic_id index; its downgrade drops the table
# ====================================================================================================================


def test_ac1_sentence_topics_revision_is_the_single_head_after_0006():
    script = _script()
    heads = script.get_heads()
    assert len(heads) == 1, heads
    assert NEW_REVISION in {r.revision for r in script.walk_revisions()}, f"revision {NEW_REVISION} missing"
    rev = script.get_revision(NEW_REVISION)
    assert rev is not None
    assert rev.down_revision == PREVIOUS_REVISION
    # 0007 is reachable from the head, so the history stays linear (a later story may add revisions on top).
    assert NEW_REVISION in {r.revision for r in script.walk_revisions("base", heads[0])}


def _run(monkeypatch: pytest.MonkeyPatch, direction: str, *, offline: bool, inspector: Any = None) -> str:
    import sqlalchemy

    script = _script()
    assert NEW_REVISION in {r.revision for r in script.walk_revisions()}, f"revision {NEW_REVISION} missing"
    rev = script.get_revision(NEW_REVISION)
    assert rev is not None
    monkeypatch.setattr(alembic.context, "is_offline_mode", lambda: offline)
    if inspector is not None:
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
    return " ".join(buf.getvalue().split())


def _create_table_body(sql: str) -> str:
    match = re.search(rf"CREATE TABLE (?:IF NOT EXISTS )?\"?{TABLE}\"? \((?P<body>.+?)\)\s*;", sql, re.IGNORECASE)
    assert match, sql
    return match.group("body")


def _assert_creates_table_and_index(sql: str) -> None:
    created = re.findall(r"CREATE TABLE (?:IF NOT EXISTS )?\"?(\w+)\"?", sql, re.IGNORECASE)
    assert created == [TABLE], created
    body = _create_table_body(sql)
    for column in COLUMNS:
        assert re.search(rf"\b{column}\b[^,]*NOT NULL", body), f"{column} missing or nullable: {body}"
    assert re.search(r"\bsimilarity (?:FLOAT|DOUBLE PRECISION|REAL)\b", body, re.IGNORECASE), body
    assert re.search(r"PRIMARY KEY \(sentence_id, topic_id\)", body), body
    for column, (target_table, target_column) in FOREIGN_KEYS.items():
        assert re.search(
            rf"FOREIGN KEY ?\({column}\) REFERENCES {target_table} ?\({target_column}\) ON DELETE CASCADE", body
        ), f"{column} FK: {body}"
    for column in ("topic_id", "document_id"):
        assert re.search(rf"CREATE INDEX (?:IF NOT EXISTS )?\S+ ON \"?{TABLE}\"? \({column}\)", sql, re.IGNORECASE), (
            f"{column} index: {sql}"
        )


def test_ac1_offline_upgrade_creates_the_sentence_topics_table_and_its_indexes(monkeypatch: pytest.MonkeyPatch):
    sql = _run(monkeypatch, "upgrade", offline=True)

    _assert_creates_table_and_index(sql)
    assert not re.search(r"\b(?:DROP|ALTER)\s+TABLE\b", sql, re.IGNORECASE), sql


def test_ac1_offline_downgrade_drops_only_the_sentence_topics_table(monkeypatch: pytest.MonkeyPatch):
    sql = _run(monkeypatch, "downgrade", offline=True)

    dropped = re.findall(r"DROP TABLE (?:IF EXISTS )?\"?(\w+)\"?", sql, re.IGNORECASE)
    assert dropped == [TABLE], sql
    assert not re.search(r"\bCREATE\b", sql, re.IGNORECASE), sql


class _FakeInspector:
    def __init__(self, has_table: bool):
        self.has = has_table
        self.asked: list[str] = []

    def has_table(self, name: str, *args: Any, **kwargs: Any) -> bool:
        self.asked.append(name)
        return self.has if name == TABLE else True


def test_ac1_online_upgrade_on_a_database_at_0006_creates_the_table_and_index(monkeypatch: pytest.MonkeyPatch):
    inspector = _FakeInspector(has_table=False)
    sql = _run(monkeypatch, "upgrade", offline=False, inspector=inspector)

    assert TABLE in inspector.asked
    _assert_creates_table_and_index(sql)
    assert not re.search(r"\bDROP\b", sql, re.IGNORECASE), sql


def test_ac1_online_upgrade_when_the_baseline_already_created_the_table_creates_nothing(
    monkeypatch: pytest.MonkeyPatch,
):
    """0001_baseline builds every model table from the metadata, so on a fresh database the table already exists."""
    inspector = _FakeInspector(has_table=True)
    sql = _run(monkeypatch, "upgrade", offline=False, inspector=inspector)

    assert TABLE in inspector.asked
    assert not re.search(r"\b(?:CREATE|DROP|ALTER)\b", sql, re.IGNORECASE), sql


def test_ac1_online_downgrade_drops_the_table_when_present(monkeypatch: pytest.MonkeyPatch):
    sql = _run(monkeypatch, "downgrade", offline=False, inspector=_FakeInspector(has_table=True))

    assert re.findall(r"DROP TABLE (?:IF EXISTS )?\"?(\w+)\"?", sql, re.IGNORECASE) == [TABLE], sql
    assert not re.search(r"\bCREATE\b", sql, re.IGNORECASE), sql


def test_t2_online_downgrade_without_the_table_does_nothing(monkeypatch: pytest.MonkeyPatch):
    inspector = _FakeInspector(has_table=False)
    sql = _run(monkeypatch, "downgrade", offline=False, inspector=inspector)

    assert TABLE in inspector.asked
    assert sql == "", sql
