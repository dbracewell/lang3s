"""Story 179-db-prepare-command: ``python -m lang3s.services.db prepare`` creates or migrates the database.

Interface under test (human-approved design):

- ``main(["prepare"])`` in ``lang3s.services.db`` builds the engine through ``db.create_engine`` and ``db.config``,
  calls ``run_prepare(engine)`` in ``lang3s.services.db.prepare`` and disposes of the engine.
- ``prepare`` uses the module-level names ``MigrationContext``, ``inspect``, ``push``, ``stamp_head``, ``command`` and
  ``time``, which ``FakeDatabase`` replaces there. The repo's real ``ScriptDirectory`` supplies the known revisions.

No database is needed: ``FakeDatabase`` holds the stamped revisions, the tables, the advisory lock and the clock.
"""

import importlib
import json
import logging
import re
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import pytest
import sqlalchemy
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy.exc import DBAPIError, OperationalError, ProgrammingError

SERVICES_DIR = Path(__file__).resolve().parents[1]
MIGRATIONS_DIR = SERVICES_DIR / "migrations"

SECRETS = ("Sup3r-S3cret-Pa55", "db.leak-check.internal", "lang3s_admin")
FAKE_DB_URL = f"postgresql://{SECRETS[2]}:{SECRETS[0]}@{SECRETS[1]}:6543/lang3s_prepare_db"

WRITE_SQL = re.compile(r"\b(CREATE|DROP|ALTER|INSERT|UPDATE|DELETE|TRUNCATE)\b", re.IGNORECASE)
MAX_CONNECTS = 1000


def _db() -> ModuleType:
    return importlib.import_module("lang3s.services.db")


def _prepare() -> ModuleType:
    """Import the module under test inside each test, so each one fails on its own while it doesn't exist."""
    return importlib.import_module("lang3s.services.db.prepare")


def _revisions() -> list[str]:
    """Every revision id of the repo's real migrations, oldest first."""
    script = ScriptDirectory.from_config(Config(str(SERVICES_DIR / "alembic.ini")))
    return [revision.revision for revision in script.walk_revisions()][::-1]


def _leaky(error_class: type[Exception]) -> Exception:
    """An error whose message holds the database URL, as a driver error might."""
    detail = f"connection to {FAKE_DB_URL} failed for {SECRETS[2]}@{SECRETS[1]}"
    if issubclass(error_class, DBAPIError):
        return error_class(f"-- {FAKE_DB_URL}", {"url": FAKE_DB_URL}, Exception(detail))
    return error_class(detail)


