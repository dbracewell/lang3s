"""Story 008-db-push, criteria 2 to 5: ``python -m lang3s.services.db push`` builds the backend schema.

Interface under test (``lang3s.services.db``, a package distinct from ``lang3s.services.common.db``):

- ``push(conn)``: takes a SQLAlchemy sync ``Connection`` that is already inside a transaction. It runs
  ``CREATE EXTENSION IF NOT EXISTS`` for ``vector``, ``pgroonga`` and ``ltree``, imports every domain's
  ``models.py``, calls ``Base.metadata.create_all(conn, checkfirst=True)`` and then
  ``create_hash_partitions(conn, "text_annotations", 10)``.
- ``create_hash_partitions(conn, table, modulus)``: validates its arguments before running SQL, then creates
  ``<table>_part_<r>`` for every remainder with ``IF NOT EXISTS``, quoting names with
  ``conn.dialect.identifier_preparer``.
- ``main(argv)``: the CLI. ``push`` builds a sync engine with ``create_engine`` from ``config.require_database_url()``
  and runs ``push`` inside one ``engine.begin()`` block.

Patch points: ``lang3s.services.db.create_engine`` and ``lang3s.services.db.config`` (the module-level names the CLI
uses), and ``Base.metadata.create_all`` on ``lang3s.services.common.base_model.Base``. The connection is a
``MagicMock`` with the real PostgreSQL dialect, so identifier quoting is real. No database is needed.
"""

import importlib
import importlib.util
import json
import logging
import os
import re
import subprocess
import sys
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import pytest
from sqlalchemy import Column, Integer, Table
from sqlalchemy.dialects import postgresql
from sqlalchemy.exc import ProgrammingError

from lang3s.services.common.base_model import Base

EXTENSIONS = ("vector", "pgroonga", "ltree")
DOMAIN_DIR = Path(__file__).resolve().parents[1] / "src" / "lang3s" / "services" / "domain"
DOMAIN_MODEL_MODULES = sorted(f"lang3s.services.domain.{p.parent.name}.models" for p in DOMAIN_DIR.glob("*/models.py"))

# A distinctive URL with credentials, so a leak into logs or output is easy to spot.
SECRET_PASSWORD = "Sup3r-S3cret-Pa55"
FAKE_DB_URL = f"postgresql://lang3s_admin:{SECRET_PASSWORD}@db.leak-check.internal:6543/lang3s_push_db"
URL_FRAGMENTS = (FAKE_DB_URL, SECRET_PASSWORD, "db.leak-check.internal", "lang3s_admin")

EXTENSION_SQL = re.compile(r'^CREATE EXTENSION IF NOT EXISTS "?(\w+)"?', re.IGNORECASE)
PARTITION_SQL = re.compile(
    r'^CREATE TABLE IF NOT EXISTS ("[^"]*"|\S+) PARTITION OF ("[^"]*"|\S+) '
    r"FOR VALUES WITH \(\s*MODULUS (\d+)\s*,\s*REMAINDER (\d+)\s*\)",
    re.IGNORECASE,
)


def _db() -> ModuleType:
    """Import the module under test inside each test, so each one fails on its own while it doesn't exist."""
    return importlib.import_module("lang3s.services.db")


def _normalize(sql: object) -> str:
    return " ".join(str(sql).split())


class Recorder:
    """A mocked connection plus an ordered log of the SQL it ran and of ``create_all`` calls."""

    def __init__(self, fail_on_extension: str | None = None) -> None:
        self.log: list[tuple[str, str]] = []
        self.create_all_calls: list[dict[str, Any]] = []
        self.fail_on_extension = fail_on_extension
        self.conn = MagicMock(name="Connection")
        self.conn.dialect = postgresql.dialect()
        self.conn.execute.side_effect = self._record
        self.conn.exec_driver_sql.side_effect = self._record

    def _record(self, statement: object, *args: object, **kwargs: object) -> MagicMock:
        sql = _normalize(statement)
        self.log.append(("sql", sql))
        match = EXTENSION_SQL.match(sql)
        if self.fail_on_extension and match and match[1].lower() == self.fail_on_extension:
            raise ProgrammingError(
                sql,
                {},
                Exception(f'extension "{self.fail_on_extension}" is not available on {FAKE_DB_URL}'),
            )
        return MagicMock(name="Result")

    def fake_create_all(self, *args: Any, **kwargs: Any) -> None:
        bind = kwargs.get("bind", args[0] if args else None)
        self.create_all_calls.append({"bind": bind, "checkfirst": kwargs.get("checkfirst", True)})
        self.log.append(("create_all", ""))

    @property
    def sql(self) -> list[str]:
        return [text for kind, text in self.log if kind == "sql"]

    def index_of_extension(self, name: str) -> int:
        hits = [
            i
            for i, (kind, text) in enumerate(self.log)
            if kind == "sql" and (m := EXTENSION_SQL.match(text)) and m[1].lower() == name
        ]
        assert hits, f"no CREATE EXTENSION IF NOT EXISTS {name} in {self.sql}"
        return hits[0]

    def partitions(self) -> list[tuple[int, re.Match[str]]]:
        return [(i, m) for i, (kind, text) in enumerate(self.log) if kind == "sql" and (m := PARTITION_SQL.match(text))]


