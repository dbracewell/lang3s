"""Story 015-db-nuke, criteria 1, 2, 3 and 6: ``python -m lang3s.services.db nuke --yes`` wipes the ``public`` schema.

Interface under test (``lang3s.services.db``):

- ``nuke(conn)``: takes a SQLAlchemy sync ``Connection`` that is already inside a transaction and runs, in order,
  ``DROP SCHEMA public CASCADE``, ``CREATE SCHEMA public``, ``GRANT ALL ON SCHEMA public TO CURRENT_USER`` and
  ``GRANT ALL ON SCHEMA public TO PUBLIC`` through ``conn.execute(text(...))``. It never commits or rolls back itself.
- ``main(["nuke", "--yes"])``: builds a sync engine with ``create_engine`` from ``config.require_database_url()``, runs
  ``nuke`` inside one ``engine.begin()`` block, logs an INFO record saying the schema was wiped, disposes the engine and
  returns 0.
- ``main(["nuke"])`` (no ``--yes``): returns 1 (a handled exit, not an argparse ``SystemExit``), logs exactly one ERROR
  that mentions ``--yes`` and never calls ``config.require_database_url``, ``create_engine`` or runs SQL, so it works
  even when no DATABASE_URL is configured.
- A ``SQLAlchemyError`` while connecting (``engine.begin()`` or entering it) or from any statement makes ``main``
  return 1 after the ``engine.begin()`` context saw the exception (so it rolled back). Exactly one ERROR record names
  the exception class and the step (``connect`` for the connection, ``wipe`` for a statement, ``commit`` for the
  commit), never the exception message, so the database URL, user, password and host never reach the logs, stdout
  or stderr.

Patch points, as in ``test_db_push.py``: ``lang3s.services.db.create_engine`` and ``lang3s.services.db.config``. The
connection is a ``MagicMock`` with the real PostgreSQL dialect. No database is needed; the real-connection tests only
touch the loopback interface on port 1, where nothing listens.
"""

import importlib
import logging
import os
import re
import subprocess
import sys
import time
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import pytest
from sqlalchemy.dialects import postgresql
from sqlalchemy.exc import OperationalError, ProgrammingError, SQLAlchemyError

NUKE_SQL = (
    "DROP SCHEMA public CASCADE",
    "CREATE SCHEMA public",
    "GRANT ALL ON SCHEMA public TO CURRENT_USER",
    "GRANT ALL ON SCHEMA public TO PUBLIC",
)

SECRET_USER = "nuke_leak_user"
SECRET_PASSWORD = "Nuk3-S3cret-Pa55"
SECRET_HOST = "db.nuke-leak-check.internal"
FAKE_DB_URL = f"postgresql://{SECRET_USER}:{SECRET_PASSWORD}@{SECRET_HOST}:6543/lang3s_nuke_db"
URL_FRAGMENTS = (FAKE_DB_URL, SECRET_PASSWORD, SECRET_HOST, SECRET_USER)

# A real, refused connection: nothing listens on loopback port 1.
REAL_USER = "nuke_real_user_7f3a"
REAL_PASSWORD = "nuke_real_pass_9c1e"
REAL_URL = f"postgresql+psycopg://{REAL_USER}:{REAL_PASSWORD}@127.0.0.1:1/lang3s_nuke_none"
REAL_FRAGMENTS = (REAL_URL, REAL_USER, REAL_PASSWORD)

ERROR_KINDS = ("ProgrammingError", "OperationalError", "SQLAlchemyError")
STEP_WORDS = ("connect", "wipe", "commit")


def _db() -> ModuleType:
    return importlib.import_module("lang3s.services.db")


def _normalize(sql: object) -> str:
    """Collapse whitespace, drop a trailing semicolon and upper-case, so formatting choices don't matter."""
    return re.sub(r"\s+", " ", str(sql)).strip().rstrip(";").strip().upper()


def _driver_error(kind: str) -> Exception:
    """A SQLAlchemyError whose message embeds the full database URL and its parts, as a driver error might."""
    detail = f"connection to {FAKE_DB_URL} failed for {SECRET_USER}:{SECRET_PASSWORD}@{SECRET_HOST}"
    if kind == "ProgrammingError":
        return ProgrammingError(f"-- {FAKE_DB_URL}", {"url": FAKE_DB_URL}, Exception(detail))
    if kind == "OperationalError":
        return OperationalError(f"-- {FAKE_DB_URL}", {"url": FAKE_DB_URL}, Exception(detail))
    return SQLAlchemyError(detail)


