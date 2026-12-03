"""Story 071-db-reset-env-and-analytics, criteria 2, 3, 4 and 5: ``nuke --yes`` also deletes the analytics data.

Interface under test (``lang3s.services.db``):

- ``main(["nuke", "--yes"])``: after the ``engine.begin()`` block that runs ``nuke(conn)`` has committed, deletes the
  directory at ``config.analytics_data_dir`` (a ``Path``) with everything in it using ``shutil.rmtree``, logs an INFO
  record saying the analytics data was deleted, and returns 0. A missing directory is not an error: it still
  returns 0.
- When the schema wipe fails (a ``SQLAlchemyError`` while connecting, from a statement, or at commit), ``main``
  returns 1 and never touches the analytics directory.
- When deleting the analytics directory raises an ``OSError``, ``main`` returns 1 and logs exactly one ERROR naming the
  exception class, never the full path or the error message, in the logs, stdout or stderr.
- ``main(["nuke"])`` (no ``--yes``) returns 1 and deletes no analytics files.

Patch points, as in ``test_db_nuke.py``: ``lang3s.services.db.create_engine`` and ``lang3s.services.db.config`` (with
``analytics_data_dir`` pointing at a temporary directory), and ``shutil.rmtree`` (the module attribute the CLI calls
through ``lang3s.services.db.shutil.rmtree``). The connection is a ``MagicMock`` with the real PostgreSQL dialect, so no
database is needed and the real ``<root_dir>/analytics`` directory is never touched.
"""

import importlib
import logging
import re
import shutil
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import pytest
from sqlalchemy.dialects import postgresql
from sqlalchemy.exc import OperationalError

FAKE_DB_URL = "postgresql://nuke_user:nuke_pass@db.nuke-analytics.internal:6543/lang3s_nuke_db"

ANALYTICS_FILES = (
    "CURRENT",
    "gen-0001/annotations/job-1/a.parquet",
    "gen-0002/annotations/job-4/d.parquet",
    "_staging/job_id=2/b.parquet",
    "annotations/job_id=3/c.parquet",
)

ANALYTICS_WORD = re.compile(r"analytic", re.IGNORECASE)
DELETED_WORD = re.compile(r"\b(deleted|removed)\b", re.IGNORECASE)


def _db() -> ModuleType:
    return importlib.import_module("lang3s.services.db")


def _make_analytics_dir(root: Path) -> Path:
    for relative in ANALYTICS_FILES:
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"data for {relative}\n" if relative != "CURRENT" else "gen-0002\n", encoding="utf-8")
    return root


def _snapshot(root: Path) -> dict[str, str]:
    """Every file under ``root`` and its content, keyed by its POSIX path relative to ``root``."""
    return {p.relative_to(root).as_posix(): p.read_text(encoding="utf-8") for p in root.rglob("*") if p.is_file()}


def _db_error() -> OperationalError:
    return OperationalError(f"-- {FAKE_DB_URL}", {"url": FAKE_DB_URL}, Exception(f"could not reach {FAKE_DB_URL}"))


class FakeTransaction:
    """Stands in for ``engine.begin()``: yields the connection and records commit or rollback on exit."""

    def __init__(self, conn: MagicMock, events: list[str], commit_error: Exception | None = None) -> None:
        self.conn = conn
        self.events = events
        self.commit_error = commit_error
        self.committed = False
        self.rolled_back = False

    def __enter__(self) -> MagicMock:
        return self.conn

    def __exit__(self, exc_type: object, exc: object, tb: object) -> bool:
        if exc_type is None:
            if self.commit_error is not None:
                raise self.commit_error
            self.committed = True
            self.events.append("commit")
        else:
            self.rolled_back = True
            self.events.append("rollback")
        return False


@pytest.fixture
def analytics_dir(tmp_path: Path) -> Path:
    return tmp_path / "analytics"


