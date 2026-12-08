"""Story 053-analytics-query-resource-limits: analytics queries run within CPU, memory and concurrency limits.

Interface under test (agreed design):

- ``lang3s.core.config.config`` has ``analytics_duckdb_threads``, ``analytics_duckdb_memory_limit`` and
  ``analytics_max_concurrent_queries``. The repository reads them at query time, so tests change them with
  ``monkeypatch.setattr(config, ...)``.
- Story 081 removed ``annotation_counts``: the queries here are ``AnalyticsRepository.counts`` of an
  ``annotation_metadata`` key (``type`` or ``value``, both written into each fixture row's ``metadata_json``),
  through ``GET /analytics/counts`` for the route.
- ``AnalyticsRepository(root)`` opens every DuckDB connection with
  ``ibis.duckdb.connect(threads=..., memory_limit=...)`` (AC2).
- A module-level semaphore sized ``config.analytics_max_concurrent_queries`` (per running event loop and configured
  limit) is held around the worker-thread query, so at most that many queries run at once; extra queries wait and
  then complete (AC3). A cancelled request keeps its slot until its worker thread has finished (the thread cannot be
  stopped), while the cancellation itself returns promptly.
- ``duckdb.OutOfMemoryException`` is logged at WARNING with ``exc_info`` and re-raised ``from None`` as
  ``lang3s.services.common.exceptions.ServiceUnavailableException`` (code 503, message
  ``"Service temporarily unavailable"``). The route returns that as a 503 ``ErrorDetail`` without DuckDB text (AC4).
  Other DuckDB errors are not turned into 503s.

Query activity is observed by wrapping ``ibis.duckdb.connect`` (which the repository looks up at call time): a query
is "running" from its connection being opened until that connection is disconnected. Concurrency is proven with
barriers and gates held inside the open connection, not with sleeps; every wait has a timeout so nothing can hang.

No models, GPU, network or database are used.
"""

import asyncio
import gc
import json
import logging
import threading
from collections.abc import Callable, Coroutine, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import duckdb
import ibis
import pyarrow as pa
import pyarrow.parquet as pq
import pytest
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.testclient import TestClient

from lang3s.core.config import config
from lang3s.services.apps.main import global_coded_exception_handler, validation_exception_handler
from lang3s.services.common.exceptions import CodedException, ErrorDetail, ServiceUnavailableException
from lang3s.services.common.security import AuthedUser, require_auth
from lang3s.services.domain.analytics.repository import AnalyticsRepository, get_analytics_repository
from lang3s.services.domain.analytics.router import analytics_router
from lang3s.services.domain.analytics.schemas import AnalyticsQuery
from lang3s.services.domain.analytics.snapshots import ANNOTATION_SCHEMA
from lang3s.services.domain.metadata.models import DataType
from lang3s.services.domain.metadata.router import get_metadata_repository
from lang3s.services.domain.ontology.router import get_ontology_repository


class _NoMappingsOntologyRepository:
    """Stands in for the ontology repository the counts route injects; there are no nodes."""

    async def nodes_with_mappings(self, paths: list[str] | None = None) -> list[tuple[int, str, str, str | None]]:
        return []


class _AllMetadataRepository:
    """Stands in for the metadata repository the query route injects."""

    async def types_by_source(self, source: Any) -> dict[str, DataType]:
        return {"type": DataType.string, "value": DataType.string}


USER = AuthedUser(user_id="user-1", role="user", permissions={})
URL = "/analytics/query"
REPOSITORY_LOGGER = "lang3s.services.domain.analytics.repository"
GENERIC_503 = "Service temporarily unavailable"

# A tiny DuckDB memory limit that reliably runs out of memory on the large fixture (DuckDB allocates 2 MiB blocks).
TINY_MEMORY_LIMIT = "2MB"
LARGE_ROWS = 200_000

# Small fixture: (type, value, mapping) x count per job. Row i of job N sits in sentence jN-s{i} of document
# jN-d{i % 2}.
Spec = list[tuple[str | None, str | None, str | None, int]]
SMALL_JOBS: dict[int, Spec] = {
    1: [("entity", "PERSON", "m1", 3), ("entity", "ORG", None, 2)],
    2: [("token", "the", None, 2)],
}
# (item, mention count) of the ``type`` and ``value`` metadata keys.
SMALL_BY_TYPE = [("entity", 5), ("token", 2)]
SMALL_BY_VALUE = [("PERSON", 3), ("ORG", 2), ("the", 2)]


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


