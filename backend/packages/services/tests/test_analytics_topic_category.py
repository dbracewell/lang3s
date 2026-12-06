"""Story 078-analytics-topic-category: count sentence topics by sentence or document and pair them with categories.

Interface under test (human-approved design), under ``lang3s.services``:

- ``domain.analytics.snapshots.SENTENCE_TOPIC_SCHEMA``: ``document_id`` (string), ``sentence_id`` (string),
  ``topic_id`` (int64), ``topic_name`` (string). ``domain.analytics.generations.TOPICS_DIR == "topics"``.
- ``sources.sentence_topics(con, root) -> ir.Table | None`` reads ``<current gen>/topics/*.parquet`` (the generation
  directory is the parent of ``generations.current_annotations_dir(root)``); ``None`` when there are no files or
  ``CURRENT`` is invalid.
- ``export.sentence_topic_rows(session, document_ids)``: one SQLAlchemy expression query joining ``SentenceTopicModel``
  to ``TopicModel`` for those documents, rows keyed by ``SENTENCE_TOPIC_SCHEMA.names``.
- ``snapshots.replace_topics_dir(root, batches) -> Path | None`` (sync): every non-empty batch becomes one Parquet file
  in a new hidden ``<gen>/.topics-<uuid>/``; ``<gen>/topics`` becomes a symlink to it, swapped with one ``os.replace``
  of a temporary symlink; the previously linked hidden directory is deleted. Returns the new target, or ``None`` when
  the root has no current generation. A failed write removes the new hidden directory, leaves the live link alone and
  propagates. Zero rows still swap in an empty directory.
- ``apps.annotation._publish_topics_snapshot(logger, job_id)``: called by ``on_annotation_job_complete`` right after
  ``_finalize_topics`` (only for a loaded, non-reannotation job). Holds ``ANALYTICS_LOCK_KEY`` while it streams the
  rows from Postgres and runs ``replace_topics_dir`` in a thread. Failures are logged, never raised.
- ``rebuild.AnnotationSource.sentence_topic_rows(document_ids)`` (``PostgresAnnotationSource`` via
  ``export.sentence_topic_rows``); ``rebuild_generation`` writes the new generation's topics (not filtered for staged
  documents) before switching ``CURRENT``. A topics failure fails the rebuild like any other.
- ``schemas.IMPLEMENTED_CATEGORIES`` includes ``topic``; ``key`` with ``topic`` and ``unit=mention`` with ``topic`` are
  422 ``ErrorDetail`` responses. ``queries.topic_units(table, unit)`` gives distinct string columns ``item`` (topic id),
  ``label`` (topic name) and ``unit_id``. The repository reads ``sources.sentence_topics`` for a ``topic`` axis.

Fixture snapshot (``CURRENT`` -> ``gen-0001``; annotations, documents and sentences in ``annotations/job-1/``; topic
rows in ``topics/``)::

    topics      1 Politics   2 Sports   3 Politics (same name as 1)   4 Weather (no sentences)
    d1 s0 -> 1, 2   d1 s1 -> 1   d1 s2 -> (none)
    d2 s0 -> 3      d2 s1 -> 2
    d3 s0 -> 2      d3 s1 -> (none)

    topic counts (sentence)  2 Sports 3, 1 Politics 2, 3 Politics 1
    topic counts (document)  2 Sports 3, 1 Politics 1, 3 Politics 1

Postgres is replaced by fake sessions and in-memory sources, Redis by a fake client. Every data directory is a
``tmp_path``. No models, GPU, network or database are used.
"""

import asyncio
import contextlib
import datetime
import json
import os
import re
from collections.abc import AsyncIterator, Callable, Iterator, Sequence
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import ibis
import ibis.expr.types as ir
import pyarrow as pa
import pyarrow.parquet as pq
import pytest
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy.dialects import postgresql
from sqlalchemy.exc import OperationalError

from lang3s.core import config
from lang3s.core.parallel.core import JobCompleteEvent
from lang3s.core.schema import Job, JobStatus, JobType
from lang3s.services.apps import annotation as annotation_app
from lang3s.services.apps.main import global_coded_exception_handler, validation_exception_handler
from lang3s.services.common.exceptions import CodedException
from lang3s.services.common.security import AuthedUser, require_auth
from lang3s.services.domain.analytics import export, generations, queries, rebuild, schemas, snapshots, sources
from lang3s.services.domain.analytics.repository import AnalyticsRepository, get_analytics_repository
from lang3s.services.domain.analytics.router import analytics_router
from lang3s.services.domain.analytics.snapshots import ANNOTATION_SCHEMA, DOCUMENT_SCHEMA, SENTENCE_SCHEMA
from lang3s.services.domain.metadata.models import MetadataSource
from lang3s.services.domain.metadata.router import get_metadata_repository
from lang3s.services.domain.ontology import schemas as ontology_schemas
from lang3s.services.domain.ontology.router import get_ontology_repository

USER = AuthedUser(user_id="user-1", role="user", permissions={})
COUNTS_URL = "/analytics/counts"
COOC_URL = "/analytics/cooccurrence"
GEN = "gen-0001"
TOPIC_COLUMNS = ["document_id", "sentence_id", "topic_id", "topic_name"]

Row = dict[str, Any]


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture
def con() -> Iterator[Any]:
    backend = ibis.duckdb.connect()
    yield backend
    backend.disconnect()


# --------------------------------------------------------------------------------------------------------------------
# Fixture data
# --------------------------------------------------------------------------------------------------------------------
ALL = "ALL"
ENTITY = "ALL.Entity"
PERSON = "ALL.Entity.Person"
POLITICIAN = "ALL.Entity.Person.Politician"
GROUP = "ALL.Entity.PersonGroup"
ORG = "ALL.Entity.Organization"
EVENT = "ALL.Event"
ATTACK = "ALL.Event.Attack"
PLACE = "ALL.Place"

OntologyRow = tuple[int, str, str, str | None]

ONTOLOGY: list[OntologyRow] = [
    (1, ALL, "ALL", None),
    (2, ENTITY, "Entity", None),
    (3, PERSON, "Person", "entity:person"),
    (4, POLITICIAN, "Politician", "entity:politician"),
    (5, GROUP, "PersonGroup", "entity:group"),
    (6, ORG, "Organization", "entity:org"),
    (6, ORG, "Organization", "entity:company"),
    (7, EVENT, "Event", None),
    (8, ATTACK, "Attack", "event:attack"),
    (9, PLACE, "Place", None),
]
NAMES = {path: name for _, path, name, _ in ONTOLOGY}

AnnotationRow = tuple[str, str, str | None]
"""``(document_id, sentence_id, mapping)``; the annotation id is ``a<index>``."""

ANNOTATIONS: list[AnnotationRow] = [
    ("d1", "s0", "entity:person"),
    ("d1", "s0", "entity:politician"),
    ("d1", "s1", "entity:politician"),
    ("d2", "s0", "entity:person"),
    ("d2", "s0", "entity:org"),
    ("d2", "s1", "entity:company"),
    ("d2", "s1", "event:attack"),
    ("d3", "s0", "entity:group"),
    ("d3", "s1", None),
    ("d1", "s2", "entity:person"),
]

# Annotation metadata by annotation index (T5); the other annotations have ``{}``.
ANNOTATION_METADATA: dict[int, dict[str, Any]] = {
    0: {"sentiment": "pos"},
    1: {"sentiment": ["neg", "pos"]},
    2: {"sentiment": "neu"},
    3: {"sentiment": "pos"},
    5: {"sentiment": "neg"},
    7: {"sentiment": "neu"},
    9: {"sentiment": "pos"},
}

SENTENCES: list[tuple[str, str, dict[str, Any]]] = [
    ("d1", "s0", {"speaker": "a"}),
    ("d1", "s1", {"speaker": "b"}),
    ("d1", "s2", {"speaker": "c"}),
    ("d2", "s0", {"speaker": "a"}),
    ("d2", "s1", {"speaker": "b"}),
    ("d3", "s0", {"speaker": "a"}),
    ("d3", "s1", {"speaker": "c"}),
]

DOCUMENTS: list[tuple[str, dict[str, Any]]] = [
    ("d1", {"source": "news"}),
    ("d2", {"source": "blog"}),
    ("d3", {"source": "news"}),
]

TOPICS: dict[int, str] = {1: "Politics", 2: "Sports", 3: "Politics", 4: "Weather"}

ASSIGNMENTS: list[tuple[str, str, int]] = [
    ("d1", "s0", 1),
    ("d1", "s0", 2),
    ("d1", "s1", 1),
    ("d2", "s0", 3),
    ("d2", "s1", 2),
    ("d3", "s0", 2),
]


def _topic_row(document_id: str, sentence_id: str, topic_id: int, topics: dict[int, str] = TOPICS) -> Row:
    return {
        "document_id": document_id,
        "sentence_id": sentence_id,
        "topic_id": topic_id,
        "topic_name": topics[topic_id],
    }


TOPIC_ROWS: list[Row] = [_topic_row(d, s, t) for d, s, t in ASSIGNMENTS]
NEW_TOPIC_ROWS: list[Row] = [
    {"document_id": "d1", "sentence_id": "s1", "topic_id": 7, "topic_name": "Economy"},
    {"document_id": "d3", "sentence_id": "s1", "topic_id": 8, "topic_name": "Health"},
]


# --------------------------------------------------------------------------------------------------------------------
# Parquet helpers
# --------------------------------------------------------------------------------------------------------------------
def _annotation_table(rows: Sequence[AnnotationRow], metadata: dict[int, dict[str, Any]] | None = None) -> pa.Table:
    columns: dict[str, list[Any]] = {name: [] for name in ANNOTATION_SCHEMA.names}
    for i, (document_id, sentence_id, mapping) in enumerate(rows):
        columns["annotation_id"].append(f"a{i}")
        columns["document_id"].append(document_id)
        columns["sentence_id"].append(sentence_id)
        columns["type"].append("entity")
        columns["value"].append(f"v{i}")
        columns["mapping"].append(mapping)
        columns["content"].append(f"v{i}")
        columns["normalized"].append(f"v{i}")
        columns["metadata_json"].append(json.dumps((metadata or {}).get(i, {})))
        columns["source"].append(None)
    return pa.Table.from_pydict(columns, schema=ANNOTATION_SCHEMA)


def _topic_table(rows: Sequence[Row]) -> pa.Table:
    return pa.Table.from_pylist(
        [dict(r) for r in rows],
        schema=pa.schema(
            [
                pa.field("document_id", pa.string()),
                pa.field("sentence_id", pa.string()),
                pa.field("topic_id", pa.int64()),
                pa.field("topic_name", pa.string()),
            ]
        ),
    )