@pytest.fixture
def cli(monkeypatch: pytest.MonkeyPatch, analytics_dir: Path):
    """Patch the CLI's engine factory, config and ``shutil.rmtree``, and hand back a runner plus what it touched.

    ``rmtree`` wraps the real ``shutil.rmtree`` (or raises ``rmtree_error``) and records each call in ``events``,
    after the SQL statements and the commit, so tests can check the order.
    """

    def setup(
        fail_statement: int | None = None,
        connect_error: bool = False,
        fail_commit: bool = False,
        rmtree_error: OSError | None = None,
    ) -> SimpleNamespace:
        db = _db()
        events: list[str] = []
        error = _db_error()

        conn = MagicMock(name="Connection")
        conn.dialect = postgresql.dialect()
        statement_count = 0

        def execute(statement: object, *args: object, **kwargs: object) -> MagicMock:
            nonlocal statement_count
            events.append(f"sql:{statement}")
            statement_count += 1
            if fail_statement is not None and statement_count - 1 == fail_statement:
                raise error
            return MagicMock(name="Result")

        conn.execute.side_effect = execute
        conn.exec_driver_sql.side_effect = execute
        transactions: list[FakeTransaction] = []

        def begin() -> FakeTransaction:
            tx = FakeTransaction(conn, events, commit_error=error if fail_commit else None)
            transactions.append(tx)
            return tx

        engine = MagicMock(name="Engine")
        engine.begin.side_effect = error if connect_error else begin
        monkeypatch.setattr(db, "create_engine", MagicMock(name="create_engine", return_value=engine))
        monkeypatch.setattr(
            db,
            "config",
            SimpleNamespace(require_database_url=lambda: FAKE_DB_URL, analytics_data_dir=analytics_dir),
        )

        real_rmtree = shutil.rmtree
        rmtree_calls: list[tuple[object, ...]] = []

        def rmtree(path: object, *args: Any, **kwargs: Any) -> None:
            rmtree_calls.append((path, *args))
            events.append(f"rmtree:{path}")
            if rmtree_error is not None:
                raise rmtree_error
            real_rmtree(path, *args, **kwargs)  # type: ignore[arg-type]

        monkeypatch.setattr(shutil, "rmtree", rmtree)

        def run(argv: list[str]) -> int:
            try:
                code = db.main(argv)
            except SystemExit as exit_:  # pragma: no cover - the failure being asserted
                pytest.fail(f"main({argv!r}) raised SystemExit({exit_.code!r}) instead of returning an exit code")
            except Exception as exc:  # noqa: BLE001 - the failure being asserted
                pytest.fail(f"main({argv!r}) raised {type(exc).__name__} instead of logging an error and returning 1")
            return code

        return SimpleNamespace(
            run=run, events=events, engine=engine, transactions=transactions, rmtree_calls=rmtree_calls
        )

    return setup


def _errors(caplog: pytest.LogCaptureFixture) -> list[logging.LogRecord]:
    return [r for r in caplog.records if r.levelno >= logging.ERROR]


