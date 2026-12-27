"""Story 010-alembic-db-update, criteria 1, 2, 3 and 5: Alembic migrations for the backend database.

Interface under test (human-approved design):

- ``backend/packages/services/alembic.ini`` with ``script_location = %(here)s/migrations``, and
  ``backend/packages/services/migrations/`` holding ``env.py``, ``script.py.mako`` and ``versions/``.
- ``migrations/env.py`` (async template): URL from ``config.require_database_url()`` passed through
  ``lang3s.services.common.db.async_database_url``, an async engine plus ``connection.run_sync``,
  ``target_metadata = Base.metadata`` with every domain's models imported, and ``include_object`` from
  ``lang3s.services.db.migrations_support`` passed to ``context.configure``.
- One baseline revision (``down_revision is None``) whose ``upgrade()`` calls
  ``lang3s.services.db.create_schema(op.get_bind())``.
- ``lang3s.services.db.create_schema(conn)``: push's schema steps (extensions, ``create_all``, partitions), no seed.
  ``push(conn)`` is ``create_schema(conn)`` then ``seed_ontology(conn)``.
- ``lang3s.services.db.stamp_head(conn)``: stamps ``conn`` at the Alembic head without committing.
  ``main(["push"])`` calls it on the same connection, inside the same ``engine.begin()`` block, after ``push``.
- ``lang3s.services.db.migrations_support``: ``make_include_object(extension_owned)`` and
  ``extension_owned_relations(conn)``.

No database is needed: connections are ``MagicMock`` objects with the real PostgreSQL dialect, and ``env.py`` runs in a
fresh interpreter against a fake ``alembic.context`` and a fake async engine.
"""

import functools
import importlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Any
from unittest.mock import MagicMock, call

import pytest
from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import Column, Index, Integer, MetaData, Table
from sqlalchemy.dialects import postgresql
from sqlalchemy.engine.result import IteratorResult, SimpleResultMetaData

from lang3s.services.common.base_model import Base

SERVICES_DIR = Path(__file__).resolve().parents[1]
ALEMBIC_INI = SERVICES_DIR / "alembic.ini"
MIGRATIONS_DIR = SERVICES_DIR / "migrations"
VERSIONS_DIR = MIGRATIONS_DIR / "versions"
ENV_PY = MIGRATIONS_DIR / "env.py"
DOMAIN_DIR = SERVICES_DIR / "src" / "lang3s" / "services" / "domain"
DOMAIN_MODEL_MODULES = sorted(f"lang3s.services.domain.{p.parent.name}.models" for p in DOMAIN_DIR.glob("*/models.py"))
MODEL_TABLES = {"global_metadata", "ontology", "annotation_ontology_mappings", "text_annotations", "documents", "texts"}

EXTENSIONS = ("vector", "pgroonga", "ltree")
SECRET_PASSWORD = "Sup3r-S3cret-Pa55"
FAKE_DB_URL = f"postgresql://lang3s_admin:{SECRET_PASSWORD}@db.alembic-check.internal:6543/lang3s_migrate_db"
ASYNC_FAKE_DB_URL = FAKE_DB_URL.replace("postgresql://", "postgresql+asyncpg://", 1)

EXTENSION_SQL = re.compile(r'^CREATE EXTENSION IF NOT EXISTS "?(\w+)"?', re.IGNORECASE)
PARTITION_SQL = re.compile(
    r'^CREATE TABLE IF NOT EXISTS ("[^"]*"|\S+) PARTITION OF ("[^"]*"|\S+) '
    r"FOR VALUES WITH \(\s*MODULUS (\d+)\s*,\s*REMAINDER (\d+)\s*\)",
    re.IGNORECASE,
)


def _db() -> ModuleType:
    """Import the module under test inside each test, so each one fails on its own while it doesn't exist."""
    return importlib.import_module("lang3s.services.db")


def _common_db() -> ModuleType:
    return importlib.import_module("lang3s.services.common.db")


def _support() -> ModuleType:
    return importlib.import_module("lang3s.services.db.migrations_support")


def _alembic_config() -> Config:
    assert ALEMBIC_INI.is_file(), f"missing {ALEMBIC_INI}"
    return Config(str(ALEMBIC_INI))


def _script() -> ScriptDirectory:
    return ScriptDirectory.from_config(_alembic_config())


def _baseline() -> Any:
    """The baseline revision: the one revision with no ``down_revision``. Found through Alembic, not by file name."""
    script = _script()
    bases = script.get_bases()
    assert len(bases) == 1, f"expected exactly one base revision, found {bases}"
    revision = script.get_revision(bases[0])
    assert revision is not None
    return revision


def _normalize(sql: object) -> str:
    return " ".join(str(sql).split())


class Recorder:
    """A mocked connection plus an ordered log of the SQL it ran and of ``create_all`` calls."""

    def __init__(self) -> None:
        self.log: list[tuple[str, str]] = []
        self.create_all_calls: list[dict[str, Any]] = []
        self.conn = MagicMock(name="Connection")
        self.conn.dialect = postgresql.dialect()
        self.conn.execute.side_effect = self._record
        self.conn.exec_driver_sql.side_effect = self._record

    def _record(self, statement: object, *args: object, **kwargs: object) -> MagicMock:
        self.log.append(("sql", _normalize(statement)))
        return MagicMock(name="Result")

    def fake_create_all(self, *args: Any, **kwargs: Any) -> None:
        bind = kwargs.get("bind", args[0] if args else None)
        self.create_all_calls.append({"bind": bind, "checkfirst": kwargs.get("checkfirst", True)})
        self.log.append(("create_all", ""))

    def extensions(self) -> list[str]:
        return [m[1].lower() for kind, sql in self.log if kind == "sql" and (m := EXTENSION_SQL.match(sql))]

    def partitions(self) -> list[tuple[str, str, int, int]]:
        return [
            (m[1], m[2], int(m[3]), int(m[4]))
            for kind, sql in self.log
            if kind == "sql" and (m := PARTITION_SQL.match(sql))
        ]


@pytest.fixture
def recorder(monkeypatch: pytest.MonkeyPatch) -> Recorder:
    rec = Recorder()
    monkeypatch.setattr(Base.metadata, "create_all", rec.fake_create_all)
    return rec