class Recorder:
    """A mocked sync ``Connection`` with the real PostgreSQL dialect that records every statement it runs."""

    def __init__(self, fail_on: int | None = None, error: Exception | None = None) -> None:
        self.statements: list[str] = []
        self.fail_on = fail_on
        self.error = error
        self.conn = MagicMock(name="Connection")
        self.conn.dialect = postgresql.dialect()
        self.conn.execute.side_effect = self._record
        self.conn.exec_driver_sql.side_effect = self._record

    def _record(self, statement: object, *args: object, **kwargs: object) -> MagicMock:
        self.statements.append(_normalize(statement))
        if self.fail_on is not None and len(self.statements) - 1 == self.fail_on:
            assert self.error is not None
            raise self.error
        return MagicMock(name="Result")


class FakeTransaction:
    """Stands in for ``engine.begin()``: yields the connection and records commit or rollback on exit."""

    def __init__(self, conn: MagicMock, enter_error: Exception | None = None, commit_error: Exception | None = None):
        self.conn = conn
        self.enter_error = enter_error
        self.commit_error = commit_error
        self.entered = False
        self.committed = False
        self.rolled_back = False
        self.exit_exc_type: object = None

    def __enter__(self) -> MagicMock:
        if self.enter_error is not None:
            raise self.enter_error
        self.entered = True
        return self.conn

    def __exit__(self, exc_type: object, exc: object, tb: object) -> bool:
        self.exit_exc_type = exc_type
        if exc_type is None:
            if self.commit_error is not None:
                raise self.commit_error
            self.committed = True
        else:
            self.rolled_back = True
        return False


