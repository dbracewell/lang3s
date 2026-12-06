"""Shared analytics behaviour first tested through the annotation counts endpoint (stories 051, 064 and 070).

Story 081 removed ``GET /analytics/annotations/counts`` and ``AnalyticsRepository.annotation_counts``. The behaviour
they shared with ``GET /analytics/counts`` is kept here, through ``AnalyticsRepository.counts``:

- ``repository.get_analytics_repository()`` builds a repository over ``config.analytics_data_dir`` (story 051).
- Concurrent queries on one repository return correct results, and DuckDB connects off the event loop thread
  (story 051).
- The analytics query modules never connect to Postgres, never run raw SQL, and never import the database layer or the
  ontology domain (story 064). ``queries.node_units`` joins the ontology rows in as plain tuples.
- Ontology paths may hold ``-`` in their labels (story 070).

Fixture data (``annotations/job-N/part.parquet``; tuples are ``(type, value, mapping)`` x count)::

    job 1: (entity, PERSON, m1) x3, (entity, ORG, None) x2, (token, the, None) x1
    job 2: (entity, PERSON, m1) x1, (entity, LOC, m2) x2, (token, the, None) x2, (token, a, None) x1
    _staging/job_id=99: (entity, PERSON, m1) x10  (unpublished: must never be counted)

Row ``i`` of job ``N`` sits in sentence ``jN-s{i}`` of document ``jN-d{i % 2}``. Ontology: ``ALL`` (no mapping),
``ALL.M1`` (``m1``) and ``ALL.M2`` (``m2``).

No models, GPU, network or database are used.
"""

import asyncio
import inspect
import json
import os
import subprocess
import sys
import threading
from pathlib import Path
from typing import Any

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from lang3s.core.config import config
from lang3s.services.domain.analytics import queries
from lang3s.services.domain.analytics.repository import AnalyticsRepository, get_analytics_repository
from lang3s.services.domain.analytics.schemas import CountsQuery
from lang3s.services.domain.analytics.snapshots import ANNOTATION_SCHEMA

Spec = list[tuple[str | None, str | None, str | None, int]]

JOBS: dict[int, Spec] = {
    1: [("entity", "PERSON", "m1", 3), ("entity", "ORG", None, 2), ("token", "the", None, 1)],
    2: [("entity", "PERSON", "m1", 1), ("entity", "LOC", "m2", 2), ("token", "the", None, 2), ("token", "a", None, 1)],
}
STAGING: dict[int, Spec] = {99: [("entity", "PERSON", "m1", 10)]}

ONTOLOGY: list[queries.OntologyRow] = [
    (1, "ALL", "ALL", None),
    (2, "ALL.M1", "M1", "m1"),
    (3, "ALL.M2", "M2", "m2"),
]

# (item, count) per unit. m1 is 3 rows of job 1 (documents j1-d0 and j1-d1) and 1 row of job 2 (j2-d0); m2 is 2 rows
# of job 2 (j2-d1 and j2-d0). Every row is its own sentence.
BY_MENTION = [("ALL", 6), ("ALL.M1", 4), ("ALL.M2", 2)]
BY_SENTENCE = [("ALL", 6), ("ALL.M1", 4), ("ALL.M2", 2)]
BY_DOCUMENT = [("ALL", 4), ("ALL.M1", 3), ("ALL.M2", 2)]


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


def _write_parquet(path: Path, job_id: int, spec: Spec) -> None:
    """Write one Parquet file with the snapshot schema."""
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
            columns["metadata_json"].append("{}")
            columns["source"].append(None)
            i += 1
    path.parent.mkdir(parents=True, exist_ok=True)
    pq.write_table(pa.Table.from_pydict(columns, schema=ANNOTATION_SCHEMA), path)


def _populate(root: Path) -> Path:
    for job_id, spec in JOBS.items():
        _write_parquet(root / "annotations" / f"job-{job_id}" / "part.parquet", job_id, spec)
    for job_id, spec in STAGING.items():
        _write_parquet(root / "_staging" / f"job_id={job_id}" / "part.parquet", job_id, spec)
    return root


@pytest.fixture
def root(tmp_path: Path) -> Path:
    return _populate(tmp_path)


async def _counts(repository: AnalyticsRepository, unit: str) -> list[tuple[str, int]]:
    query = CountsQuery(category="node", unit=unit)  # pyright: ignore[reportArgumentType]
    response = await repository.counts(query, ONTOLOGY)
    return [(item.item, item.count) for item in response.items]


# --------------------------------------------------------------------------------------------------------------------
# Story 051: the repository built from config, concurrency, and DuckDB off the event loop
# --------------------------------------------------------------------------------------------------------------------
@pytest.mark.anyio
async def test_get_analytics_repository_reads_config_analytics_data_dir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    # Story 073: analytics_data_dir is computed as root_dir / "analytics", so point root_dir at tmp_path.
    root = _populate(tmp_path / "analytics")
    monkeypatch.setattr(config, "root_dir", tmp_path)
    assert config.analytics_data_dir == root

    repository = get_analytics_repository()

    assert isinstance(repository, AnalyticsRepository)
    # The unpublished staged m1 rows are not counted.
    assert await _counts(repository, "mention") == BY_MENTION