@pytest.fixture
def seed_spies(monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    """Stub out the ontology seed wherever it can be reached from, so a call to it is visible and harmless."""
    db_seed = MagicMock(name="lang3s.services.db.seed_ontology")
    module_seed = MagicMock(name="lang3s.services.domain.ontology.seed.seed_ontology")
    monkeypatch.setattr("lang3s.services.db.seed_ontology", db_seed)
    monkeypatch.setattr("lang3s.services.domain.ontology.seed.seed_ontology", module_seed)
    return SimpleNamespace(db=db_seed, module=module_seed)


# --------------------------------------------------------------------------------------------------------------------
# Criterion 1: alembic.ini, the migrations folder and env.py
# --------------------------------------------------------------------------------------------------------------------


def test_c1_alembic_ini_exists_in_the_services_package():
    """criterion 1: backend/packages/services/alembic.ini exists."""
    assert ALEMBIC_INI.is_file(), f"missing {ALEMBIC_INI}"


@pytest.mark.parametrize("name", ["env.py", "script.py.mako"])
def test_c1_migrations_folder_has_the_alembic_files(name: str):
    """criterion 1: the migrations/ folder holds env.py and script.py.mako."""
    assert (MIGRATIONS_DIR / name).is_file(), f"missing {MIGRATIONS_DIR / name}"


def test_c1_migrations_folder_has_a_versions_directory():
    """criterion 1: the migrations/ folder holds versions/."""
    assert VERSIONS_DIR.is_dir(), f"missing {VERSIONS_DIR}"


def test_c1_script_location_resolves_to_the_migrations_folder_from_any_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """criterion 1: alembic.ini's script_location is relative to the ini file (``%(here)s``), not the working
    directory, so the root scripts and the services tests find the same migrations folder."""
    monkeypatch.chdir(tmp_path)
    script = _script()
    assert Path(script.dir).resolve() == MIGRATIONS_DIR.resolve()


def test_c1_migrations_have_exactly_one_head():
    """criterion 1: the migration history is linear, with exactly one head."""
    heads = _script().get_heads()
    assert len(heads) == 1, heads


def test_179_c2_revision_ids_fit_the_alembic_version_column():
    """story 179, criterion 2: Alembic can only record a revision id that fits its varchar(32) version column. The one
    exception is an existing migration whose id is already too long."""
    known_too_long = {"0008_backfill_ontology_include_in_kb"}
    too_long = {r.revision for r in _script().walk_revisions() if len(r.revision) > 32}
    assert too_long <= known_too_long, sorted(too_long - known_too_long)


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("postgresql://u:p@h:5432/db", "postgresql+asyncpg://u:p@h:5432/db"),
        ("postgresql+psycopg://u:p@h:5432/db", "postgresql+asyncpg://u:p@h:5432/db"),
        ("postgresql+psycopg2://u:p@h/db", "postgresql+asyncpg://u:p@h/db"),
        ("postgresql+asyncpg://u:p@h/db", "postgresql+asyncpg://u:p@h/db"),
    ],
)
def test_c1_async_database_url_uses_the_asyncpg_driver(url: str, expected: str):
    """criterion 1: async_database_url rewrites any postgresql URL to the asyncpg driver and keeps the rest."""
    assert _common_db().async_database_url(url) == expected


def test_c1_async_database_url_only_rewrites_the_scheme():
    """criterion 1 (edge): a ``postgresql:`` inside the password or path is not rewritten."""
    url = "postgresql://u:postgresql:x@h/postgresql:db"
    assert _common_db().async_database_url(url) == "postgresql+asyncpg://u:postgresql:x@h/postgresql:db"


ENV_PROBE = r"""
import asyncio, json, runpy, sys
from contextlib import contextmanager
from unittest.mock import MagicMock

ini, env_py, fake_url, mode = sys.argv[1:5]
seen = {
    "url_calls": 0,
    "async_engines": [],
    "sync_engines": 0,
    "configure": [],
    "run_migrations": 0,
    "disposed": 0,
    "events": [],
    "sql": [],
}
events = seen["events"]

# config.require_database_url() is the only source of the URL; DATABASE_URL in the environment is a decoy.
from lang3s.core.config import Config as Settings

def fake_require(self):
    seen["url_calls"] += 1
    return fake_url

Settings.require_database_url = fake_require

from sqlalchemy.dialects import postgresql
from sqlalchemy.engine.result import IteratorResult, SimpleResultMetaData

SYNC_CONNECTION = MagicMock(name="sync_connection")
SYNC_CONNECTION.dialect = postgresql.dialect()


def owned_result():
    return IteratorResult(SimpleResultMetaData(["relname"]), iter([("pgroonga_owned",)]))


def record_sql(statement, *args, **kwargs):
    # Every query on the sync connection is recorded; the pg_depend lookup finds one extension-owned table.
    events.append("sql")
    seen["sql"].append(" ".join(str(statement).split()))
    return owned_result()


def record_scalars(statement, *args, **kwargs):
    record_sql(statement, *args, **kwargs)
    return owned_result().scalars()


SYNC_CONNECTION.execute.side_effect = record_sql
SYNC_CONNECTION.exec_driver_sql.side_effect = record_sql
SYNC_CONNECTION.scalars.side_effect = record_scalars


class FakeAsyncConnection:
    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def run_sync(self, fn, *args, **kwargs):
        return fn(SYNC_CONNECTION, *args, **kwargs)

    async def commit(self):
        pass


class FakeAsyncEngine:
    def connect(self):
        return FakeAsyncConnection()

    def begin(self):
        return FakeAsyncConnection()

    async def dispose(self):
        seen["disposed"] += 1


def fake_create_async_engine(url, *args, **kwargs):
    seen["async_engines"].append(str(url))
    return FakeAsyncEngine()


def fake_async_engine_from_config(configuration, prefix="sqlalchemy.", **kwargs):
    seen["async_engines"].append(str(configuration[prefix + "url"]))
    return FakeAsyncEngine()


import sqlalchemy
import sqlalchemy.ext.asyncio as sa_async

sa_async.create_async_engine = fake_create_async_engine
sa_async.async_engine_from_config = fake_async_engine_from_config


def fake_sync_engine(*args, **kwargs):
    seen["sync_engines"] += 1
    raise RuntimeError("env.py built a sync engine")


sqlalchemy.create_engine = fake_sync_engine
sqlalchemy.engine_from_config = fake_sync_engine

from alembic import context
from alembic.config import Config

captured = {}


def configure(**kwargs):
    events.append("configure")
    captured.update(kwargs)
    seen["configure"].append(sorted(kwargs))


@contextmanager
def begin_transaction():
    events.append("begin_transaction")
    yield
    events.append("end_transaction")


def run_migrations(**kwargs):
    # A plain upgrade: no autogenerate, so include_object is never called.
    events.append("run_migrations")
    seen["run_migrations"] += 1


context.config = Config(ini)
context.is_offline_mode = lambda: mode == "offline"
context.begin_transaction = begin_transaction
context.configure = configure
context.run_migrations = run_migrations

runpy.run_path(env_py, run_name="env_py")
seen["events_during_env"] = list(events)

from lang3s.services.common.base_model import Base
from lang3s.services.common.db import async_database_url
from sqlalchemy import Column, Integer, MetaData, Table

seen["connection_is_sync_connection"] = captured.get("connection") is SYNC_CONNECTION
seen["has_connection"] = "connection" in captured
seen["target_is_base_metadata"] = captured.get("target_metadata") is Base.metadata
seen["configured_url"] = None if captured.get("url") is None else str(captured.get("url"))
seen["configured_url_is_async_url"] = captured.get("url") == async_database_url(fake_url)
seen["literal_binds"] = captured.get("literal_binds")
seen["tables"] = sorted(Base.metadata.tables)
seen["modules"] = sorted(m for m in sys.modules if m.startswith("lang3s."))
include = captured.get("include_object")
seen["has_include_object"] = callable(include)
if callable(include):
    sql_before_includes = events.count("sql")
    reflected = MetaData()
    owned = Table("pgroonga_owned", reflected, Column("id", Integer))
    seen["include_owned"] = include(owned, owned.name, "table", True, None)
    seen["include_owned_again"] = include(owned, owned.name, "table", True, None)
    partition = Table("text_annotations_part_3", reflected, Column("id", Integer))
    old = Table("old_table", reflected, Column("id", Integer))
    seen["include_partition"] = include(partition, partition.name, "table", True, None)
    seen["include_old_table"] = include(old, old.name, "table", True, None)
    model = Base.metadata.tables["text_annotations"]
    seen["include_model_table"] = include(model, model.name, "table", False, None)
    seen["include_owned_third"] = include(owned, owned.name, "table", True, None)
    seen["sql_before_includes"] = sql_before_includes
    seen["sql_during_includes"] = events.count("sql") - sql_before_includes
print("@@ENV_PROBE@@" + json.dumps(seen))
"""

