"""Story 055-analytics-query-runner: one DuckDB runner for every analytics query.

Interface under test (agreed design):

- ``lang3s.services.domain.analytics.runner.DuckDBRunner()`` has ``async def run(fn)``. ``fn(con)`` gets an Ibis DuckDB
  backend and returns a value, and ``run`` returns that value (AC1). ``run`` keeps all the story 053 behaviour:
  process-wide concurrency slots sized ``config.analytics_max_concurrent_queries`` (read at call time and shared by
  every runner instance and by ``AnalyticsRepository``), ``fn`` runs in a worker thread, a cancelled caller returns
  promptly but its slot is held until the thread ends, the connection is opened with the configured ``threads`` and
  ``memory_limit``, ``duckdb.OutOfMemoryException`` becomes ``ServiceUnavailableException`` (logged as a WARNING
  with ``exc_info``), other exceptions propagate unchanged, and the connection is always disconnected.
- ``ibis.duckdb.connect`` appears only in ``analytics/runner.py`` (AC2, checked by scanning the package source).
- ``AnalyticsRepository.counts`` composes the runner and has no slot, thread or connection code (AC5). Story 081
  removed ``annotation_counts``, so these checks run through ``counts`` with a one-node ontology.

Runner activity is observed by wrapping ``ibis.duckdb.connect`` (looked up at call time). Concurrency is proven with
``threading.Event`` gates and barriers inside ``fn``, not with sleeps; every wait has a timeout so nothing can hang.

No models, GPU, network or database are used.
"""

import asyncio
import gc
import logging
import threading
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import duckdb
import ibis
import pyarrow as pa
import pyarrow.parquet as pq
import pytest
from ibis.backends.duckdb import Backend as DuckDBBackend

import lang3s.services.domain.analytics as analytics_package
from lang3s.core.config import config
from lang3s.services.common.exceptions import ServiceUnavailableException
from lang3s.services.domain.analytics.repository import AnalyticsRepository
from lang3s.services.domain.analytics.runner import DuckDBRunner
from lang3s.services.domain.analytics.schemas import CountsQuery
from lang3s.services.domain.analytics.snapshots import ANNOTATION_SCHEMA

ANALYTICS_LOGGER_PREFIX = "lang3s.services.domain.analytics"
SYNC_TIMEOUT = 5.0  # safety net only: a broken limit fails clearly instead of hanging
CHANCES = 3  # times the event loop gets to run (0.1 s each) before asserting something has NOT happened


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


# --------------------------------------------------------------------------------------------------------------------
# Fixture helpers
# --------------------------------------------------------------------------------------------------------------------
@pytest.fixture
def limits(monkeypatch: pytest.MonkeyPatch) -> Callable[..., None]:
    """Set analytics limits on the shared config object; the runner must read them at call time."""

    def _set(*, threads: int | None = None, memory_limit: str | None = None, max_concurrent: int | None = None) -> None:
        if threads is not None:
            monkeypatch.setattr(config, "analytics_duckdb_threads", threads)
        if memory_limit is not None:
            monkeypatch.setattr(config, "analytics_duckdb_memory_limit", memory_limit)
        if max_concurrent is not None:
            monkeypatch.setattr(config, "analytics_max_concurrent_queries", max_concurrent)

    return _set


def _read_settings(con: Any) -> tuple[str, str]:
    row = con.con.execute("select current_setting('threads'), current_setting('memory_limit')").fetchone()
    assert row is not None
    return str(row[0]), str(row[1])


def _duckdb_normalized(threads: int, memory_limit: str) -> tuple[str, str]:
    """What DuckDB itself reports for these settings (it normalizes ``300MB`` to ``286.1 MiB``)."""
    con = duckdb.connect(config={"threads": threads, "memory_limit": memory_limit})
    try:
        row = con.execute("select current_setting('threads'), current_setting('memory_limit')").fetchone()
        assert row is not None
        return str(row[0]), str(row[1])
    finally:
        con.close()