# --------------------------------------------------------------------------------------------------------------------
# Fixture helpers
# --------------------------------------------------------------------------------------------------------------------
def _write_table(path: Path, columns: dict[str, list[Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    pq.write_table(pa.Table.from_pydict(columns, schema=ANNOTATION_SCHEMA), path)


def _write_spec(path: Path, job_id: int, spec: Spec) -> None:
    columns: dict[str, list[Any]] = {name: [] for name in ANNOTATION_SCHEMA.names}
    i = 0
    for type_, value, mapping, n in spec:
        for _ in range(n):
            columns["annotation_id"].append(f"j{job_id}-a{i}")
            columns["document_id"].append(f"j{job_id}-d{i % 2}")
            columns["sentence_id"].append(f"j{job_id}-s{i}")
            columns["type"].append(type_)
            columns["value"].append(value)
            columns["mapping"].append(mapping)
            columns["content"].append(f"content {i}")
            columns["normalized"].append(f"normalized {i}")
            columns["metadata_json"].append(json.dumps({"type": type_, "value": value}))
            columns["source"].append(None)
            i += 1
    _write_table(path, columns)


@pytest.fixture
def small_root(tmp_path: Path) -> Path:
    root = tmp_path / "small"
    for job_id, spec in SMALL_JOBS.items():
        _write_spec(root / "annotations" / f"job-{job_id}" / "part.parquet", job_id, spec)
    return root


@pytest.fixture(scope="module")
def large_root(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """One job with ``LARGE_ROWS`` distinct ``value`` strings: counting by ``value`` needs far more than 2 MB."""
    root = tmp_path_factory.mktemp("analytics-large")
    values = [f"value-{i:012d}-abcdefghijklmnopqrstuvwxyz" for i in range(LARGE_ROWS)]
    columns: dict[str, list[Any]] = {name: ["x"] * LARGE_ROWS for name in ANNOTATION_SCHEMA.names}
    columns["annotation_id"] = values
    columns["value"] = values
    columns["mapping"] = [None] * LARGE_ROWS
    columns["metadata_json"] = [json.dumps({"type": "x", "value": value}) for value in values]
    _write_table(root / "annotations" / "job-1" / "part.parquet", columns)
    return root


@pytest.fixture
def corrupt_root(tmp_path: Path) -> Path:
    root = tmp_path / "corrupt"
    path = root / "annotations" / "job-1" / "part.parquet"
    path.parent.mkdir(parents=True)
    path.write_bytes(b"this is not a parquet file")
    return root


@pytest.fixture
def limits(monkeypatch: pytest.MonkeyPatch) -> Callable[..., None]:
    """Set analytics limits on the shared config object; the repository must read them at query time."""

    def _set(*, threads: int | None = None, memory_limit: str | None = None, max_concurrent: int | None = None) -> None:
        if threads is not None:
            monkeypatch.setattr(config, "analytics_duckdb_threads", threads)
        if memory_limit is not None:
            monkeypatch.setattr(config, "analytics_duckdb_memory_limit", memory_limit)
        if max_concurrent is not None:
            monkeypatch.setattr(config, "analytics_max_concurrent_queries", max_concurrent)

    return _set


async def _counts(repository: AnalyticsRepository, key: str) -> list[tuple[str, int]]:
    """The ``(display, value)`` mention counts of the ``annotation_metadata`` key ``key``, through ``repository``."""
    query = AnalyticsQuery(category="annotation_metadata", value="mention_count", keys=[key])
    response = await repository.query(query, [], [key])
    return [(item.display, int(item.value)) for item in response.items]


def _read_settings(backend: Any) -> tuple[str, str]:
    row = backend.con.execute("select current_setting('threads'), current_setting('memory_limit')").fetchone()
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


SYNC_TIMEOUT = 5.0  # safety net only: a broken limit fails clearly instead of hanging
CHANCES = 3  # times the event loop gets to run (0.1 s each) before asserting a query has NOT connected


@dataclass
class Gate:
    """Blocks one connection right after it opens: ``entered`` is set, then it waits for ``release``."""

    entered: threading.Event = field(default_factory=threading.Event)
    release: threading.Event = field(default_factory=threading.Event)


class ConnectionSpy:
    """Wraps ``ibis.duckdb.connect`` to record each connection's settings and how many queries run at once.

    A query counts as active from ``connect`` until its backend is disconnected. Connections are numbered in the
    order ``connect`` is called (``attempts``). Optional synchronization runs inside the connection hold (after the
    connection is open, before the query proceeds) so concurrency is proven deterministically instead of by timing:

    - ``use_barrier(parties, connections)``: the next ``connections`` connections wait on a ``threading.Barrier`` of
      ``parties``, so getting past it proves ``parties`` connections were open at the same time.
    - ``gate_next(n)``: the next ``n`` connections each set their ``Gate.entered`` and block until ``Gate.release``.
    - ``kwargs_overrides[i]``: extra ``connect`` keyword arguments for connection ``i``.
    """

    def __init__(self, real_connect: Callable[..., Any]) -> None:
        self._real_connect = real_connect
        self._lock = threading.Lock()
        self.attempts = 0
        self.active = 0
        self.max_active = 0
        self.connects = 0
        self.settings: list[tuple[str, str]] = []
        self.kwargs_overrides: dict[int, dict[str, Any]] = {}
        self._barrier: threading.Barrier | None = None
        self._barrier_indices: set[int] = set()
        self._gates: dict[int, Gate] = {}

    def use_barrier(self, parties: int, connections: int | None = None) -> None:
        with self._lock:
            self._barrier = threading.Barrier(parties, timeout=SYNC_TIMEOUT)
            count = parties if connections is None else connections
            self._barrier_indices = set(range(self.attempts, self.attempts + count))

    def gate_next(self, n: int) -> list[Gate]:
        with self._lock:
            gates = [Gate() for _ in range(n)]
            for offset, gate in enumerate(gates):
                self._gates[self.attempts + offset] = gate
            return gates

    def release_all(self) -> None:
        """Teardown safety net: unblock every gated or barrier-waiting worker thread."""
        with self._lock:
            for gate in self._gates.values():
                gate.release.set()
            if self._barrier is not None:
                self._barrier.abort()

    def _hold(self, index: int) -> None:
        with self._lock:
            barrier = self._barrier if index in self._barrier_indices else None
            gate = self._gates.get(index)
        if barrier is not None:
            barrier.wait()  # raises BrokenBarrierError after SYNC_TIMEOUT: fewer than ``parties`` ran at once
        if gate is not None:
            gate.entered.set()
            if not gate.release.wait(SYNC_TIMEOUT):
                raise RuntimeError(f"connection {index} was never released by the test")

    def connect(self, *args: Any, **kwargs: Any) -> Any:
        with self._lock:
            index = self.attempts
            self.attempts += 1
        backend = self._real_connect(*args, **{**kwargs, **self.kwargs_overrides.get(index, {})})
        with self._lock:
            self.connects += 1
            self.active += 1
            self.max_active = max(self.max_active, self.active)
        real_disconnect = backend.disconnect
        closed = False

        def disconnect(*d_args: Any, **d_kwargs: Any) -> Any:
            nonlocal closed
            if not closed:
                closed = True
                settings = _read_settings(backend)
                with self._lock:
                    self.settings.append(settings)
                    self.active -= 1
            return real_disconnect(*d_args, **d_kwargs)

        backend.disconnect = disconnect
        try:
            self._hold(index)
        except BaseException:
            backend.disconnect()
            raise
        return backend


@pytest.fixture
def spy(monkeypatch: pytest.MonkeyPatch) -> Iterator[ConnectionSpy]:
    connection_spy = ConnectionSpy(ibis.duckdb.connect)
    monkeypatch.setattr(ibis.duckdb, "connect", connection_spy.connect)
    yield connection_spy
    connection_spy.release_all()


async def _wait_entered(gate: Gate, what: str) -> None:
    """Poll (without blocking the event loop) until a gated connection has opened; fail clearly on timeout."""
    deadline = asyncio.get_running_loop().time() + SYNC_TIMEOUT
    while not gate.entered.is_set():
        if asyncio.get_running_loop().time() > deadline:
            pytest.fail(f"{what} never opened its connection")
        await asyncio.sleep(0.01)


async def _give_loop_a_chance() -> None:
    for _ in range(CHANCES):
        await asyncio.sleep(0.1)


async def _run_one_at_a_time(spy: ConnectionSpy, coros: list[Coroutine[Any, Any, Any]]) -> list[Any]:
    """Run queries under a limit of 1: while each one is blocked inside its connection, no other may connect."""
    gates = spy.gate_next(len(coros))
    first = spy.attempts
    tasks = [asyncio.create_task(coro) for coro in coros]
    try:
        for i, gate in enumerate(gates):
            await _wait_entered(gate, f"query {i + 1}")
            await _give_loop_a_chance()
            assert spy.attempts - first == i + 1, f"another query connected while query {i + 1} held the only slot"
            assert spy.active == 1
            gate.release.set()
        return await asyncio.wait_for(asyncio.gather(*tasks), timeout=SYNC_TIMEOUT * 2)
    finally:
        spy.release_all()
        for task in tasks:
            task.cancel()


def _client(repository: AnalyticsRepository) -> TestClient:
    app = FastAPI()

    @app.exception_handler(CodedException)
    async def _coded(request: Request, exc: CodedException):
        return await global_coded_exception_handler(request, exc)

    app.add_exception_handler(RequestValidationError, validation_exception_handler)  # type: ignore[arg-type]
    app.include_router(analytics_router)
    app.dependency_overrides[require_auth] = lambda: USER
    app.dependency_overrides[get_analytics_repository] = lambda: repository
    app.dependency_overrides[get_ontology_repository] = _NoMappingsOntologyRepository
    app.dependency_overrides[get_metadata_repository] = _AllMetadataRepository
    return TestClient(app, raise_server_exceptions=False)


# --------------------------------------------------------------------------------------------------------------------
# AC2: every connection gets the configured threads and memory_limit
# --------------------------------------------------------------------------------------------------------------------
@pytest.mark.anyio
async def test_ac2_connection_uses_configured_threads_and_memory_limit(
    small_root: Path, spy: ConnectionSpy, limits: Callable[..., None]
):
    limits(threads=3, memory_limit="300MB")

    response = await _counts(AnalyticsRepository(small_root), "type")

    assert response == SMALL_BY_TYPE
    assert spy.connects >= 1, "the repository must open a DuckDB connection through ibis.duckdb.connect"
    assert len(spy.settings) == spy.connects, "every connection must be disconnected"
    expected = _duckdb_normalized(3, "300MB")
    assert spy.settings == [expected] * spy.connects


@pytest.mark.anyio
async def test_ac2_connection_uses_default_limits(small_root: Path, spy: ConnectionSpy):
    # The shared config has the defaults (threads=2, memory_limit=1GB) unless the environment overrides them.
    await _counts(AnalyticsRepository(small_root), "value")

    assert spy.connects >= 1
    expected = _duckdb_normalized(config.analytics_duckdb_threads, config.analytics_duckdb_memory_limit)
    assert spy.settings == [expected] * spy.connects


@pytest.mark.anyio
async def test_ac2_limits_are_read_at_query_time(small_root: Path, spy: ConnectionSpy, limits: Callable[..., None]):
    repository = AnalyticsRepository(small_root)

    limits(threads=1, memory_limit="64MB")
    await _counts(repository, "type")
    limits(threads=4, memory_limit="128MiB")
    await _counts(repository, "type")

    assert spy.settings[0] == _duckdb_normalized(1, "64MB")
    assert spy.settings[-1] == _duckdb_normalized(4, "128MiB")


# --------------------------------------------------------------------------------------------------------------------
# AC3: at most analytics_max_concurrent_queries queries run at once; extra queries wait, then complete correctly
# --------------------------------------------------------------------------------------------------------------------
@pytest.mark.anyio
async def test_ac3_limit_one_two_concurrent_queries_never_overlap(
    small_root: Path, spy: ConnectionSpy, limits: Callable[..., None]
):
    limits(max_concurrent=1)
    repository = AnalyticsRepository(small_root)

    by_type, by_value = await _run_one_at_a_time(
        spy,
        [
            _counts(repository, "type"),
            _counts(repository, "value"),
        ],
    )

    assert by_type == SMALL_BY_TYPE
    assert by_value == SMALL_BY_VALUE
    assert spy.connects == 2
    assert spy.max_active == 1
    assert spy.active == 0


@pytest.mark.anyio
async def test_ac3_positive_control_limit_two_lets_two_queries_overlap(
    small_root: Path, spy: ConnectionSpy, limits: Callable[..., None]
):
    # Proves the spy can see overlap: both connections must be open at once to get past a 2-party barrier.
    limits(max_concurrent=2)
    spy.use_barrier(2)
    repository = AnalyticsRepository(small_root)

    results = await asyncio.wait_for(
        asyncio.gather(*(_counts(repository, "type") for _ in range(2))),
        timeout=SYNC_TIMEOUT * 2,
    )

    assert [r for r in results] == [SMALL_BY_TYPE, SMALL_BY_TYPE]
    assert spy.max_active == 2


@pytest.mark.anyio
async def test_ac3_extra_queries_wait_for_a_slot_and_all_complete(
    small_root: Path, spy: ConnectionSpy, limits: Callable[..., None]
):
    # The first four connections meet in pairs at a 2-party barrier (two full slots, twice); the fifth runs alone.
    limits(max_concurrent=2)
    spy.use_barrier(2, connections=4)
    repository = AnalyticsRepository(small_root)

    results = await asyncio.wait_for(
        asyncio.gather(*(_counts(repository, "type") for _ in range(5))),
        timeout=SYNC_TIMEOUT * 2,
    )

    assert [r for r in results] == [SMALL_BY_TYPE] * 5
    assert spy.connects == 5
    assert spy.max_active == 2
    assert spy.active == 0


@pytest.mark.anyio
async def test_ac3_limit_is_shared_across_repository_instances(
    small_root: Path, spy: ConnectionSpy, limits: Callable[..., None]
):
    # Each request gets its own repository (get_analytics_repository), so the limit must be process-wide.
    limits(max_concurrent=1)

    results = await _run_one_at_a_time(spy, [_counts(AnalyticsRepository(small_root), "type") for _ in range(3)])

    assert [r for r in results] == [SMALL_BY_TYPE] * 3
    assert spy.max_active == 1


@pytest.mark.anyio
async def test_ac3_limit_is_read_from_config_when_it_changes(
    small_root: Path, spy: ConnectionSpy, limits: Callable[..., None]
):
    repository = AnalyticsRepository(small_root)

    limits(max_concurrent=1)
    await _run_one_at_a_time(spy, [_counts(repository, "type") for _ in range(2)])
    assert spy.max_active == 1

    spy.max_active = 0
    limits(max_concurrent=3)
    spy.use_barrier(3)
    await asyncio.wait_for(
        asyncio.gather(*(_counts(repository, "type") for _ in range(3))),
        timeout=SYNC_TIMEOUT * 2,
    )
    assert spy.max_active == 3


@pytest.mark.anyio
async def test_ac3_slot_is_released_after_out_of_memory(
    large_root: Path, small_root: Path, spy: ConnectionSpy, limits: Callable[..., None]
):
    limits(max_concurrent=1, threads=1, memory_limit=TINY_MEMORY_LIMIT)
    with pytest.raises(ServiceUnavailableException):
        await _counts(AnalyticsRepository(large_root), "value")
    assert spy.connects >= 1
    assert spy.active == 0
    assert len(spy.settings) == spy.connects, "the failed query's connection must be disconnected"

    limits(memory_limit="256MB")
    response = await asyncio.wait_for(_counts(AnalyticsRepository(small_root), "type"), timeout=10)
    assert response == SMALL_BY_TYPE
    assert spy.active == 0
    assert len(spy.settings) == spy.connects


@pytest.mark.anyio
async def test_ac3_slot_is_released_after_other_query_error(
    corrupt_root: Path, small_root: Path, spy: ConnectionSpy, limits: Callable[..., None]
):
    limits(max_concurrent=1)
    with pytest.raises(Exception):  # noqa: B017 - any DuckDB error; only the released slot matters here
        await _counts(AnalyticsRepository(corrupt_root), "type")
    assert spy.connects >= 1
    assert spy.active == 0
    assert len(spy.settings) == spy.connects, "the failed query's connection must be disconnected"

    response = await asyncio.wait_for(_counts(AnalyticsRepository(small_root), "type"), timeout=10)
    assert response == SMALL_BY_TYPE
    assert spy.active == 0
    assert len(spy.settings) == spy.connects


# --------------------------------------------------------------------------------------------------------------------
# AC3: a cancelled request keeps its slot until its worker thread has really finished
# --------------------------------------------------------------------------------------------------------------------
async def _cancel_while_blocked(task: asyncio.Task[Any]) -> None:
    """Cancel a query whose worker thread is blocked; the cancel must return promptly, not wait for the thread."""
    task.cancel()
    done, _ = await asyncio.wait({task}, timeout=SYNC_TIMEOUT / 2)
    assert task in done, "cancelling the request waited for the worker thread instead of returning promptly"
    with pytest.raises(asyncio.CancelledError):
        await task


@pytest.mark.anyio
async def test_ac3_cancelled_query_holds_its_slot_until_its_thread_finishes(
    small_root: Path, spy: ConnectionSpy, limits: Callable[..., None]
):
    limits(max_concurrent=1)
    repository = AnalyticsRepository(small_root)
    (gate,) = spy.gate_next(1)

    first = asyncio.create_task(_counts(repository, "type"))
    await _wait_entered(gate, "the first query")
    await _cancel_while_blocked(first)

    second = asyncio.create_task(_counts(repository, "value"))
    try:
        await _give_loop_a_chance()
        assert spy.attempts == 1, "the second query connected while the cancelled query's thread still ran"
        assert spy.active == 1

        gate.release.set()
        response = await asyncio.wait_for(second, timeout=SYNC_TIMEOUT * 2)
    finally:
        spy.release_all()
        second.cancel()

    assert response == SMALL_BY_VALUE
    assert spy.connects == 2
    assert spy.max_active == 1
    assert spy.active == 0
    assert len(spy.settings) == 2, "every connection must be disconnected"


@pytest.mark.anyio
async def test_ac3_cancelled_query_that_runs_out_of_memory_still_releases_its_slot(
    large_root: Path, small_root: Path, spy: ConnectionSpy, limits: Callable[..., None]
):
    limits(max_concurrent=1)
    # Only the cancelled query gets the tiny limit, so its detached thread ends in duckdb.OutOfMemoryException.
    spy.kwargs_overrides[0] = {"threads": 1, "memory_limit": TINY_MEMORY_LIMIT}
    (gate,) = spy.gate_next(1)

    loop = asyncio.get_running_loop()
    previous_handler = loop.get_exception_handler()
    loop_errors: list[dict[str, Any]] = []
    loop.set_exception_handler(lambda _loop, context: loop_errors.append(context))
    try:
        first = asyncio.create_task(_counts(AnalyticsRepository(large_root), "value"))
        await _wait_entered(gate, "the first query")
        await _cancel_while_blocked(first)

        second = asyncio.create_task(_counts(AnalyticsRepository(small_root), "type"))
        try:
            await _give_loop_a_chance()
            assert spy.attempts == 1, "the second query connected while the cancelled query's thread still ran"

            gate.release.set()
            response = await asyncio.wait_for(second, timeout=SYNC_TIMEOUT * 2)
        finally:
            spy.release_all()
            second.cancel()

        assert response == SMALL_BY_TYPE
        assert spy.max_active == 1
        assert spy.active == 0
        assert len(spy.settings) == 2, "every connection must be disconnected"

        # The detached query's exception must be retrieved: no "Task exception was never retrieved" report.
        del first, second
        await _give_loop_a_chance()
        gc.collect()
        await asyncio.sleep(0)
    finally:
        loop.set_exception_handler(previous_handler)

    assert not loop_errors, f"unexpected event loop errors: {[c.get('message') for c in loop_errors]}"


# --------------------------------------------------------------------------------------------------------------------
# AC4: a query over the memory limit -> 503 ErrorDetail with a generic message and no DuckDB text
# --------------------------------------------------------------------------------------------------------------------
def test_ac4_service_unavailable_exception_is_a_coded_503():
    exc = ServiceUnavailableException()
    assert isinstance(exc, CodedException)
    assert exc.code == 503
    assert str(exc) == GENERIC_503


def test_ac4_large_fixture_really_runs_out_of_memory_in_duckdb(large_root: Path):
    # Guards the fixture: without the repository's translation, DuckDB raises OutOfMemoryException at this limit.
    con = ibis.duckdb.connect(threads=1, memory_limit=TINY_MEMORY_LIMIT)
    try:
        t = con.read_parquet(str(large_root / "annotations/*/*.parquet"), hive_partitioning=False)
        with pytest.raises(duckdb.OutOfMemoryException):
            t.group_by(["value"]).aggregate(count=t.count()).order_by(ibis.desc("count")).limit(10).to_pyarrow()
    finally:
        con.disconnect()


@pytest.mark.anyio
async def test_ac4_repository_turns_out_of_memory_into_service_unavailable(
    large_root: Path, limits: Callable[..., None]
):
    limits(threads=1, memory_limit=TINY_MEMORY_LIMIT)

    with pytest.raises(ServiceUnavailableException) as exc_info:
        await _counts(AnalyticsRepository(large_root), "value")

    exc = exc_info.value
    assert exc.code == 503
    assert str(exc) == GENERIC_503
    # Raised ``from None``: the DuckDB error is not chained onto the client-facing exception.
    assert exc.__cause__ is None
    assert exc.__suppress_context__ is True
    assert "Out of Memory" not in str(exc)


@pytest.mark.anyio
async def test_ac4_out_of_memory_is_logged_as_warning_with_exc_info(
    large_root: Path, limits: Callable[..., None], caplog: pytest.LogCaptureFixture
):
    limits(threads=1, memory_limit=TINY_MEMORY_LIMIT)

    with caplog.at_level(logging.WARNING, logger=REPOSITORY_LOGGER):
        with pytest.raises(ServiceUnavailableException):
            await _counts(AnalyticsRepository(large_root), "value")

    warnings = [r for r in caplog.records if r.name == REPOSITORY_LOGGER and r.levelno == logging.WARNING]
    assert warnings, f"expected a WARNING from {REPOSITORY_LOGGER}"
    assert any(r.exc_info and isinstance(r.exc_info[1], duckdb.OutOfMemoryException) for r in warnings), (
        "the warning must carry the DuckDB OutOfMemoryException as exc_info"
    )


def test_ac4_route_returns_generic_503_error_detail_without_duckdb_text(large_root: Path, limits: Callable[..., None]):
    limits(threads=1, memory_limit=TINY_MEMORY_LIMIT)
    client = _client(AnalyticsRepository(large_root))

    response = client.get(URL, params={"category": "annotation_metadata", "keys": "value", "value": "mention_count"})

    assert response.status_code == 503, response.text
    body = response.json()
    error = ErrorDetail.model_validate(body)
    assert error.code == 503
    assert error.detail == GENERIC_503
    for leaked in ("Out of Memory", "allocate", "MiB", "threads", "memory_limit", "duckdb", str(large_root)):
        assert leaked.lower() not in response.text.lower(), f"response leaks {leaked!r}: {response.text}"


@pytest.mark.anyio
async def test_ac4_other_duckdb_errors_are_not_turned_into_503(corrupt_root: Path):
    with pytest.raises(Exception) as exc_info:  # noqa: B017 - the specific DuckDB error type is not under test
        await _counts(AnalyticsRepository(corrupt_root), "type")

    assert not isinstance(exc_info.value, ServiceUnavailableException)
    assert not isinstance(exc_info.value, duckdb.OutOfMemoryException)


@pytest.mark.anyio
async def test_ac4_query_within_memory_limit_still_succeeds(large_root: Path, limits: Callable[..., None]):
    # The large fixture is fine with a realistic limit: only exceeding the limit produces a 503.
    limits(threads=1, memory_limit="256MB")

    response = await _counts(AnalyticsRepository(large_root), "type")

    # Every large-fixture row has type "x" and its own annotation_id.
    assert response == [("x", LARGE_ROWS)]