def _write_generation(root: Path, gen: str = GEN, *, current: bool = True) -> Path:
    """A generation with the fixture annotations, documents and sentences (and no topics)."""
    job_dir = root / gen / "annotations" / "job-1"
    (job_dir / "documents").mkdir(parents=True, exist_ok=True)
    (job_dir / "sentences").mkdir(parents=True, exist_ok=True)
    pq.write_table(_annotation_table(ANNOTATIONS, ANNOTATION_METADATA), job_dir / "part.parquet")
    pq.write_table(
        pa.Table.from_pylist(
            [{"document_id": d, "metadata_json": json.dumps(m)} for d, m in DOCUMENTS], schema=DOCUMENT_SCHEMA
        ),
        job_dir / "documents" / "part.parquet",
    )
    pq.write_table(
        pa.Table.from_pylist(
            [{"document_id": d, "sentence_id": s, "metadata_json": json.dumps(m)} for d, s, m in SENTENCES],
            schema=SENTENCE_SCHEMA,
        ),
        job_dir / "sentences" / "part.parquet",
    )
    if current:
        generations.write_current(root, gen)
    return root / gen


def _write_topics(root: Path, rows: Sequence[Row], gen: str = GEN, name: str = "part.parquet") -> Path:
    """Write topic rows to a plain ``<gen>/topics/`` directory (the layout ``sources.sentence_topics`` reads)."""
    directory = root / gen / "topics"
    directory.mkdir(parents=True, exist_ok=True)
    pq.write_table(_topic_table(rows), directory / name)
    return directory


@pytest.fixture
def root(tmp_path: Path) -> Path:
    _write_generation(tmp_path)
    _write_topics(tmp_path, TOPIC_ROWS)
    return tmp_path


def _topic_key(row: Row) -> tuple[Any, ...]:
    return (row["document_id"], row["sentence_id"], int(row["topic_id"]), row["topic_name"])


def _read_topics(root: Path) -> list[tuple[Any, ...]] | None:
    """The topic rows that ``sources.sentence_topics`` reads now, sorted, or ``None`` when it returns ``None``."""
    backend = ibis.duckdb.connect()
    try:
        table = sources.sentence_topics(backend, root)
        if table is None:
            return None
        return sorted(_topic_key(r) for r in table.to_pyarrow().to_pylist())
    finally:
        backend.disconnect()


def _expected_topics(rows: Sequence[Row]) -> list[tuple[Any, ...]]:
    return sorted(_topic_key(r) for r in rows)


def _hidden_topic_dirs(gen_dir: Path) -> list[Path]:
    return sorted(p for p in gen_dir.iterdir() if p.name.startswith(".topics-"))


def _tree(directory: Path) -> dict[str, bytes]:
    return {str(p.relative_to(directory)): p.read_bytes() for p in sorted(directory.rglob("*")) if p.is_file()}


# ====================================================================================================================
# AC1: SENTENCE_TOPIC_SCHEMA, TOPICS_DIR and sources.sentence_topics
# ====================================================================================================================
def test_ac1_sentence_topic_schema_columns_and_types():
    schema = snapshots.SENTENCE_TOPIC_SCHEMA
    assert schema.names == TOPIC_COLUMNS
    assert schema.field("document_id").type == pa.string()
    assert schema.field("sentence_id").type == pa.string()
    assert schema.field("topic_id").type == pa.int64()
    assert schema.field("topic_name").type == pa.string()


def test_ac1_topics_dir_name():
    assert generations.TOPICS_DIR == "topics"


def test_ac1_sentence_topics_reads_the_current_generation_topics(root: Path, con: Any):
    table = sources.sentence_topics(con, root)

    assert isinstance(table, ir.Table)
    assert list(table.columns) == TOPIC_COLUMNS
    assert sorted(_topic_key(r) for r in table.to_pyarrow().to_pylist()) == _expected_topics(TOPIC_ROWS)


def test_ac1_sentence_topics_reads_every_file_of_the_topics_dir(tmp_path: Path, con: Any):
    _write_generation(tmp_path)
    _write_topics(tmp_path, TOPIC_ROWS[:3], name="a.parquet")
    _write_topics(tmp_path, TOPIC_ROWS[3:], name="b.parquet")

    table = sources.sentence_topics(con, tmp_path)

    assert table is not None
    assert sorted(_topic_key(r) for r in table.to_pyarrow().to_pylist()) == _expected_topics(TOPIC_ROWS)


def test_ac1_sentence_topics_reads_only_the_current_generation(tmp_path: Path, con: Any):
    _write_generation(tmp_path, "gen-0001", current=False)
    _write_topics(tmp_path, TOPIC_ROWS, gen="gen-0001")
    _write_generation(tmp_path, "gen-0002")
    _write_topics(tmp_path, NEW_TOPIC_ROWS, gen="gen-0002")

    table = sources.sentence_topics(con, tmp_path)

    assert table is not None
    assert sorted(_topic_key(r) for r in table.to_pyarrow().to_pylist()) == _expected_topics(NEW_TOPIC_ROWS)


def test_ac1_sentence_topics_follows_a_symlinked_topics_dir(tmp_path: Path, con: Any):
    gen_dir = _write_generation(tmp_path)
    target = gen_dir / ".topics-abc"
    target.mkdir()
    pq.write_table(_topic_table(TOPIC_ROWS), target / "part.parquet")
    (gen_dir / "topics").symlink_to(target.name)

    table = sources.sentence_topics(con, tmp_path)

    assert table is not None
    assert sorted(_topic_key(r) for r in table.to_pyarrow().to_pylist()) == _expected_topics(TOPIC_ROWS)


def test_ac1_ac7_sentence_topics_is_none_without_topic_files(tmp_path: Path, con: Any):
    assert sources.sentence_topics(con, tmp_path) is None
    assert sources.sentence_topics(con, tmp_path / "missing") is None
    _write_generation(tmp_path)
    assert sources.sentence_topics(con, tmp_path) is None
    (tmp_path / GEN / "topics").mkdir()
    assert sources.sentence_topics(con, tmp_path) is None


@pytest.mark.parametrize("current", ["garbage", "gen-0009"])
def test_ac1_sentence_topics_is_none_when_current_is_invalid(root: Path, con: Any, current: str):
    (root / generations.CURRENT_FILE).write_text(f"{current}\n")

    assert sources.sentence_topics(con, root) is None


def test_ac1_sentence_topics_ignores_topic_files_outside_the_generation(tmp_path: Path, con: Any):
    _write_generation(tmp_path)
    (tmp_path / "topics").mkdir()
    pq.write_table(_topic_table(TOPIC_ROWS), tmp_path / "topics" / "part.parquet")

    assert sources.sentence_topics(con, tmp_path) is None


# ====================================================================================================================
# AC2: snapshots.replace_topics_dir swaps the corpus-wide topics directory with one rename
# ====================================================================================================================
def test_ac2_replace_topics_dir_writes_hidden_dir_and_links_topics_to_it(tmp_path: Path):
    gen_dir = _write_generation(tmp_path)

    target = snapshots.replace_topics_dir(tmp_path, [TOPIC_ROWS[:2], TOPIC_ROWS[2:]])

    assert target is not None
    assert target.parent == gen_dir
    assert target.name.startswith(".topics-")
    link = gen_dir / generations.TOPICS_DIR
    assert link.is_symlink()
    assert link.resolve() == target.resolve()
    assert len(list(target.glob("*.parquet"))) == 2
    for path in target.glob("*.parquet"):
        assert pq.read_schema(path).names == TOPIC_COLUMNS
    assert _read_topics(tmp_path) == _expected_topics(TOPIC_ROWS)


def test_ac2_replace_topics_dir_skips_empty_batches(tmp_path: Path):
    _write_generation(tmp_path)

    target = snapshots.replace_topics_dir(tmp_path, iter([[], TOPIC_ROWS, []]))

    assert target is not None
    assert len(list(target.glob("*.parquet"))) == 1
    assert _read_topics(tmp_path) == _expected_topics(TOPIC_ROWS)


def test_ac2_d4_replace_topics_dir_keeps_the_previous_target_and_deletes_older_ones(tmp_path: Path):
    gen_dir = _write_generation(tmp_path)
    first = snapshots.replace_topics_dir(tmp_path, [TOPIC_ROWS])
    assert first is not None

    second = snapshots.replace_topics_dir(tmp_path, [NEW_TOPIC_ROWS])

    assert second is not None and second != first
    # D4: the target linked before stays, so a query that resolved the old link can still read it.
    assert first.is_dir()
    assert _tree(first) != {}
    assert set(_hidden_topic_dirs(gen_dir)) == {first, second}
    assert (gen_dir / "topics").resolve() == second.resolve()
    assert _read_topics(tmp_path) == _expected_topics(NEW_TOPIC_ROWS)

    third = snapshots.replace_topics_dir(tmp_path, [TOPIC_ROWS[:1]])

    assert third is not None
    assert not first.exists()
    assert second.is_dir()
    assert set(_hidden_topic_dirs(gen_dir)) == {second, third}
    assert (gen_dir / "topics").resolve() == third.resolve()
    assert _read_topics(tmp_path) == _expected_topics(TOPIC_ROWS[:1])


def test_ac2_ac7_replace_topics_dir_with_zero_rows_swaps_in_an_empty_dir(tmp_path: Path):
    gen_dir = _write_generation(tmp_path)
    first = snapshots.replace_topics_dir(tmp_path, [TOPIC_ROWS])
    assert first is not None

    second = snapshots.replace_topics_dir(tmp_path, [])

    assert second is not None
    assert second.is_dir()
    assert list(second.glob("*.parquet")) == []
    assert first.is_dir(), "D4: the previously linked target is kept"
    assert (gen_dir / "topics").resolve() == second.resolve()
    assert _read_topics(tmp_path) is None


def test_ac2_replace_topics_dir_swaps_the_link_with_a_single_os_replace(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    gen_dir = _write_generation(tmp_path)
    snapshots.replace_topics_dir(tmp_path, [TOPIC_ROWS])
    real_replace = os.replace
    swaps: list[tuple[Path, bool]] = []

    def recording_replace(src: Any, dst: Any, *args: Any, **kwargs: Any) -> None:
        if Path(dst) == gen_dir / "topics":
            swaps.append((Path(src), Path(src).is_symlink()))
        real_replace(src, dst, *args, **kwargs)

    monkeypatch.setattr(os, "replace", recording_replace)

    target = snapshots.replace_topics_dir(tmp_path, [NEW_TOPIC_ROWS])

    assert len(swaps) == 1, swaps
    src, was_symlink = swaps[0]
    assert was_symlink, "the topics link must be swapped by renaming a fully made temporary symlink"
    assert src.parent == gen_dir
    assert not src.exists() and not src.is_symlink()
    assert target is not None and (gen_dir / "topics").resolve() == target.resolve()


class _WriteFailure(OSError):
    pass


def _fail_parquet_writes_after(monkeypatch: pytest.MonkeyPatch, n_ok: int) -> list[int]:
    """Make ``pq.write_table`` raise after ``n_ok`` successful writes; returns the call counter."""
    real_write = pq.write_table
    calls = [0]

    def failing_write(table: Any, where: Any, *args: Any, **kwargs: Any) -> None:
        calls[0] += 1
        if calls[0] > n_ok:
            raise _WriteFailure("disk full")
        real_write(table, where, *args, **kwargs)

    monkeypatch.setattr(pq, "write_table", failing_write)
    return calls


@pytest.mark.parametrize("n_ok", [0, 1])
def test_ac2_failed_replace_keeps_the_previous_topics_and_leaves_no_new_dir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, n_ok: int
):
    gen_dir = _write_generation(tmp_path)
    live = snapshots.replace_topics_dir(tmp_path, [TOPIC_ROWS])
    assert live is not None
    before = _tree(live)
    _fail_parquet_writes_after(monkeypatch, n_ok)

    with pytest.raises(_WriteFailure):
        snapshots.replace_topics_dir(tmp_path, [NEW_TOPIC_ROWS[:1], NEW_TOPIC_ROWS[1:]])

    monkeypatch.undo()
    assert _hidden_topic_dirs(gen_dir) == [live]
    assert (gen_dir / "topics").is_symlink()
    assert (gen_dir / "topics").resolve() == live.resolve()
    assert _tree(live) == before
    assert _read_topics(tmp_path) == _expected_topics(TOPIC_ROWS)
    assert sorted(p.name for p in gen_dir.iterdir() if p.name not in ("annotations",)) == sorted(["topics", live.name])