class FakeDatabase:
    """A database as ``prepare`` sees it, plus an ordered log of what was done to it.

    ``events`` holds ``(action, detail, lock_held)``. ``errors`` maps an action (``lock``, ``read heads``,
    ``read tables``, ``push``, ``stamp``, ``commit`` or a revision id) to the exception it raises.
    ``on_lock`` runs when the lock is granted, to play the other copy.
    """

    def __init__(
        self, monkeypatch: pytest.MonkeyPatch, heads: tuple[str, ...] = (), tables: tuple[str, ...] = ()
    ) -> None:
        self.heads = heads
        self.tables = tables
        self.events: list[tuple[str, Any, bool]] = []
        self.write_sql: list[str] = []
        self.errors: dict[str, Exception] = {}
        self.on_lock: Callable[[], None] = lambda: None
        self.lock_holder: object = None
        self.lock_isolation: str | None = None
        self.transactions: list[str] = []
        self.upgrade_configs: list[Config] = []
        self.now = 1000.0
        self.slept = 0.0
        self.connects = 0
        self.failing_connects = 0
        self.connect_seconds = 0.0

        self.engine = MagicMock(name="Engine")
        self.engine.execution_options.return_value = self.engine
        self.engine.connect.side_effect = self._connect
        self.engine.begin.side_effect = self._begin

        db, prepare = _db(), _prepare()
        self.real_steps = (prepare.push, prepare.stamp_head)
        monkeypatch.setattr(db, "create_engine", MagicMock(name="create_engine", return_value=self.engine))
        monkeypatch.setattr(db, "config", SimpleNamespace(require_database_url=lambda: FAKE_DB_URL))
        fakes = {
            "MigrationContext": SimpleNamespace(
                configure=lambda *args, **kwargs: SimpleNamespace(get_current_heads=self._read_heads)
            ),
            "inspect": lambda conn: SimpleNamespace(get_table_names=self._read_tables),
            "push": lambda conn: self._do("push", conn),
            "stamp_head": self._stamp,
            "command": SimpleNamespace(upgrade=self._upgrade),
            "time": SimpleNamespace(sleep=self._sleep, monotonic=lambda: self.now),
        }
        for name, fake in fakes.items():
            monkeypatch.setattr(prepare, name, fake)

    def _do(self, action: str, detail: Any = None) -> None:
        self.events.append((action, detail, self.lock_holder is not None))
        if action in self.errors:
            raise self.errors[action]

    def _read_heads(self) -> tuple[str, ...]:
        self._do("read heads")
        return self.heads

    def _read_tables(self, *args: object, **kwargs: object) -> list[str]:
        self._do("read tables")
        return list(self.tables)

    def _stamp(self, conn: object) -> None:
        self._do("stamp", conn)
        self.heads = (_revisions()[-1],)

    def _upgrade(self, config: Config, revision: str, *args: object, **kwargs: object) -> None:
        self.upgrade_configs.append(config)
        self.events.append(("upgrade", revision, self.lock_holder is not None))
        if revision in self.errors:
            raise self.errors[revision]
        self.heads = (revision,)

    def _sleep(self, seconds: float) -> None:
        self.now += seconds
        self.slept += seconds

    def _connect(self) -> MagicMock:
        self.connects += 1
        if self.connects > MAX_CONNECTS:
            pytest.fail(f"still retrying after {MAX_CONNECTS} connection attempts")
        self.now += self.connect_seconds
        if self.connects <= self.failing_connects:
            raise _leaky(OperationalError)
        return self._connection()

    def _connection(self) -> MagicMock:
        conn = MagicMock(name="Connection")

        def execute(statement: object, *args: object, **kwargs: object) -> MagicMock:
            sql = str(statement)
            if re.search(r"\bpg_advisory_lock\b", sql):
                self.lock_holder = conn
                options = [*self.engine.execution_options.mock_calls, *conn.execution_options.mock_calls]
                levels = [call.kwargs["isolation_level"] for call in options if "isolation_level" in call.kwargs]
                self.lock_isolation = levels[-1] if levels else None
                self.on_lock()
                self._do("lock")
            elif re.search(r"\bpg_advisory_unlock", sql):
                self.lock_holder = None
            elif WRITE_SQL.search(sql):
                self.write_sql.append(sql)
            return MagicMock(name="Result")

        def close(*args: object) -> None:
            if self.lock_holder is conn:
                self.lock_holder = None

        conn.execution_options.return_value = conn
        conn.execute.side_effect = conn.scalar.side_effect = conn.exec_driver_sql.side_effect = execute
        conn.close.side_effect = close
        conn.__enter__.return_value = conn
        conn.__exit__.side_effect = close
        return conn

    def _begin(self) -> MagicMock:
        conn = self._connection()

        def finish(exc_type: object, *args: object) -> None:
            if exc_type is None and "commit" in self.errors:
                self.transactions.append("rolled back")
                raise self.errors["commit"]
            self.transactions.append("committed" if exc_type is None else "rolled back")

        transaction = MagicMock(name="Transaction")
        transaction.__enter__.return_value = conn
        transaction.__exit__.side_effect = finish
        return transaction

    @property
    def work(self) -> list[str]:
        """The changes made, in order: ``push``, ``stamp`` or the revision migrated to."""
        return [detail if action == "upgrade" else action for action, detail, _ in self._changes()]

    def _changes(self) -> list[tuple[str, Any, bool]]:
        return [event for event in self.events if event[0] in ("push", "stamp", "upgrade")]

    def run(self) -> int:
        """Run the CLI. In every case it must return a code, dispose of the engine and let go of the lock."""
        try:
            code = _db().main(["prepare"])
        except Exception as error:  # noqa: BLE001 - the failure being asserted
            pytest.fail(f"prepare raised {type(error).__name__} instead of logging an error and exiting 1")
        assert self.engine.dispose.call_count == 1, "the engine must be disposed of once"
        assert self.lock_holder is None, "the lock connection was left open"
        return code

    def assert_nothing_changed(self) -> None:
        assert self.work == []
        assert self.write_sql == []