def _analytics_infos(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [
        r.getMessage()
        for r in caplog.records
        if r.levelno == logging.INFO and ANALYTICS_WORD.search(r.getMessage()) and DELETED_WORD.search(r.getMessage())
    ]


# --------------------------------------------------------------------------------------------------------------------
# Criterion 2: after the wipe commits, `nuke --yes` deletes the analytics directory and exits 0
# --------------------------------------------------------------------------------------------------------------------


def test_c2_nuke_yes_deletes_the_whole_analytics_directory(cli: Any, analytics_dir: Path):
    """criterion 2: `nuke --yes` removes `analytics_data_dir` with CURRENT, every gen-*, _staging and the old root
    annotations/ layout, and exits 0."""
    _make_analytics_dir(analytics_dir)
    env = cli()
    assert env.run(["nuke", "--yes"]) == 0
    assert not analytics_dir.exists(), sorted(_snapshot(analytics_dir))


def test_c2_nuke_yes_leaves_siblings_of_the_analytics_directory(cli: Any, analytics_dir: Path, tmp_path: Path):
    """criterion 2 (scope): only `analytics_data_dir` is deleted, not its parent or a sibling directory."""
    _make_analytics_dir(analytics_dir)
    sibling = tmp_path / "models" / "keep.bin"
    sibling.parent.mkdir(parents=True)
    sibling.write_text("keep\n", encoding="utf-8")
    env = cli()
    assert env.run(["nuke", "--yes"]) == 0
    assert not analytics_dir.exists()
    assert sibling.read_text(encoding="utf-8") == "keep\n"
    assert tmp_path.is_dir()


def test_c2_nuke_yes_logs_that_the_analytics_data_was_deleted(
    cli: Any, analytics_dir: Path, caplog: pytest.LogCaptureFixture
):
    """criterion 2: a successful run logs an INFO record saying the analytics data was deleted, and no error."""
    _make_analytics_dir(analytics_dir)
    env = cli()
    with caplog.at_level(logging.DEBUG):
        assert env.run(["nuke", "--yes"]) == 0
    assert _errors(caplog) == []
    assert _analytics_infos(caplog), [r.getMessage() for r in caplog.records]


def test_c2_nuke_yes_deletes_only_after_the_wipe_commits(cli: Any, analytics_dir: Path):
    """criterion 2: the schema statements run and the transaction commits before the analytics directory is deleted."""
    _make_analytics_dir(analytics_dir)
    env = cli()
    assert env.run(["nuke", "--yes"]) == 0
    rmtree_events = [i for i, e in enumerate(env.events) if e.startswith("rmtree:")]
    assert len(rmtree_events) == 1, env.events
    assert "commit" in env.events, env.events
    assert env.events.index("commit") < rmtree_events[0], env.events
    assert all(i < env.events.index("commit") for i, e in enumerate(env.events) if e.startswith("sql:")), env.events
    assert Path(str(env.rmtree_calls[0][0])) == analytics_dir


def test_c2_nuke_yes_with_no_analytics_directory_exits_zero(
    cli: Any, analytics_dir: Path, caplog: pytest.LogCaptureFixture
):
    """criterion 2: when `analytics_data_dir` does not exist, `nuke --yes` still exits 0 and logs no error."""
    assert not analytics_dir.exists()
    env = cli()
    with caplog.at_level(logging.DEBUG):
        assert env.run(["nuke", "--yes"]) == 0
    assert _errors(caplog) == []
    assert not analytics_dir.exists()
    assert env.transactions and env.transactions[0].committed


# --------------------------------------------------------------------------------------------------------------------
# Criterion 3: a failed wipe leaves the analytics directory alone; an OSError on delete exits non-zero
# --------------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "failure",
    (
        pytest.param({"connect_error": True}, id="connect"),
        pytest.param({"fail_statement": 0}, id="wipe-first-statement"),
        pytest.param({"fail_statement": 3}, id="wipe-last-statement"),
        pytest.param({"fail_commit": True}, id="commit"),
    ),
)
def test_c3_failed_wipe_leaves_the_analytics_directory_untouched(
    cli: Any, analytics_dir: Path, caplog: pytest.LogCaptureFixture, failure: dict[str, Any]
):
    """criterion 3: when connecting, a wipe statement or the commit fails, `nuke --yes` exits 1, never calls rmtree,
    and every analytics file is still there unchanged."""
    _make_analytics_dir(analytics_dir)
    before = _snapshot(analytics_dir)
    env = cli(**failure)
    with caplog.at_level(logging.DEBUG):
        assert env.run(["nuke", "--yes"]) == 1
    assert env.rmtree_calls == []
    assert _snapshot(analytics_dir) == before
    assert _analytics_infos(caplog) == []


def _permission_error(path: Path) -> PermissionError:
    return PermissionError(13, f"Permission denied: {path / 'gen-0001' / 'annotations'}", str(path))


def test_c3_os_error_on_delete_exits_non_zero(cli: Any, analytics_dir: Path):
    """criterion 3: when deleting the analytics directory raises an OSError, `nuke --yes` exits 1."""
    _make_analytics_dir(analytics_dir)
    env = cli(rmtree_error=_permission_error(analytics_dir))
    assert env.run(["nuke", "--yes"]) == 1
    assert len(env.rmtree_calls) == 1