@pytest.mark.anyio
async def test_concurrent_queries_on_one_repository_return_correct_results(root: Path):
    repository = AnalyticsRepository(root)

    by_mention, by_sentence, by_document = await asyncio.gather(
        _counts(repository, "mention"), _counts(repository, "sentence"), _counts(repository, "document")
    )

    assert by_mention == BY_MENTION
    assert by_sentence == BY_SENTENCE
    assert by_document == BY_DOCUMENT


@pytest.mark.anyio
async def test_duckdb_connects_off_the_event_loop_thread(root: Path, monkeypatch: pytest.MonkeyPatch):
    import duckdb

    real_connect = duckdb.connect
    connect_threads: list[int] = []

    def recording_connect(*args: Any, **kwargs: Any) -> Any:
        connect_threads.append(threading.get_ident())
        return real_connect(*args, **kwargs)

    monkeypatch.setattr(duckdb, "connect", recording_connect)
    loop_thread = threading.get_ident()

    assert await _counts(AnalyticsRepository(root), "mention") == BY_MENTION
    assert connect_threads, "the repository never opened a DuckDB connection"
    assert loop_thread not in connect_threads, "DuckDB was opened on the event loop thread"


# --------------------------------------------------------------------------------------------------------------------
# Story 064: the analytics query code never touches Postgres; the ontology is joined in as plain rows
# --------------------------------------------------------------------------------------------------------------------
def test_analytics_query_code_never_connects_to_postgres_or_runs_raw_sql():
    analytics_dir = Path(queries.__file__).parent
    for name in ["queries.py", "repository.py", "sources.py", "runner.py"]:
        source = (analytics_dir / name).read_text(encoding="utf-8")
        lowered = source.lower()
        assert "attach" not in lowered, name
        assert "postgres" not in lowered, name
        assert "con.sql(" not in source, name
        assert ".sql(" not in source, name
        assert "raw_sql" not in source, name


_LOADED_SCRIPT = """
import importlib, json, sys
importlib.import_module(sys.argv[1])
watch = json.loads(sys.argv[2])
print("@@RESULT@@" + json.dumps([m for m in watch if m in sys.modules]))
"""

DB_MODULES = ["sqlalchemy", "asyncpg", "psycopg", "psycopg2", "lang3s.services.domain.ontology"]


def _loaded_after_import(tmp_path: Path, module: str, watch: list[str]) -> list[str]:
    env = dict(os.environ)
    env["ROOT_DIR"] = str(tmp_path / "does-not-exist")
    env.pop("LANG3S_ENV_FILE", None)
    workdir = tmp_path / "cwd"
    workdir.mkdir(exist_ok=True)
    proc = subprocess.run(
        [sys.executable, "-c", _LOADED_SCRIPT, module, json.dumps(watch)],
        capture_output=True,
        text=True,
        env=env,
        cwd=workdir,
        timeout=120,
    )
    assert proc.returncode == 0, f"import {module} exited {proc.returncode}:\n{proc.stderr[-4000:]}"
    marker = [line for line in proc.stdout.splitlines() if line.startswith("@@RESULT@@")]
    assert marker, f"import {module} printed no result:\n{proc.stderr[-4000:]}"
    return json.loads(marker[-1].removeprefix("@@RESULT@@"))


@pytest.mark.parametrize(
    "module",
    ["lang3s.services.domain.analytics.queries", "lang3s.services.domain.analytics.repository"],
)
def test_analytics_query_modules_do_not_load_postgres_or_the_ontology_domain(tmp_path: Path, module: str):
    assert _loaded_after_import(tmp_path, module, DB_MODULES) == []


def test_node_units_exists_in_the_analytics_queries_module():
    # Guards the subprocess check above against passing only because the ontology join lives somewhere else.
    assert callable(getattr(queries, "node_units", None))
    assert inspect.getmodule(queries.node_units) is queries


# --------------------------------------------------------------------------------------------------------------------
# Story 070: ontology path labels may hold "-"
# --------------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("path", ["ALL.Entity.Pre-Med", "ALL.Pre-Med-School", "A-B.C_D.e-1"])
def test_node_paths_accept_hyphenated_labels(path: str):
    query = CountsQuery(category="node", unit="mention", nodes=[path])  # pyright: ignore[reportArgumentType]
    assert query.nodes == [path]


@pytest.mark.anyio
async def test_hyphenated_node_counts_its_own_mappings(tmp_path: Path):
    _write_parquet(tmp_path / "annotations" / "job-1" / "part.parquet", 1, [("entity", "x", "pre-med", 2)])
    ontology: list[queries.OntologyRow] = [(1, "ALL", "ALL", None), (2, "ALL.Pre-Med", "Pre-Med", "pre-med")]
    query = CountsQuery(category="node", unit="mention", nodes=["ALL.Pre-Med"])  # pyright: ignore[reportArgumentType]

    response = await AnalyticsRepository(tmp_path).counts(query, ontology)

    assert [(item.item, item.count) for item in response.items] == [("ALL.Pre-Med", 2)]