class ConnectionSpy:
    """Wraps ``ibis.duckdb.connect``: counts connections, open connections and the peak number open at once."""

    def __init__(self, real_connect: Callable[..., Any]) -> None:
        self._real_connect = real_connect
        self._lock = threading.Lock()
        self.connects = 0
        self.disconnects = 0
        self.active = 0
        self.max_active = 0
        self.kwargs: list[dict[str, Any]] = []
        self.settings: list[tuple[str, str]] = []

    def connect(self, *args: Any, **kwargs: Any) -> Any:
        backend = self._real_connect(*args, **kwargs)
        with self._lock:
            self.connects += 1
            self.active += 1
            self.max_active = max(self.max_active, self.active)
            self.kwargs.append(dict(kwargs))
        real_disconnect = backend.disconnect
        closed = False

        def disconnect(*d_args: Any, **d_kwargs: Any) -> Any:
            nonlocal closed
            if not closed:
                closed = True
                settings = _read_settings(backend)
                with self._lock:
                    self.settings.append(settings)
                    self.disconnects += 1
                    self.active -= 1
            return real_disconnect(*d_args, **d_kwargs)

        backend.disconnect = disconnect
        return backend


@pytest.fixture
def spy(monkeypatch: pytest.MonkeyPatch) -> ConnectionSpy:
    connection_spy = ConnectionSpy(ibis.duckdb.connect)
    monkeypatch.setattr(ibis.duckdb, "connect", connection_spy.connect)
    return connection_spy


class Blocker:
    """An ``fn`` that signals ``entered`` and then blocks its worker thread until ``release`` (or a timeout)."""

    def __init__(self, result: Any = "done", error: BaseException | None = None) -> None:
        self.entered = threading.Event()
        self.release = threading.Event()
        self.finished = threading.Event()
        self.result = result
        self.error = error

    def __call__(self, con: Any) -> Any:
        self.entered.set()
        try:
            if not self.release.wait(SYNC_TIMEOUT):
                raise RuntimeError("the test never released this query")
            if self.error is not None:
                raise self.error
            return self.result
        finally:
            self.finished.set()


@pytest.fixture
def blockers() -> Iterator[Callable[..., Blocker]]:
    created: list[Blocker] = []

    def _make(**kwargs: Any) -> Blocker:
        blocker = Blocker(**kwargs)
        created.append(blocker)
        return blocker

    yield _make
    for blocker in created:  # teardown safety net: never leave a worker thread blocked
        blocker.release.set()


async def _wait_entered(event: threading.Event, what: str) -> None:
    """Poll (without blocking the event loop) until a worker thread has set ``event``; fail clearly on timeout."""
    deadline = asyncio.get_running_loop().time() + SYNC_TIMEOUT
    while not event.is_set():
        if asyncio.get_running_loop().time() > deadline:
            pytest.fail(f"{what} never started")
        await asyncio.sleep(0.01)


async def _give_loop_a_chance() -> None:
    for _ in range(CHANCES):
        await asyncio.sleep(0.1)


async def _cancel_while_blocked(task: asyncio.Task[Any]) -> None:
    """Cancel a run whose worker thread is blocked; the cancel must return promptly, not wait for the thread."""
    task.cancel()
    done, _ = await asyncio.wait({task}, timeout=SYNC_TIMEOUT / 2)
    assert task in done, "cancelling the caller waited for the worker thread instead of returning promptly"
    with pytest.raises(asyncio.CancelledError):
        await task


def _select_one(con: Any) -> list[tuple[Any, ...]]:
    return con.raw_sql("select 1 as x").fetchall()


# --------------------------------------------------------------------------------------------------------------------
# AC1: run(fn) passes an Ibis DuckDB backend to fn and returns fn's value
# --------------------------------------------------------------------------------------------------------------------
@pytest.mark.anyio
async def test_ac1_run_returns_the_value_of_fn():
    assert await DuckDBRunner().run(_select_one) == [(1,)]