def test_ac2_failed_first_replace_leaves_no_topics(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    gen_dir = _write_generation(tmp_path)
    _fail_parquet_writes_after(monkeypatch, 1)

    with pytest.raises(_WriteFailure):
        snapshots.replace_topics_dir(tmp_path, [TOPIC_ROWS[:2], TOPIC_ROWS[2:]])

    monkeypatch.undo()
    assert _hidden_topic_dirs(gen_dir) == []
    assert not (gen_dir / "topics").exists() and not (gen_dir / "topics").is_symlink()
    assert _read_topics(tmp_path) is None


def test_ac2_replace_topics_dir_without_a_generation_writes_nothing(tmp_path: Path):
    assert snapshots.replace_topics_dir(tmp_path, [TOPIC_ROWS]) is None
    assert list(tmp_path.iterdir()) == []


def test_ac2_replace_topics_dir_with_current_naming_a_missing_generation_writes_nothing(tmp_path: Path):
    generations.write_current(tmp_path, "gen-0007")

    assert snapshots.replace_topics_dir(tmp_path, [TOPIC_ROWS]) is None
    assert [p.name for p in tmp_path.iterdir()] == [generations.CURRENT_FILE]


TOPICS_TARGET = re.compile(r"\.?topics-[0-9a-f]{32}")


def _topics_link_tmp_files(gen_dir: Path) -> list[str]:
    return sorted(p.name for p in gen_dir.iterdir() if p.name.startswith(".topics-link-"))


def test_ac2_t2_failed_link_swap_keeps_the_live_link_and_leaves_nothing_behind(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    gen_dir = _write_generation(tmp_path)
    live = snapshots.replace_topics_dir(tmp_path, [TOPIC_ROWS])
    assert live is not None
    before = _tree(live)
    real_replace = os.replace

    def failing_swap(src: Any, dst: Any, *args: Any, **kwargs: Any) -> None:
        if Path(dst) == gen_dir / generations.TOPICS_DIR:
            raise _WriteFailure("rename failed")
        real_replace(src, dst, *args, **kwargs)

    monkeypatch.setattr(os, "replace", failing_swap)

    with pytest.raises(_WriteFailure):
        snapshots.replace_topics_dir(tmp_path, [NEW_TOPIC_ROWS])

    monkeypatch.undo()
    assert _topics_link_tmp_files(gen_dir) == []
    assert _hidden_topic_dirs(gen_dir) == [live]
    assert (gen_dir / "topics").is_symlink()
    assert (gen_dir / "topics").resolve() == live.resolve()
    assert _tree(live) == before
    assert _read_topics(tmp_path) == _expected_topics(TOPIC_ROWS)


def _replace_twice(tmp_path: Path) -> None:
    """Two replaces: with D4, the second deletes the target linked before the first, if it is a topics target."""
    snapshots.replace_topics_dir(tmp_path, [TOPIC_ROWS])
    snapshots.replace_topics_dir(tmp_path, [NEW_TOPIC_ROWS])


def test_ac2_t3_replace_never_deletes_a_previous_link_target_named_annotations(tmp_path: Path):
    gen_dir = _write_generation(tmp_path)
    annotations_before = _tree(gen_dir / "annotations")
    (gen_dir / "topics").symlink_to("annotations", target_is_directory=True)

    _replace_twice(tmp_path)

    assert (gen_dir / "annotations").is_dir()
    assert _tree(gen_dir / "annotations") == annotations_before
    assert _read_topics(tmp_path) == _expected_topics(NEW_TOPIC_ROWS)


@pytest.mark.parametrize("absolute", [True, False], ids=["absolute", "relative"])
def test_ac2_t3_replace_never_deletes_a_previous_link_target_outside_the_generation(tmp_path: Path, absolute: bool):
    gen_dir = _write_generation(tmp_path)
    # A topics-like directory in another generation: its name matches, but it is not in this generation.
    other = _write_generation(tmp_path, "gen-0002", current=False) / f"topics-{'a' * 32}"
    other.mkdir()
    pq.write_table(_topic_table(TOPIC_ROWS), other / "part.parquet")
    other_before = _tree(other)
    link_to = str(other) if absolute else f"../gen-0002/{other.name}"
    (gen_dir / "topics").symlink_to(link_to, target_is_directory=True)

    _replace_twice(tmp_path)

    assert other.is_dir()
    assert _tree(other) == other_before
    assert _read_topics(tmp_path) == _expected_topics(NEW_TOPIC_ROWS)


def test_ac2_t3_replace_never_deletes_a_previous_link_target_outside_the_root(tmp_path: Path):
    root = tmp_path / "analytics"
    gen_dir = _write_generation(root)
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "keep.txt").write_text("keep")
    (gen_dir / "topics").symlink_to(outside, target_is_directory=True)

    _replace_twice(root)

    assert (outside / "keep.txt").read_text() == "keep"


def _link_topics_cases(gen_dir: Path) -> list[Path]:
    other_gen = gen_dir.parent / "gen-0002"
    other = other_gen / f"topics-{'b' * 32}"
    other.mkdir(parents=True)
    return [
        Path(".."),
        gen_dir / "annotations",
        gen_dir / "..",
        other,
        other_gen / f".topics-{'c' * 32}",
        gen_dir / "topics-notahexuuid",
        gen_dir / f"topics-{'d' * 31}",
        gen_dir / f"topics-{'E' * 32}",
        gen_dir / f"xtopics-{'f' * 32}",
    ]


@pytest.mark.parametrize("case", range(9))
def test_ac2_t3_link_topics_dir_rejects_targets_that_are_not_topics_dirs_of_the_generation(tmp_path: Path, case: int):
    gen_dir = _write_generation(tmp_path)
    live = snapshots.replace_topics_dir(tmp_path, [TOPIC_ROWS])
    assert live is not None
    target = _link_topics_cases(gen_dir)[case]
    if target.parent == gen_dir and not target.exists():
        target.mkdir()
    before = _tree(tmp_path)
    entries = sorted(p.name for p in gen_dir.iterdir())

    with pytest.raises(ValueError):
        snapshots.link_topics_dir(gen_dir, target)

    assert _tree(tmp_path) == before
    assert sorted(p.name for p in gen_dir.iterdir()) == entries
    assert (gen_dir / "topics").resolve() == live.resolve()


@pytest.mark.parametrize("hidden", [True, False])
def test_ac2_t3_link_topics_dir_accepts_a_topics_dir_of_the_generation(tmp_path: Path, hidden: bool):
    gen_dir = _write_generation(tmp_path)
    target = gen_dir / f"{'.' if hidden else ''}topics-{'0123456789abcdef' * 2}"
    target.mkdir()

    snapshots.link_topics_dir(gen_dir, target)

    assert (gen_dir / "topics").resolve() == target.resolve()


def test_d2_current_generation_dir_reads_current_once(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    gen_dir = _write_generation(tmp_path)
    real_read = generations.read_current
    reads: list[Path] = []

    def counting_read(root: Path) -> str | None:
        reads.append(root)
        return real_read(root)

    def no_annotations_dir(_root: Path) -> Path | None:
        raise AssertionError("current_generation_dir must read CURRENT itself, once")

    monkeypatch.setattr(generations, "read_current", counting_read)
    monkeypatch.setattr(generations, "current_annotations_dir", no_annotations_dir)

    assert generations.current_generation_dir(tmp_path) == gen_dir
    assert reads == [tmp_path]

    reads.clear()
    generations.write_current(tmp_path, "gen-0009")
    assert generations.current_generation_dir(tmp_path) is None
    assert len(reads) == 1

    reads.clear()
    assert generations.current_generation_dir(tmp_path / "empty") is None
    assert len(reads) <= 1


# ====================================================================================================================
# AC2 / AC8: export.sentence_topic_rows against a fake AsyncSession (mocked Postgres rows)
# ====================================================================================================================
def _sql(stmt: Any) -> str:
    return " ".join(str(stmt.compile(dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True})).split())


def _in_clause(sql: str) -> set[str]:
    match = re.search(r"\bIN \(((?:'(?:[^']|'')*'(?:, )?)*)\)", sql)
    assert match is not None, f"no IN clause on the batch documents: {sql}"
    return {v.replace("''", "'") for v in re.findall(r"'((?:[^']|'')*)'", match.group(1))}


class _Rows:
    def __init__(self, rows: list[Any]) -> None:
        self._rows = rows

    def all(self) -> list[Any]:
        return list(self._rows)

    def __iter__(self):
        return iter(list(self._rows))

    def first(self) -> Any:
        return self._rows[0] if self._rows else None


class _ResultRow(tuple):
    _mapping: dict[str, Any]

    def __new__(cls, mapping: dict[str, Any]) -> "_ResultRow":
        row = super().__new__(cls, tuple(mapping.values()))
        row._mapping = dict(mapping)
        return row

    def __getattr__(self, name: str) -> Any:
        try:
            return self._mapping[name]
        except KeyError:
            raise AttributeError(name) from None

    def _asdict(self) -> dict[str, Any]:
        return dict(self._mapping)


class _Result:
    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self._rows = rows

    def mappings(self) -> _Rows:
        return _Rows([dict(r) for r in self._rows])

    def all(self) -> list[_ResultRow]:
        return [_ResultRow(r) for r in self._rows]

    def fetchall(self) -> list[_ResultRow]:
        return self.all()

    def scalars(self) -> _Rows:
        return _Rows([next(iter(r.values())) for r in self._rows])

    def __iter__(self):
        return iter(self.all())


class TopicSession:
    """Fake ``AsyncSession`` answering the topic assignment and document id queries like Postgres would.

    ``assignments`` holds ``(document_id, sentence_id, topic_id)`` rows of ``sentence_topics`` and ``topics`` maps a
    topic id to its name. Each answer row is keyed by the statement's own column labels. ``fail_topics`` makes the topic
    query raise a database error.
    """

    def __init__(
        self,
        assignments: Sequence[tuple[str, str, int]],
        topics: dict[int, str],
        document_ids: Sequence[str] | None = None,
        *,
        fail_topics: bool = False,
        statements: list[str] | None = None,
        stmts: list[Any] | None = None,
        gate: asyncio.Event | None = None,
        entered: asyncio.Event | None = None,
    ) -> None:
        self.gate = gate
        self.entered = entered
        self.assignments = list(assignments)
        self.topics = topics
        self.document_ids = sorted(document_ids if document_ids is not None else {d for d, _, _ in assignments})
        self.fail_topics = fail_topics
        self.statements = statements if statements is not None else []
        self.stmts = stmts if stmts is not None else []

    def _document_ids(self, sql: str) -> list[str]:
        after = re.search(r"documents\.id > '((?:[^']|'')*)'", sql)
        ids = [d for d in self.document_ids if after is None or d > after.group(1).replace("''", "'")]
        limit = re.search(r"LIMIT (\d+)", sql)
        return ids[: int(limit.group(1))] if limit else ids

    def _answer(self, stmt: Any) -> list[dict[str, Any]]:
        sql = _sql(stmt)
        self.statements.append(sql)
        self.stmts.append(stmt)
        if "sentence_topics" in sql:
            if self.fail_topics:
                raise OperationalError(sql, {}, Exception("connection lost"))
            wanted = _in_clause(sql)
            labels = list(stmt.selected_columns.keys())
            records = [
                {"document_id": d, "sentence_id": s, "topic_id": t, "topic_name": self.topics[t]}
                for d, s, t in self.assignments
                if d in wanted
            ]
            return [{label: r[label] for label in labels} for r in records]
        if "FROM documents" in sql:
            return [{"id": d} for d in self._document_ids(sql)]
        raise AssertionError(f"unexpected statement: {sql}")

    async def execute(self, stmt: Any, *_a: Any, **_kw: Any) -> _Result:
        if self.gate is not None and "sentence_topics" in _sql(stmt):
            # T4: the topic read blocks until the test opens the gate.
            if self.entered is not None:
                self.entered.set()
            await self.gate.wait()
        return _Result(self._answer(stmt))

    async def scalars(self, stmt: Any, *_a: Any, **_kw: Any) -> _Rows:
        return _Rows([next(iter(r.values())) for r in self._answer(stmt)])

    async def scalar(self, stmt: Any, *_a: Any, **_kw: Any) -> Any:
        sql = _sql(stmt)
        self.statements.append(sql)
        if "count(" in sql.lower():
            return len(self.document_ids)
        raise AssertionError(f"unexpected scalar statement: {sql}")

    async def stream(self, stmt: Any, *_a: Any, **_kw: Any) -> Any:
        raise AssertionError("read one batch with execute, not a server-side cursor")


@pytest.mark.anyio
async def test_ac2_export_sentence_topic_rows_returns_rows_keyed_by_the_topic_schema():
    session = TopicSession([*ASSIGNMENTS, ("d9", "s0", 4)], TOPICS)

    rows = await export.sentence_topic_rows(session, ["d1", "d2"])  # type: ignore[arg-type]

    assert all(list(r.keys()) == TOPIC_COLUMNS for r in rows)
    assert sorted(_topic_key(r) for r in rows) == _expected_topics([r for r in TOPIC_ROWS if r["document_id"] != "d3"])
    assert all(isinstance(r["topic_id"], int) for r in rows)


@pytest.mark.anyio
async def test_ac2_export_sentence_topic_rows_joins_topics_for_the_batch_documents():
    stmts: list[Any] = []
    session = TopicSession(ASSIGNMENTS, TOPICS, stmts=stmts)

    await export.sentence_topic_rows(session, ["d1", "d'2"])  # type: ignore[arg-type]

    (sql,) = session.statements
    assert "FROM sentence_topics" in sql
    assert re.search(
        r"JOIN topics ON (topics\.id = sentence_topics\.topic_id|sentence_topics\.topic_id = topics\.id)", sql
    ), sql
    assert re.search(r"sentence_topics\.document_id IN \(", sql), sql
    assert _in_clause(sql) == {"d1", "d'2"}
    assert "topics.name" in sql
    assert "LIMIT" not in sql and "OFFSET" not in sql
    assert list(stmts[0].selected_columns.keys()) == TOPIC_COLUMNS


@pytest.mark.anyio
async def test_ac2_postgres_annotation_source_reads_topic_rows_in_a_short_lived_session(
    monkeypatch: pytest.MonkeyPatch,
):
    opened: list[int] = []
    state = {"open": 0}

    @asynccontextmanager
    async def factory() -> AsyncIterator[Any]:
        state["open"] += 1
        opened.append(1)
        try:
            yield object()
        finally:
            state["open"] -= 1

    calls: list[tuple[list[str], int]] = []

    async def sentence_topic_rows(_session: Any, document_ids: list[str]) -> list[Row]:
        calls.append((list(document_ids), state["open"]))
        return [dict(r) for r in TOPIC_ROWS if r["document_id"] in document_ids]

    monkeypatch.setattr(export, "sentence_topic_rows", sentence_topic_rows)
    source = rebuild.PostgresAnnotationSource(factory)

    rows = await source.sentence_topic_rows(["d2"])

    assert sorted(_topic_key(r) for r in rows) == _expected_topics([r for r in TOPIC_ROWS if r["document_id"] == "d2"])
    assert calls == [(["d2"], 1)]
    assert len(opened) == 1
    assert state["open"] == 0


# ====================================================================================================================
# AC2: every rebuild writes the new generation's topics before switching CURRENT
# ====================================================================================================================
class SourceFailure(RuntimeError):
    pass


class TopicSource:
    """In-memory ``AnnotationSource`` over the fixture rows and topic rows, in document id order."""

    def __init__(
        self,
        topic_rows: Sequence[Row] = NEW_TOPIC_ROWS,
        *,
        extra_documents: Sequence[str] = (),
        fail_topics_on_batch: int | None = None,
    ) -> None:
        self.annotations = [
            {
                "annotation_id": f"pg-a{i}",
                "document_id": d,
                "sentence_id": s,
                "type": "entity",
                "value": f"v{i}",
                "mapping": m,
                "content": f"v{i}",
                "normalized": f"v{i}",
                "metadata_json": "{}",
                "source": None,
            }
            for i, (d, s, m) in enumerate(ANNOTATIONS)
        ]
        self.topic_rows = [dict(r) for r in topic_rows]
        self.document_ids = sorted({d for d, _ in DOCUMENTS} | set(extra_documents))
        self.fail_topics_on_batch = fail_topics_on_batch
        self.topic_requests: list[list[str]] = []

    async def document_id_batches(self, batch_size: int) -> AsyncIterator[list[str]]:
        for start in range(0, len(self.document_ids), batch_size):
            yield self.document_ids[start : start + batch_size]

    async def annotation_rows(self, document_ids: list[str]) -> list[Row]:
        return [dict(r) for r in self.annotations if r["document_id"] in set(document_ids)]

    async def document_rows(self, document_ids: list[str]) -> list[Row]:
        return [{"document_id": d, "metadata_json": json.dumps(m)} for d, m in DOCUMENTS if d in set(document_ids)]

    async def sentence_rows(self, document_ids: list[str]) -> list[Row]:
        return [
            {"document_id": d, "sentence_id": s, "metadata_json": json.dumps(m)}
            for d, s, m in SENTENCES
            if d in set(document_ids)
        ]

    async def sentence_topic_rows(self, document_ids: list[str]) -> list[Row]:
        self.topic_requests.append(list(document_ids))
        if self.fail_topics_on_batch == len(self.topic_requests):
            raise SourceFailure("postgres failed reading topics")
        return [dict(r) for r in self.topic_rows if r["document_id"] in set(document_ids)]

    async def document_count(self) -> int:
        return len(self.document_ids)


def _rebuild_root(tmp_path: Path) -> Path:
    """A root whose current generation ``gen-0001`` holds the fixture rows and the ``TOPIC_ROWS`` topics."""
    root = tmp_path / "analytics"
    _write_generation(root)
    _write_topics(root, TOPIC_ROWS)
    return root


@pytest.mark.anyio
async def test_ac2_rebuild_writes_the_new_generation_topics(tmp_path: Path):
    root = _rebuild_root(tmp_path)
    old_gen_tree = _tree(root / GEN)
    rows = [*NEW_TOPIC_ROWS, {"document_id": "d2", "sentence_id": "s0", "topic_id": 9, "topic_name": "Economy"}]
    source = TopicSource(rows)

    name = await rebuild.rebuild_generation(root, source, 1)

    assert name == "gen-0002"
    assert generations.read_current(root) == "gen-0002"
    assert _read_topics(root) == _expected_topics(rows)
    # One topic read per batch, with that batch's documents.
    assert source.topic_requests == [["d1"], ["d2"], ["d3"]]
    # The previous generation's topics are left as they were.
    assert _tree(root / GEN) == old_gen_tree


@pytest.mark.anyio
async def test_ac2_ac7_rebuild_with_no_topic_rows_leaves_no_topic_items(tmp_path: Path):
    root = _rebuild_root(tmp_path)

    await rebuild.rebuild_generation(root, TopicSource([]), 2)

    assert generations.read_current(root) == "gen-0002"
    assert _read_topics(root) is None
    body = _ok(root, COUNTS_URL, [("category", "topic"), ("unit", "sentence")])
    assert body == EMPTY_PAGE


@pytest.mark.anyio
async def test_ac2_rebuild_does_not_filter_topic_rows_of_staged_documents(tmp_path: Path):
    root = _rebuild_root(tmp_path)
    staged = root / "_staging" / "job_id=7" / "batch-0.parquet"
    staged.parent.mkdir(parents=True)
    pq.write_table(_annotation_table([("d2", "s0", "entity:person")]), staged)

    await rebuild.rebuild_generation(root, TopicSource(TOPIC_ROWS), 2)

    assert _read_topics(root) == _expected_topics(TOPIC_ROWS)


@pytest.mark.anyio
@pytest.mark.parametrize("batch", [1, 2])
async def test_ac2_rebuild_failing_to_read_topics_fails_and_keeps_the_previous_generation(tmp_path: Path, batch: int):
    root = _rebuild_root(tmp_path)
    before = _tree(root)

    with pytest.raises(SourceFailure):
        await rebuild.rebuild_generation(root, TopicSource(fail_topics_on_batch=batch), 2)

    assert not (root / "gen-0002").exists()
    assert generations.read_current(root) == GEN
    assert _tree(root) == before
    assert _read_topics(root) == _expected_topics(TOPIC_ROWS)


@pytest.mark.anyio
async def test_ac2_rebuild_failing_to_write_topics_fails_and_keeps_the_previous_generation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    root = _rebuild_root(tmp_path)
    before = _tree(root)
    real_write = pq.write_table

    def failing_write(table: Any, where: Any, *args: Any, **kwargs: Any) -> None:
        if "topic_id" in table.schema.names:
            raise _WriteFailure("disk full")
        real_write(table, where, *args, **kwargs)

    monkeypatch.setattr(pq, "write_table", failing_write)

    with pytest.raises(_WriteFailure):
        await rebuild.rebuild_generation(root, TopicSource(), 2)

    monkeypatch.undo()
    assert not (root / "gen-0002").exists()
    assert generations.read_current(root) == GEN
    assert _tree(root) == before
    assert _read_topics(root) == _expected_topics(TOPIC_ROWS)


@pytest.mark.anyio
async def test_ac2_t1_rebuild_links_topics_then_replaces_keep_its_dir_for_one_more_replace(tmp_path: Path):
    root = _rebuild_root(tmp_path)

    name = await rebuild.rebuild_generation(root, TopicSource(TOPIC_ROWS), 2)

    gen_dir = root / name
    link = gen_dir / generations.TOPICS_DIR
    assert link.is_symlink()
    rebuilt = Path(os.path.realpath(link))
    assert rebuilt.parent == gen_dir.resolve()
    assert re.fullmatch(r"topics-[0-9a-f]{32}", rebuilt.name), rebuilt.name
    assert _read_topics(root) == _expected_topics(TOPIC_ROWS)

    first = snapshots.replace_topics_dir(root, [NEW_TOPIC_ROWS])

    assert first is not None
    assert first.parent == gen_dir and first.name.startswith(".topics-")
    assert link.resolve() == first.resolve()
    assert rebuilt.is_dir(), "D4: the rebuild's directory is the previous target and is kept"
    assert _read_topics(root) == _expected_topics(NEW_TOPIC_ROWS)

    second = snapshots.replace_topics_dir(root, [TOPIC_ROWS[:1]])

    assert second is not None
    assert not rebuilt.exists()
    assert first.is_dir()
    assert link.resolve() == second.resolve()
    assert _read_topics(root) == _expected_topics(TOPIC_ROWS[:1])


# ====================================================================================================================
# AC2: on_annotation_job_complete replaces the topics directory after topic finalization, under the analytics lock
# ====================================================================================================================
class _LockRecorder:
    """Fake ``RedisAsyncClient`` handing out locks that record their name, timeout and the topics link at each step."""

    def __init__(self, order: list[str], observe: Callable[[], Any]) -> None:
        self.order = order
        self.observe = observe
        self.lock_calls: list[tuple[tuple[Any, ...], dict[str, Any]]] = []
        self.observed: list[tuple[str, Any]] = []
        self.held = 0
        self.extend_calls: list[tuple[tuple[Any, ...], dict[str, Any]]] = []
        self.fail_release_for: set[int] = set()
        """Indexes (in ``lock_calls`` order) of the locks whose ``release`` raises after releasing."""

    async def __aenter__(self) -> "_LockRecorder":
        return self

    async def __aexit__(self, *_exc: object) -> bool:
        return False

    def lock(self, *args: Any, **kwargs: Any) -> Any:
        self.lock_calls.append((args, kwargs))
        recorder = self
        index = len(self.lock_calls) - 1

        class _Lock:
            async def acquire(self, *_a: Any, **_kw: Any) -> bool:
                recorder.held += 1
                recorder.order.append("acquire")
                recorder.observed.append(("acquire", recorder.observe()))
                return True

            async def release(self) -> None:
                recorder.held -= 1
                recorder.order.append("release")
                recorder.observed.append(("release", recorder.observe()))
                if index in recorder.fail_release_for:
                    raise RuntimeError("cannot release a lock that is no longer owned")

            async def extend(self, *args: Any, **kwargs: Any) -> bool:
                recorder.extend_calls.append((args, kwargs))
                recorder.order.append("extend")
                return True

            async def __aenter__(self) -> "_Lock":
                await self.acquire()
                return self

            async def __aexit__(self, *_exc: object) -> bool:
                await self.release()
                return False

        return _Lock()

    async def enqueue(self, *_a: Any, **_kw: Any) -> int:
        return 1

    async def subscribe(self, *_a: Any, **_kw: Any) -> Any:
        class _PubSub:
            async def get_message(self, **_kw: Any) -> None:
                return None

            async def unsubscribe(self, *_a: Any) -> None:
                return None

            async def aclose(self) -> None:
                return None

        return _PubSub()


def _job(job_id: int = 77, type_: JobType = JobType.Annotation) -> Job:
    now = datetime.datetime(2026, 12, 1, 12, 0, tzinfo=datetime.timezone.utc)
    return Job(
        id=job_id,
        name=f"Job {job_id}",
        status=JobStatus.Running,
        type_=type_,
        user_id="u-1",
        total=0,
        completed=0,
        failed=0,
        metadata_json={},
        created_at=now,
        started_at=now,
    )


class CompleteHarness:
    """Drives ``on_annotation_job_complete`` with a real analytics root and fake Redis, Postgres and job repository."""

    def __init__(
        self,
        monkeypatch: pytest.MonkeyPatch,
        tmp_path: Path,
        *,
        job_type: JobType | None = JobType.Annotation,
        fail_topics: bool = False,
    ) -> None:
        self.root = tmp_path / "analytics"
        self.gen_dir = _write_generation(self.root)
        self.order: list[str] = []
        self.redis = _LockRecorder(self.order, self._observe)
        self.logger = MagicMock(name="logger")
        self.statements: list[str] = []
        self.fail_topics = fail_topics
        self.updates: list[Any] = []
        self.gate: asyncio.Event | None = None
        self.entered: asyncio.Event | None = None
        job = _job(type_=job_type) if job_type is not None else None

        @asynccontextmanager
        async def fake_db_ctx(*_a: Any, **_kw: Any) -> AsyncIterator[Any]:
            yield TopicSession(
                ASSIGNMENTS,
                TOPICS,
                [d for d, _ in DOCUMENTS],
                fail_topics=self.fail_topics,
                statements=self.statements,
                gate=self.gate,
                entered=self.entered,
            )

        async def fake_update(request: Any) -> Job:
            self.updates.append(request)
            self.order.append("completed")
            return _job()

        repo = AsyncMock(name="JobRepository")
        repo.get.return_value = job
        repo.update.side_effect = fake_update

        async def fake_finalize(*_a: Any, **_kw: Any) -> None:
            self.order.append("finalize")

        def fake_publish(*_a: Any) -> None:
            self.order.append("publish")

        self.publish_snapshot = MagicMock(name="publish_job_snapshot", side_effect=fake_publish)
        self.finalize = AsyncMock(name="_finalize_topics", side_effect=fake_finalize)

        monkeypatch.setattr(config, "root_dir", tmp_path)
        monkeypatch.setattr(config, "analytics_rebuild_batch_size", 2)
        monkeypatch.setattr(config, "topic_model_finalize_timeout", 0.0)
        monkeypatch.setattr(annotation_app, "RedisAsyncClient", lambda *_a, **_kw: self.redis)
        monkeypatch.setattr(annotation_app, "create_indexes", AsyncMock())
        monkeypatch.setattr(annotation_app, "publish_job_snapshot", self.publish_snapshot)
        monkeypatch.setattr(annotation_app, "_finalize_topics", self.finalize)
        monkeypatch.setattr(annotation_app, "async_db_session", fake_db_ctx)
        monkeypatch.setattr(annotation_app, "JobRepository", lambda _s: repo)
        monkeypatch.setattr(annotation_app, "publish_event", AsyncMock(return_value=1))
        monkeypatch.setattr(annotation_app, "get_local_logger", lambda: self.logger)
        assert config.analytics_data_dir == self.root

    def _observe(self) -> str | None:
        link = self.gen_dir / "topics"
        return os.path.realpath(link) if link.exists() else None

    async def run(self) -> None:
        await asyncio.wait_for(annotation_app.on_annotation_job_complete(JobCompleteEvent(job_id=77)), timeout=10)

    def errors_logged(self) -> bool:
        return self.logger.error.called or self.logger.exception.called


async def _publish_topics(logger: Any, job_id: int) -> None:
    """Call ``annotation._publish_topics_snapshot`` (module-private, so read by name)."""
    await getattr(annotation_app, "_publish_topics_snapshot")(logger, job_id)


def _lock_names(h: CompleteHarness) -> list[tuple[Any, Any, Any]]:
    return [
        (args[0] if args else kwargs.get("name"), kwargs.get("timeout"), kwargs.get("blocking_timeout", "unset"))
        for args, kwargs in h.redis.lock_calls
    ]


@pytest.mark.anyio
async def test_ac2_job_complete_writes_topics_after_finalize_under_the_analytics_lock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    h = CompleteHarness(monkeypatch, tmp_path)

    await h.run()

    assert _read_topics(h.root) == _expected_topics(TOPIC_ROWS)
    # Publish under the lock, finalize, then the topics write under the lock again, then the job is completed.
    assert h.order == [
        "acquire",
        "publish",
        "release",
        "finalize",
        "acquire",
        "extend",
        "extend",
        "release",
        "completed",
    ], h.order
    assert _lock_names(h) == [(rebuild.ANALYTICS_LOCK_KEY, rebuild.LOCK_TIMEOUT, None)] * 2
    topics_acquire, topics_release = h.redis.observed[2], h.redis.observed[3]
    assert topics_acquire == ("acquire", None), "the topics must not be written before the lock is held"
    assert topics_release[0] == "release" and topics_release[1] is not None, "topics are written while the lock is held"
    assert h.redis.held == 0
    assert not h.errors_logged()
    assert any("sentence_topics" in sql for sql in h.statements)


@pytest.mark.anyio
async def test_ac2_job_complete_replaces_the_previous_topics_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    h = CompleteHarness(monkeypatch, tmp_path)
    old = snapshots.replace_topics_dir(h.root, [NEW_TOPIC_ROWS])
    assert old is not None

    await h.run()

    assert _read_topics(h.root) == _expected_topics(TOPIC_ROWS)
    # D4: the previously linked target is kept until the next replace.
    assert old.is_dir()
    hidden = _hidden_topic_dirs(h.gen_dir)
    assert len(hidden) == 2 and old in hidden
    assert (h.gen_dir / "topics").resolve() != old.resolve()


@pytest.mark.anyio
async def test_ac2_job_complete_topics_read_failure_is_logged_and_keeps_the_previous_dir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    h = CompleteHarness(monkeypatch, tmp_path, fail_topics=True)
    old = snapshots.replace_topics_dir(h.root, [NEW_TOPIC_ROWS])
    assert old is not None

    await h.run()

    assert h.errors_logged()
    assert _read_topics(h.root) == _expected_topics(NEW_TOPIC_ROWS)
    assert _hidden_topic_dirs(h.gen_dir) == [old]
    assert h.redis.held == 0, "the analytics lock must be released after a failed topics write"
    assert h.order[-1] == "completed"


@pytest.mark.anyio
async def test_ac2_job_complete_topics_write_failure_is_logged_and_keeps_the_previous_dir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    h = CompleteHarness(monkeypatch, tmp_path)
    old = snapshots.replace_topics_dir(h.root, [NEW_TOPIC_ROWS])
    assert old is not None
    _fail_parquet_writes_after(monkeypatch, 0)

    await h.run()

    assert h.errors_logged()
    assert _hidden_topic_dirs(h.gen_dir) == [old]
    assert (h.gen_dir / "topics").resolve() == old.resolve()
    assert h.redis.held == 0
    assert h.order[-1] == "completed"


@pytest.mark.anyio
async def test_ac2_job_complete_survives_redis_being_down_for_the_topics_write(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    h = CompleteHarness(monkeypatch, tmp_path)
    old = snapshots.replace_topics_dir(h.root, [NEW_TOPIC_ROWS])
    assert old is not None

    def broken_redis(*_a: Any, **_kw: Any) -> Any:
        raise ConnectionError("redis unavailable")

    monkeypatch.setattr(annotation_app, "RedisAsyncClient", broken_redis)

    await _publish_topics(h.logger, 77)

    assert h.errors_logged()
    assert _read_topics(h.root) == _expected_topics(NEW_TOPIC_ROWS)


def _extend_args(call: tuple[tuple[Any, ...], dict[str, Any]]) -> tuple[Any, Any]:
    args, kwargs = call
    timeout = args[0] if args else kwargs.get("additional_time", kwargs.get("timeout"))
    return timeout, kwargs.get("replace_ttl")


@pytest.mark.anyio
@pytest.mark.parametrize(("batch_size", "batches"), [(1, 3), (2, 2), (3, 1)])
async def test_ac2_t4_topics_write_extends_the_lock_once_per_batch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, batch_size: int, batches: int
):
    h = CompleteHarness(monkeypatch, tmp_path)
    monkeypatch.setattr(config, "analytics_rebuild_batch_size", batch_size)

    await _publish_topics(h.logger, 77)

    assert [_extend_args(c) for c in h.redis.extend_calls] == [(rebuild.LOCK_TIMEOUT, True)] * batches
    assert h.order == ["acquire", *["extend"] * batches, "release"], h.order
    assert _read_topics(h.root) == _expected_topics(TOPIC_ROWS)


@pytest.mark.anyio
async def test_ac2_t4_lock_release_failure_is_logged_and_the_job_still_completes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    h = CompleteHarness(monkeypatch, tmp_path)
    h.redis.fail_release_for = {1}

    await h.run()

    assert h.errors_logged()
    assert _read_topics(h.root) == _expected_topics(TOPIC_ROWS)
    assert h.order[-1] == "completed"
    assert len(h.updates) == 1


def _logged_text(logger: MagicMock) -> str:
    calls = [*logger.error.call_args_list, *logger.exception.call_args_list, *logger.warning.call_args_list]
    return " ".join(" ".join(str(a) for a in call.args) for call in calls)


@pytest.mark.anyio
async def test_ac2_t4_lock_release_failure_does_not_mask_the_topics_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    h = CompleteHarness(monkeypatch, tmp_path, fail_topics=True)
    old = snapshots.replace_topics_dir(h.root, [NEW_TOPIC_ROWS])
    assert old is not None
    h.redis.fail_release_for = {1}

    await h.run()

    assert "OperationalError" in _logged_text(h.logger), _logged_text(h.logger)
    assert _read_topics(h.root) == _expected_topics(NEW_TOPIC_ROWS)
    assert (h.gen_dir / "topics").resolve() == old.resolve()
    assert h.order[-1] == "completed"


async def _settled(condition: Callable[[], bool], timeout: float = 3.0) -> bool:
    deadline = asyncio.get_running_loop().time() + timeout
    while not condition():
        if asyncio.get_running_loop().time() > deadline:
            return False
        await asyncio.sleep(0.01)
    # Stay settled for a moment, so a worker thread finishing late is caught.
    await asyncio.sleep(0.2)
    return condition()


@pytest.mark.anyio
async def test_ac2_t4_cancelling_the_topics_write_keeps_the_previous_topics_and_releases_the_lock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    h = CompleteHarness(monkeypatch, tmp_path)
    old = snapshots.replace_topics_dir(h.root, [NEW_TOPIC_ROWS])
    assert old is not None
    h.gate = asyncio.Event()
    h.entered = asyncio.Event()

    task = asyncio.create_task(_publish_topics(h.logger, 77))
    try:
        await asyncio.wait_for(h.entered.wait(), timeout=5)
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await asyncio.wait_for(task, timeout=5)
    finally:
        # Never leave the fake Postgres read blocked; a write that ignored the cancellation now finishes.
        h.gate.set()

    def unchanged() -> bool:
        link = h.gen_dir / "topics"
        return (
            _hidden_topic_dirs(h.gen_dir) == [old]
            and _topics_link_tmp_files(h.gen_dir) == []
            and link.is_symlink()
            and link.resolve() == old.resolve()
        )

    assert await _settled(unchanged), sorted(p.name for p in h.gen_dir.iterdir())
    assert _read_topics(h.root) == _expected_topics(NEW_TOPIC_ROWS)
    assert h.redis.held == 0, "the analytics lock must be released when the topics write is cancelled"
    assert h.order.count("acquire") == h.order.count("release") == 1


def _patch_topics_snapshot(monkeypatch: pytest.MonkeyPatch, h: CompleteHarness) -> AsyncMock:
    async def fake_topics(*_a: Any, **_kw: Any) -> None:
        h.order.append("topics")

    mock = AsyncMock(name="_publish_topics_snapshot", side_effect=fake_topics)
    # No raising=False: the handler must call a module-level ``_publish_topics_snapshot``.
    monkeypatch.setattr(annotation_app, "_publish_topics_snapshot", mock)
    return mock


@pytest.mark.anyio
async def test_ac2_job_complete_calls_publish_topics_snapshot_right_after_finalize(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    h = CompleteHarness(monkeypatch, tmp_path)
    topics = _patch_topics_snapshot(monkeypatch, h)

    await h.run()

    assert [m for m in h.order if m in ("publish", "finalize", "topics", "completed")] == [
        "publish",
        "finalize",
        "topics",
        "completed",
    ]
    topics.assert_awaited_once()
    call = topics.await_args
    assert call is not None
    assert call.args[1:] == (77,) or call.kwargs.get("job_id") == 77


@pytest.mark.anyio
async def test_ac2_reannotation_job_complete_does_not_write_topics(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    h = CompleteHarness(monkeypatch, tmp_path, job_type=JobType.Reannotation)
    topics = _patch_topics_snapshot(monkeypatch, h)
    monkeypatch.setattr(annotation_app, "_schedule_rebuild", lambda *_a, **_kw: None)

    await h.run()

    topics.assert_not_awaited()
    h.finalize.assert_not_awaited()


@pytest.mark.anyio
async def test_ac2_unloaded_job_complete_does_not_write_topics(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    h = CompleteHarness(monkeypatch, tmp_path, job_type=None)
    topics = _patch_topics_snapshot(monkeypatch, h)

    await h.run()

    topics.assert_not_awaited()
    h.finalize.assert_not_awaited()


# ====================================================================================================================
# AC3: topic is an implemented category with units sentence and document; key and unit=mention are 422
# ====================================================================================================================
def test_ac3_topic_is_an_implemented_category():
    assert schemas.IMPLEMENTED_CATEGORIES == frozenset(
        {"node", "annotation_metadata", "sentence_metadata", "document_metadata", "topic"}
    )
    assert schemas.CATEGORY_UNITS["topic"] == frozenset({"sentence", "document"})


def test_ac3_category_spec_accepts_topic_without_key():
    spec = schemas.CategorySpec(category="topic")
    assert (spec.category, spec.key, spec.nodes) == ("topic", None, None)


@pytest.mark.parametrize("unit", ["sentence", "document"])
def test_ac3_counts_query_accepts_topic_with_sentence_and_document(unit: str):
    query = schemas.CountsQuery(category="topic", unit=unit)
    assert (query.category, query.unit) == ("topic", unit)


def test_ac3_category_spec_rejects_a_key_with_topic():
    with pytest.raises(ValidationError) as excinfo:
        schemas.CategorySpec(category="topic", key="x")
    message = " | ".join(e["msg"] for e in excinfo.value.errors())
    assert "key" in message
    assert "not supported yet" not in message


def test_ac3_counts_query_rejects_topic_with_mention():
    with pytest.raises(ValidationError) as excinfo:
        schemas.CountsQuery(category="topic", unit="mention")
    message = " | ".join(e["msg"] for e in excinfo.value.errors())
    assert "unit mention" in message
    assert "not supported yet" not in message


# --------------------------------------------------------------------------------------------------------------------
# Route helpers
# --------------------------------------------------------------------------------------------------------------------
class FakeOntologyRepository:
    def __init__(self, rows: Sequence[OntologyRow] = ONTOLOGY) -> None:
        self.rows = list(rows)
        self.calls = 0

    async def nodes_with_mappings(self) -> list[Any]:
        self.calls += 1
        return [ontology_schemas.OntologyNodeMapping(*row) for row in self.rows]


class FakeMetadataRepository:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []

    async def exists(self, source: Any, name: str) -> bool:
        self.calls.append((MetadataSource(source).value, name))
        return True


def _client(
    root: Path, metadata: FakeMetadataRepository | None = None, ontology: FakeOntologyRepository | None = None
) -> TestClient:
    app = FastAPI()

    @app.exception_handler(CodedException)
    async def _coded(request: Request, exc: CodedException):
        return await global_coded_exception_handler(request, exc)

    app.add_exception_handler(RequestValidationError, validation_exception_handler)  # type: ignore[arg-type]
    app.include_router(analytics_router)
    app.dependency_overrides[require_auth] = lambda: USER
    repo = AnalyticsRepository(root)
    app.dependency_overrides[get_analytics_repository] = lambda: repo
    fake_ontology = ontology if ontology is not None else FakeOntologyRepository()
    app.dependency_overrides[get_ontology_repository] = lambda: fake_ontology
    fake_metadata = metadata if metadata is not None else FakeMetadataRepository()
    app.dependency_overrides[get_metadata_repository] = lambda: fake_metadata
    return TestClient(app, raise_server_exceptions=False)


Params = Sequence[tuple[str, str]]


def _get(
    root: Path,
    url: str,
    params: Params,
    metadata: FakeMetadataRepository | None = None,
    ontology: FakeOntologyRepository | None = None,
) -> Any:
    return _client(root, metadata, ontology).get(url, params=list(params))


def _ok(root: Path, url: str, params: Params, **kwargs: Any) -> dict[str, Any]:
    response = _get(root, url, params, **kwargs)
    assert response.status_code == 200, response.text
    return response.json()


def _assert_validation_error(response: Any) -> str:
    assert response.status_code == 422, response.text
    body = response.json()
    assert body["code"] == 422
    assert body["reason"] == "validation_error"
    assert isinstance(body["detail"], str)
    assert "items" not in body and "cells" not in body
    return body["detail"]


EMPTY_PAGE = {"items": [], "total": 0, "total_pages": 0, "next_cursor": None, "previous_cursor": None}


@pytest.mark.parametrize(
    "params",
    [
        pytest.param([("category", "topic"), ("unit", "sentence"), ("key", "x")], id="key-sentence"),
        pytest.param([("category", "topic"), ("unit", "document"), ("key", "name")], id="key-document"),
        pytest.param([("category", "topic"), ("unit", "mention")], id="mention"),
        pytest.param([("category", "topic"), ("unit", "mention"), ("key", "x")], id="mention-and-key"),
    ],
)
def test_ac3_counts_topic_invalid_requests_return_422_error_detail(root: Path, params: list[tuple[str, str]]):
    metadata = FakeMetadataRepository()
    _assert_validation_error(_get(root, COUNTS_URL, params, metadata))
    assert metadata.calls == []


def test_ac3_counts_topic_with_mention_names_the_unit_in_the_detail(root: Path):
    detail = _assert_validation_error(_get(root, COUNTS_URL, [("category", "topic"), ("unit", "mention")]))
    assert "mention" in detail
    assert "not supported yet" not in detail


def test_ac3_counts_topic_with_a_key_names_the_key_in_the_detail(root: Path):
    detail = _assert_validation_error(
        _get(root, COUNTS_URL, [("category", "topic"), ("unit", "sentence"), ("key", "x")])
    )
    assert "key" in detail
    assert "not supported yet" not in detail


@pytest.mark.parametrize(
    "params",
    [
        pytest.param(
            [("row_category", "topic"), ("row_key", "x"), ("col_category", "node"), ("unit", "sentence")],
            id="row-key",
        ),
        pytest.param(
            [("row_category", "node"), ("col_category", "topic"), ("col_key", "x"), ("unit", "sentence")],
            id="col-key",
        ),
        pytest.param([("row_category", "topic"), ("col_category", "node"), ("unit", "mention")], id="row-mention"),
        pytest.param([("row_category", "node"), ("col_category", "topic"), ("unit", "mention")], id="col-mention"),
        pytest.param(
            [("row_category", "topic"), ("col_category", "annotation_metadata"), ("col_key", "x"), ("unit", "mention")],
            id="row-mention-with-annotation-metadata",
        ),
    ],
)
def test_ac3_cooccurrence_topic_invalid_requests_return_422_error_detail(root: Path, params: list[tuple[str, str]]):
    metadata = FakeMetadataRepository()
    ontology = FakeOntologyRepository()
    _assert_validation_error(_get(root, COOC_URL, params, metadata, ontology))
    assert metadata.calls == []
    assert ontology.calls == 0


# --------------------------------------------------------------------------------------------------------------------
# Brute-force oracle over the fixture rows
# --------------------------------------------------------------------------------------------------------------------
def _unit_key(unit: str, document_id: str, sentence_id: str) -> Any:
    return (document_id, sentence_id) if unit == "sentence" else document_id


def _topic_unit_items(unit: str, rows: Sequence[Row] = TOPIC_ROWS) -> dict[Any, set[str]]:
    result: dict[Any, set[str]] = {}
    for r in rows:
        result.setdefault(_unit_key(unit, r["document_id"], r["sentence_id"]), set()).add(str(r["topic_id"]))
    return result


def _node_unit_items(unit: str) -> dict[Any, set[str]]:
    mapped: dict[str, set[str]] = {}
    for _, path, _, mapping in ONTOLOGY:
        if mapping is None:
            continue
        labels = path.split(".")
        mapped.setdefault(mapping, set()).update(
            {".".join(labels[:depth]) for depth in range(1, len(labels) + 1)} & set(NAMES)
        )
    result: dict[Any, set[str]] = {}
    for d, s, mapping in ANNOTATIONS:
        if mapping is None or mapping not in mapped:
            continue
        result.setdefault(_unit_key(unit, d, s), set()).update(mapped[mapping])
    return result


def _sentence_metadata_unit_items(key: str, unit: str) -> dict[Any, set[str]]:
    result: dict[Any, set[str]] = {}
    for d, s, meta in SENTENCES:
        if key in meta:
            result.setdefault(_unit_key(unit, d, s), set()).add(str(meta[key]))
    return result


def _annotation_metadata_unit_items(key: str, unit: str) -> dict[Any, set[str]]:
    result: dict[Any, set[str]] = {}
    for i, (d, s, _) in enumerate(ANNOTATIONS):
        value = ANNOTATION_METADATA.get(i, {}).get(key)
        if value is None:
            continue
        values = value if isinstance(value, list) else [value]
        result.setdefault(_unit_key(unit, d, s), set()).update(str(v) for v in values)
    return result


def _document_metadata_unit_items(key: str) -> dict[Any, set[str]]:
    return {d: {str(meta[key])} for d, meta in DOCUMENTS if key in meta}


def _expected_items(unit_items: dict[Any, set[str]], label: Callable[[str], str]) -> list[dict[str, Any]]:
    counts: dict[str, int] = {}
    for items in unit_items.values():
        for item in items:
            counts[item] = counts.get(item, 0) + 1
    ordered = sorted(counts.items(), key=lambda pair: (-pair[1], pair[0]))
    return [{"item": item, "label": label(item), "count": count} for item, count in ordered]


def _topic_label(item: str) -> str:
    return TOPICS[int(item)]


def _expected_cells(
    row_units: dict[Any, set[str]], col_units: dict[Any, set[str]], row_items: list[str], col_items: list[str]
) -> list[dict[str, Any]]:
    cells: list[dict[str, Any]] = []
    for r in row_items:
        for c in col_items:
            n = sum(1 for unit, items in row_units.items() if r in items and c in col_units.get(unit, set()))
            if n >= 1:
                cells.append({"row": r, "column": c, "count": n})
    return cells


def test_oracle_matches_the_documented_counts():
    assert _expected_items(_topic_unit_items("sentence"), _topic_label) == [
        {"item": "2", "label": "Sports", "count": 3},
        {"item": "1", "label": "Politics", "count": 2},
        {"item": "3", "label": "Politics", "count": 1},
    ]
    assert _expected_items(_topic_unit_items("document"), _topic_label) == [
        {"item": "2", "label": "Sports", "count": 3},
        {"item": "1", "label": "Politics", "count": 1},
        {"item": "3", "label": "Politics", "count": 1},
    ]


# ====================================================================================================================
# AC4 / AC5: counts of topics by sentence and by document
# ====================================================================================================================
@pytest.mark.parametrize("unit", ["sentence", "document"])
def test_ac4_ac5_counts_topics_by_unit(root: Path, unit: str):
    metadata = FakeMetadataRepository()
    ontology = FakeOntologyRepository()

    body = _ok(root, COUNTS_URL, [("category", "topic"), ("unit", unit)], metadata=metadata, ontology=ontology)

    expected = _expected_items(_topic_unit_items(unit), _topic_label)
    assert body["items"] == expected
    assert body["total"] == len(expected) == 3
    assert body["total_pages"] == 1
    assert metadata.calls == []
    assert ontology.calls == 0


def test_ac4_counts_topics_by_sentence_hand_checked(root: Path):
    body = _ok(root, COUNTS_URL, [("category", "topic"), ("unit", "sentence")])
    assert body["items"] == [
        {"item": "2", "label": "Sports", "count": 3},
        {"item": "1", "label": "Politics", "count": 2},
        {"item": "3", "label": "Politics", "count": 1},
    ]


def test_ac4_counts_topics_by_document_hand_checked(root: Path):
    body = _ok(root, COUNTS_URL, [("category", "topic"), ("unit", "document")])
    assert body["items"] == [
        {"item": "2", "label": "Sports", "count": 3},
        {"item": "1", "label": "Politics", "count": 1},
        {"item": "3", "label": "Politics", "count": 1},
    ]


def test_ac4_two_topics_with_the_same_name_stay_separate_items(tmp_path: Path):
    _write_generation(tmp_path)
    _write_topics(
        tmp_path,
        [
            {"document_id": "d1", "sentence_id": "s0", "topic_id": 1, "topic_name": "Politics"},
            {"document_id": "d2", "sentence_id": "s0", "topic_id": 3, "topic_name": "Politics"},
            {"document_id": "d3", "sentence_id": "s0", "topic_id": 3, "topic_name": "Politics"},
        ],
    )

    body = _ok(tmp_path, COUNTS_URL, [("category", "topic"), ("unit", "sentence")])

    assert body["items"] == [
        {"item": "3", "label": "Politics", "count": 2},
        {"item": "1", "label": "Politics", "count": 1},
    ]
    assert body["total"] == 2


def test_ac5_sentence_without_a_topic_is_not_counted(tmp_path: Path):
    _write_generation(tmp_path)
    # Seven sentences, only one with a topic.
    _write_topics(tmp_path, [_topic_row("d1", "s1", 2)])

    sentence = _ok(tmp_path, COUNTS_URL, [("category", "topic"), ("unit", "sentence")])
    document = _ok(tmp_path, COUNTS_URL, [("category", "topic"), ("unit", "document")])

    assert sentence["items"] == [{"item": "2", "label": "Sports", "count": 1}]
    assert document["items"] == [{"item": "2", "label": "Sports", "count": 1}]


def test_ac5_sentence_with_two_topics_counts_once_for_each(tmp_path: Path):
    _write_generation(tmp_path)
    _write_topics(tmp_path, [_topic_row("d1", "s0", 1), _topic_row("d1", "s0", 2)])

    body = _ok(tmp_path, COUNTS_URL, [("category", "topic"), ("unit", "sentence")])

    assert body["items"] == [
        {"item": "1", "label": "Politics", "count": 1},
        {"item": "2", "label": "Sports", "count": 1},
    ]


def test_ac5_repeated_topic_rows_count_a_sentence_once(tmp_path: Path):
    _write_generation(tmp_path)
    _write_topics(tmp_path, [_topic_row("d1", "s0", 2)], name="a.parquet")
    _write_topics(tmp_path, [_topic_row("d1", "s0", 2), _topic_row("d1", "s1", 2)], name="b.parquet")

    sentence = _ok(tmp_path, COUNTS_URL, [("category", "topic"), ("unit", "sentence")])
    document = _ok(tmp_path, COUNTS_URL, [("category", "topic"), ("unit", "document")])

    assert sentence["items"] == [{"item": "2", "label": "Sports", "count": 2}]
    assert document["items"] == [{"item": "2", "label": "Sports", "count": 1}]


def test_ac4_ac5_sentences_with_the_same_id_in_different_documents_are_different(tmp_path: Path):
    _write_generation(tmp_path)
    _write_topics(tmp_path, [_topic_row("d1", "s0", 2), _topic_row("d2", "s0", 2)])

    body = _ok(tmp_path, COUNTS_URL, [("category", "topic"), ("unit", "sentence")])

    assert body["items"] == [{"item": "2", "label": "Sports", "count": 2}]


def test_ac4_counts_topics_pages_like_other_categories(tmp_path: Path):
    _write_generation(tmp_path)
    topics = {i: f"T{i}" for i in range(1, 8)}
    _write_topics(tmp_path, [_topic_row("d1", "s0", i, topics) for i in range(1, 8)])

    first = _ok(tmp_path, COUNTS_URL, [("category", "topic"), ("unit", "sentence"), ("limit", "5")])
    second = _ok(tmp_path, COUNTS_URL, [("category", "topic"), ("unit", "sentence"), ("limit", "5"), ("cursor", "2")])

    assert [i["item"] for i in first["items"]] == ["1", "2", "3", "4", "5"]
    assert [i["item"] for i in second["items"]] == ["6", "7"]
    assert first["total"] == second["total"] == 7
    assert first["next_cursor"] == 2 and second["previous_cursor"] == 1


# --------------------------------------------------------------------------------------------------------------------
# queries.topic_units: pure Ibis
# --------------------------------------------------------------------------------------------------------------------
def _topic_memtable(rows: Sequence[Row]) -> ir.Table:
    return ibis.memtable(
        {name: [r[name] for r in rows] for name in TOPIC_COLUMNS},
        schema={"document_id": "string", "sentence_id": "string", "topic_id": "int64", "topic_name": "string"},
    )


def test_ac4_topic_units_columns_and_string_item(con: Any):
    units = queries.topic_units(_topic_memtable(TOPIC_ROWS), "sentence")

    assert list(units.columns) == ["item", "label", "unit_id"]
    assert all(units.schema()[c].is_string() for c in ("item", "label", "unit_id"))
    rows = con.to_pyarrow(units).to_pylist()
    assert sorted((r["item"], r["label"]) for r in rows) == sorted(
        (str(r["topic_id"]), str(r["topic_name"])) for r in TOPIC_ROWS
    )


def test_ac5_topic_units_are_distinct_per_unit(con: Any):
    rows = [*TOPIC_ROWS, _topic_row("d1", "s0", 1)]

    sentence = con.to_pyarrow(queries.topic_units(_topic_memtable(rows), "sentence")).to_pylist()
    document = con.to_pyarrow(queries.topic_units(_topic_memtable(rows), "document")).to_pylist()

    assert len(sentence) == len(TOPIC_ROWS)
    assert sorted((r["item"], r["unit_id"]) for r in document) == sorted(
        {(str(r["topic_id"]), str(r["document_id"])) for r in TOPIC_ROWS}
    )


def test_ac6_topic_units_sentence_ids_match_the_sentence_key_of_other_categories(con: Any):
    table = _topic_memtable([_topic_row("d1", "s0", 2)])

    (row,) = con.to_pyarrow(queries.topic_units(table, "sentence")).to_pylist()
    (key,) = con.to_pyarrow(table.select(key=queries.sentence_key(table))).to_pylist()

    assert row["unit_id"] == key["key"]


# ====================================================================================================================
# AC6: topics pair with nodes and metadata on sentences and documents
# ====================================================================================================================
def _page_items(body: dict[str, Any]) -> list[str]:
    return [i["item"] for i in body["items"]]


@pytest.mark.parametrize("unit", ["sentence", "document"])
def test_ac6_topic_rows_against_node_columns(root: Path, unit: str):
    body = _ok(
        root,
        COOC_URL,
        [("row_category", "topic"), ("col_category", "node"), ("unit", unit), ("col_limit", "100")],
    )

    topic_units = _topic_unit_items(unit)
    node_units = _node_unit_items(unit)
    assert body["rows"]["items"] == _expected_items(topic_units, _topic_label)
    assert body["columns"]["items"] == _expected_items(node_units, lambda p: NAMES[p])
    assert body["cells"] == _expected_cells(
        topic_units, node_units, _page_items(body["rows"]), _page_items(body["columns"])
    )


def test_ac6_topic_against_node_by_sentence_counts_sentences_with_the_topic_and_the_subtree(root: Path):
    body = _ok(
        root,
        COOC_URL,
        [
            ("row_category", "topic"),
            ("col_category", "node"),
            ("col_nodes", PERSON),
            ("col_nodes", ORG),
            ("unit", "sentence"),
        ],
    )

    # Person subtree sentences: d1 s0, d1 s1, d2 s0, d1 s2. Organization: d2 s0, d2 s1. Story 085: Person's
    # descendants are columns too; only the Person and Organization columns are checked here.
    assert [cell for cell in body["cells"] if cell["column"] in (PERSON, ORG)] == [
        {"row": "2", "column": PERSON, "count": 1},
        {"row": "2", "column": ORG, "count": 1},
        {"row": "1", "column": PERSON, "count": 2},
        {"row": "3", "column": PERSON, "count": 1},
        {"row": "3", "column": ORG, "count": 1},
    ]


@pytest.mark.parametrize("unit", ["sentence", "document"])
def test_ac6_node_rows_against_topic_columns(root: Path, unit: str):
    body = _ok(
        root,
        COOC_URL,
        [("row_category", "node"), ("col_category", "topic"), ("unit", unit), ("row_limit", "100")],
    )

    node_units = _node_unit_items(unit)
    topic_units = _topic_unit_items(unit)
    assert body["columns"]["items"] == _expected_items(topic_units, _topic_label)
    assert body["cells"] == _expected_cells(
        node_units, topic_units, _page_items(body["rows"]), _page_items(body["columns"])
    )


@pytest.mark.parametrize("unit", ["sentence", "document"])
def test_ac6_topic_against_sentence_metadata(root: Path, unit: str):
    metadata = FakeMetadataRepository()

    body = _ok(
        root,
        COOC_URL,
        [("row_category", "topic"), ("col_category", "sentence_metadata"), ("col_key", "speaker"), ("unit", unit)],
        metadata=metadata,
    )

    topic_units = _topic_unit_items(unit)
    speaker_units = _sentence_metadata_unit_items("speaker", unit)
    assert body["rows"]["items"] == _expected_items(topic_units, _topic_label)
    assert body["columns"]["items"] == _expected_items(speaker_units, lambda v: v)
    assert body["cells"] == _expected_cells(
        topic_units, speaker_units, _page_items(body["rows"]), _page_items(body["columns"])
    )
    assert metadata.calls == [("sentence", "speaker")]


def test_ac6_topic_against_sentence_metadata_by_sentence_hand_checked(root: Path):
    body = _ok(
        root,
        COOC_URL,
        [
            ("row_category", "topic"),
            ("col_category", "sentence_metadata"),
            ("col_key", "speaker"),
            ("unit", "sentence"),
        ],
    )

    # Topic 2: d1 s0 (a), d2 s1 (b), d3 s0 (a). Topic 1: d1 s0 (a), d1 s1 (b). Topic 3: d2 s0 (a).
    cells = {(c["row"], c["column"]): c["count"] for c in body["cells"]}
    assert cells == {("2", "a"): 2, ("2", "b"): 1, ("1", "a"): 1, ("1", "b"): 1, ("3", "a"): 1}


def test_ac6_document_metadata_against_topic_by_document(root: Path):
    metadata = FakeMetadataRepository()

    body = _ok(
        root,
        COOC_URL,
        [("row_category", "document_metadata"), ("row_key", "source"), ("col_category", "topic"), ("unit", "document")],
        metadata=metadata,
    )

    # Topic 1: d1 (news). Topic 2: d1, d2, d3 (news, blog, news). Topic 3: d2 (blog).
    cells = {(c["row"], c["column"]): c["count"] for c in body["cells"]}
    assert cells == {("news", "1"): 1, ("news", "2"): 2, ("blog", "2"): 1, ("blog", "3"): 1}
    assert body["columns"]["items"] == _expected_items(_topic_unit_items("document"), _topic_label)
    assert metadata.calls == [("document", "source")]


@pytest.mark.parametrize("unit", ["sentence", "document"])
@pytest.mark.parametrize("topic_axis", ["row", "col"])
def test_ac6_t5_topic_against_annotation_metadata(root: Path, unit: str, topic_axis: str):
    metadata = FakeMetadataRepository()
    other = "col" if topic_axis == "row" else "row"
    params = [
        (f"{topic_axis}_category", "topic"),
        (f"{other}_category", "annotation_metadata"),
        (f"{other}_key", "sentiment"),
        ("unit", unit),
    ]

    body = _ok(root, COOC_URL, params, metadata=metadata)

    topic_units = _topic_unit_items(unit)
    sentiment_units = _annotation_metadata_unit_items("sentiment", unit)
    topic_page, sentiment_page = (
        (body["rows"], body["columns"]) if topic_axis == "row" else (body["columns"], body["rows"])
    )
    assert topic_page["items"] == _expected_items(topic_units, _topic_label)
    assert sentiment_page["items"] == _expected_items(sentiment_units, lambda v: v)
    if topic_axis == "row":
        expected = _expected_cells(topic_units, sentiment_units, _page_items(topic_page), _page_items(sentiment_page))
    else:
        expected = _expected_cells(sentiment_units, topic_units, _page_items(sentiment_page), _page_items(topic_page))
    assert body["cells"] == expected
    assert expected, "the fixture must give the pairing some cells"
    assert metadata.calls == [("annotation", "sentiment")]


def test_ac6_t5_topic_against_annotation_metadata_by_sentence_hand_checked(root: Path):
    body = _ok(
        root,
        COOC_URL,
        [
            ("row_category", "topic"),
            ("col_category", "annotation_metadata"),
            ("col_key", "sentiment"),
            ("unit", "sentence"),
        ],
    )

    # Sentiments per sentence: d1 s0 {pos, neg}, d1 s1 {neu}, d2 s0 {pos}, d2 s1 {neg}, d3 s0 {neu}, d1 s2 {pos}.
    # Topic 2: d1 s0, d2 s1, d3 s0. Topic 1: d1 s0, d1 s1. Topic 3: d2 s0.
    cells = {(c["row"], c["column"]): c["count"] for c in body["cells"]}
    assert cells == {
        ("2", "pos"): 1,
        ("2", "neg"): 2,
        ("2", "neu"): 1,
        ("1", "pos"): 1,
        ("1", "neg"): 1,
        ("1", "neu"): 1,
        ("3", "pos"): 1,
    }


def test_ac6_topic_against_topic_by_document(root: Path):
    body = _ok(root, COOC_URL, [("row_category", "topic"), ("col_category", "topic"), ("unit", "document")])

    units = _topic_unit_items("document")
    assert body["cells"] == _expected_cells(units, units, _page_items(body["rows"]), _page_items(body["columns"]))


# ====================================================================================================================
# AC7: generations with no topic rows return no topic items and total 0
# ====================================================================================================================
@pytest.mark.parametrize("unit", ["sentence", "document"])
def test_ac7_generation_without_topics_dir_returns_no_items(tmp_path: Path, unit: str):
    _write_generation(tmp_path)

    body = _ok(tmp_path, COUNTS_URL, [("category", "topic"), ("unit", unit)])

    assert body == EMPTY_PAGE


def test_ac7_empty_topics_dir_returns_no_items(tmp_path: Path):
    _write_generation(tmp_path)
    (tmp_path / GEN / "topics").mkdir()

    assert _ok(tmp_path, COUNTS_URL, [("category", "topic"), ("unit", "sentence")]) == EMPTY_PAGE


def test_ac7_empty_root_returns_no_topic_items(tmp_path: Path):
    assert _ok(tmp_path, COUNTS_URL, [("category", "topic"), ("unit", "document")]) == EMPTY_PAGE


def test_ac7_cooccurrence_without_topics_has_an_empty_topic_axis_and_no_cells(tmp_path: Path):
    _write_generation(tmp_path)

    body = _ok(tmp_path, COOC_URL, [("row_category", "topic"), ("col_category", "node"), ("unit", "sentence")])

    assert body["rows"] == EMPTY_PAGE
    assert body["columns"]["total"] > 0
    assert body["cells"] == []