PROBE_MARKER = "@@ENV_PROBE@@"


@functools.cache
def _run_env_probe(mode: str = "online") -> tuple[int, str, str]:
    env = {k: v for k, v in os.environ.items() if k != "LANG3S_ENV_FILE"}
    env["DATABASE_URL"] = "postgresql://decoy_user:decoy@decoy.from-environ.internal:1/decoy_db"
    result = subprocess.run(
        [sys.executable, "-c", ENV_PROBE, str(ALEMBIC_INI), str(ENV_PY), FAKE_DB_URL, mode],
        capture_output=True,
        text=True,
        timeout=180,
        check=False,
        env=env,
    )
    return result.returncode, result.stdout, result.stderr


def _env_probe(mode: str = "online") -> dict[str, Any]:
    """Run migrations/env.py (online by default) in a fresh interpreter, against a fake context and a fake async
    engine."""
    assert ENV_PY.is_file(), f"missing {ENV_PY}"
    code, out, err = _run_env_probe(mode)
    assert code == 0, err[-3000:]
    lines = [line for line in out.splitlines() if line.startswith(PROBE_MARKER)]
    assert len(lines) == 1, out[-3000:]
    return json.loads(lines[0][len(PROBE_MARKER) :])


def test_c1_env_py_gets_its_url_from_require_database_url_with_the_async_driver():
    """criterion 1: env.py builds one async engine from config.require_database_url(), rewritten to asyncpg, and
    never builds a sync engine or reads DATABASE_URL itself."""
    seen = _env_probe()
    assert seen["url_calls"] >= 1, "env.py never called config.require_database_url()"
    assert seen["async_engines"] == [ASYNC_FAKE_DB_URL], seen["async_engines"]
    assert seen["sync_engines"] == 0


def test_c1_env_py_runs_migrations_on_the_sync_side_of_the_async_connection():
    """criterion 1: env.py configures the context once with the connection from run_sync, then runs migrations."""
    seen = _env_probe()
    assert len(seen["configure"]) == 1, seen["configure"]
    assert seen["connection_is_sync_connection"], "context.configure did not get the run_sync connection"
    assert seen["run_migrations"] == 1


def test_c1_env_py_target_metadata_is_base_metadata():
    """criterion 1: env.py sets target_metadata to Base.metadata."""
    seen = _env_probe()
    assert seen["target_is_base_metadata"], "target_metadata is not Base.metadata"


def test_c1_env_py_imports_every_domain_models_module():
    """criterion 1: in a fresh interpreter, env.py imports every domain's models.py and common.base, so every model
    table is in target_metadata."""
    seen = _env_probe()
    assert DOMAIN_MODEL_MODULES, "no domain models.py files found"
    missing = [m for m in DOMAIN_MODEL_MODULES if m not in seen["modules"]]
    assert not missing, f"domain models not imported by env.py: {missing}"
    assert "lang3s.services.common.base" in seen["modules"]
    assert MODEL_TABLES <= set(seen["tables"]), sorted(MODEL_TABLES - set(seen["tables"]))


# --------------------------------------------------------------------------------------------------------------------
# Criterion 2: the baseline revision calls the same functions as push
# --------------------------------------------------------------------------------------------------------------------


def test_c2_baseline_is_the_single_base_revision_in_versions():
    """criterion 2: there is one baseline revision, with no down_revision, in migrations/versions/."""
    revision = _baseline()
    assert revision.down_revision is None
    assert Path(revision.path).resolve().parent == VERSIONS_DIR.resolve()


def test_c2_baseline_has_upgrade_and_downgrade():
    """criterion 2: the baseline module defines upgrade() and downgrade()."""
    module = _baseline().module
    assert callable(getattr(module, "upgrade", None))
    assert callable(getattr(module, "downgrade", None))


def _patch_bind(monkeypatch: pytest.MonkeyPatch, conn: object) -> None:
    import alembic.op

    monkeypatch.setattr(alembic.op, "get_bind", lambda: conn)


def test_c2_baseline_upgrade_calls_create_schema_with_the_migration_connection(monkeypatch: pytest.MonkeyPatch):
    """criterion 2: upgrade() calls lang3s.services.db.create_schema(op.get_bind()) once."""
    create_schema = MagicMock(name="create_schema")
    monkeypatch.setattr("lang3s.services.db.create_schema", create_schema)
    conn = MagicMock(name="Connection")
    conn.dialect = postgresql.dialect()
    _patch_bind(monkeypatch, conn)
    _baseline().module.upgrade()
    create_schema.assert_called_once()
    args, kwargs = create_schema.call_args
    assert (args[0] if args else kwargs.get("conn")) is conn


def test_c2_baseline_upgrade_runs_the_same_schema_steps_as_push(
    monkeypatch: pytest.MonkeyPatch, recorder: Recorder, seed_spies: SimpleNamespace
):
    """criterion 2: upgrade() on an empty database runs exactly push's schema SQL and create_all, in the same order,
    so `alembic upgrade head` and `db:push` build the same schema."""
    _patch_bind(monkeypatch, recorder.conn)
    _baseline().module.upgrade()
    upgrade_log = list(recorder.log)
    recorder.log.clear()
    _db().push(recorder.conn)
    push_log = list(recorder.log)
    assert upgrade_log, "upgrade() ran no SQL"
    assert upgrade_log == push_log