@pytest.mark.anyio
async def test_ac1_run_returns_arbitrary_python_values_unchanged():
    sentinel = object()
    assert await DuckDBRunner().run(lambda con: sentinel) is sentinel
    assert await DuckDBRunner().run(lambda con: None) is None


@pytest.mark.anyio
async def test_ac1_fn_receives_an_ibis_duckdb_backend(spy: ConnectionSpy):
    seen: list[Any] = []

    def fn(con: Any) -> None:
        seen.append(con)

    await DuckDBRunner().run(fn)

    assert len(seen) == 1
    assert isinstance(seen[0], DuckDBBackend)
    assert spy.connects == 1, "the runner must open its connection through ibis.duckdb.connect"


@pytest.mark.anyio
async def test_ac1_fn_can_query_parquet_through_the_backend(tmp_path: Path):
    path = tmp_path / "part.parquet"
    columns: dict[str, list[Any]] = {name: ["x", "y"] for name in ANNOTATION_SCHEMA.names}
    pq.write_table(pa.Table.from_pydict(columns, schema=ANNOTATION_SCHEMA), path)

    def fn(con: Any) -> int:
        return con.read_parquet(str(path)).to_pyarrow().num_rows

    assert await DuckDBRunner().run(fn) == 2


@pytest.mark.anyio
async def test_ac1_fn_runs_in_a_worker_thread_not_on_the_event_loop():
    loop_thread = threading.get_ident()
    fn_threads: list[int] = []

    def fn(con: Any) -> None:
        fn_threads.append(threading.get_ident())

    await DuckDBRunner().run(fn)

    assert fn_threads and fn_threads[0] != loop_thread


# --------------------------------------------------------------------------------------------------------------------
# AC1: connection settings (threads and memory_limit) are read from config at call time
# --------------------------------------------------------------------------------------------------------------------
@pytest.mark.anyio
async def test_ac1_connection_uses_configured_threads_and_memory_limit(spy: ConnectionSpy, limits: Callable[..., None]):
    limits(threads=3, memory_limit="300MB")

    inside = await DuckDBRunner().run(_read_settings)

    assert inside == _duckdb_normalized(3, "300MB")
    assert spy.settings == [_duckdb_normalized(3, "300MB")]


@pytest.mark.anyio
async def test_ac1_connection_uses_default_limits(spy: ConnectionSpy):
    inside = await DuckDBRunner().run(_read_settings)

    assert inside == _duckdb_normalized(config.analytics_duckdb_threads, config.analytics_duckdb_memory_limit)


@pytest.mark.anyio
async def test_ac1_limits_are_read_at_call_time_by_the_same_runner(spy: ConnectionSpy, limits: Callable[..., None]):
    runner = DuckDBRunner()

    limits(threads=1, memory_limit="64MB")
    first = await runner.run(_read_settings)
    limits(threads=4, memory_limit="128MiB")
    second = await runner.run(_read_settings)

    assert first == _duckdb_normalized(1, "64MB")
    assert second == _duckdb_normalized(4, "128MiB")


@pytest.mark.anyio
async def test_ac1_each_run_opens_a_fresh_connection(spy: ConnectionSpy):
    runner = DuckDBRunner()
    backends: list[Any] = []

    await runner.run(backends.append)
    await runner.run(backends.append)

    assert spy.connects == 2
    assert backends[0] is not backends[1]


# --------------------------------------------------------------------------------------------------------------------
# AC1: the connection is always disconnected
# --------------------------------------------------------------------------------------------------------------------
@pytest.mark.anyio
async def test_ac1_connection_is_disconnected_after_success(spy: ConnectionSpy):
    await DuckDBRunner().run(_select_one)

    assert spy.connects == 1
    assert spy.disconnects == 1
    assert spy.active == 0


@pytest.mark.anyio
async def test_ac1_connection_is_disconnected_after_an_error(spy: ConnectionSpy):
    def fn(con: Any) -> None:
        raise ValueError("boom")

    with pytest.raises(ValueError):
        await DuckDBRunner().run(fn)

    assert spy.connects == 1
    assert spy.disconnects == 1
    assert spy.active == 0