@pytest.fixture
def cli(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    """Patch the CLI's engine factory and config, and hand back a runner plus what it touched."""

    def setup(
        fail_on: int | None = None,
        kind: str = "OperationalError",
        connect_mode: str | None = None,
        fail_commit: bool = False,
    ) -> SimpleNamespace:
        db = _db()
        error = _driver_error(kind)
        rec = Recorder(fail_on=fail_on, error=error)
        transactions: list[FakeTransaction] = []

        def begin() -> FakeTransaction:
            tx = FakeTransaction(
                rec.conn,
                enter_error=error if connect_mode == "enter" else None,
                commit_error=error if fail_commit else None,
            )
            transactions.append(tx)
            return tx

        engine = MagicMock(name="Engine")
        engine.begin.side_effect = error if connect_mode == "begin" else begin
        create_engine = MagicMock(name="create_engine", return_value=engine)
        require_database_url = MagicMock(name="require_database_url", return_value=FAKE_DB_URL)
        monkeypatch.setattr(db, "create_engine", create_engine)
        monkeypatch.setattr(
            db,
            "config",
            SimpleNamespace(require_database_url=require_database_url, analytics_data_dir=tmp_path / "analytics"),
        )

        def run(argv: list[str]) -> int:
            try:
                code = db.main(argv)
            except SystemExit as exit_:  # pragma: no cover - the failure being asserted
                pytest.fail(f"main({argv!r}) raised SystemExit({exit_.code!r}) instead of returning an exit code")
            except Exception as exc:  # noqa: BLE001 - the failure being asserted
                pytest.fail(f"main({argv!r}) raised {type(exc).__name__} instead of logging an error and returning 1")
            return code

        return SimpleNamespace(
            run=run,
            rec=rec,
            error=error,
            engine=engine,
            create_engine=create_engine,
            require_database_url=require_database_url,
            transactions=transactions,
        )

    return setup


def _errors(caplog: pytest.LogCaptureFixture) -> list[logging.LogRecord]:
    return [r for r in caplog.records if r.levelno >= logging.ERROR]


def _assert_no_leak(
    caplog: pytest.LogCaptureFixture, capsys: pytest.CaptureFixture[str], fragments: tuple[str, ...]
) -> None:
    from lang3s.services.common.db import sync_database_url

    fragments = (*fragments, *(sync_database_url(f) for f in fragments if "://" in f))
    out = capsys.readouterr()
    handler_text = "\n".join(logging.Formatter("%(message)s").format(r) for r in caplog.records)  # includes exc_info
    raw_args = "\n".join(repr(r.args) + repr(r.msg) for r in caplog.records)
    channels = {"log": caplog.text + handler_text + raw_args, "stdout": out.out, "stderr": out.err}
    for channel, text in channels.items():
        leaked = sorted({fragment for fragment in fragments if fragment and fragment in text})
        assert not leaked, f"{channel} leaks database URL parts {leaked}"


def _assert_names_only(message: str, step: str, error_class: str) -> None:
    assert error_class in message, f"error does not name {error_class}: {message}"
    assert re.search(rf"\b{step}", message, re.IGNORECASE), f"error does not name the step {step}: {message}"
    others = [w for w in STEP_WORDS if w != step and re.search(rf"\b{w}", message, re.IGNORECASE)]
    assert not others, f"{step} failure also names {others}: {message}"


# --------------------------------------------------------------------------------------------------------------------
# Criterion 1: nuke(conn) runs the four statements in order; `nuke --yes` commits one transaction and exits 0
# --------------------------------------------------------------------------------------------------------------------


def test_c1_nuke_runs_the_four_statements_in_order():
    """criterion 1: nuke(conn) runs exactly DROP SCHEMA, CREATE SCHEMA and the two GRANTs, in that order."""
    rec = Recorder()
    _db().nuke(rec.conn)
    assert rec.statements == [_normalize(s) for s in NUKE_SQL]


def test_c1_nuke_uses_conn_execute_with_text_clauses():
    """criterion 1: each statement goes through ``conn.execute`` as a SQLAlchemy ``text`` clause."""
    from sqlalchemy.sql.elements import TextClause

    rec = Recorder()
    _db().nuke(rec.conn)
    assert rec.conn.execute.call_count == len(NUKE_SQL)
    for call in rec.conn.execute.call_args_list:
        assert isinstance(call.args[0], TextClause), call


def test_c1_nuke_stays_inside_the_callers_transaction():
    """criterion 1: nuke never commits, rolls back or opens its own transaction."""
    rec = Recorder()
    _db().nuke(rec.conn)
    rec.conn.commit.assert_not_called()
    rec.conn.rollback.assert_not_called()
    rec.conn.begin.assert_not_called()
    rec.conn.begin_nested.assert_not_called()


def test_c1_cli_nuke_yes_exits_zero_and_commits_one_transaction(cli: Any):
    """criterion 1: `nuke --yes` runs the four statements in one engine.begin() block that commits, and exits 0."""
    env = cli()
    assert env.run(["nuke", "--yes"]) == 0
    env.create_engine.assert_called_once()
    assert env.engine.begin.call_count == 1
    assert len(env.transactions) == 1
    tx = env.transactions[0]
    assert tx.committed and not tx.rolled_back
    assert env.rec.statements == [_normalize(s) for s in NUKE_SQL]


def test_c1_cli_nuke_yes_uses_the_configured_url_with_the_sync_driver(cli: Any):
    """criterion 1: the engine is built from config.require_database_url(), rewritten for the sync psycopg driver."""
    from lang3s.services.common.db import sync_database_url

    env = cli()
    assert env.run(["nuke", "--yes"]) == 0
    env.require_database_url.assert_called_once()
    call = env.create_engine.call_args
    url = call.args[0] if call.args else call.kwargs["url"]
    assert str(url) == sync_database_url(FAKE_DB_URL)
    assert str(url).startswith("postgresql+psycopg://")


def test_c1_cli_nuke_yes_logs_that_the_schema_was_wiped_and_no_error(cli: Any, caplog: pytest.LogCaptureFixture):
    """criterion 1: a successful run logs an INFO record saying the schema was wiped, and no error."""
    env = cli()
    with caplog.at_level(logging.DEBUG):
        assert env.run(["nuke", "--yes"]) == 0
    assert _errors(caplog) == []
    infos = [r.getMessage() for r in caplog.records if r.levelno == logging.INFO]
    assert any(re.search(r"\bwiped\b", m, re.IGNORECASE) and re.search(r"schema", m, re.IGNORECASE) for m in infos), (
        infos
    )


def test_c1_cli_nuke_yes_disposes_the_engine_once(cli: Any):
    """criterion 1: the engine is disposed exactly once after a successful run."""
    env = cli()
    assert env.run(["nuke", "--yes"]) == 0
    assert env.engine.dispose.call_count == 1


def test_c1_cli_nuke_logs_success_only_after_the_commit(cli: Any, caplog: pytest.LogCaptureFixture):
    """criterion 1: the "wiped" message is logged only once the transaction committed, not when the commit fails."""
    env = cli(fail_commit=True)
    with caplog.at_level(logging.DEBUG):
        code = env.run(["nuke", "--yes"])
    assert code != 0
    assert not [r for r in caplog.records if re.search(r"\bwiped\b", r.getMessage(), re.IGNORECASE)], caplog.text


# --------------------------------------------------------------------------------------------------------------------
# Criterion 2: without --yes, nothing happens and one error says to pass --yes
# --------------------------------------------------------------------------------------------------------------------


def test_c2_nuke_without_yes_exits_non_zero(cli: Any):
    """criterion 2: `nuke` without `--yes` returns a non-zero exit code (handled, not an argparse SystemExit)."""
    env = cli()
    assert env.run(["nuke"]) == 1


def test_c2_nuke_without_yes_creates_no_engine_and_runs_no_sql(cli: Any):
    """criterion 2: `nuke` without `--yes` never reads the database URL, builds an engine, opens a transaction or
    runs a statement."""
    env = cli()
    env.run(["nuke"])
    env.require_database_url.assert_not_called()
    env.create_engine.assert_not_called()
    env.engine.begin.assert_not_called()
    assert env.transactions == []
    assert env.rec.statements == []


def test_c2_nuke_without_yes_logs_one_error_telling_the_user_to_pass_yes(cli: Any, caplog: pytest.LogCaptureFixture):
    """criterion 2: exactly one ERROR record, and it tells the user to pass `--yes`."""
    env = cli()
    with caplog.at_level(logging.DEBUG):
        env.run(["nuke"])
    errors = _errors(caplog)
    assert len(errors) == 1, [r.getMessage() for r in errors]
    assert "--yes" in errors[0].getMessage(), errors[0].getMessage()


def test_c2_nuke_without_yes_does_not_log_success(cli: Any, caplog: pytest.LogCaptureFixture):
    """criterion 2: without `--yes` nothing claims the schema was wiped."""
    env = cli()
    with caplog.at_level(logging.DEBUG):
        env.run(["nuke"])
    assert not [r for r in caplog.records if re.search(r"\bwiped\b", r.getMessage(), re.IGNORECASE)], caplog.text


def test_c2_python_dash_m_nuke_without_yes_exits_non_zero(tmp_path: Path):
    """criterion 2: `python -m lang3s.services.db nuke` without `--yes` exits non-zero and says to pass `--yes`, even
    with no DATABASE_URL configured (the refusal comes before any config is read)."""
    env = {k: v for k, v in os.environ.items() if k not in ("DATABASE_URL", "LANG3S_ENV_FILE", "ANALYTICS_DATA_DIR")}
    # Story 073: analytics files live under ROOT_DIR/analytics, so ROOT_DIR keeps the CLI inside tmp_path.
    env["ROOT_DIR"] = str(tmp_path)
    result = subprocess.run(
        [sys.executable, "-m", "lang3s.services.db", "nuke"],
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
        env=env,
        cwd=tmp_path,
    )
    assert result.returncode != 0, result.stdout + result.stderr
    assert "--yes" in result.stdout + result.stderr
    assert "Traceback" not in result.stderr, result.stderr


# --------------------------------------------------------------------------------------------------------------------
# Criterion 3: a SQLAlchemyError while connecting or from any statement rolls back and logs one safe error
# --------------------------------------------------------------------------------------------------------------------

CONNECT_MODES = ("begin", "enter")
STATEMENT_INDEXES = tuple(range(len(NUKE_SQL)))


@pytest.mark.parametrize("connect_mode", CONNECT_MODES)
@pytest.mark.parametrize("kind", ERROR_KINDS)
def test_c3_connect_failure_exits_non_zero_and_runs_no_sql(cli: Any, kind: str, connect_mode: str):
    """criterion 3: a SQLAlchemyError while opening the connection exits non-zero and runs no statement."""
    env = cli(kind=kind, connect_mode=connect_mode)
    assert env.run(["nuke", "--yes"]) == 1
    assert env.engine.begin.call_count == 1
    assert env.rec.statements == []
    assert not any(tx.committed for tx in env.transactions)


@pytest.mark.parametrize("connect_mode", CONNECT_MODES)
@pytest.mark.parametrize("kind", ERROR_KINDS)
def test_c3_connect_failure_logs_one_error_naming_the_class_and_connect(
    cli: Any, caplog: pytest.LogCaptureFixture, kind: str, connect_mode: str
):
    """criterion 3: exactly one ERROR record names the exception class and the step `connect`, and no other step."""
    env = cli(kind=kind, connect_mode=connect_mode)
    with caplog.at_level(logging.DEBUG):
        env.run(["nuke", "--yes"])
    errors = _errors(caplog)
    assert len(errors) == 1, [r.getMessage() for r in errors]
    _assert_names_only(errors[0].getMessage(), "connect", kind)


@pytest.mark.parametrize("connect_mode", CONNECT_MODES)
@pytest.mark.parametrize("kind", ERROR_KINDS)
def test_c3_connect_failure_never_reveals_the_url_user_password_or_host(
    cli: Any, caplog: pytest.LogCaptureFixture, capsys: pytest.CaptureFixture[str], kind: str, connect_mode: str
):
    """criterion 3: the error embeds the URL, yet logs (messages, args, tracebacks), stdout and stderr never do."""
    env = cli(kind=kind, connect_mode=connect_mode)
    assert FAKE_DB_URL in str(env.error)  # sanity: the error itself does carry the URL
    with caplog.at_level(logging.DEBUG):
        assert env.run(["nuke", "--yes"]) == 1
    _assert_no_leak(caplog, capsys, URL_FRAGMENTS)


@pytest.mark.parametrize("connect_mode", CONNECT_MODES)
def test_c3_connect_failure_disposes_the_engine_once(cli: Any, connect_mode: str):
    """criterion 3: after a connect failure the engine is disposed exactly once."""
    env = cli(connect_mode=connect_mode)
    assert env.run(["nuke", "--yes"]) == 1
    assert env.engine.dispose.call_count == 1


@pytest.mark.parametrize("kind", ERROR_KINDS)
@pytest.mark.parametrize("index", STATEMENT_INDEXES)
def test_c3_statement_failure_exits_non_zero_rolls_back_and_stops(cli: Any, index: int, kind: str):
    """criterion 3: a SQLAlchemyError from any of the four statements exits non-zero, the one transaction sees the
    exception (so it rolls back, never commits) and no later statement runs."""
    env = cli(fail_on=index, kind=kind)
    assert env.run(["nuke", "--yes"]) == 1
    assert env.engine.begin.call_count == 1
    assert len(env.transactions) == 1
    tx = env.transactions[0]
    assert tx.rolled_back and not tx.committed, "transaction was not rolled back"
    assert isinstance(tx.exit_exc_type, type) and issubclass(tx.exit_exc_type, SQLAlchemyError)
    assert env.rec.statements == [_normalize(s) for s in NUKE_SQL[: index + 1]]


@pytest.mark.parametrize("kind", ERROR_KINDS)
@pytest.mark.parametrize("index", STATEMENT_INDEXES)
def test_c3_statement_failure_logs_one_error_naming_the_class_and_the_wipe_step(
    cli: Any, caplog: pytest.LogCaptureFixture, index: int, kind: str
):
    """criterion 3: exactly one ERROR record names the exception class and the wipe step, not connect or commit."""
    env = cli(fail_on=index, kind=kind)
    with caplog.at_level(logging.DEBUG):
        env.run(["nuke", "--yes"])
    errors = _errors(caplog)
    assert len(errors) == 1, [r.getMessage() for r in errors]
    _assert_names_only(errors[0].getMessage(), "wipe", kind)


@pytest.mark.parametrize("kind", ERROR_KINDS)
@pytest.mark.parametrize("index", STATEMENT_INDEXES)
def test_c3_statement_failure_never_reveals_the_url_user_password_or_host(
    cli: Any, caplog: pytest.LogCaptureFixture, capsys: pytest.CaptureFixture[str], index: int, kind: str
):
    """criterion 3: same leak assertions as the connect failure, for a URL-bearing error from a statement."""
    env = cli(fail_on=index, kind=kind)
    assert FAKE_DB_URL in str(env.error)  # sanity: the error itself does carry the URL
    with caplog.at_level(logging.DEBUG):
        assert env.run(["nuke", "--yes"]) == 1
    _assert_no_leak(caplog, capsys, URL_FRAGMENTS)


@pytest.mark.parametrize("index", STATEMENT_INDEXES)
def test_c3_statement_failure_disposes_the_engine_once_and_logs_no_success(
    cli: Any, caplog: pytest.LogCaptureFixture, index: int
):
    """criterion 3: after a statement failure the engine is disposed once and nothing claims the schema was wiped."""
    env = cli(fail_on=index)
    with caplog.at_level(logging.DEBUG):
        assert env.run(["nuke", "--yes"]) == 1
    assert env.engine.dispose.call_count == 1
    assert not [r for r in caplog.records if re.search(r"\bwiped\b", r.getMessage(), re.IGNORECASE)], caplog.text


@pytest.mark.parametrize("kind", ERROR_KINDS)
def test_c3_commit_failure_exits_non_zero_with_one_safe_error(
    cli: Any, caplog: pytest.LogCaptureFixture, capsys: pytest.CaptureFixture[str], kind: str
):
    """criterion 3 (edge): a SQLAlchemyError from the commit exits non-zero with one error naming the class and the
    step `commit` (and no other step), and no URL part leaks."""
    env = cli(kind=kind, fail_commit=True)
    with caplog.at_level(logging.DEBUG):
        assert env.run(["nuke", "--yes"]) == 1
    errors = _errors(caplog)
    assert len(errors) == 1, [r.getMessage() for r in errors]
    _assert_names_only(errors[0].getMessage(), "commit", kind)
    assert env.engine.dispose.call_count == 1
    _assert_no_leak(caplog, capsys, URL_FRAGMENTS)


def test_c3_real_refused_connection_is_reported_without_the_url(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
):
    """criterion 3: with SQLAlchemy's own create_engine and a refused loopback connection, `nuke --yes` exits
    non-zero quickly, logs one error naming `connect` and OperationalError, and leaks no part of the URL."""
    db = _db()
    monkeypatch.setattr(
        db, "config", SimpleNamespace(require_database_url=lambda: REAL_URL, analytics_data_dir=tmp_path / "analytics")
    )
    started = time.monotonic()
    with caplog.at_level(logging.DEBUG):
        try:
            code = db.main(["nuke", "--yes"])
        except SystemExit as exit_:
            pytest.fail(f"main raised SystemExit({exit_.code!r}) instead of returning an exit code")
        except Exception as exc:  # noqa: BLE001 - the failure being asserted
            pytest.fail(f"main raised {type(exc).__name__} instead of logging an error and returning 1")
    assert time.monotonic() - started < 10
    assert code == 1
    errors = _errors(caplog)
    assert len(errors) == 1, [r.getMessage() for r in errors]
    _assert_names_only(errors[0].getMessage(), "connect", "OperationalError")
    _assert_no_leak(caplog, capsys, REAL_FRAGMENTS)


def test_c3_python_dash_m_nuke_yes_with_a_refused_connection_leaks_nothing(tmp_path: Path):
    """criterion 3: `python -m lang3s.services.db nuke --yes` against a refused loopback connection exits non-zero
    with no traceback, and neither stdout nor stderr contains the URL, user or password."""
    # Story 073: analytics files live under ROOT_DIR/analytics, so ROOT_DIR keeps nuke inside tmp_path.
    env = {**os.environ, "DATABASE_URL": REAL_URL, "ROOT_DIR": str(tmp_path)}
    env.pop("ANALYTICS_DATA_DIR", None)
    env.pop("LANG3S_ENV_FILE", None)
    result = subprocess.run(
        [sys.executable, "-m", "lang3s.services.db", "nuke", "--yes"],
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
        env=env,
        cwd=tmp_path,
    )
    output = result.stdout + result.stderr
    assert result.returncode != 0, output
    assert "Traceback" not in result.stderr, result.stderr
    leaked = [f for f in REAL_FRAGMENTS if f in output]
    assert not leaked, f"output leaks {leaked}"
    assert "OperationalError" in output, output


# --------------------------------------------------------------------------------------------------------------------
# Criterion 6: push and seed-ontology still parse and run as before (their own tests cover the rest)
# --------------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("command", ("push", "seed-ontology"))
def test_c6_push_and_seed_ontology_reject_yes(command: str):
    """criterion 6: `--yes` belongs to `nuke` only; `push` and `seed-ontology` keep their old arguments."""
    with pytest.raises(SystemExit) as exit_:
        _db().main([command, "--yes"])
    assert exit_.value.code != 0