@pytest.fixture(autouse=True)
def _capture_all_logs(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)


def _error_text(caplog: pytest.LogCaptureFixture) -> str:
    return "\n".join(r.getMessage() for r in caplog.records if r.levelno >= logging.ERROR)


def _assert_no_leak(caplog: pytest.LogCaptureFixture, capsys: pytest.CaptureFixture[str]) -> None:
    """caplog.text includes formatted tracebacks; the raw args matter to handlers that don't format the message."""
    out = capsys.readouterr()
    raw = "\n".join(repr((r.msg, r.args, r.exc_info)) for r in caplog.records)
    for channel, text in {"log": caplog.text + raw, "stdout": out.out, "stderr": out.err}.items():
        leaked = [secret for secret in SECRETS if secret in text]
        assert not leaked, f"{channel} leaks {leaked}"


# Criterion 1: an empty database -------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "tables",
    [(), ("spatial_ref_sys",), ("alembic_version",)],
    ids=["no-tables", "foreign-table", "empty-version-table"],
)
def test_c1_empty_database_is_pushed_and_stamped_in_one_transaction(
    monkeypatch: pytest.MonkeyPatch, tables: tuple[str, ...]
):
    """criterion 1: without any Lang3s table, `prepare` runs push (schema and ontology), then stamps the head on the
    same connection, commits once and exits 0. No migration runs."""
    database = FakeDatabase(monkeypatch, tables=tables)
    assert database.real_steps == (_db().push, _db().stamp_head)
    assert database.run() == 0
    assert database.work == ["push", "stamp"]
    pushed_on, stamped_on = (detail for action, detail, _ in database.events if action in ("push", "stamp"))
    assert pushed_on is stamped_on
    assert database.transactions == ["committed"]


@pytest.mark.parametrize("step", ["push", "stamp", "commit"])
@pytest.mark.parametrize("error_class", [ProgrammingError, RuntimeError])
def test_c1_failure_on_an_empty_database_rolls_back_and_names_only_the_error_class(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    capsys: pytest.CaptureFixture[str],
    step: str,
    error_class: type[Exception],
):
    """criteria 1 and 8: a failing push, stamp or commit rolls back, exits 1 and logs the error class, no secrets."""
    database = FakeDatabase(monkeypatch)
    database.errors[step] = _leaky(error_class)
    assert database.run() == 1
    assert database.transactions == ["rolled back"]
    assert error_class.__name__ in _error_text(caplog)
    _assert_no_leak(caplog, capsys)


# Criterion 2: a database at an older revision -----------------------------------------------------------------------


@pytest.mark.parametrize("start", [0, 5, -2], ids=["baseline", "middle", "one-behind"])
def test_c2_older_database_gets_each_missing_migration_in_order(monkeypatch: pytest.MonkeyPatch, start: int):
    """criterion 2: one upgrade per missing revision, oldest first. Existing rows are safe, since nothing else runs:
    no push, no ontology seed and no other write."""
    revisions = _revisions()
    database = FakeDatabase(monkeypatch, heads=(revisions[start],), tables=("alembic_version", "documents"))
    assert database.run() == 0
    assert database.work == revisions[start:][1:]
    assert database.write_sql == []
    for config in database.upgrade_configs:
        assert Path(ScriptDirectory.from_config(config).dir).resolve() == MIGRATIONS_DIR


# Criterion 3: a database at the head --------------------------------------------------------------------------------


def test_c3_database_at_the_head_is_left_alone(monkeypatch: pytest.MonkeyPatch):
    """criterion 3: at the head nothing runs, not even the ontology seed that would add deleted entries back."""
    database = FakeDatabase(monkeypatch, heads=(_revisions()[-1],), tables=("alembic_version", "ontology"))
    assert database.run() == 0
    database.assert_nothing_changed()


# Criterion 4: Lang3s tables without a revision ----------------------------------------------------------------------