@pytest.mark.anyio
async def test_ac1_connection_is_disconnected_after_out_of_memory(spy: ConnectionSpy):
    def fn(con: Any) -> None:
        raise duckdb.OutOfMemoryException("Out of Memory Error: failed to allocate")

    with pytest.raises(ServiceUnavailableException):
        await DuckDBRunner().run(fn)

    assert spy.connects == 1
    assert spy.disconnects == 1
    assert spy.active == 0


@pytest.mark.anyio
async def test_ac1_connection_is_disconnected_after_the_caller_is_cancelled(
    spy: ConnectionSpy, blockers: Callable[..., Blocker]
):
    blocker = blockers()
    task = asyncio.create_task(DuckDBRunner().run(blocker))
    await _wait_entered(blocker.entered, "the cancelled run")
    await _cancel_while_blocked(task)

    assert spy.active == 1, "the connection must stay open while the worker thread still runs"
    blocker.release.set()
    assert await asyncio.to_thread(blocker.finished.wait, SYNC_TIMEOUT)
    deadline = asyncio.get_running_loop().time() + SYNC_TIMEOUT
    while spy.active and asyncio.get_running_loop().time() < deadline:
        await asyncio.sleep(0.01)

    assert spy.connects == 1
    assert spy.disconnects == 1
    assert spy.active == 0


# --------------------------------------------------------------------------------------------------------------------
# AC1: out of memory -> ServiceUnavailableException (logged as a WARNING); other errors propagate unchanged
# --------------------------------------------------------------------------------------------------------------------
@pytest.mark.anyio
async def test_ac1_out_of_memory_becomes_service_unavailable_without_duckdb_text():
    def fn(con: Any) -> None:
        raise duckdb.OutOfMemoryException("Out of Memory Error: could not allocate block of 2 MiB")

    with pytest.raises(ServiceUnavailableException) as exc_info:
        await DuckDBRunner().run(fn)

    exc = exc_info.value
    assert exc.code == 503
    assert "Out of Memory" not in str(exc)
    assert exc.__cause__ is None
    assert exc.__suppress_context__ is True


@pytest.mark.anyio
async def test_ac1_real_duckdb_out_of_memory_becomes_service_unavailable(tmp_path: Path, limits: Callable[..., None]):
    # A real DuckDB OOM (2 MB limit, 200k distinct strings), not just a hand-raised exception.
    rows = 200_000
    values = [f"value-{i:012d}-abcdefghijklmnopqrstuvwxyz" for i in range(rows)]
    path = tmp_path / "large.parquet"
    pq.write_table(pa.table({"value": values}), path)
    limits(threads=1, memory_limit="2MB")

    def fn(con: Any) -> Any:
        t = con.read_parquet(str(path))
        return t.group_by("value").aggregate(count=t.count()).order_by(ibis.desc("count")).limit(10).to_pyarrow()

    with pytest.raises(ServiceUnavailableException):
        await DuckDBRunner().run(fn)


@pytest.mark.anyio
async def test_ac1_out_of_memory_is_logged_as_warning_with_exc_info(caplog: pytest.LogCaptureFixture):
    def fn(con: Any) -> None:
        raise duckdb.OutOfMemoryException("Out of Memory Error")

    with caplog.at_level(logging.WARNING):
        with pytest.raises(ServiceUnavailableException):
            await DuckDBRunner().run(fn)

    warnings = [
        r for r in caplog.records if r.name.startswith(ANALYTICS_LOGGER_PREFIX) and r.levelno == logging.WARNING
    ]
    assert warnings, f"expected a WARNING from a logger under {ANALYTICS_LOGGER_PREFIX}"
    assert any(r.exc_info and isinstance(r.exc_info[1], duckdb.OutOfMemoryException) for r in warnings), (
        "the warning must carry the DuckDB OutOfMemoryException as exc_info"
    )