@pytest.mark.parametrize(
    "error_factory",
    (
        pytest.param(_permission_error, id="PermissionError"),
        pytest.param(lambda p: OSError(39, f"Directory not empty: {p}", str(p)), id="OSError"),
    ),
)
def test_c3_os_error_on_delete_logs_one_error_naming_the_class(
    cli: Any, analytics_dir: Path, caplog: pytest.LogCaptureFixture, error_factory: Any
):
    """criterion 3: an OSError on delete logs exactly one ERROR, and it names the exception class."""
    _make_analytics_dir(analytics_dir)
    error = error_factory(analytics_dir)
    env = cli(rmtree_error=error)
    with caplog.at_level(logging.DEBUG):
        assert env.run(["nuke", "--yes"]) == 1
    errors = _errors(caplog)
    assert len(errors) == 1, [r.getMessage() for r in errors]
    assert type(error).__name__ in errors[0].getMessage(), errors[0].getMessage()
    assert _analytics_infos(caplog) == []


def test_c3_os_error_on_delete_never_shows_the_full_path(
    cli: Any, analytics_dir: Path, caplog: pytest.LogCaptureFixture, capsys: pytest.CaptureFixture[str]
):
    """criterion 3: neither the full analytics path nor the error message reach the log records (including exc_info
    and raw args), stdout or stderr."""
    _make_analytics_dir(analytics_dir)
    error = _permission_error(analytics_dir)
    env = cli(rmtree_error=error)
    with caplog.at_level(logging.DEBUG):
        assert env.run(["nuke", "--yes"]) == 1
    out = capsys.readouterr()
    formatter = logging.Formatter("%(message)s")
    log_text = "\n".join(formatter.format(r) + repr(r.args) + repr(r.msg) for r in caplog.records) + caplog.text
    fragments = (str(analytics_dir), str(analytics_dir.resolve()), str(error), error.strerror or "")
    for channel, text in {"log": log_text, "stdout": out.out, "stderr": out.err}.items():
        leaked = sorted({f for f in fragments if f and f in text})
        assert not leaked, f"{channel} leaks {leaked}"


# --------------------------------------------------------------------------------------------------------------------
# Criterion 4: without --yes, no analytics files are deleted
# --------------------------------------------------------------------------------------------------------------------


def test_c4_nuke_without_yes_deletes_no_analytics_files(cli: Any, analytics_dir: Path):
    """criterion 4: `nuke` without `--yes` exits 1, never calls rmtree and leaves every analytics file in place."""
    _make_analytics_dir(analytics_dir)
    before = _snapshot(analytics_dir)
    env = cli()
    assert env.run(["nuke"]) == 1
    assert env.rmtree_calls == []
    assert env.engine.begin.call_count == 0
    assert _snapshot(analytics_dir) == before


# --------------------------------------------------------------------------------------------------------------------
# Review fixes: a vanished file mid-delete is a failure; a missing directory is reported honestly; help mentions it
# --------------------------------------------------------------------------------------------------------------------

ANALYTICS_DATA_DELETED = re.compile(r"analytics data deleted", re.IGNORECASE)
NO_ANALYTICS_DATA = re.compile(r"no analytics data", re.IGNORECASE)


def _file_vanished_error(path: Path) -> FileNotFoundError:
    vanished = path / "gen-0001" / "annotations" / "job-1" / "a.parquet"
    return FileNotFoundError(2, f"No such file or directory: {vanished}", str(vanished))


def test_c3_file_not_found_while_the_directory_exists_exits_non_zero(
    cli: Any, analytics_dir: Path, caplog: pytest.LogCaptureFixture
):
    """criteria 2/3: a FileNotFoundError from rmtree while `analytics_data_dir` still exists (a file vanished
    mid-walk) is a failed delete: `nuke --yes` exits 1, logs exactly one ERROR naming FileNotFoundError, and never
    claims the analytics data was deleted."""
    _make_analytics_dir(analytics_dir)
    env = cli(rmtree_error=_file_vanished_error(analytics_dir))
    with caplog.at_level(logging.DEBUG):
        assert env.run(["nuke", "--yes"]) == 1
    assert analytics_dir.is_dir()
    errors = _errors(caplog)
    assert len(errors) == 1, [r.getMessage() for r in errors]
    assert "FileNotFoundError" in errors[0].getMessage(), errors[0].getMessage()
    assert _analytics_infos(caplog) == []
    assert not [r.getMessage() for r in caplog.records if ANALYTICS_DATA_DELETED.search(r.getMessage())]