@pytest.fixture(autouse=True)
def _no_ontology_seed(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    """Story 009 makes push() also seed the ontology. These story 008 tests cover the schema steps only, and their
    MagicMock connection can't answer the seed's selects, so the seed is stubbed out here. Story 009's own tests
    (test_ontology_seed.py) cover the seed and its place in push()."""
    stub = MagicMock(name="seed_ontology")
    monkeypatch.setattr("lang3s.services.db.seed_ontology", stub, raising=False)
    return stub


@pytest.fixture(autouse=True)
def _no_alembic_stamp(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    """Story 010 makes a successful `push` CLI run also stamp the database at the Alembic head. These story 008 tests
    use a MagicMock connection that Alembic can't stamp, so stamp_head is stubbed out here. Story 010's own tests
    (test_alembic.py) cover the stamp and its place in the CLI."""
    stub = MagicMock(name="stamp_head")
    monkeypatch.setattr("lang3s.services.db.stamp_head", stub, raising=False)
    return stub


@pytest.fixture
def recorder(monkeypatch: pytest.MonkeyPatch) -> Recorder:
    rec = Recorder()
    monkeypatch.setattr(Base.metadata, "create_all", rec.fake_create_all)
    return rec


# --------------------------------------------------------------------------------------------------------------------
# Criterion 2: extensions first, then every table, in one transaction
# --------------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("extension", EXTENSIONS)
def test_c2_push_creates_each_extension_if_not_exists(recorder: Recorder, extension: str):
    """criterion 2: push runs CREATE EXTENSION IF NOT EXISTS for vector, pgroonga and ltree."""
    _db().push(recorder.conn)
    recorder.index_of_extension(extension)


def test_c2_push_creates_extensions_before_any_table(recorder: Recorder):
    """criterion 2: every extension is created before create_all and before any CREATE TABLE."""
    _db().push(recorder.conn)
    ext_positions = [recorder.index_of_extension(name) for name in EXTENSIONS]
    create_all_positions = [i for i, (kind, _) in enumerate(recorder.log) if kind == "create_all"]
    table_positions = [
        i for i, (kind, text) in enumerate(recorder.log) if kind == "sql" and re.match(r"CREATE TABLE", text, re.I)
    ]
    assert create_all_positions, "push never called Base.metadata.create_all"
    assert max(ext_positions) < min(create_all_positions + table_positions), recorder.log


def test_c2_push_creates_all_tables_on_the_given_connection_with_checkfirst(recorder: Recorder):
    """criterion 2: Base.metadata.create_all runs once, on the caller's connection, creating only missing tables."""
    _db().push(recorder.conn)
    assert len(recorder.create_all_calls) == 1, recorder.create_all_calls
    call = recorder.create_all_calls[0]
    assert call["bind"] is recorder.conn
    assert call["checkfirst"] is True


def test_c2_push_stays_inside_the_callers_transaction(recorder: Recorder):
    """criterion 2: push neither commits, rolls back, nor opens its own transaction; the caller's one covers it all."""
    _db().push(recorder.conn)
    recorder.conn.commit.assert_not_called()
    recorder.conn.rollback.assert_not_called()
    recorder.conn.begin.assert_not_called()
    recorder.conn.begin_nested.assert_not_called()


def test_c2_domain_model_modules_found():
    """criterion 2 (guard): the domain folders this test relies on still have models.py files."""
    assert "lang3s.services.domain.topic.models" in DOMAIN_MODEL_MODULES
    assert "lang3s.services.domain.metadata.models" in DOMAIN_MODEL_MODULES
    assert "lang3s.services.domain.ontology.models" in DOMAIN_MODEL_MODULES


PUSH_IMPORT_PROBE = """
import json, sys
from unittest.mock import MagicMock
from sqlalchemy.dialects import postgresql
import lang3s.services.db as db
from lang3s.services.common.base_model import Base

seen = {}

def fake_create_all(*args, **kwargs):
    seen["modules"] = sorted(sys.modules)
    seen["tables"] = sorted(Base.metadata.tables)

Base.metadata.create_all = fake_create_all
db.seed_ontology = lambda conn: None  # story 009: the ontology seed is not what this probe checks
conn = MagicMock()
conn.dialect = postgresql.dialect()
db.push(conn)
print(json.dumps(seen))
"""


def test_c2_push_imports_every_domain_models_module_before_create_all():
    """criterion 2: in a fresh interpreter, every domain's models.py (topic's empty one too) is imported, and every
    model table is in Base.metadata, by the time create_all runs."""
    result = subprocess.run(
        [sys.executable, "-c", PUSH_IMPORT_PROBE], capture_output=True, text=True, timeout=120, check=False
    )
    assert result.returncode == 0, result.stderr[-3000:]
    seen = json.loads(result.stdout.strip().splitlines()[-1])
    assert seen, "create_all was never called"
    missing = [m for m in DOMAIN_MODEL_MODULES if m not in seen["modules"]]
    assert not missing, f"domain models not imported before create_all: {missing}"
    assert "lang3s.services.common.base" in seen["modules"], "common.base (model registry + DDL) not imported"
    expected_tables = {
        "global_metadata",
        "ontology",
        "annotation_ontology_mappings",
        "text_annotations",
        "documents",
        "texts",
    }
    assert expected_tables <= set(seen["tables"]), sorted(expected_tables - set(seen["tables"]))


# --------------------------------------------------------------------------------------------------------------------
# Criterion 3: text_annotations hash partitions after the tables; push is repeatable
# --------------------------------------------------------------------------------------------------------------------


def test_c3_push_creates_ten_text_annotation_partitions_after_the_tables(recorder: Recorder):
    """criterion 3: text_annotations_part_0..9, MODULUS 10, REMAINDER 0..9, IF NOT EXISTS, after create_all."""
    _db().push(recorder.conn)
    parts = recorder.partitions()
    got = sorted((m[1], m[2], int(m[3]), int(m[4])) for _, m in parts)
    expected = [(f"text_annotations_part_{r}", "text_annotations", 10, r) for r in range(10)]
    assert got == sorted(expected), recorder.sql
    create_all_pos = next(i for i, (kind, _) in enumerate(recorder.log) if kind == "create_all")
    assert all(i > create_all_pos for i, _ in parts), recorder.log


def test_c3_push_twice_raises_no_error_and_all_ddl_is_idempotent(recorder: Recorder):
    """criterion 3: running push twice raises no error; all DDL uses IF NOT EXISTS or checkfirst."""
    db = _db()
    db.push(recorder.conn)
    db.push(recorder.conn)
    assert len(recorder.create_all_calls) == 2
    assert all(call["checkfirst"] is True for call in recorder.create_all_calls)
    create_statements = [s for s in recorder.sql if re.match(r"CREATE\b", s, re.I)]
    assert len(create_statements) == 2 * (len(EXTENSIONS) + 10), recorder.sql
    assert all("IF NOT EXISTS" in s.upper() for s in create_statements), create_statements


# --------------------------------------------------------------------------------------------------------------------
# Criterion 4: create_hash_partitions validates first, then quotes names with the dialect's preparer
# --------------------------------------------------------------------------------------------------------------------


C4_MODEL_TABLES = ("text_annotations", "documents", "texts")


@pytest.fixture
def loaded_models() -> None:
    """Load the model registry so the C4 tests don't depend on another test having imported the models first."""
    importlib.import_module("lang3s.services.common.base")
    missing = [name for name in C4_MODEL_TABLES if name not in Base.metadata.tables]
    assert not missing, f"models not registered in Base.metadata: {missing}"


def _temporary_partitioned_table(name: str, partition_by: str):
    table = Table(name, Base.metadata, Column("id", Integer, primary_key=True), postgresql_partition_by=partition_by)
    try:
        yield table
    finally:
        Base.metadata.remove(table)


@pytest.fixture
def range_partitioned_table():
    """A RANGE-partitioned table, registered in Base.metadata for the test only."""
    yield from _temporary_partitioned_table("c4_range_partitioned", "RANGE (id)")


@pytest.fixture
def list_partitioned_table():
    """A LIST-partitioned table, registered in Base.metadata for the test only."""
    yield from _temporary_partitioned_table("c4_list_partitioned", "LIST (id)")


@pytest.fixture
def lowercase_hash_partitioned_table():
    """A table partitioned with a lowercase ``hash (id)`` clause, registered in Base.metadata for the test only."""
    yield from _temporary_partitioned_table("c4_lowercase_hash", "hash (id)")


def _assert_no_sql(recorder: Recorder) -> None:
    assert recorder.sql == []
    recorder.conn.execute.assert_not_called()
    recorder.conn.exec_driver_sql.assert_not_called()


NOT_A_TABLE = r"not a table in Base\.metadata"
NOT_HASH_PARTITIONED = r"not hash-partitioned"
BAD_MODULUS = r"modulus must be an int from 1 to 64"


@pytest.mark.usefixtures("loaded_models")
@pytest.mark.parametrize(
    ("table", "modulus", "message"),
    [
        ("no_such_table", 10, NOT_A_TABLE),
        ("text_annotations; DROP TABLE texts", 10, NOT_A_TABLE),
        (None, 10, NOT_A_TABLE),
        (123, 10, NOT_A_TABLE),
        ("documents", 10, NOT_HASH_PARTITIONED),  # in Base.metadata, but not declared with postgresql_partition_by
        ("texts", 4, NOT_HASH_PARTITIONED),
        ("text_annotations", 0, BAD_MODULUS),
        ("text_annotations", -1, BAD_MODULUS),
        ("text_annotations", 65, BAD_MODULUS),
        ("text_annotations", True, BAD_MODULUS),
        ("text_annotations", 10.0, BAD_MODULUS),
        ("text_annotations", "10", BAD_MODULUS),
        ("text_annotations", None, BAD_MODULUS),
    ],
    ids=[
        "unknown-table",
        "injection-name",
        "table-none",
        "table-int",
        "unpartitioned-documents",
        "unpartitioned-texts",
        "modulus-0",
        "modulus-negative",
        "modulus-65",
        "modulus-bool",
        "modulus-float",
        "modulus-str",
        "modulus-none",
    ],
)
def test_c4_create_hash_partitions_rejects_bad_arguments_before_running_sql(
    recorder: Recorder, table: Any, modulus: Any, message: str
):
    """criterion 4: ValueError, with no SQL run, unless table is hash-partitioned in Base.metadata and
    1 <= modulus <= 64. The message names the reason, so each case fails for the check it targets."""
    db = _db()
    with pytest.raises(ValueError, match=message):
        db.create_hash_partitions(recorder.conn, table, modulus)
    _assert_no_sql(recorder)


@pytest.mark.usefixtures("loaded_models")
@pytest.mark.parametrize("fixture_name", ["range_partitioned_table", "list_partitioned_table"])
def test_c4_create_hash_partitions_rejects_non_hash_partitioned_tables(
    recorder: Recorder, request: pytest.FixtureRequest, fixture_name: str
):
    """criterion 4: a table partitioned by RANGE or LIST is not hash-partitioned, so it is rejected before any SQL."""
    table: Table = request.getfixturevalue(fixture_name)
    with pytest.raises(ValueError, match=NOT_HASH_PARTITIONED):
        _db().create_hash_partitions(recorder.conn, table.name, 4)
    _assert_no_sql(recorder)


@pytest.mark.usefixtures("loaded_models")
def test_c4_create_hash_partitions_accepts_lowercase_hash_clause(
    recorder: Recorder, lowercase_hash_partitioned_table: Table
):
    """criterion 4: the HASH check is case-insensitive, so ``hash (id)`` is accepted."""
    _db().create_hash_partitions(recorder.conn, lowercase_hash_partitioned_table.name, 3)
    parts = recorder.partitions()
    assert len(parts) == 3 == len(recorder.sql), recorder.sql
    assert sorted(int(m[4]) for _, m in parts) == [0, 1, 2]


PARTITIONS_ONLY_PROBE = """
import json
from unittest.mock import MagicMock
from sqlalchemy.dialects import postgresql
import lang3s.services.db as db

statements = []
conn = MagicMock()
conn.dialect = postgresql.dialect()
conn.execute.side_effect = lambda statement, *a, **k: statements.append(" ".join(str(statement).split()))
db.create_hash_partitions(conn, "text_annotations", 10)
print(json.dumps(statements))
"""


def test_c4_create_hash_partitions_loads_the_models_itself_in_a_fresh_interpreter():
    """criterion 4: with only lang3s.services.db imported, create_hash_partitions loads the models before validating,
    so it does not depend on push() (or a test) having imported them first."""
    result = subprocess.run(
        [sys.executable, "-c", PARTITIONS_ONLY_PROBE], capture_output=True, text=True, timeout=120, check=False
    )
    assert result.returncode == 0, result.stderr[-3000:]
    statements = json.loads(result.stdout.strip().splitlines()[-1])
    assert len(statements) == 10, statements
    matches = [PARTITION_SQL.match(s) for s in statements]
    assert all(matches), statements
    assert sorted(int(m[4]) for m in matches if m) == list(range(10))


@pytest.mark.usefixtures("loaded_models")
@pytest.mark.parametrize("modulus", [1, 64])
def test_c4_create_hash_partitions_accepts_modulus_bounds(recorder: Recorder, modulus: int):
    """criterion 4: modulus 1 and 64 are allowed and produce exactly that many partitions."""
    _db().create_hash_partitions(recorder.conn, "text_annotations", modulus)
    parts = recorder.partitions()
    assert len(parts) == modulus == len(recorder.sql), recorder.sql
    assert sorted(int(m[4]) for _, m in parts) == list(range(modulus))
    assert {int(m[3]) for _, m in parts} == {modulus}


@pytest.fixture
def awkward_partitioned_table(loaded_models: None):
    """A partitioned table whose name needs quoting, registered in Base.metadata for the test only."""
    table = Table(
        "Odd Annotations",
        Base.metadata,
        Column("id", Integer, primary_key=True),
        postgresql_partition_by="HASH (id)",
    )
    try:
        yield table
    finally:
        Base.metadata.remove(table)


def test_c4_create_hash_partitions_quotes_names_with_the_identifier_preparer(
    recorder: Recorder, awkward_partitioned_table: Table
):
    """criterion 4: table and partition names go through conn.dialect.identifier_preparer, so they get quoted."""
    preparer = recorder.conn.dialect.identifier_preparer
    _db().create_hash_partitions(recorder.conn, awkward_partitioned_table.name, 2)
    parts = recorder.partitions()
    got = sorted((m[1], m[2], int(m[4])) for _, m in parts)
    expected = sorted(
        (preparer.quote(f"Odd Annotations_part_{r}"), preparer.quote("Odd Annotations"), r) for r in range(2)
    )
    assert expected[0][1] == '"Odd Annotations"'  # sanity: the real dialect quotes this name
    assert got == expected, recorder.sql


# --------------------------------------------------------------------------------------------------------------------
# Criterion 5 (and the CLI that criterion 1 calls): one transaction, rollback and a safe error on extension failure
# --------------------------------------------------------------------------------------------------------------------


class FakeTransaction:
    """Stands in for ``engine.begin()``: yields the connection and records commit or rollback on exit."""

    def __init__(self, conn: MagicMock) -> None:
        self.conn = conn
        self.committed = False
        self.rolled_back = False

    def __enter__(self) -> MagicMock:
        return self.conn

    def __exit__(self, exc_type: object, exc: object, tb: object) -> bool:
        if exc_type is None:
            self.committed = True
        else:
            self.rolled_back = True
        return False


@pytest.fixture
def cli(monkeypatch: pytest.MonkeyPatch):
    """Patch the CLI's engine factory and config, and hand back a runner plus what it touched."""

    def setup(fail_on_extension: str | None = None) -> SimpleNamespace:
        db = _db()
        rec = Recorder(fail_on_extension)
        monkeypatch.setattr(Base.metadata, "create_all", rec.fake_create_all)
        transactions: list[FakeTransaction] = []

        def begin() -> FakeTransaction:
            tx = FakeTransaction(rec.conn)
            transactions.append(tx)
            return tx

        engine = MagicMock(name="Engine")
        engine.begin.side_effect = begin
        create_engine = MagicMock(name="create_engine", return_value=engine)
        monkeypatch.setattr(db, "create_engine", create_engine)
        monkeypatch.setattr(db, "config", SimpleNamespace(require_database_url=lambda: FAKE_DB_URL))

        def run(argv: list[str]) -> int:
            try:
                code = db.main(argv)
            except SystemExit as exit_:
                code = exit_.code
            return 0 if code is None else code  # pyright: ignore[reportReturnType]

        return SimpleNamespace(run=run, rec=rec, engine=engine, create_engine=create_engine, transactions=transactions)

    return setup


def test_c5_cli_push_succeeds_in_one_transaction_with_a_psycopg_engine(cli: Any):
    """criteria 1 and 5 (happy path): `push` uses a sync psycopg engine, runs everything in one begin() and exits 0."""
    env = cli()
    assert env.run(["push"]) == 0
    env.create_engine.assert_called_once()
    url = (
        env.create_engine.call_args.args[0]
        if env.create_engine.call_args.args
        else env.create_engine.call_args.kwargs["url"]
    )
    assert str(url).startswith("postgresql+psycopg://"), "push should use the sync psycopg driver"
    assert env.engine.begin.call_count == 1
    assert len(env.transactions) == 1 and env.transactions[0].committed
    assert len(env.rec.create_all_calls) == 1
    assert len(env.rec.partitions()) == 10


def test_c5_module_main_entry_point_exists():
    """criterion 1: `python -m lang3s.services.db` is runnable (the package has a __main__ module)."""
    assert importlib.util.find_spec("lang3s.services.db.__main__") is not None


@pytest.mark.parametrize("extension", EXTENSIONS)
def test_c5_extension_failure_exits_non_zero_and_rolls_back_without_creating_tables(cli: Any, extension: str):
    """criterion 5: a failing CREATE EXTENSION exits non-zero and rolls back, so no table is created."""
    env = cli(fail_on_extension=extension)
    code = env.run(["push"])
    assert code != 0
    assert env.engine.begin.call_count == 1
    tx = env.transactions[0]
    assert (tx.rolled_back or env.rec.conn.rollback.called) and not tx.committed, "transaction was not rolled back"
    assert env.rec.create_all_calls == [], "create_all ran after an extension failed"
    assert not [s for s in env.rec.sql if re.match(r"CREATE TABLE", s, re.I)], env.rec.sql


@pytest.mark.parametrize("extension", EXTENSIONS)
def test_c5_extension_failure_logs_an_error_naming_the_extension(
    cli: Any, caplog: pytest.LogCaptureFixture, extension: str
):
    """criterion 5: the failure is logged at ERROR level, naming the extension that couldn't be created."""
    env = cli(fail_on_extension=extension)
    with caplog.at_level(logging.DEBUG):
        env.run(["push"])
    errors = [r for r in caplog.records if r.levelno >= logging.ERROR]
    assert errors, "no error was logged"
    assert any(extension in r.getMessage() for r in errors), [r.getMessage() for r in errors]


def test_c5_extension_failure_never_reveals_the_database_url(
    cli: Any, caplog: pytest.LogCaptureFixture, capsys: pytest.CaptureFixture[str]
):
    """criterion 5: neither the log (messages and tracebacks) nor stdout/stderr include the database URL, even though
    the driver error itself mentions it."""
    env = cli(fail_on_extension="pgroonga")
    with caplog.at_level(logging.DEBUG):
        code = env.run(["push"])
    assert code != 0
    out = capsys.readouterr()
    handler_text = "\n".join(
        logging.Formatter("%(message)s").format(r) for r in caplog.records
    )  # formats the message and any exc_info
    for channel, text in {"log": caplog.text + handler_text, "stdout": out.out, "stderr": out.err}.items():
        leaked = [fragment for fragment in URL_FRAGMENTS if fragment in text]
        assert not leaked, f"{channel} leaks database URL parts {leaked}"


def test_c5_cli_disposes_the_engine_once_on_success(cli: Any):
    """criteria 1 and 5: the CLI disposes of its engine exactly once after a successful push."""
    env = cli()
    assert env.run(["push"]) == 0
    assert env.engine.dispose.call_count == 1


@pytest.mark.parametrize("extension", EXTENSIONS)
def test_c5_cli_disposes_the_engine_once_on_extension_failure(cli: Any, extension: str):
    """criterion 5: the engine is disposed of exactly once even when an extension can't be created."""
    env = cli(fail_on_extension=extension)
    assert env.run(["push"]) != 0
    assert env.engine.dispose.call_count == 1


@pytest.mark.parametrize("argv", [[], ["drop"]], ids=["no-command", "unknown-command"])
def test_c5_cli_without_the_push_command_exits_non_zero_without_an_engine(cli: Any, argv: list[str]):
    """criterion 1: no subcommand, or an unknown one, exits non-zero and never builds an engine."""
    env = cli()
    assert env.run(argv) != 0
    env.create_engine.assert_not_called()
    assert env.rec.sql == []


def test_c5_cli_rewrites_an_asyncpg_url_from_config_to_psycopg(cli: Any, monkeypatch: pytest.MonkeyPatch):
    """criterion 1: the CLI uses the shared sync_database_url helper, so an asyncpg URL becomes a psycopg one."""
    from lang3s.services.common.db import sync_database_url

    async_url = "postgresql+asyncpg://u:p@h:5432/d"
    env = cli()
    monkeypatch.setattr(_db(), "config", SimpleNamespace(require_database_url=lambda: async_url))
    assert env.run(["push"]) == 0
    env.create_engine.assert_called_once()
    call = env.create_engine.call_args
    url = call.args[0] if call.args else call.kwargs["url"]
    assert str(url) == "postgresql+psycopg://u:p@h:5432/d"
    assert str(url) == sync_database_url(async_url)


def test_c5_importing_the_main_module_does_not_run_the_cli(monkeypatch: pytest.MonkeyPatch):
    """criterion 1: `lang3s.services.db.__main__` only runs main() under `python -m`, never on a plain import."""
    db = _db()
    fake_main = MagicMock(name="main", return_value=0)
    monkeypatch.setattr(db, "main", fake_main)
    monkeypatch.delitem(sys.modules, "lang3s.services.db.__main__", raising=False)
    try:
        importlib.import_module("lang3s.services.db.__main__")
    except SystemExit as exit_:  # pragma: no cover - the failure being asserted
        pytest.fail(f"importing lang3s.services.db.__main__ raised SystemExit({exit_.code!r})")
    finally:
        sys.modules.pop("lang3s.services.db.__main__", None)
    fake_main.assert_not_called()


@pytest.mark.parametrize("args", [[], ["drop"]], ids=["no-command", "unknown-command"])
def test_c5_python_dash_m_without_the_push_command_exits_non_zero(args: list[str], tmp_path: Path):
    """criterion 1: `python -m lang3s.services.db` with no subcommand or an unknown one exits non-zero."""
    env = {**os.environ, "DATABASE_URL": "postgresql://nobody:nothing@127.0.0.1:1/none"}
    result = subprocess.run(
        [sys.executable, "-m", "lang3s.services.db", *args],
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
        env=env,
        cwd=tmp_path,
    )
    assert result.returncode != 0, result.stdout + result.stderr


# --------------------------------------------------------------------------------------------------------------------
# Story 011-db-cli-url-redaction: no failure of the database command prints DATABASE_URL or its credentials
# --------------------------------------------------------------------------------------------------------------------

S011_USER = "s3cretuser"
S011_PASSWORD = "hunter2pass"
S011_HOST = "db.secret-host.example"
S011_MALFORMED_URL = f"postgresql://{S011_USER}:{S011_PASSWORD}@{S011_HOST}:notaport/x"
# A URL the real SQLAlchemy parser rejects with ArgumentError (one slash after the scheme).
S011_UNPARSEABLE_URL = f"postgresql:/{S011_USER}:{S011_PASSWORD}@{S011_HOST}/x"
S011_FRAGMENTS = (
    S011_MALFORMED_URL,
    S011_UNPARSEABLE_URL,
    S011_PASSWORD,
    S011_HOST,
    S011_USER,
)
S011_SUBCOMMANDS = ("push", "seed-ontology")
INVALID_DB_URL_MESSAGE = re.compile(r"invalid.*database[ _-]?url|database[ _-]?url.*invalid", re.IGNORECASE | re.DOTALL)


def _s011_url_fragments(url: str) -> tuple[str, ...]:
    """The URL as configured, the URL rewritten for the sync driver, and its secret parts."""
    from lang3s.services.common.db import sync_database_url

    return (url, sync_database_url(url), *S011_FRAGMENTS, *URL_FRAGMENTS)


def _s011_run(env: SimpleNamespace, argv: list[str]) -> int:
    """Run the CLI and turn an escaping exception into a test failure, so missing handling reads as such."""
    try:
        return env.run(argv)
    except Exception as error:  # noqa: BLE001 - the failure being asserted
        pytest.fail(f"main({argv!r}) raised {type(error).__name__} instead of logging an error and exiting non-zero")


def _s011_assert_no_leak(
    caplog: pytest.LogCaptureFixture, capsys: pytest.CaptureFixture[str], fragments: tuple[str, ...]
) -> None:
    out = capsys.readouterr()
    handler_text = "\n".join(logging.Formatter("%(message)s").format(r) for r in caplog.records)  # includes exc_info
    raw_args = "\n".join(repr(r.args) + repr(r.msg) for r in caplog.records)
    channels = {"log": caplog.text + handler_text + raw_args, "stdout": out.out, "stderr": out.err}
    for channel, text in channels.items():
        leaked = sorted({fragment for fragment in fragments if fragment and fragment in text})
        assert not leaked, f"{channel} leaks database URL parts {leaked}"


def _s011_errors(caplog: pytest.LogCaptureFixture) -> list[logging.LogRecord]:
    return [r for r in caplog.records if r.levelno >= logging.ERROR]


@pytest.fixture
def malformed_url_cli(cli: Any, monkeypatch: pytest.MonkeyPatch):
    """The CLI with a malformed DATABASE_URL whose create_engine raises ArgumentError embedding the URL."""
    from sqlalchemy.exc import ArgumentError

    def setup() -> SimpleNamespace:
        env = cli()
        db = _db()
        monkeypatch.setattr(db, "config", SimpleNamespace(require_database_url=lambda: S011_MALFORMED_URL))

        def raising_create_engine(url: object, *args: object, **kwargs: object) -> None:
            raise ArgumentError(f"Could not parse SQLAlchemy URL from string '{url}'")

        env.create_engine.side_effect = raising_create_engine
        return env

    return setup


# Criterion 1: a malformed DATABASE_URL -----------------------------------------------------------------------------


@pytest.mark.parametrize("command", S011_SUBCOMMANDS)
def test_011_c1_malformed_url_exits_non_zero(malformed_url_cli: Any, command: str):
    """criterion 1: create_engine raising ArgumentError makes the command exit non-zero instead of crashing."""
    env = malformed_url_cli()
    assert _s011_run(env, [command]) != 0
    env.create_engine.assert_called_once()


@pytest.mark.parametrize("command", S011_SUBCOMMANDS)
def test_011_c1_malformed_url_logs_one_invalid_database_url_error(
    malformed_url_cli: Any, caplog: pytest.LogCaptureFixture, command: str
):
    """criterion 1: exactly one ERROR record is logged, saying the database URL is invalid."""
    env = malformed_url_cli()
    with caplog.at_level(logging.DEBUG):
        _s011_run(env, [command])
    errors = _s011_errors(caplog)
    assert len(errors) == 1, [r.getMessage() for r in errors]
    assert INVALID_DB_URL_MESSAGE.search(errors[0].getMessage()), errors[0].getMessage()


@pytest.mark.parametrize("command", S011_SUBCOMMANDS)
def test_011_c1_malformed_url_never_reveals_the_url_password_or_host(
    malformed_url_cli: Any, caplog: pytest.LogCaptureFixture, capsys: pytest.CaptureFixture[str], command: str
):
    """criterion 1: neither log records (messages, args, tracebacks) nor stdout nor stderr contain the URL, the
    password or the host, even though the ArgumentError message embeds the whole URL."""
    env = malformed_url_cli()
    with caplog.at_level(logging.DEBUG):
        code = _s011_run(env, [command])
    assert code != 0
    _s011_assert_no_leak(caplog, capsys, _s011_url_fragments(S011_MALFORMED_URL))


@pytest.mark.parametrize("command", S011_SUBCOMMANDS)
def test_011_c1_unparseable_url_with_the_real_create_engine_is_reported_safely(
    cli: Any,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    capsys: pytest.CaptureFixture[str],
    command: str,
):
    """criterion 1: with SQLAlchemy's own create_engine (which raises ArgumentError while parsing, before any
    connection), the command exits non-zero, logs one invalid-URL error and leaks nothing."""
    import sqlalchemy

    env = cli()
    db = _db()
    monkeypatch.setattr(db, "create_engine", sqlalchemy.create_engine)
    monkeypatch.setattr(db, "config", SimpleNamespace(require_database_url=lambda: S011_UNPARSEABLE_URL))
    with caplog.at_level(logging.DEBUG):
        code = _s011_run(env, [command])
    assert code != 0
    errors = _s011_errors(caplog)
    assert len(errors) == 1, [r.getMessage() for r in errors]
    assert INVALID_DB_URL_MESSAGE.search(errors[0].getMessage()), errors[0].getMessage()
    _s011_assert_no_leak(caplog, capsys, _s011_url_fragments(S011_UNPARSEABLE_URL))


@pytest.mark.parametrize("command", S011_SUBCOMMANDS)
def test_011_c1_bad_port_url_with_the_real_create_engine_is_reported_safely(
    cli: Any,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    capsys: pytest.CaptureFixture[str],
    command: str,
):
    """criterion 1: a URL with a non-numeric port makes SQLAlchemy's own create_engine raise ValueError (not
    ArgumentError); the command still exits non-zero, logs one invalid-URL error and leaks nothing."""
    import sqlalchemy

    env = cli()
    db = _db()
    monkeypatch.setattr(db, "create_engine", sqlalchemy.create_engine)
    monkeypatch.setattr(db, "config", SimpleNamespace(require_database_url=lambda: S011_MALFORMED_URL))
    with caplog.at_level(logging.DEBUG):
        code = _s011_run(env, [command])
    assert code != 0
    errors = _s011_errors(caplog)
    assert len(errors) == 1, [r.getMessage() for r in errors]
    assert INVALID_DB_URL_MESSAGE.search(errors[0].getMessage()), errors[0].getMessage()
    _s011_assert_no_leak(caplog, capsys, _s011_url_fragments(S011_MALFORMED_URL))


# Criterion 2: SQLAlchemyError during table or partition creation --------------------------------------------------


def _s011_driver_error(kind: str) -> Exception:
    """A SQLAlchemyError whose message embeds the full database URL, as a driver error might."""
    from sqlalchemy.exc import OperationalError, SQLAlchemyError

    detail = f"connection to {FAKE_DB_URL} failed: server closed the connection for {S011_USER}@{S011_HOST}"
    if kind == "ProgrammingError":
        return ProgrammingError(f"-- {FAKE_DB_URL}", {"url": FAKE_DB_URL}, Exception(detail))
    if kind == "OperationalError":
        return OperationalError(f"-- {FAKE_DB_URL}", {"url": FAKE_DB_URL}, Exception(detail))
    return SQLAlchemyError(detail)


S011_ERROR_KINDS = ("ProgrammingError", "OperationalError", "SQLAlchemyError")
S011_STEPS = ("tables", "partitions")


@pytest.fixture
def failing_step_cli(cli: Any, monkeypatch: pytest.MonkeyPatch):
    """The CLI whose push fails with a SQLAlchemyError at the given step, after the extensions were created."""

    def setup(step: str, kind: str) -> SimpleNamespace:
        env = cli()
        rec: Recorder = env.rec
        error = _s011_driver_error(kind)
        if step == "tables":

            def failing_create_all(*args: Any, **kwargs: Any) -> None:
                rec.fake_create_all(*args, **kwargs)
                raise error

            monkeypatch.setattr(Base.metadata, "create_all", failing_create_all)
        else:
            record = rec.conn.execute.side_effect

            def failing_execute(statement: object, *args: object, **kwargs: object) -> MagicMock:
                result = record(statement, *args, **kwargs)
                if PARTITION_SQL.match(_normalize(statement)):
                    raise error
                return result

            rec.conn.execute.side_effect = failing_execute
            rec.conn.exec_driver_sql.side_effect = failing_execute
        env.error = error
        return env

    return setup


@pytest.mark.parametrize("kind", S011_ERROR_KINDS)
@pytest.mark.parametrize("step", S011_STEPS)
def test_011_c2_step_failure_exits_non_zero_and_rolls_back(failing_step_cli: Any, step: str, kind: str):
    """criterion 2: a SQLAlchemyError while creating tables or partitions exits non-zero and rolls the one
    transaction back, after every extension was created."""
    env = failing_step_cli(step, kind)
    code = _s011_run(env, ["push"])
    assert code != 0
    assert env.engine.begin.call_count == 1
    tx = env.transactions[0]
    assert tx.rolled_back and not tx.committed, "transaction was not rolled back"
    for extension in EXTENSIONS:
        env.rec.index_of_extension(extension)  # the extension step ran first
    if step == "partitions":
        assert len(env.rec.create_all_calls) == 1, "tables were not created before the partitions"


@pytest.mark.parametrize("kind", S011_ERROR_KINDS)
@pytest.mark.parametrize("step", S011_STEPS)
def test_011_c2_step_failure_logs_one_error_naming_the_exception_class_and_step(
    failing_step_cli: Any, caplog: pytest.LogCaptureFixture, step: str, kind: str
):
    """criterion 2: exactly one ERROR record names the exception class and the step that failed."""
    env = failing_step_cli(step, kind)
    with caplog.at_level(logging.DEBUG):
        _s011_run(env, ["push"])
    errors = _s011_errors(caplog)
    assert len(errors) == 1, [r.getMessage() for r in errors]
    message = errors[0].getMessage()
    assert type(env.error).__name__ in message, message
    assert re.search(rf"\b{step}\b", message, re.IGNORECASE), message
    if step == "tables":
        assert not re.search(r"\bpartitions\b", message, re.IGNORECASE), f"tables failure names partitions: {message}"
    else:
        assert not re.search(r"\btables\b", message, re.IGNORECASE), f"partitions failure names tables: {message}"


@pytest.mark.parametrize("kind", S011_ERROR_KINDS)
@pytest.mark.parametrize("step", S011_STEPS)
def test_011_c2_step_failure_never_reveals_the_url_password_user_or_host(
    failing_step_cli: Any, caplog: pytest.LogCaptureFixture, capsys: pytest.CaptureFixture[str], step: str, kind: str
):
    """criterion 2: the driver error embeds the full URL, yet neither log records (messages, args, tracebacks) nor
    stdout nor stderr contain the URL, password, user or host."""
    env = failing_step_cli(step, kind)
    assert FAKE_DB_URL in str(env.error)  # sanity: the error itself does carry the URL
    with caplog.at_level(logging.DEBUG):
        code = _s011_run(env, ["push"])
    assert code != 0
    _s011_assert_no_leak(caplog, capsys, _s011_url_fragments(FAKE_DB_URL))


@pytest.mark.parametrize("kind", S011_ERROR_KINDS)
@pytest.mark.parametrize("step", S011_STEPS)
def test_011_c2_step_failure_disposes_the_engine_once(failing_step_cli: Any, step: str, kind: str):
    """criterion 2: after a step failure the engine is disposed exactly once."""
    env = failing_step_cli(step, kind)
    assert _s011_run(env, ["push"]) != 0
    assert env.engine.dispose.call_count == 1, env.engine.dispose.call_args_list


@pytest.mark.parametrize("kind", S011_ERROR_KINDS)
def test_011_c2_tables_failure_runs_no_partition_ddl(failing_step_cli: Any, kind: str):
    """criterion 2: when creating the tables fails, no ``PARTITION OF`` statement is executed."""
    env = failing_step_cli("tables", kind)
    assert _s011_run(env, ["push"]) != 0
    assert env.rec.partitions() == [], env.rec.sql
    assert not [sql for sql in env.rec.sql if "PARTITION OF" in sql.upper()], env.rec.sql


# Criterion 4: the extension-failure behavior from 008-db-push is unchanged ------------------------------------------


@pytest.mark.parametrize("extension", EXTENSIONS)
def test_011_c4_extension_failure_still_logs_one_extension_error_and_no_step_error(
    cli: Any, caplog: pytest.LogCaptureFixture, extension: str
):
    """criterion 4: a failing extension still logs exactly one error naming that extension, not a tables or
    partitions step error."""
    env = cli(fail_on_extension=extension)
    with caplog.at_level(logging.DEBUG):
        assert _s011_run(env, ["push"]) != 0
    errors = _s011_errors(caplog)
    assert len(errors) == 1, [r.getMessage() for r in errors]
    message = errors[0].getMessage()
    assert extension in message and "extension" in message.lower(), message
    assert not re.search(r"\b(tables|partitions)\b", message, re.IGNORECASE), message


# --------------------------------------------------------------------------------------------------------------------
# Story 013-db-cli-connection-failure-redaction: connect, ontology, stamp and commit failures are one safe error
# --------------------------------------------------------------------------------------------------------------------

S013_STEPS = ("connect", "ontology", "stamp", "commit")
# How opening the connection can fail: engine.begin() itself raises, or entering its context raises.
S013_CONNECT_MODES = ("begin", "enter")


class _S013FailingEnterTransaction(FakeTransaction):
    """A ``engine.begin()`` context whose ``__enter__`` raises, as when the connection is refused."""

    def __init__(self, conn: MagicMock, error: Exception) -> None:
        super().__init__(conn)
        self.error = error

    def __enter__(self) -> MagicMock:
        raise self.error


class _S013FailingCommitTransaction(FakeTransaction):
    """A ``engine.begin()`` context whose commit (``__exit__`` without an exception) raises."""

    def __init__(self, conn: MagicMock, error: Exception) -> None:
        super().__init__(conn)
        self.error = error

    def __exit__(self, exc_type: object, exc: object, tb: object) -> bool:
        if exc_type is None:
            raise self.error
        return super().__exit__(exc_type, exc, tb)


@pytest.fixture
def s013_cli(cli: Any, monkeypatch: pytest.MonkeyPatch):
    """The CLI whose run fails with a URL-bearing SQLAlchemyError at ``step`` (connect, ontology, stamp or commit).

    The ontology and stamp patches are applied in the test, after the autouse stubs, so they win.
    """

    def setup(step: str, kind: str, connect_mode: str = "enter") -> SimpleNamespace:
        env = cli()
        db = _db()
        rec: Recorder = env.rec
        error = _s011_driver_error(kind)
        transactions: list[FakeTransaction] = env.transactions

        if step == "connect" and connect_mode == "begin":
            env.engine.begin.side_effect = error
        elif step == "connect":

            def begin_failing_enter() -> FakeTransaction:
                tx = _S013FailingEnterTransaction(rec.conn, error)
                transactions.append(tx)
                return tx

            env.engine.begin.side_effect = begin_failing_enter
        elif step == "commit":

            def begin_failing_commit() -> FakeTransaction:
                tx = _S013FailingCommitTransaction(rec.conn, error)
                transactions.append(tx)
                return tx

            env.engine.begin.side_effect = begin_failing_commit
        elif step in ("ontology", "stamp"):
            target = "seed_ontology" if step == "ontology" else "stamp_head"
            monkeypatch.setattr(db, target, MagicMock(name=target, side_effect=error))
        else:  # pragma: no cover - guards the parametrization
            raise AssertionError(f"unknown step {step!r}")
        env.error = error
        return env

    return setup


def _s013_assert_names_only(message: str, step: str, error_class: str) -> None:
    assert error_class in message, f"error does not name {error_class}: {message}"
    assert re.search(rf"\b{step}\b", message, re.IGNORECASE), f"error does not name the step {step}: {message}"
    others = [other for other in S013_STEPS if other != step and re.search(rf"\b{other}\b", message, re.IGNORECASE)]
    assert not others, f"{step} failure also names {others}: {message}"


# Criterion 1: opening the connection fails ---------------------------------------------------------------------------


@pytest.mark.parametrize("connect_mode", S013_CONNECT_MODES)
@pytest.mark.parametrize("kind", S011_ERROR_KINDS)
@pytest.mark.parametrize("command", S011_SUBCOMMANDS)
def test_013_c1_connect_failure_exits_non_zero(s013_cli: Any, command: str, kind: str, connect_mode: str):
    """criterion 1: a SQLAlchemyError while opening the connection makes the command exit non-zero, not crash."""
    env = s013_cli("connect", kind, connect_mode)
    assert _s011_run(env, [command]) != 0
    assert env.engine.begin.call_count == 1


@pytest.mark.parametrize("connect_mode", S013_CONNECT_MODES)
@pytest.mark.parametrize("kind", S011_ERROR_KINDS)
@pytest.mark.parametrize("command", S011_SUBCOMMANDS)
def test_013_c1_connect_failure_logs_one_error_naming_the_class_and_connect(
    s013_cli: Any, caplog: pytest.LogCaptureFixture, command: str, kind: str, connect_mode: str
):
    """criterion 1: exactly one ERROR record names the exception class and the step ``connect``, and no other step."""
    env = s013_cli("connect", kind, connect_mode)
    with caplog.at_level(logging.DEBUG):
        _s011_run(env, [command])
    errors = _s011_errors(caplog)
    assert len(errors) == 1, [r.getMessage() for r in errors]
    _s013_assert_names_only(errors[0].getMessage(), "connect", type(env.error).__name__)


@pytest.mark.parametrize("connect_mode", S013_CONNECT_MODES)
@pytest.mark.parametrize("kind", S011_ERROR_KINDS)
@pytest.mark.parametrize("command", S011_SUBCOMMANDS)
def test_013_c1_connect_failure_never_reveals_the_url_password_user_or_host(
    s013_cli: Any,
    caplog: pytest.LogCaptureFixture,
    capsys: pytest.CaptureFixture[str],
    command: str,
    kind: str,
    connect_mode: str,
):
    """criterion 1: the driver error embeds the full URL, yet neither log records (messages, args, tracebacks) nor
    stdout nor stderr contain the URL, password, user or host."""
    env = s013_cli("connect", kind, connect_mode)
    assert FAKE_DB_URL in str(env.error)  # sanity: the error itself does carry the URL
    with caplog.at_level(logging.DEBUG):
        code = _s011_run(env, [command])
    assert code != 0
    _s011_assert_no_leak(caplog, capsys, _s011_url_fragments(FAKE_DB_URL))


@pytest.mark.parametrize("connect_mode", S013_CONNECT_MODES)
@pytest.mark.parametrize("command", S011_SUBCOMMANDS)
def test_013_c1_connect_failure_disposes_the_engine_once_and_runs_no_sql(
    s013_cli: Any, command: str, connect_mode: str
):
    """criterion 1: after a connect failure the engine is disposed exactly once and no statement ran."""
    env = s013_cli("connect", "OperationalError", connect_mode)
    assert _s011_run(env, [command]) != 0
    assert env.engine.dispose.call_count == 1, env.engine.dispose.call_args_list
    assert env.rec.sql == [], env.rec.sql


# Criterion 2: seed_ontology raises a SQLAlchemyError -----------------------------------------------------------------


@pytest.mark.parametrize("kind", S011_ERROR_KINDS)
@pytest.mark.parametrize("command", S011_SUBCOMMANDS)
def test_013_c2_ontology_failure_exits_non_zero_and_rolls_back(s013_cli: Any, command: str, kind: str):
    """criterion 2: a SQLAlchemyError from seed_ontology exits non-zero and rolls the one transaction back."""
    env = s013_cli("ontology", kind)
    assert _s011_run(env, [command]) != 0
    assert env.engine.begin.call_count == 1
    tx = env.transactions[0]
    assert tx.rolled_back and not tx.committed, "transaction was not rolled back"


@pytest.mark.parametrize("kind", S011_ERROR_KINDS)
@pytest.mark.parametrize("command", S011_SUBCOMMANDS)
def test_013_c2_ontology_failure_logs_one_error_naming_the_class_and_ontology(
    s013_cli: Any, caplog: pytest.LogCaptureFixture, command: str, kind: str
):
    """criterion 2: exactly one ERROR record names the exception class and the step ``ontology``, and no other."""
    env = s013_cli("ontology", kind)
    with caplog.at_level(logging.DEBUG):
        _s011_run(env, [command])
    errors = _s011_errors(caplog)
    assert len(errors) == 1, [r.getMessage() for r in errors]
    _s013_assert_names_only(errors[0].getMessage(), "ontology", type(env.error).__name__)


@pytest.mark.parametrize("kind", S011_ERROR_KINDS)
@pytest.mark.parametrize("command", S011_SUBCOMMANDS)
def test_013_c2_ontology_failure_never_reveals_the_url_password_user_or_host(
    s013_cli: Any, caplog: pytest.LogCaptureFixture, capsys: pytest.CaptureFixture[str], command: str, kind: str
):
    """criterion 2: same leak assertions as criterion 1 for a URL-bearing error from seed_ontology."""
    env = s013_cli("ontology", kind)
    assert FAKE_DB_URL in str(env.error)  # sanity: the error itself does carry the URL
    with caplog.at_level(logging.DEBUG):
        code = _s011_run(env, [command])
    assert code != 0
    _s011_assert_no_leak(caplog, capsys, _s011_url_fragments(FAKE_DB_URL))


@pytest.mark.parametrize("command", S011_SUBCOMMANDS)
def test_013_c2_ontology_failure_disposes_the_engine_once(s013_cli: Any, command: str):
    """criterion 2: after an ontology failure the engine is disposed exactly once."""
    env = s013_cli("ontology", "OperationalError")
    assert _s011_run(env, [command]) != 0
    assert env.engine.dispose.call_count == 1, env.engine.dispose.call_args_list


def test_013_c2_ontology_failure_in_push_does_not_stamp(s013_cli: Any, _no_alembic_stamp: MagicMock):
    """criterion 2: when seeding fails inside ``push`` the database is not stamped at the Alembic head."""
    env = s013_cli("ontology", "OperationalError")
    assert _s011_run(env, ["push"]) != 0
    _no_alembic_stamp.assert_not_called()


@pytest.mark.parametrize("command", S011_SUBCOMMANDS)
def test_013_c2_ontology_seed_error_still_logs_the_existing_seed_message(
    cli: Any, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, command: str
):
    """criteria 2 and 5: an ``OntologySeedError`` (not a SQLAlchemyError) keeps its existing message and rollback."""
    from lang3s.services.domain.ontology.seed import OntologySeedError

    env = cli()
    error = OntologySeedError("node 'person' has no label")
    monkeypatch.setattr(_db(), "seed_ontology", MagicMock(name="seed_ontology", side_effect=error))
    with caplog.at_level(logging.DEBUG):
        code = _s011_run(env, [command])
    assert code != 0
    errors = _s011_errors(caplog)
    assert len(errors) == 1, [r.getMessage() for r in errors]
    assert errors[0].getMessage() == f"Could not load the ontology: {error}. Nothing was loaded."
    tx = env.transactions[0]
    assert tx.rolled_back and not tx.committed
    assert env.engine.dispose.call_count == 1


# Criterion 3: stamp_head or the final commit raises a SQLAlchemyError ------------------------------------------------


@pytest.mark.parametrize("kind", S011_ERROR_KINDS)
@pytest.mark.parametrize("step", ("stamp", "commit"))
def test_013_c3_stamp_or_commit_failure_exits_non_zero(s013_cli: Any, step: str, kind: str):
    """criterion 3: a SQLAlchemyError from stamp_head or the commit makes ``push`` exit non-zero, not crash."""
    env = s013_cli(step, kind)
    assert _s011_run(env, ["push"]) != 0
    assert env.engine.begin.call_count == 1
    if step == "stamp":
        tx = env.transactions[0]
        assert tx.rolled_back and not tx.committed, "transaction was not rolled back"


@pytest.mark.parametrize("kind", S011_ERROR_KINDS)
@pytest.mark.parametrize("step", ("stamp", "commit"))
def test_013_c3_stamp_or_commit_failure_logs_one_error_naming_the_class_and_step(
    s013_cli: Any, caplog: pytest.LogCaptureFixture, step: str, kind: str
):
    """criterion 3: exactly one ERROR record names the exception class and the step, and no other step."""
    env = s013_cli(step, kind)
    with caplog.at_level(logging.DEBUG):
        _s011_run(env, ["push"])
    errors = _s011_errors(caplog)
    assert len(errors) == 1, [r.getMessage() for r in errors]
    _s013_assert_names_only(errors[0].getMessage(), step, type(env.error).__name__)


@pytest.mark.parametrize("kind", S011_ERROR_KINDS)
@pytest.mark.parametrize("step", ("stamp", "commit"))
def test_013_c3_stamp_or_commit_failure_never_reveals_the_url_password_user_or_host(
    s013_cli: Any, caplog: pytest.LogCaptureFixture, capsys: pytest.CaptureFixture[str], step: str, kind: str
):
    """criterion 3: same leak assertions as criterion 1 for a URL-bearing error from stamp_head or the commit."""
    env = s013_cli(step, kind)
    assert FAKE_DB_URL in str(env.error)  # sanity: the error itself does carry the URL
    with caplog.at_level(logging.DEBUG):
        code = _s011_run(env, ["push"])
    assert code != 0
    _s011_assert_no_leak(caplog, capsys, _s011_url_fragments(FAKE_DB_URL))


@pytest.mark.parametrize("step", ("stamp", "commit"))
def test_013_c3_stamp_or_commit_failure_disposes_the_engine_once(s013_cli: Any, step: str):
    """criterion 3: after a stamp or commit failure the engine is disposed exactly once."""
    env = s013_cli(step, "OperationalError")
    assert _s011_run(env, ["push"]) != 0
    assert env.engine.dispose.call_count == 1, env.engine.dispose.call_args_list


def test_013_c3_commit_failure_does_not_log_success(s013_cli: Any, caplog: pytest.LogCaptureFixture):
    """criterion 3: when the commit fails, the success message is not logged."""
    env = s013_cli("commit", "OperationalError")
    with caplog.at_level(logging.DEBUG):
        _s011_run(env, ["push"])
    assert not [r for r in caplog.records if "up to date" in r.getMessage()], caplog.text


@pytest.mark.parametrize("kind", S011_ERROR_KINDS)
def test_013_c3_seed_commit_failure_exits_non_zero(s013_cli: Any, kind: str):
    """criterion 3: a SQLAlchemyError from the commit makes ``seed-ontology`` exit non-zero, not crash."""
    env = s013_cli("commit", kind)
    assert _s011_run(env, ["seed-ontology"]) != 0
    assert env.engine.begin.call_count == 1


@pytest.mark.parametrize("kind", S011_ERROR_KINDS)
def test_013_c3_seed_commit_failure_logs_one_error_naming_the_class_and_commit(
    s013_cli: Any, caplog: pytest.LogCaptureFixture, kind: str
):
    """criterion 3: a ``seed-ontology`` commit failure logs exactly one ERROR record naming the exception class and
    the step ``commit``, not ``ontology``: the seed itself succeeded, only the commit failed."""
    env = s013_cli("commit", kind)
    with caplog.at_level(logging.DEBUG):
        _s011_run(env, ["seed-ontology"])
    errors = _s011_errors(caplog)
    assert len(errors) == 1, [r.getMessage() for r in errors]
    _s013_assert_names_only(errors[0].getMessage(), "commit", type(env.error).__name__)


@pytest.mark.parametrize("kind", S011_ERROR_KINDS)
def test_013_c3_seed_commit_failure_does_not_log_success(s013_cli: Any, caplog: pytest.LogCaptureFixture, kind: str):
    """criterion 3: when the ``seed-ontology`` commit fails, the "Ontology loaded" message is not logged."""
    env = s013_cli("commit", kind)
    with caplog.at_level(logging.DEBUG):
        _s011_run(env, ["seed-ontology"])
    assert not [r for r in caplog.records if "Ontology loaded" in r.getMessage()], caplog.text


@pytest.mark.parametrize("kind", S011_ERROR_KINDS)
def test_013_c3_seed_commit_failure_never_reveals_the_url_password_user_or_host(
    s013_cli: Any, caplog: pytest.LogCaptureFixture, capsys: pytest.CaptureFixture[str], kind: str
):
    """criterion 3: same leak assertions as criterion 1 for a URL-bearing error from the ``seed-ontology`` commit."""
    env = s013_cli("commit", kind)
    assert FAKE_DB_URL in str(env.error)  # sanity: the error itself does carry the URL
    with caplog.at_level(logging.DEBUG):
        code = _s011_run(env, ["seed-ontology"])
    assert code != 0
    _s011_assert_no_leak(caplog, capsys, _s011_url_fragments(FAKE_DB_URL))


@pytest.mark.parametrize("kind", S011_ERROR_KINDS)
def test_013_c3_seed_commit_failure_disposes_the_engine_once(s013_cli: Any, kind: str):
    """criterion 3: after a ``seed-ontology`` commit failure the engine is disposed exactly once."""
    env = s013_cli("commit", kind)
    assert _s011_run(env, ["seed-ontology"]) != 0
    assert env.engine.dispose.call_count == 1, env.engine.dispose.call_args_list


# Criterion 5: behavior from 008-db-push and 011-db-cli-url-redaction is unchanged ------------------------------------


@pytest.mark.parametrize("extension", EXTENSIONS)
def test_013_c5_extension_failure_logs_one_error_without_a_connect_or_commit_step(
    cli: Any, caplog: pytest.LogCaptureFixture, extension: str
):
    """criterion 5: a failing extension still logs exactly one extension error, not a connect or commit error."""
    env = cli(fail_on_extension=extension)
    with caplog.at_level(logging.DEBUG):
        assert _s011_run(env, ["push"]) != 0
    errors = _s011_errors(caplog)
    assert len(errors) == 1, [r.getMessage() for r in errors]
    message = errors[0].getMessage()
    assert extension in message and "extension" in message.lower(), message
    assert not re.search(r"\b(connect|commit)\b", message, re.IGNORECASE), message


@pytest.mark.parametrize("kind", S011_ERROR_KINDS)
def test_013_c5_tables_failure_logs_one_tables_error_without_a_connect_or_commit_step(
    failing_step_cli: Any, caplog: pytest.LogCaptureFixture, kind: str
):
    """criterion 5: a tables SchemaStepError still logs exactly one tables error, not a connect or commit error."""
    env = failing_step_cli("tables", kind)
    with caplog.at_level(logging.DEBUG):
        assert _s011_run(env, ["push"]) != 0
    errors = _s011_errors(caplog)
    assert len(errors) == 1, [r.getMessage() for r in errors]
    message = errors[0].getMessage()
    assert re.search(r"\btables\b", message, re.IGNORECASE), message
    assert not re.search(r"\b(connect|commit)\b", message, re.IGNORECASE), message


@pytest.mark.parametrize("command", S011_SUBCOMMANDS)
def test_013_c5_successful_run_still_commits_and_logs_no_error(
    cli: Any, caplog: pytest.LogCaptureFixture, command: str
):
    """criterion 5: a run with no failure still exits 0, commits its one transaction and logs no error."""
    env = cli()
    with caplog.at_level(logging.DEBUG):
        assert _s011_run(env, [command]) == 0
    assert _s011_errors(caplog) == []
    tx = env.transactions[0]
    assert tx.committed and not tx.rolled_back
    assert env.engine.dispose.call_count == 1