@pytest.mark.anyio
async def test_ac1_other_exceptions_propagate_unchanged():
    error = ValueError("not a memory problem")

    def fn(con: Any) -> None:
        raise error

    with pytest.raises(ValueError) as exc_info:
        await DuckDBRunner().run(fn)

    assert exc_info.value is error


@pytest.mark.anyio
async def test_ac1_other_duckdb_errors_are_not_turned_into_service_unavailable():
    def fn(con: Any) -> Any:
        return con.raw_sql("select * from no_such_table").fetchall()

    with pytest.raises(Exception) as exc_info:  # noqa: B017 - the specific DuckDB error type is not under test
        await DuckDBRunner().run(fn)

    assert not isinstance(exc_info.value, ServiceUnavailableException)


# --------------------------------------------------------------------------------------------------------------------
# AC1: process-wide concurrency slots
# --------------------------------------------------------------------------------------------------------------------
@pytest.mark.anyio
async def test_ac1_limit_one_second_run_waits_for_the_first(
    spy: ConnectionSpy, limits: Callable[..., None], blockers: Callable[..., Blocker]
):
    limits(max_concurrent=1)
    runner = DuckDBRunner()
    first_fn, second_fn = blockers(result=1), blockers(result=2)

    first = asyncio.create_task(runner.run(first_fn))
    await _wait_entered(first_fn.entered, "the first run")
    second = asyncio.create_task(runner.run(second_fn))
    try:
        await _give_loop_a_chance()
        assert not second_fn.entered.is_set(), "the second run started while the first held the only slot"
        assert spy.connects == 1, "the second run connected while the first held the only slot"

        first_fn.release.set()
        await _wait_entered(second_fn.entered, "the second run")
        second_fn.release.set()
        results = await asyncio.wait_for(asyncio.gather(first, second), timeout=SYNC_TIMEOUT * 2)
    finally:
        first.cancel()
        second.cancel()

    assert results == [1, 2]
    assert spy.max_active == 1
    assert spy.active == 0


@pytest.mark.anyio
async def test_ac1_limit_is_shared_across_runner_instances(
    limits: Callable[..., None], blockers: Callable[..., Blocker]
):
    limits(max_concurrent=1)
    first_fn, second_fn = blockers(), blockers()

    first = asyncio.create_task(DuckDBRunner().run(first_fn))
    await _wait_entered(first_fn.entered, "the first run")
    second = asyncio.create_task(DuckDBRunner().run(second_fn))
    try:
        await _give_loop_a_chance()
        assert not second_fn.entered.is_set(), "a second runner instance ignored the process-wide slot limit"

        first_fn.release.set()
        await _wait_entered(second_fn.entered, "the second run")
        second_fn.release.set()
        await asyncio.wait_for(asyncio.gather(first, second), timeout=SYNC_TIMEOUT * 2)
    finally:
        first.cancel()
        second.cancel()


@pytest.mark.anyio
async def test_ac1_positive_control_limit_two_lets_two_runs_overlap(spy: ConnectionSpy, limits: Callable[..., None]):
    # Both fns must be inside their connections at once to get past a 2-party barrier.
    limits(max_concurrent=2)
    barrier = threading.Barrier(2, timeout=SYNC_TIMEOUT)

    def fn(con: Any) -> str:
        barrier.wait()
        return "ok"

    results = await asyncio.wait_for(
        asyncio.gather(DuckDBRunner().run(fn), DuckDBRunner().run(fn)), timeout=SYNC_TIMEOUT * 2
    )

    assert results == ["ok", "ok"]
    assert spy.max_active == 2


@pytest.mark.anyio
async def test_ac1_extra_runs_wait_for_a_slot_and_all_complete(spy: ConnectionSpy, limits: Callable[..., None]):
    limits(max_concurrent=2)
    lock = threading.Lock()
    running = 0
    peak = 0

    def fn(con: Any) -> int:
        nonlocal running, peak
        with lock:
            running += 1
            peak = max(peak, running)
        try:
            (row,) = con.raw_sql("select 7 as x").fetchall()
            return int(row[0])
        finally:
            with lock:
                running -= 1

    runner = DuckDBRunner()
    results = await asyncio.wait_for(asyncio.gather(*(runner.run(fn) for _ in range(6))), timeout=SYNC_TIMEOUT * 2)

    assert results == [7] * 6
    assert peak <= 2
    assert spy.max_active <= 2
    assert spy.connects == 6
    assert spy.active == 0