def test_c3_file_not_found_while_the_directory_exists_never_shows_the_path(
    cli: Any, analytics_dir: Path, caplog: pytest.LogCaptureFixture, capsys: pytest.CaptureFixture[str]
):
    """criterion 3: the FileNotFoundError's path and message reach neither the logs, stdout nor stderr."""
    _make_analytics_dir(analytics_dir)
    error = _file_vanished_error(analytics_dir)
    env = cli(rmtree_error=error)
    with caplog.at_level(logging.DEBUG):
        assert env.run(["nuke", "--yes"]) == 1
    out = capsys.readouterr()
    formatter = logging.Formatter("%(message)s")
    log_text = "\n".join(formatter.format(r) + repr(r.args) + repr(r.msg) for r in caplog.records) + caplog.text
    fragments = (str(analytics_dir), str(analytics_dir.resolve()), str(error), error.filename or "")
    for channel, text in {"log": log_text, "stdout": out.out, "stderr": out.err}.items():
        leaked = sorted({f for f in fragments if f and f in text})
        assert not leaked, f"{channel} leaks {leaked}"


def test_c2_missing_directory_logs_that_there_was_no_analytics_data(
    cli: Any, analytics_dir: Path, caplog: pytest.LogCaptureFixture
):
    """criterion 2: when `analytics_data_dir` does not exist, `nuke --yes` exits 0, logs no error, logs an INFO
    record saying there was no analytics data to delete, and does not claim the analytics data was deleted."""
    assert not analytics_dir.exists()
    env = cli()
    with caplog.at_level(logging.DEBUG):
        assert env.run(["nuke", "--yes"]) == 0
    assert _errors(caplog) == []
    infos = [r.getMessage() for r in caplog.records if r.levelno == logging.INFO]
    assert [m for m in infos if NO_ANALYTICS_DATA.search(m)], infos
    assert not [m for m in infos if ANALYTICS_DATA_DELETED.search(m)], infos
    assert _analytics_infos(caplog) == [], infos


def test_c2_existing_directory_still_logs_analytics_data_deleted(
    cli: Any, analytics_dir: Path, caplog: pytest.LogCaptureFixture
):
    """criterion 2: deleting an existing directory logs "Analytics data deleted" and not the no-data message."""
    _make_analytics_dir(analytics_dir)
    env = cli()
    with caplog.at_level(logging.DEBUG):
        assert env.run(["nuke", "--yes"]) == 0
    infos = [r.getMessage() for r in caplog.records if r.levelno == logging.INFO]
    assert [m for m in infos if ANALYTICS_DATA_DELETED.search(m)], infos
    assert not [m for m in infos if NO_ANALYTICS_DATA.search(m)], infos


def _nuke_help(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> str:
    monkeypatch.setenv("COLUMNS", "500")
    with pytest.raises(SystemExit) as exit_:
        _db().main(["--help"])
    assert exit_.value.code == 0
    out = capsys.readouterr().out
    match = re.search(r"^\s+nuke\s+(.+?)(?=^\s{4}\S|\n\s*\n|\Z)", out, re.MULTILINE | re.DOTALL)
    assert match, out
    return " ".join(match.group(1).split())


def test_c4_nuke_help_mentions_the_analytics_data(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]):
    """criterion 4 (wording): the `nuke` help shown by `--help` says it also deletes the analytics data."""
    help_text = _nuke_help(monkeypatch, capsys)
    assert ANALYTICS_WORD.search(help_text), help_text


def test_c4_missing_yes_error_mentions_the_analytics_data(
    cli: Any, analytics_dir: Path, caplog: pytest.LogCaptureFixture
):
    """criterion 4 (wording): the error logged without `--yes` says the analytics data would be deleted too, and
    still tells the user to pass `--yes`."""
    _make_analytics_dir(analytics_dir)
    env = cli()
    with caplog.at_level(logging.DEBUG):
        assert env.run(["nuke"]) == 1
    errors = _errors(caplog)
    assert len(errors) == 1, [r.getMessage() for r in errors]
    message = errors[0].getMessage()
    assert ANALYTICS_WORD.search(message), message
    assert "--yes" in message, message