def test_c2_baseline_upgrade_creates_the_extensions_tables_and_partitions(
    monkeypatch: pytest.MonkeyPatch, recorder: Recorder, seed_spies: SimpleNamespace
):
    """criterion 2: upgrade() creates the three extensions, every table (create_all with checkfirst on the migration
    connection) and the ten text_annotations partitions."""
    _patch_bind(monkeypatch, recorder.conn)
    _baseline().module.upgrade()
    assert sorted(recorder.extensions()) == sorted(EXTENSIONS)
    assert recorder.create_all_calls == [{"bind": recorder.conn, "checkfirst": True}]
    expected = [(f"text_annotations_part_{r}", "text_annotations", 10, r) for r in range(10)]
    assert sorted(recorder.partitions()) == sorted(expected)


def test_c2_baseline_upgrade_does_not_seed_the_ontology(
    monkeypatch: pytest.MonkeyPatch, recorder: Recorder, seed_spies: SimpleNamespace
):
    """criterion 2: the baseline is schema only; it never loads the ontology."""
    _patch_bind(monkeypatch, recorder.conn)
    _baseline().module.upgrade()
    seed_spies.db.assert_not_called()
    seed_spies.module.assert_not_called()


def test_c2_create_schema_runs_the_schema_steps_without_seeding(recorder: Recorder, seed_spies: SimpleNamespace):
    """criterion 2: create_schema(conn) creates the extensions (first), every table, then the partitions, and does
    not seed the ontology."""
    _db().create_schema(recorder.conn)
    assert sorted(recorder.extensions()) == sorted(EXTENSIONS)
    kinds = [kind for kind, _ in recorder.log]
    create_all_at = kinds.index("create_all")
    ext_at = [i for i, (k, s) in enumerate(recorder.log) if k == "sql" and EXTENSION_SQL.match(s)]
    part_at = [i for i, (k, s) in enumerate(recorder.log) if k == "sql" and PARTITION_SQL.match(s)]
    assert max(ext_at) < create_all_at < min(part_at), recorder.log
    assert len(part_at) == 10
    seed_spies.db.assert_not_called()
    seed_spies.module.assert_not_called()


def test_c2_create_schema_stays_inside_the_callers_transaction(recorder: Recorder, seed_spies: SimpleNamespace):
    """criterion 2: create_schema neither commits, rolls back nor opens a transaction (Alembic owns it)."""
    _db().create_schema(recorder.conn)
    recorder.conn.commit.assert_not_called()
    recorder.conn.rollback.assert_not_called()
    recorder.conn.begin.assert_not_called()


def test_c2_push_calls_create_schema_then_seed_ontology(monkeypatch: pytest.MonkeyPatch):
    """criterion 2: push(conn) is create_schema(conn) followed by seed_ontology(conn), on the same connection."""
    manager = MagicMock()
    monkeypatch.setattr("lang3s.services.db.create_schema", manager.create_schema)
    monkeypatch.setattr("lang3s.services.db.seed_ontology", manager.seed_ontology)
    conn = MagicMock(name="Connection")
    conn.dialect = postgresql.dialect()
    _db().push(conn)
    assert manager.mock_calls == [call.create_schema(conn), call.seed_ontology(conn)]


# --------------------------------------------------------------------------------------------------------------------
# Criterion 3: a successful push stamps the database at head
# --------------------------------------------------------------------------------------------------------------------


class FakeTransaction:
    """Stands in for ``engine.begin()``: yields the connection and records commit or rollback on exit."""

    def __init__(self, conn: MagicMock) -> None:
        self.conn = conn
        self.open = False
        self.committed = False
        self.rolled_back = False

    def __enter__(self) -> MagicMock:
        self.open = True
        return self.conn

    def __exit__(self, exc_type: object, exc: object, tb: object) -> bool:
        self.open = False
        if exc_type is None:
            self.committed = True
        else:
            self.rolled_back = True
        return False


@pytest.fixture
def cli(monkeypatch: pytest.MonkeyPatch):
    """Patch the CLI's engine factory, config, push and stamp_head, and hand back a runner plus what it touched."""

    def setup(push_error: Exception | None = None) -> SimpleNamespace:
        db = _db()
        conn = MagicMock(name="Connection")
        conn.dialect = postgresql.dialect()
        log: list[tuple[str, Any, bool]] = []
        transactions: list[FakeTransaction] = []

        def begin() -> FakeTransaction:
            tx = FakeTransaction(conn)
            transactions.append(tx)
            return tx

        def in_transaction() -> bool:
            return bool(transactions) and transactions[-1].open

        def fake_push(c: Any) -> None:
            log.append(("push", c, in_transaction()))
            if push_error is not None:
                raise push_error

        def fake_stamp(c: Any) -> None:
            log.append(("stamp_head", c, in_transaction()))

        engine = MagicMock(name="Engine")
        engine.begin.side_effect = begin
        monkeypatch.setattr(db, "create_engine", MagicMock(name="create_engine", return_value=engine))
        monkeypatch.setattr(db, "config", SimpleNamespace(require_database_url=lambda: FAKE_DB_URL))
        push = MagicMock(name="push", side_effect=fake_push)
        stamp = MagicMock(name="stamp_head", side_effect=fake_stamp)
        monkeypatch.setattr(db, "push", push)
        monkeypatch.setattr(db, "stamp_head", stamp)

        def run(argv: list[str]) -> int:
            try:
                code = db.main(argv)
            except SystemExit as exit_:
                code = exit_.code
            return 0 if code is None else code  # pyright: ignore[reportReturnType]

        return SimpleNamespace(
            run=run, conn=conn, log=log, engine=engine, transactions=transactions, push=push, stamp=stamp
        )

    return setup


def test_c3_cli_push_stamps_head_after_push_in_the_same_transaction(cli: Any):
    """criterion 3: `push` calls stamp_head(conn) once, after push, on the same connection, inside the one begin()
    block, and the transaction commits with exit code 0."""
    env = cli()
    assert env.run(["push"]) == 0
    assert [(name, c is env.conn, inside) for name, c, inside in env.log] == [
        ("push", True, True),
        ("stamp_head", True, True),
    ]
    assert env.engine.begin.call_count == 1
    assert env.transactions[0].committed and not env.transactions[0].rolled_back


def _extension_error() -> Exception:
    return _db().ExtensionError("pgroonga")


def _seed_error() -> Exception:
    return importlib.import_module("lang3s.services.domain.ontology.seed").OntologySeedError("Bad Node")


@pytest.mark.parametrize("make_error", [_extension_error, _seed_error], ids=["extension-error", "ontology-seed-error"])
def test_c3_cli_push_failure_does_not_stamp_head(cli: Any, make_error: Any):
    """criterion 3: when push fails (extension or ontology seed error), stamp_head is not called, nothing is
    committed and the CLI exits 1."""
    env = cli(push_error=make_error())
    assert env.run(["push"]) == 1
    env.stamp.assert_not_called()
    assert env.transactions[0].rolled_back and not env.transactions[0].committed