@pytest.mark.anyio
async def test_ac1_limit_is_read_from_config_when_it_changes(limits: Callable[..., None]):
    runner = DuckDBRunner()

    limits(max_concurrent=1)
    await runner.run(_select_one)

    limits(max_concurrent=3)
    barrier = threading.Barrier(3, timeout=SYNC_TIMEOUT)

    def fn(con: Any) -> str:
        barrier.wait()  # BrokenBarrierError unless three runs are in flight at once
        return "ok"

    results = await asyncio.wait_for(asyncio.gather(*(runner.run(fn) for _ in range(3))), timeout=SYNC_TIMEOUT * 2)
    assert results == ["ok"] * 3


@pytest.mark.anyio
async def test_ac1_slot_is_released_after_out_of_memory(limits: Callable[..., None]):
    limits(max_concurrent=1)

    def oom(con: Any) -> None:
        raise duckdb.OutOfMemoryException("Out of Memory Error")

    with pytest.raises(ServiceUnavailableException):
        await DuckDBRunner().run(oom)

    assert await asyncio.wait_for(DuckDBRunner().run(_select_one), timeout=SYNC_TIMEOUT) == [(1,)]


@pytest.mark.anyio
async def test_ac1_slot_is_released_after_other_error(limits: Callable[..., None]):
    limits(max_concurrent=1)

    def boom(con: Any) -> None:
        raise RuntimeError("boom")

    with pytest.raises(RuntimeError):
        await DuckDBRunner().run(boom)

    assert await asyncio.wait_for(DuckDBRunner().run(_select_one), timeout=SYNC_TIMEOUT) == [(1,)]


# --------------------------------------------------------------------------------------------------------------------
# AC1: a cancelled caller returns promptly, but its slot is held until its worker thread ends
# --------------------------------------------------------------------------------------------------------------------
@pytest.mark.anyio
async def test_ac1_cancelled_run_holds_its_slot_until_its_thread_finishes(
    spy: ConnectionSpy, limits: Callable[..., None], blockers: Callable[..., Blocker]
):
    limits(max_concurrent=1)
    runner = DuckDBRunner()
    first_fn, second_fn = blockers(), blockers(result="second")

    first = asyncio.create_task(runner.run(first_fn))
    await _wait_entered(first_fn.entered, "the first run")
    await _cancel_while_blocked(first)

    second = asyncio.create_task(runner.run(second_fn))
    try:
        await _give_loop_a_chance()
        assert not second_fn.entered.is_set(), "the second run started while the cancelled run's thread still ran"
        assert spy.connects == 1

        first_fn.release.set()
        await _wait_entered(second_fn.entered, "the second run")
        second_fn.release.set()
        result = await asyncio.wait_for(second, timeout=SYNC_TIMEOUT * 2)
    finally:
        second.cancel()

    assert result == "second"
    assert spy.max_active == 1
    assert spy.active == 0
    assert spy.disconnects == 2


@pytest.mark.anyio
async def test_ac1_cancelled_run_that_fails_releases_its_slot_without_unretrieved_errors(
    limits: Callable[..., None], blockers: Callable[..., Blocker]
):
    limits(max_concurrent=1)
    first_fn = blockers(error=duckdb.OutOfMemoryException("Out of Memory Error"))

    loop = asyncio.get_running_loop()
    previous_handler = loop.get_exception_handler()
    loop_errors: list[dict[str, Any]] = []
    loop.set_exception_handler(lambda _loop, context: loop_errors.append(context))
    try:
        first = asyncio.create_task(DuckDBRunner().run(first_fn))
        await _wait_entered(first_fn.entered, "the first run")
        await _cancel_while_blocked(first)

        first_fn.release.set()
        result = await asyncio.wait_for(DuckDBRunner().run(_select_one), timeout=SYNC_TIMEOUT * 2)
        assert result == [(1,)]

        # The detached run's exception must be retrieved: no "Task exception was never retrieved" report.
        del first
        await _give_loop_a_chance()
        gc.collect()
        await asyncio.sleep(0)
    finally:
        loop.set_exception_handler(previous_handler)

    assert not loop_errors, f"unexpected event loop errors: {[c.get('message') for c in loop_errors]}"