@pytest.mark.parametrize(
    "tables",
    [("documents",), ("spatial_ref_sys", "ontology"), ("alembic_version", "documents")],
    ids=["one-table", "with-foreign-table", "empty-version-table"],
)
def test_c4_unstamped_database_with_lang3s_tables_is_refused(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, tables: tuple[str, ...]
):
    """criterion 4: a Lang3s table without a revision changes nothing, exits 1 and asks for a stamp by hand."""
    database = FakeDatabase(monkeypatch, tables=tables)
    assert database.run() == 1
    database.assert_nothing_changed()
    assert re.search(r"stamp", _error_text(caplog), re.IGNORECASE)


UNSTAMPED_PROBE = """
import json, sys
sys.path.insert(0, sys.argv[1])
import pytest
from test_db_prepare import FakeDatabase

accepted = []
for table in json.loads(sys.argv[2]):
    with pytest.MonkeyPatch.context() as patch:
        if FakeDatabase(patch, tables=(table,)).run() != 1:
            accepted.append(table)
print(json.dumps(accepted))
"""


def test_c4_every_model_table_is_recognized_in_a_fresh_interpreter():
    """criterion 4: a fresh process, where no other test has imported the models, still recognizes the tables of
    every domain. Otherwise `prepare` would take a filled database for an empty one."""
    _prepare()
    _db().import_models()
    tables = sorted(_db().Base.metadata.tables)
    result = subprocess.run(
        [sys.executable, "-c", UNSTAMPED_PROBE, str(Path(__file__).parent), json.dumps(tables)],
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert result.returncode == 0, result.stderr[-3000:]
    assert json.loads(result.stdout.strip().splitlines()[-1]) == []


# Criterion 5: a revision this version does not know -----------------------------------------------------------------


def test_c5_unknown_revision_is_refused_as_a_newer_version(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
):
    """criterion 5: an unknown revision changes nothing, exits 1 and says the database belongs to a newer version."""
    database = FakeDatabase(monkeypatch, heads=("9999_from_the_future",), tables=("alembic_version", "documents"))
    assert database.run() == 1
    database.assert_nothing_changed()
    assert re.search(r"newer\s+version", _error_text(caplog), re.IGNORECASE)


# Criterion 6: two copies at once ------------------------------------------------------------------------------------


@pytest.mark.parametrize("stamped", [False, True], ids=["empty", "older"])
def test_c6_lock_is_taken_before_reading_the_state_and_held_during_the_work(
    monkeypatch: pytest.MonkeyPatch, stamped: bool
):
    """criterion 6: the advisory lock comes first, and every read and change happens while it is held. Its connection
    is in autocommit mode by then, so its reads leave no transaction open that could block the migrations."""
    database = FakeDatabase(monkeypatch, heads=(_revisions()[0],) if stamped else ())
    assert database.run() == 0
    assert database.work
    assert database.events[0][0] == "lock"
    assert database.lock_isolation == "AUTOCOMMIT"
    unlocked = [(action, detail) for action, detail, held in database.events if not held]
    assert unlocked == []


@pytest.mark.parametrize("stamped", [False, True], ids=["empty", "older"])
def test_c6_second_copy_does_nothing_after_waiting_for_the_first(monkeypatch: pytest.MonkeyPatch, stamped: bool):
    """criterion 6: when the other copy finished the work while this one waited for the lock, this one sees the head,
    changes nothing and exits 0."""
    revisions = _revisions()
    database = FakeDatabase(monkeypatch, heads=(revisions[0],) if stamped else ())

    def other_copy_finishes() -> None:
        database.heads = (revisions[-1],)
        database.tables = ("alembic_version", "documents")

    database.on_lock = other_copy_finishes
    assert database.run() == 0
    assert database.events[0][0] == "lock"
    database.assert_nothing_changed()


# Criterion 7: a database that is not reachable yet ------------------------------------------------------------------


def test_c7_retries_until_the_database_is_reachable(monkeypatch: pytest.MonkeyPatch):
    """criterion 7: after some refused connections, with a pause between them, `prepare` does its work."""
    database = FakeDatabase(monkeypatch)
    database.failing_connects = 3
    assert database.run() == 0
    assert database.slept > 0
    assert database.work == ["push", "stamp"]


@pytest.mark.parametrize("connect_seconds", [0, 7], ids=["refused-at-once", "slow-to-fail"])
def test_c7_gives_up_after_about_60_seconds(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    capsys: pytest.CaptureFixture[str],
    connect_seconds: float,
):
    """criterion 7: an unreachable database is retried for about 60 seconds, counting the time the attempts take,
    then `prepare` logs an error without secrets and exits 1."""
    database = FakeDatabase(monkeypatch)
    database.failing_connects = sys.maxsize
    database.connect_seconds = connect_seconds
    started = database.now
    assert database.run() == 1
    assert 45 <= database.now - started <= 75
    assert database.events == []
    assert _error_text(caplog)
    _assert_no_leak(caplog, capsys)


@pytest.mark.parametrize("own_timeout", [None, 30], ids=["default", "set-in-url"])
def test_c7_each_connection_attempt_has_a_short_timeout(monkeypatch: pytest.MonkeyPatch, own_timeout: int | None):
    """criterion 7: a host that never answers can't hold one attempt past the 60 seconds, since `prepare` sets a short
    connect_timeout. One set in DATABASE_URL is kept (connect_args would win over the URL)."""
    FakeDatabase(monkeypatch, heads=(_revisions()[-1],))
    url = FAKE_DB_URL if own_timeout is None else f"{FAKE_DB_URL}?connect_timeout={own_timeout}"
    monkeypatch.setattr(_db(), "config", SimpleNamespace(require_database_url=lambda: url))
    assert _db().main(["prepare"]) == 0
    call = _db().create_engine.call_args
    timeout = call.kwargs.get("connect_args", {}).get("connect_timeout")
    if own_timeout is None:
        assert timeout is not None and 0 < timeout <= 10
    else:
        assert f"connect_timeout={own_timeout}" in str(call.args[0] if call.args else call.kwargs["url"])
        assert timeout in (None, own_timeout)


# Criterion 8: failures never reveal the URL or password -------------------------------------------------------------


@pytest.mark.parametrize("error_class", [OperationalError, OSError, RuntimeError])
def test_c8_failing_migration_stops_and_logs_only_the_revision_and_error_class(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    capsys: pytest.CaptureFixture[str],
    error_class: type[Exception],
):
    """criterion 8: the first failing migration ends the run with exit 1. Its revision and error class are logged, and
    the URL, host, user and password in the error message reach neither the log nor stdout or stderr."""
    revisions = _revisions()
    database = FakeDatabase(monkeypatch, heads=(revisions[0],), tables=("alembic_version", "documents"))
    database.errors[revisions[2]] = _leaky(error_class)
    assert database.run() == 1
    assert database.work == revisions[1:3]
    errors = _error_text(caplog)
    assert revisions[2] in errors
    assert error_class.__name__ in errors
    _assert_no_leak(caplog, capsys)


@pytest.mark.parametrize("step", ["lock", "read heads", "read tables"])
def test_c8_failure_before_any_change_logs_only_the_error_class(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, capsys: pytest.CaptureFixture[str], step: str
):
    """criterion 8: when taking the lock or reading the state fails on an open connection, `prepare` changes nothing,
    exits 1 and logs the error class without secrets."""
    database = FakeDatabase(monkeypatch)
    database.errors[step] = _leaky(OperationalError)
    assert database.run() == 1
    assert step in [action for action, _, _ in database.events]
    database.assert_nothing_changed()
    assert "OperationalError" in _error_text(caplog)
    _assert_no_leak(caplog, capsys)


def test_c8_invalid_database_url_is_reported_without_revealing_it(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, capsys: pytest.CaptureFixture[str]
):
    """criterion 8: a URL that SQLAlchemy's own create_engine rejects exits 1 with a generic error, as for push."""
    database = FakeDatabase(monkeypatch)
    monkeypatch.setattr(_db(), "create_engine", sqlalchemy.create_engine)
    bad_url = FAKE_DB_URL.replace(":6543", ":notaport")
    monkeypatch.setattr(_db(), "config", SimpleNamespace(require_database_url=lambda: bad_url))
    assert _db().main(["prepare"]) == 1
    assert database.connects == 0
    assert re.search(r"invalid", _error_text(caplog), re.IGNORECASE)
    _assert_no_leak(caplog, capsys)