def test_c3_cli_seed_ontology_does_not_stamp_head(cli: Any, monkeypatch: pytest.MonkeyPatch):
    """criterion 3 (guard): only push stamps the database; `seed-ontology` does not."""
    env = cli()
    db = _db()
    seed_module = importlib.import_module("lang3s.services.domain.ontology.seed")
    monkeypatch.setattr(db, "seed_ontology", MagicMock(return_value=seed_module.SeedResult(0, 0)))
    assert env.run(["seed-ontology"]) == 0
    env.stamp.assert_not_called()


def test_c3_stamp_head_stamps_the_migration_head_on_the_given_connection(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
    """criterion 3: stamp_head(conn) builds a MigrationContext on conn and stamps the head of the migrations folder
    named by alembic.ini, from any working directory, so `db:update` straight after `db:push` applies nothing."""
    db = _db()
    head = _script().get_current_head()
    context = MagicMock(name="MigrationContext")
    configure = MagicMock(name="MigrationContext.configure", return_value=context)
    monkeypatch.setattr(MigrationContext, "configure", configure)
    monkeypatch.chdir(tmp_path)
    conn = MagicMock(name="Connection")
    conn.dialect = postgresql.dialect()

    db.stamp_head(conn)

    configure.assert_called_once()
    args, kwargs = configure.call_args
    assert (args[0] if args else kwargs.get("connection")) is conn
    context.stamp.assert_called_once()
    s_args, s_kwargs = context.stamp.call_args
    script = s_args[0] if s_args else s_kwargs["script_directory"]
    revision = s_args[1] if len(s_args) > 1 else s_kwargs["revision"]
    assert isinstance(script, ScriptDirectory)
    assert Path(script.dir).resolve() == MIGRATIONS_DIR.resolve()
    assert revision in {"head", "heads", head}, revision


def test_c3_stamp_head_does_not_commit_or_roll_back(monkeypatch: pytest.MonkeyPatch):
    """criterion 3: stamp_head runs inside push's transaction; it never commits, rolls back or begins one."""
    db = _db()
    monkeypatch.setattr(MigrationContext, "configure", MagicMock(return_value=MagicMock(name="MigrationContext")))
    conn = MagicMock(name="Connection")
    conn.dialect = postgresql.dialect()
    db.stamp_head(conn)
    conn.commit.assert_not_called()
    conn.rollback.assert_not_called()
    conn.begin.assert_not_called()


# --------------------------------------------------------------------------------------------------------------------
# Criterion 5: autogenerate ignores the partitions and extension-owned objects
# --------------------------------------------------------------------------------------------------------------------


def _reflected_table(name: str) -> Table:
    return Table(name, MetaData(), Column("id", Integer))


@pytest.mark.parametrize("remainder", ["0", "3", "9", "10", "63"])
def test_c5_include_object_skips_reflected_text_annotation_partitions(remainder: str):
    """criterion 5: a reflected text_annotations_part_N table with no model is ignored by autogenerate."""
    include = _support().make_include_object(set())
    table = _reflected_table(f"text_annotations_part_{remainder}")
    assert include(table, table.name, "table", True, None) is False


@pytest.mark.parametrize(
    "name", ["text_annotations_part_x", "text_annotations_partition_1", "text_annotations_part_", "documents"]
)
def test_c5_include_object_keeps_names_that_only_look_like_partitions(name: str):
    """criterion 5 (edge): only text_annotations_part_<digits> is skipped; near misses are still compared."""
    include = _support().make_include_object(set())
    table = _reflected_table(name)
    assert include(table, name, "table", True, None) is True


def test_c5_include_object_keeps_a_partition_name_that_has_a_model():
    """criterion 5 (edge): a partition-named table is skipped only when it has no model (compare_to is None)."""
    include = _support().make_include_object(set())
    reflected = _reflected_table("text_annotations_part_1")
    model = _reflected_table("text_annotations_part_1")
    assert include(reflected, reflected.name, "table", True, model) is True


def test_c5_include_object_keeps_the_text_annotations_model_table():
    """criterion 5: the partitioned parent text_annotations, a model table, is still compared."""
    importlib.import_module("lang3s.services.common.base")
    include = _support().make_include_object(set())
    model = Base.metadata.tables["text_annotations"]
    reflected = _reflected_table("text_annotations")
    assert include(model, "text_annotations", "table", False, None) is True
    assert include(reflected, "text_annotations", "table", True, model) is True


def test_c5_include_object_keeps_a_new_model_table():
    """criterion 5: a model table missing from the database (not reflected) is still created by autogenerate."""
    include = _support().make_include_object({"some_extension_table"})
    model = _reflected_table("brand_new_table")
    assert include(model, model.name, "table", False, None) is True


def test_c5_include_object_keeps_an_unrelated_reflected_table_so_drops_are_detected():
    """criterion 5: a reflected table that is neither a partition nor extension-owned is kept, so a model that was
    removed still shows up as a drop."""
    include = _support().make_include_object({"some_extension_table"})
    table = _reflected_table("old_table")
    assert include(table, "old_table", "table", True, None) is True


def test_c5_include_object_skips_reflected_extension_owned_tables():
    """criterion 5: a reflected table owned by an extension is ignored."""
    include = _support().make_include_object({"pgroonga_owned", "other_owned"})
    table = _reflected_table("pgroonga_owned")
    assert include(table, "pgroonga_owned", "table", True, None) is False


def test_c5_include_object_skips_reflected_objects_named_in_extension_owned():
    """criterion 5: a reflected index whose own name is extension-owned is ignored, even on a normal table."""
    include = _support().make_include_object({"pgroonga_owned_idx"})
    table = _reflected_table("old_table")
    index = Index("pgroonga_owned_idx", table.c.id)
    assert include(index, "pgroonga_owned_idx", "index", True, None) is False


@pytest.mark.parametrize("type_", ["index", "column"])
def test_c5_include_object_skips_objects_of_an_extension_owned_table(type_: str):
    """criterion 5: indexes and columns of an extension-owned table are ignored too (parent table name checked)."""
    include = _support().make_include_object({"pgroonga_owned"})
    table = _reflected_table("pgroonga_owned")
    obj: Any = Index("ix_pgroonga_owned_id", table.c.id) if type_ == "index" else table.c.id
    name = "ix_pgroonga_owned_id" if type_ == "index" else "id"
    assert include(obj, name, type_, True, None) is False


def test_c5_include_object_keeps_indexes_of_model_tables():
    """criterion 5 (guard): indexes of ordinary tables are still compared."""
    include = _support().make_include_object({"pgroonga_owned"})
    table = _reflected_table("documents")
    index = Index("ix_documents_id", table.c.id)
    assert include(index, "ix_documents_id", "index", True, None) is True


def test_c5_extension_owned_relations_returns_the_names_from_pg_depend():
    """criterion 5: extension_owned_relations(conn) runs one pg_depend query and returns the relation names."""
    statements: list[str] = []

    def execute(statement: object, *args: object, **kwargs: object) -> IteratorResult[Any]:
        statements.append(_normalize(statement))
        return IteratorResult(SimpleResultMetaData(["relname"]), iter([("pgroonga_owned",), ("vector_owned_idx",)]))

    conn = MagicMock(name="Connection")
    conn.dialect = postgresql.dialect()
    conn.execute.side_effect = execute
    conn.exec_driver_sql.side_effect = execute

    names = _support().extension_owned_relations(conn)

    assert set(names) == {"pgroonga_owned", "vector_owned_idx"}
    assert isinstance(names, set)
    assert len(statements) == 1, statements
    assert "pg_depend" in statements[0], statements[0]


def test_c5_extension_owned_relations_with_no_extension_objects_is_empty():
    """criterion 5 (edge): no extension-owned relations gives an empty set."""
    conn = MagicMock(name="Connection")
    conn.dialect = postgresql.dialect()
    empty = IteratorResult(SimpleResultMetaData(["relname"]), iter([]))
    conn.execute.return_value = empty
    conn.exec_driver_sql.return_value = empty
    assert _support().extension_owned_relations(conn) == set()


def test_c5_env_py_passes_the_include_object_filter_to_autogenerate():
    """criterion 5: env.py passes include_object to context.configure; it skips a reflected partition but keeps
    model tables and unrelated reflected tables."""
    seen = _env_probe()
    assert seen["has_include_object"], "env.py did not pass include_object to context.configure"
    assert seen["include_partition"] is False
    assert seen["include_model_table"] is True
    assert seen["include_old_table"] is True


# --------------------------------------------------------------------------------------------------------------------
# Review follow-ups (criteria 1, 2, 3 and 5)
# --------------------------------------------------------------------------------------------------------------------


def test_c1_env_py_runs_no_sql_on_the_connection_before_context_configure():
    """criterion 1 (C1): env.py must not query the connection before context.configure. A query on a connection from
    engine.connect() autobegins a transaction, Alembic then treats it as external and never commits, so
    `alembic upgrade head` silently rolls back."""
    seen = _env_probe()
    events = seen["events_during_env"]
    assert "configure" in events, events
    before = events[: events.index("configure")]
    assert "sql" not in before, f"SQL ran on the connection before context.configure: {events} {seen['sql']}"


def test_c1_env_py_upgrade_runs_no_query_on_the_connection():
    """criterion 1 (C1): a plain upgrade (configure, begin_transaction, run_migrations, no include_object calls)
    runs no query of env.py's own, so the extension-owned lookup only happens during autogenerate."""
    seen = _env_probe()
    events = seen["events_during_env"]
    assert [e for e in events if e != "sql"] == [
        "configure",
        "begin_transaction",
        "run_migrations",
        "end_transaction",
    ], events
    assert events.count("sql") == 0, seen["sql"]


REAL_ENV_PROBE = r"""
import asyncio, json, sys
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, event, text

script_location, sqlite_path, fake_url = sys.argv[1:4]

from lang3s.core.config import Config as Settings

Settings.require_database_url = lambda self: fake_url

real_engine = create_engine(f"sqlite:///{sqlite_path}")


@event.listens_for(real_engine, "before_cursor_execute", retval=True)
def emulate_postgres_catalog(conn, cursor, statement, parameters, context, executemany):
    # SQLite has no pg_depend: answer the extension-owned lookup with no rows, like a database without extensions.
    if "pg_depend" in statement:
        return "SELECT NULL AS relname WHERE 0", ()
    return statement, parameters


class AsyncConnectionOverRealSqlite:
    # Behaves like AsyncEngine.connect(): a real connection that autobegins, closed (rolled back) on exit.
    async def __aenter__(self):
        self.conn = real_engine.connect()
        return self

    async def __aexit__(self, *exc):
        self.conn.close()
        return False

    async def run_sync(self, fn, *args, **kwargs):
        return fn(self.conn, *args, **kwargs)


class AsyncEngineOverRealSqlite:
    def connect(self):
        return AsyncConnectionOverRealSqlite()

    async def dispose(self):
        real_engine.dispose()


import sqlalchemy.ext.asyncio as sa_async

sa_async.create_async_engine = lambda url, *a, **k: AsyncEngineOverRealSqlite()

config = Config()
config.set_main_option("script_location", script_location)
command.upgrade(config, "head")

check = create_engine(f"sqlite:///{sqlite_path}")
with check.connect() as conn:
    tables = sorted(r[0] for r in conn.execute(text("SELECT name FROM sqlite_master WHERE type = 'table'")))
    versions = []
    if "alembic_version" in tables:
        versions = [r[0] for r in conn.execute(text("SELECT version_num FROM alembic_version"))]
print("@@REAL@@" + json.dumps({"tables": tables, "versions": versions}))
"""

REAL_REVISION = '''"""widgets"""

import sqlalchemy as sa
from alembic import op

revision = "real0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table("widgets", sa.Column("id", sa.Integer, primary_key=True))
    op.execute("INSERT INTO widgets (id) VALUES (1)")


def downgrade() -> None:
    op.drop_table("widgets")
'''


def test_c1_env_py_online_upgrade_commits_the_migration(tmp_path: Path):
    """criterion 1 (C1, no mocked context): running the real env.py through `alembic upgrade head` on a real
    connection (SQLite standing in for Postgres, opened like AsyncEngine.connect()) commits the migration, so the
    database is at head afterwards and the migration's rows are kept."""
    migrations = tmp_path / "migrations"
    (migrations / "versions").mkdir(parents=True)
    (migrations / "env.py").write_text(ENV_PY.read_text(encoding="utf-8"), encoding="utf-8")
    (migrations / "script.py.mako").write_text(
        (MIGRATIONS_DIR / "script.py.mako").read_text(encoding="utf-8"), encoding="utf-8"
    )
    (migrations / "versions" / "real0001_widgets.py").write_text(REAL_REVISION, encoding="utf-8")
    sqlite_path = tmp_path / "real.db"
    env = {k: v for k, v in os.environ.items() if k != "LANG3S_ENV_FILE"}
    result = subprocess.run(
        [sys.executable, "-c", REAL_ENV_PROBE, str(migrations), str(sqlite_path), FAKE_DB_URL],
        capture_output=True,
        text=True,
        timeout=180,
        check=False,
        env=env,
        cwd=tmp_path,
    )
    assert result.returncode == 0, result.stderr[-3000:]
    lines = [line for line in result.stdout.splitlines() if line.startswith("@@REAL@@")]
    assert len(lines) == 1, result.stdout[-3000:]
    seen = json.loads(lines[0][len("@@REAL@@") :])
    assert seen["versions"] == ["real0001"], f"the upgrade was not committed: {seen}"


def test_c5_env_py_include_object_skips_extension_owned_tables_with_one_lazy_lookup():
    """criterion 5 (T2): the include_object env.py passes to context.configure skips a reflected table that the
    pg_depend lookup reports as extension-owned. The lookup is lazy (none before the first include_object call) and
    runs at most once however many objects are checked."""
    seen = _env_probe()
    assert seen["has_include_object"]
    assert seen["include_owned"] is False
    assert seen["include_owned_again"] is False
    assert seen["include_owned_third"] is False
    assert seen["include_old_table"] is True
    assert seen["sql_before_includes"] == 0, seen["sql"]
    assert seen["sql_during_includes"] == 1, seen["sql"]
    assert "pg_depend" in seen["sql"][0], seen["sql"]


def test_c1_env_py_online_disposes_the_engine_once():
    """criterion 1 (T3): env.py disposes its async engine exactly once."""
    seen = _env_probe()
    assert seen["disposed"] == 1, seen["disposed"]


def test_c1_env_py_offline_mode_configures_the_async_url_without_an_engine():
    """criterion 1 (T3): offline mode (`--sql`) configures the context with async_database_url of the configured URL,
    Base.metadata and literal binds, never builds an engine or connection, and still runs the migrations."""
    seen = _env_probe("offline")
    assert seen["url_calls"] >= 1
    assert len(seen["configure"]) == 1, seen["configure"]
    assert seen["configured_url"] == ASYNC_FAKE_DB_URL
    assert seen["configured_url_is_async_url"] is True
    assert seen["target_is_base_metadata"] is True
    assert seen["literal_binds"] is True
    assert seen["has_connection"] is False
    assert seen["async_engines"] == []
    assert seen["sync_engines"] == 0
    assert seen["disposed"] == 0
    assert seen["run_migrations"] == 1


def test_c5_env_py_offline_include_object_skips_partitions():
    """criterion 5 (T3): offline mode still passes an include_object that skips text_annotations partitions."""
    seen = _env_probe("offline")
    assert seen["has_include_object"]
    assert seen["include_partition"] is False
    assert seen["include_old_table"] is True
    assert seen["include_model_table"] is True


@pytest.mark.parametrize("mode", ["online", "offline"])
def test_c1_env_py_never_prints_the_database_url(mode: str):
    """criterion 1 (T4): neither the database URL nor its password appears in env.py's output or logs."""
    _env_probe(mode)
    _, out, err = _run_env_probe(mode)
    output = "\n".join(line for line in out.splitlines() if not line.startswith(PROBE_MARKER)) + "\n" + err
    for secret in (SECRET_PASSWORD, FAKE_DB_URL, ASYNC_FAKE_DB_URL, "db.alembic-check.internal"):
        assert secret not in output, f"{secret!r} leaked into env.py output"


def test_c2_baseline_downgrade_drops_the_model_tables_on_the_migration_connection(
    monkeypatch: pytest.MonkeyPatch, recorder: Recorder
):
    """criterion 2 (T5): downgrade() imports the models, then calls Base.metadata.drop_all(op.get_bind(),
    checkfirst=True) once, and leaves the extensions in place."""
    drops: list[dict[str, Any]] = []

    def fake_drop_all(*args: Any, **kwargs: Any) -> None:
        drops.append(
            {
                "bind": kwargs.get("bind", args[0] if args else None),
                "checkfirst": kwargs.get("checkfirst", True),
                "tables": set(Base.metadata.tables),
            }
        )

    monkeypatch.setattr(Base.metadata, "drop_all", fake_drop_all)
    _patch_bind(monkeypatch, recorder.conn)
    _baseline().module.downgrade()
    assert len(drops) == 1, drops
    assert drops[0]["bind"] is recorder.conn
    assert drops[0]["checkfirst"] is True
    assert MODEL_TABLES <= drops[0]["tables"], sorted(MODEL_TABLES - drops[0]["tables"])
    dropped_extensions = [sql for kind, sql in recorder.log if kind == "sql" and "DROP EXTENSION" in sql.upper()]
    assert not dropped_extensions, dropped_extensions


def test_c3_stamp_head_twice_on_sqlite_leaves_one_head_row(tmp_path: Path):
    """criterion 3 (T5, real SQLAlchemy): stamp_head twice inside one engine.begin() block leaves exactly one
    alembic_version row, equal to the migrations' head, and it is committed with the block."""
    from sqlalchemy import create_engine, text

    head = _script().get_current_head()
    assert head is not None
    engine = create_engine(f"sqlite:///{tmp_path / 'stamp.db'}")
    try:
        with engine.begin() as conn:
            _db().stamp_head(conn)
            _db().stamp_head(conn)
        with engine.connect() as conn:
            rows = [r[0] for r in conn.execute(text("SELECT version_num FROM alembic_version"))]
    finally:
        engine.dispose()
    assert rows == [head], rows


def test_c3_cli_push_does_not_report_success_when_stamp_head_fails(cli: Any):
    """criterion 3 (T5): when stamp_head fails after push, the transaction rolls back (nothing committed, so no
    half-stamped database), the engine is disposed once, and the CLI does not report success."""
    env = cli()
    env.stamp.side_effect = RuntimeError("stamp failed")
    try:
        code = env.run(["push"])
    except RuntimeError:
        code = None
    assert code != 0, "push reported success although stamp_head failed"
    assert len(env.transactions) == 1
    assert env.transactions[0].rolled_back and not env.transactions[0].committed
    env.engine.dispose.assert_called_once()


def test_c5_extension_owned_relations_query_is_limited_to_extension_members_of_the_current_schema():
    """criterion 5 (T6): the pg_depend query keeps only extension membership (deptype 'e') whose referenced object
    is a pg_extension, for relations in the current schema."""
    statements: list[str] = []

    def execute(statement: object, *args: object, **kwargs: object) -> IteratorResult[Any]:
        statements.append(_normalize(statement))
        return IteratorResult(SimpleResultMetaData(["relname"]), iter([]))

    conn = MagicMock(name="Connection")
    conn.dialect = postgresql.dialect()
    conn.execute.side_effect = execute
    conn.exec_driver_sql.side_effect = execute
    _support().extension_owned_relations(conn)
    assert len(statements) == 1, statements
    sql = statements[0]
    assert "pg_depend" in sql, sql
    assert re.search(r"deptype\s*=\s*'e'", sql), sql
    assert "current_schema()" in sql, sql
    assert re.search(r"refclassid\s*=\s*'(pg_catalog\.)?pg_extension'::regclass", sql), sql


@pytest.mark.parametrize("type_", ["column", "unique_constraint", "foreign_key_constraint"])
def test_c5_include_object_keeps_children_of_model_tables_named_like_extension_objects(type_: str):
    """criterion 5 (D1): the extension-owned name check applies only to tables and indexes. A column or constraint
    of a normal table that happens to share an extension-owned relation's name is still compared."""
    from sqlalchemy import ForeignKeyConstraint, UniqueConstraint

    owned = "pgroonga_owned"
    include = _support().make_include_object({owned})
    metadata = MetaData()
    Table("other", metadata, Column("id", Integer, primary_key=True))
    table = Table(
        "documents",
        metadata,
        Column("id", Integer),
        Column(owned, Integer),
        UniqueConstraint(owned, name=owned) if type_ == "unique_constraint" else UniqueConstraint("id", name="uq_id"),
        ForeignKeyConstraint([owned], ["other.id"], name=owned)
        if type_ == "foreign_key_constraint"
        else ForeignKeyConstraint(["id"], ["other.id"], name="fk_id"),
    )
    if type_ == "column":
        obj: Any = table.c[owned]
    elif type_ == "unique_constraint":
        obj = next(c for c in table.constraints if isinstance(c, UniqueConstraint) and c.name == owned)
    else:
        obj = next(c for c in table.foreign_key_constraints if c.name == owned)
    assert obj.table.name == "documents"
    assert include(obj, owned, type_, True, None) is True


def _reflected_annotation_fk(referred: str, name: str, *, resolvable: bool = True) -> Any:
    """A reflected ``text_annotations.sentence_id`` foreign key referring to ``referred``.

    With ``resolvable`` the referred table is in the same MetaData (``referred_table`` resolves); without it only the
    FK element's target string names the referred table, as for a reference that cannot be resolved.
    """
    from sqlalchemy import ForeignKeyConstraint, String

    metadata = MetaData()
    if resolvable:
        Table(referred, metadata, Column("id", String, primary_key=True))
    table = Table(
        "text_annotations",
        metadata,
        Column("id", String, primary_key=True),
        Column("sentence_id", String),
        ForeignKeyConstraint(["sentence_id"], [f"{referred}.id"], name=name, ondelete="CASCADE"),
    )
    return next(c for c in table.foreign_key_constraints if c.name == name)


@pytest.mark.parametrize("remainder", ["0", "3", "9"])
def test_c5_include_object_skips_reflected_foreign_keys_to_text_annotation_partitions(remainder: str):
    """criterion 5 (real Postgres): Postgres clones the self-referencing sentence_id FK once per hash partition, each
    referring to text_annotations_part_N. Those reflected clones have no model and must not show up as drops."""
    include = _support().make_include_object(set())
    name = f"text_annotations_sentence_id_fkey{'' if remainder == '0' else remainder}"
    fk = _reflected_annotation_fk(f"text_annotations_part_{remainder}", name)
    assert fk.referred_table.name == f"text_annotations_part_{remainder}"
    assert include(fk, name, "foreign_key_constraint", True, None) is False


def test_c5_include_object_skips_a_reflected_partition_foreign_key_whose_referred_table_is_unresolved():
    """criterion 5 (edge): the referred partition table is not in the reflected MetaData, so only the FK element's
    target string names it. The filter must not crash on the unresolved reference and still skips the FK."""
    from sqlalchemy.exc import NoReferencedTableError

    include = _support().make_include_object(set())
    name = "text_annotations_sentence_id_fkey4"
    fk = _reflected_annotation_fk("text_annotations_part_4", name, resolvable=False)
    assert fk.elements[0].target_fullname == "text_annotations_part_4.id"
    with pytest.raises(NoReferencedTableError):
        _ = fk.referred_table
    assert include(fk, name, "foreign_key_constraint", True, None) is False


def test_c5_include_object_keeps_the_models_self_referencing_sentence_id_foreign_key():
    """criterion 5 (guard): the model's own FK (text_annotations.sentence_id -> text_annotations.id) is compared,
    both as a model object and as its reflected counterpart."""
    importlib.import_module("lang3s.services.common.base")
    include = _support().make_include_object(set())
    model_table = Base.metadata.tables["text_annotations"]
    model_fk = next(c for c in model_table.foreign_key_constraints if c.name == "fk_text_annotations_sentence_id")
    assert model_fk.referred_table.name == "text_annotations"
    assert include(model_fk, model_fk.name, "foreign_key_constraint", False, None) is True

    reflected = _reflected_annotation_fk("text_annotations", "fk_text_annotations_sentence_id", resolvable=False)
    assert include(reflected, reflected.name, "foreign_key_constraint", True, None) is True
    assert include(reflected, reflected.name, "foreign_key_constraint", True, model_fk) is True


@pytest.mark.parametrize("resolvable", [True, False])
@pytest.mark.parametrize("referred", ["text_annotations_part_x", "text_annotations_partition_1", "documents"])
def test_c5_include_object_keeps_reflected_foreign_keys_to_non_partition_tables(referred: str, resolvable: bool):
    """criterion 5 (edge): only FKs referring to text_annotations_part_<digits> are skipped; FKs to lookalike names
    or ordinary tables are still compared so a removed model FK shows up as a drop."""
    include = _support().make_include_object(set())
    fk = _reflected_annotation_fk(referred, "fk_sentence", resolvable=resolvable)
    assert include(fk, "fk_sentence", "foreign_key_constraint", True, None) is True


def test_c1_async_database_url_rewrites_the_scheme_even_when_the_url_contains_the_asyncpg_scheme():
    """criterion 1 (D3): the scheme is rewritten even when `postgresql+asyncpg:` appears elsewhere in the URL (here
    in the password)."""
    url = "postgresql://u:postgresql+asyncpg:x@h/db"
    assert _common_db().async_database_url(url) == "postgresql+asyncpg://u:postgresql+asyncpg:x@h/db"


def _render_revision_template(tmp_path: Path, imports: str) -> str:
    from alembic import util

    dest = tmp_path / "rendered.py"
    util.template_to_file(
        MIGRATIONS_DIR / "script.py.mako",
        dest,
        "utf-8",
        up_revision="abc123",
        down_revision="0001_baseline",
        branch_labels=None,
        depends_on=None,
        create_date="2026-11-22 00:00:00",
        comma=util.format_as_comma,
        message="add widgets",
        imports=imports,
        upgrades="pass",
        downgrades="pass",
    )
    return dest.read_text(encoding="utf-8")


def test_c5_revision_template_separates_extra_imports_from_the_revision_identifiers(tmp_path: Path):
    """criterion 5 (D4): a generated revision with extra imports (for example pgvector) keeps a blank line between
    the import block and `revision: str`, and is valid Python."""
    source = _render_revision_template(tmp_path, "import pgvector")
    lines = source.splitlines()
    at = next(i for i, line in enumerate(lines) if line.startswith("revision: str"))
    assert "import pgvector" in lines[:at], source
    assert lines[at - 1] == "", source
    compile(source, "rendered.py", "exec")


def test_c5_revision_template_without_extra_imports_is_valid_python(tmp_path: Path):
    """criterion 5 (D4): with no extra imports the template still renders valid Python with a blank line before
    `revision: str`."""
    source = _render_revision_template(tmp_path, "")
    lines = source.splitlines()
    at = next(i for i, line in enumerate(lines) if line.startswith("revision: str"))
    assert lines[at - 1] == "", source
    compile(source, "rendered.py", "exec")