@pytest.mark.anyio
async def test_ac1_run_cancelled_while_waiting_for_a_slot_never_connects_and_frees_its_place(
    spy: ConnectionSpy, limits: Callable[..., None], blockers: Callable[..., Blocker]
):
    # B is queued behind A for the only slot and cancelled before it gets one: B must return promptly, never
    # connect, and must not leak or hold the slot, so a later run C still starts and completes.
    limits(max_concurrent=1)
    runner = DuckDBRunner()
    a_fn, b_fn, c_fn = blockers(result="a"), blockers(result="b"), blockers(result="c")

    a = asyncio.create_task(runner.run(a_fn))
    await _wait_entered(a_fn.entered, "run A")
    b = asyncio.create_task(runner.run(b_fn))
    c: asyncio.Task[Any] | None = None
    try:
        await _give_loop_a_chance()
        assert not b_fn.entered.is_set(), "run B started while run A held the only slot"
        connects_before_cancel = spy.connects
        assert connects_before_cancel == 1

        b.cancel()
        done, _ = await asyncio.wait({b}, timeout=SYNC_TIMEOUT / 2)
        assert b in done, "cancelling a run that was waiting for a slot did not return promptly"
        with pytest.raises(asyncio.CancelledError):
            await b

        a_fn.release.set()
        assert await asyncio.wait_for(a, timeout=SYNC_TIMEOUT * 2) == "a"

        c = asyncio.create_task(runner.run(c_fn))
        await _wait_entered(c_fn.entered, "run C")
        c_fn.release.set()
        assert await asyncio.wait_for(c, timeout=SYNC_TIMEOUT * 2) == "c"
    finally:
        a.cancel()
        b.cancel()
        if c is not None:
            c.cancel()

    assert not b_fn.entered.is_set(), "the cancelled run B must never run its fn"
    assert spy.connects == 2, "the cancelled run B must never open a connection"
    assert spy.max_active == 1
    assert spy.active == 0
    assert spy.disconnects == 2


# --------------------------------------------------------------------------------------------------------------------
# AC2: ibis.duckdb.connect is called only in runner.py
# --------------------------------------------------------------------------------------------------------------------
def _analytics_sources() -> dict[str, str]:
    package_dir = Path(analytics_package.__file__).parent
    files = sorted(p for p in package_dir.rglob("*.py") if "__pycache__" not in p.parts)
    assert files, f"no Python files found under {package_dir}"
    return {str(p.relative_to(package_dir)): p.read_text(encoding="utf-8") for p in files}


def test_ac2_ibis_duckdb_connect_appears_only_in_runner():
    sources = _analytics_sources()

    assert "runner.py" in sources, "analytics/runner.py must exist"
    assert "ibis.duckdb.connect" in sources["runner.py"], "runner.py must open the DuckDB connection"
    offenders = [name for name, text in sources.items() if name != "runner.py" and "ibis.duckdb.connect" in text]
    assert offenders == [], f"ibis.duckdb.connect must be called only in runner.py, also found in {offenders}"


def test_ac2_no_other_analytics_module_opens_a_duckdb_connection():
    # Guards against side doors such as ``duckdb.connect(...)`` or ``from ibis import duckdb``.
    sources = _analytics_sources()

    offenders = [
        name
        for name, text in sources.items()
        if name != "runner.py" and ("duckdb.connect(" in text or "from ibis import duckdb" in text)
    ]
    assert offenders == [], f"only runner.py may open DuckDB connections, also found in {offenders}"


def test_ac2_no_other_analytics_module_calls_ibis_connect():
    # ``ibis.connect("duckdb://...")`` is another side door to a DuckDB connection that bypasses the runner.
    sources = _analytics_sources()

    offenders = [name for name, text in sources.items() if name != "runner.py" and "ibis.connect(" in text]
    assert offenders == [], f"ibis.connect must not be called outside runner.py, found in {offenders}"


# --------------------------------------------------------------------------------------------------------------------
# AC5: AnalyticsRepository.counts composes the runner and has no slot, thread or connection code
# --------------------------------------------------------------------------------------------------------------------
# Every fixture column holds "x", so the one annotation has mapping "x", mapped to the root node.
_ONTOLOGY = [(1, "ALL", "ALL", "x")]
_COUNTS_QUERY = CountsQuery(category="node", unit="mention")  # pyright: ignore[reportCallIssue]


def test_ac5_repository_has_no_slot_thread_or_connection_code():
    repository_source = _analytics_sources()["repository.py"]

    for forbidden in (
        "to_thread",
        "Semaphore",
        "shield",
        "ibis.duckdb.connect",
        ".disconnect(",
        "OutOfMemoryException",
    ):
        assert forbidden not in repository_source, f"repository.py must leave {forbidden!r} to the runner"


def test_ac5_repository_uses_the_runner_sources_and_queries_modules():
    repository_source = _analytics_sources()["repository.py"]

    for name in ("DuckDBRunner", "sources", "queries"):
        assert name in repository_source, f"repository.py must compose {name}"


@pytest.mark.anyio
async def test_ac5_counts_runs_through_the_duckdb_runner(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    columns: dict[str, list[Any]] = {name: ["x"] for name in ANNOTATION_SCHEMA.names}
    path = tmp_path / "annotations" / "job-1" / "part.parquet"
    path.parent.mkdir(parents=True)
    pq.write_table(pa.Table.from_pydict(columns, schema=ANNOTATION_SCHEMA), path)

    calls: list[Any] = []
    real_run = DuckDBRunner.run

    async def spying_run(self: DuckDBRunner, fn: Any) -> Any:
        calls.append(fn)
        return await real_run(self, fn)

    monkeypatch.setattr(DuckDBRunner, "run", spying_run)

    response = await AnalyticsRepository(tmp_path).counts(_COUNTS_QUERY, _ONTOLOGY)

    assert calls, "counts must run its query through DuckDBRunner.run"
    assert [(item.item, item.count) for item in response.items] == [("ALL", 1)]


@pytest.mark.anyio
async def test_ac5_repository_and_runner_share_the_same_slots(
    tmp_path: Path, spy: ConnectionSpy, limits: Callable[..., None], blockers: Callable[..., Blocker]
):
    # A runner holding the only slot makes a repository query wait: they share one process-wide limit.
    columns: dict[str, list[Any]] = {name: ["x"] for name in ANNOTATION_SCHEMA.names}
    path = tmp_path / "annotations" / "job-1" / "part.parquet"
    path.parent.mkdir(parents=True)
    pq.write_table(pa.Table.from_pydict(columns, schema=ANNOTATION_SCHEMA), path)
    limits(max_concurrent=1)
    blocker = blockers()

    held = asyncio.create_task(DuckDBRunner().run(blocker))
    await _wait_entered(blocker.entered, "the slot-holding run")
    query = asyncio.create_task(AnalyticsRepository(tmp_path).counts(_COUNTS_QUERY, _ONTOLOGY))
    try:
        await _give_loop_a_chance()
        assert spy.connects == 1, "the repository query connected while a runner held the only slot"
        assert not query.done()

        blocker.release.set()
        response = await asyncio.wait_for(query, timeout=SYNC_TIMEOUT * 2)
        await asyncio.wait_for(held, timeout=SYNC_TIMEOUT)
    finally:
        held.cancel()
        query.cancel()

    assert [(item.item, item.count) for item in response.items] == [("ALL", 1)]
    assert spy.max_active == 1
