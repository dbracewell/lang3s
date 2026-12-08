"""Story 058-analytics-snapshot-generations: analytics reads one snapshot generation that can be swapped atomically.

Interface under test (agreed design), package ``lang3s.services.domain.analytics``:

- New module ``generations`` (standard library only, logger from ``lang3s.core.get_logger(__name__)``):

  - ``CURRENT_FILE = "CURRENT"``.
  - ``read_current(root) -> str | None`` reads ``root/CURRENT`` once and strips surrounding whitespace. It returns the
    name when it fullmatches ``gen-\\d{4,}``. A missing file returns ``None`` without logging; any other content logs
    an ERROR and returns ``None``.
  - ``write_current(root, name)`` writes a temporary file in ``root`` and ``os.replace``s it onto ``root/CURRENT``.
    An invalid name raises ``ValueError`` and writes nothing.
  - ``current_annotations_dir(root) -> Path | None``: no ``CURRENT`` -> ``root / "annotations"`` (legacy layout);
    a valid ``CURRENT`` whose ``root/<gen>`` directory exists -> ``root/<gen>/annotations``; an invalid ``CURRENT``,
    or one naming a missing directory -> logs an ERROR and returns ``None``. Never a path outside ``root``.

- ``sources.annotations`` reads ``CURRENT`` once per call and reads only ``<gen>/annotations/*/*.parquet``. An invalid
  ``CURRENT`` gives ``None``, so counts are empty (no fallback to the legacy root ``annotations/``).
- Story 081 removed ``GET /analytics/annotations/counts``: the counts here group the rows ``sources.annotations``
  reads (see ``_counts``), and the route checks use ``GET /analytics/counts`` by ontology node (see ``ONTOLOGY``).
- ``snapshots.publish_job_snapshot(root, job_id)`` still stages under ``root/_staging/job_id=N/`` and publishes with
  one ``os.rename`` into ``root/<gen>/annotations/job-N/``, returning that path. With no ``CURRENT`` and a legacy
  root ``annotations/``, it first renames that to ``gen-0001/annotations/`` and then writes ``CURRENT``. With nothing
  staged it returns ``None`` and creates nothing. With an invalid ``CURRENT`` it raises and leaves staging intact.

No models, GPU, network or database are used.
"""

import builtins
import importlib
import io
import logging
import os
import stat
import threading
from collections import Counter
from pathlib import Path
from types import ModuleType
from typing import Any

import pyarrow as pa
import pyarrow.parquet as pq
import pytest
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.testclient import TestClient
from ibis.backends.duckdb import Backend as DuckDBBackend

from lang3s.nlp.schema import Document
from lang3s.services.apps.main import global_coded_exception_handler, validation_exception_handler
from lang3s.services.common.exceptions import CodedException
from lang3s.services.common.security import AuthedUser, require_auth
from lang3s.services.domain.analytics import snapshots, sources
from lang3s.services.domain.analytics.repository import AnalyticsRepository, get_analytics_repository
from lang3s.services.domain.analytics.router import analytics_router
from lang3s.services.domain.analytics.runner import DuckDBRunner
from lang3s.services.domain.analytics.snapshots import ANNOTATION_SCHEMA
from lang3s.services.domain.metadata.router import get_metadata_repository
from lang3s.services.domain.ontology import schemas as ontology_schemas
from lang3s.services.domain.ontology.router import get_ontology_repository

# (node_id, path, name, mapping): every fixture mapping, including the decoy and legacy ones, counts toward a node, so
# an empty route response proves the rows were not read. ``entity:person`` is the mapping of a ``_doc`` PERSON.
ONTOLOGY: list[tuple[int, str, str, str | None]] = [
    (1, "ALL", "ALL", None),
    (2, "ALL.Person", "Person", "m1"),
    (2, "ALL.Person", "Person", "entity:person"),
    (3, "ALL.Decoy", "Decoy", "decoy:m"),
    (4, "ALL.Legacy", "Legacy", "legacy:m"),
]


class _OntologyRepository:
    """Stands in for the ontology repository the counts route injects."""

    async def nodes_with_mappings(self, paths: list[str] | None = None) -> list[ontology_schemas.OntologyNodeMapping]:
        return [ontology_schemas.OntologyNodeMapping(*row) for row in ONTOLOGY]


class _NoMetadataRepository:
    """Stands in for the metadata repository the counts route injects (story 077); no database is used."""

    async def exists(self, source: Any, name: str) -> bool:
        return False


USER = AuthedUser(user_id="user-1", role="user", permissions={})
URL = "/analytics/query"
COUNTS_PARAMS = {"category": "annotation", "value": "mention_count"}
GENERATIONS_MODULE = "lang3s.services.domain.analytics.generations"

Spec = list[tuple[str | None, str | None, str | None, int]]

JOB_1: Spec = [("entity", "PERSON", "m1", 3), ("token", "the", None, 1)]
JOB_2: Spec = [("entity", "PERSON", "m1", 1), ("entity", "ORG", None, 2), ("token", "the", None, 2)]
DECOY: Spec = [("decoy", "SHOULD_NOT_COUNT", "decoy:m", 7)]
LEGACY: Spec = [("legacy", "OLD_LAYOUT", "legacy:m", 5)]

INVALID_CURRENT = [
    "",
    "   \n",
    "gen-1",
    "gen-001",
    "gen-abc",
    "gen-00a1",
    "GEN-0001",
    "gen_0001",
    "gen-0001x",
    "xgen-0001",
    "gen-0001 gen-0002",
    "gen-0001\ngen-0002",
    "../gen-0001",
    "../outside",
    "/tmp/x",
    "gen-0001/../..",
    "gen-0001/annotations",
    "./gen-0001",
    "annotations",
    "..",
    ".",
    "gen-\u0660\u0661\u0662\u0663",  # Arabic-Indic digits: \d would match them, [0-9] does not
]


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


# --------------------------------------------------------------------------------------------------------------------
# Fixture helpers
# --------------------------------------------------------------------------------------------------------------------
def _gen() -> ModuleType:
    """Import the new module inside each test, so every test fails on its own until it exists."""
    return importlib.import_module(GENERATIONS_MODULE)


def _write_parquet(path: Path, job_id: int, spec: Spec) -> None:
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


def _doc(doc_id: str, entities: list[str]) -> Document:
    """A one-sentence document with one entity annotation per value in ``entities`` (plus its sentence)."""
    text_content = " ".join(entities) + "."
    doc = Document.create_text_document(document_id=doc_id, document_title=doc_id, text_content=text_content)
    text = doc.text
    text.add_annotation(
        start=0,
        end=len(entities),
        type_="sentence",
        value="sentence",
        content=text_content,
        source="t",
        sentence_index=0,
    )
    for i, value in enumerate(entities):
        text.add_annotation(
            start=i, end=i + 1, type_="entity", value=value, content=value, source="t", sentence_index=0
        )
    return doc


def _set_current(root: Path, content: str) -> None:
    """Write ``root/CURRENT`` directly (bypassing ``write_current``) so tests can plant any content."""
    root.mkdir(parents=True, exist_ok=True)
    (root / "CURRENT").write_text(content)


async def _counts(root: Path, *, group_by: list[str], type: str | None = None) -> list[dict[str, Any]]:
    """Count the annotation rows that ``sources.annotations`` reads from ``root``, per ``group_by`` group.

    The table is read once through the shared ``DuckDBRunner``. ``type`` keeps only the rows of that type. Each row
    holds the group columns then ``mention_count``, ``sentence_count`` (distinct ``document_id`` and ``sentence_id``
    pairs) and ``document_count``, sorted by ``mention_count`` descending, then the group columns ascending with nulls
    last.
    """

    def read(con: DuckDBBackend) -> list[dict[str, Any]]:
        table = sources.annotations(con, root)
        return [] if table is None else table.to_pyarrow().to_pylist()

    mentions: Counter[tuple[Any, ...]] = Counter()
    sentences: dict[tuple[Any, ...], set[tuple[Any, Any]]] = {}
    documents: dict[tuple[Any, ...], set[Any]] = {}
    for record in await DuckDBRunner().run(read):
        if type is not None and record["type"] != type:
            continue
        key = tuple(record[column] for column in group_by)
        mentions[key] += 1
        sentences.setdefault(key, set()).add((record["document_id"], record["sentence_id"]))
        documents.setdefault(key, set()).add(record["document_id"])
    ordered = sorted(mentions, key=lambda key: (-mentions[key], [(v is None, "" if v is None else v) for v in key]))
    return [
        {
            **dict(zip(group_by, key, strict=True)),
            "mention_count": mentions[key],
            "sentence_count": len(sentences[key]),
            "document_count": len(documents[key]),
        }
        for key in ordered
    ]


def _client(root: Path) -> TestClient:
    app = FastAPI()

    @app.exception_handler(CodedException)
    async def _coded(request: Request, exc: CodedException):
        return await global_coded_exception_handler(request, exc)

    app.add_exception_handler(RequestValidationError, validation_exception_handler)  # type: ignore[arg-type]
    app.include_router(analytics_router)
    app.dependency_overrides[require_auth] = lambda: USER
    app.dependency_overrides[get_analytics_repository] = lambda: AnalyticsRepository(root)
    app.dependency_overrides[get_ontology_repository] = _OntologyRepository
    app.dependency_overrides[get_metadata_repository] = _NoMetadataRepository
    return TestClient(app, raise_server_exceptions=False)


def _items(response: Any) -> list[tuple[str, int]]:
    """The ``(display, value)`` pairs of a 200 ``GET /analytics/query`` response."""
    assert response.status_code == 200, response.text
    return [(item["display"], item["value"]) for item in response.json()["items"]]


def _errors(caplog: pytest.LogCaptureFixture) -> list[logging.LogRecord]:
    return [r for r in caplog.records if r.levelno >= logging.ERROR and r.name.startswith("lang3s.services")]


def _files_under(path: Path) -> list[Path]:
    return sorted(p for p in path.rglob("*") if p.is_file()) if path.exists() else []


def _record_renames(monkeypatch: pytest.MonkeyPatch) -> list[tuple[Path, Path]]:
    calls: list[tuple[Path, Path]] = []
    real_rename = os.rename

    def recording_rename(src: Any, dst: Any, *args: Any, **kwargs: Any) -> None:
        calls.append((Path(src), Path(dst)))
        real_rename(src, dst, *args, **kwargs)

    monkeypatch.setattr(snapshots.os, "rename", recording_rename)
    return calls


def _count_current_opens(monkeypatch: pytest.MonkeyPatch, current: Path) -> list[str]:
    """Record every open of ``current`` through ``open`` or ``Path.open``/``read_text`` (which use ``io.open``)."""
    opens: list[str] = []
    real_io_open = io.open
    real_builtin_open = builtins.open
    target = os.path.realpath(current)

    def _is_current(file: Any) -> bool:
        return isinstance(file, (str, bytes, os.PathLike)) and os.path.realpath(os.fsdecode(file)) == target

    def io_open(file: Any, *args: Any, **kwargs: Any) -> Any:
        if _is_current(file):
            opens.append("io.open")
        return real_io_open(file, *args, **kwargs)

    def builtin_open(file: Any, *args: Any, **kwargs: Any) -> Any:
        if _is_current(file):
            opens.append("open")
        return real_builtin_open(file, *args, **kwargs)

    monkeypatch.setattr(io, "open", io_open)
    monkeypatch.setattr(builtins, "open", builtin_open)
    return opens


# --------------------------------------------------------------------------------------------------------------------
# Unit: read_current / current_annotations_dir
# --------------------------------------------------------------------------------------------------------------------
def test_ac1_current_file_name_constant():
    assert _gen().CURRENT_FILE == "CURRENT"


@pytest.mark.parametrize(
    ("content", "expected"),
    [
        ("gen-0003", "gen-0003"),
        ("gen-0003\n", "gen-0003"),
        ("  gen-0003 \r\n", "gen-0003"),
        ("gen-0000", "gen-0000"),
        ("gen-12345", "gen-12345"),
        ("gen-00000000001", "gen-00000000001"),
    ],
)
def test_ac1_read_current_returns_valid_generation_name(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, content: str, expected: str
):
    _set_current(tmp_path, content)

    with caplog.at_level(logging.DEBUG):
        assert _gen().read_current(tmp_path) == expected

    assert _errors(caplog) == []


def test_ac5_read_current_missing_file_returns_none_without_error(tmp_path: Path, caplog: pytest.LogCaptureFixture):
    with caplog.at_level(logging.DEBUG):
        assert _gen().read_current(tmp_path) is None

    assert _errors(caplog) == []


def test_ac5_current_annotations_dir_without_current_is_legacy_root_annotations(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
):
    generations = _gen()
    with caplog.at_level(logging.DEBUG):
        assert generations.current_annotations_dir(tmp_path) == tmp_path / "annotations"
        (tmp_path / "annotations").mkdir()
        assert generations.current_annotations_dir(tmp_path) == tmp_path / "annotations"

    assert _errors(caplog) == []


def test_ac1_current_annotations_dir_points_into_current_generation(tmp_path: Path):
    (tmp_path / "gen-0003").mkdir()
    (tmp_path / "annotations").mkdir()
    _set_current(tmp_path, "gen-0003\n")

    assert _gen().current_annotations_dir(tmp_path) == tmp_path / "gen-0003" / "annotations"


@pytest.mark.parametrize("content", INVALID_CURRENT)
def test_ac6_read_current_invalid_content_logs_error_and_returns_none(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, content: str
):
    _set_current(tmp_path, content)

    with caplog.at_level(logging.DEBUG):
        assert _gen().read_current(tmp_path) is None

    assert len(_errors(caplog)) >= 1


@pytest.mark.parametrize("content", INVALID_CURRENT)
def test_ac6_current_annotations_dir_invalid_content_logs_error_and_returns_none(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, content: str
):
    (tmp_path / "annotations").mkdir()
    (tmp_path / "gen-0001" / "annotations").mkdir(parents=True)
    _set_current(tmp_path, content)

    with caplog.at_level(logging.DEBUG):
        assert _gen().current_annotations_dir(tmp_path) is None

    assert len(_errors(caplog)) >= 1


def test_ac6_current_annotations_dir_missing_generation_dir_logs_error_and_returns_none(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
):
    (tmp_path / "gen-0001" / "annotations").mkdir(parents=True)
    _set_current(tmp_path, "gen-0002")

    with caplog.at_level(logging.DEBUG):
        assert _gen().current_annotations_dir(tmp_path) is None

    assert len(_errors(caplog)) >= 1


def test_ac6_current_annotations_dir_generation_that_is_a_file_is_rejected(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
):
    (tmp_path / "gen-0002").write_text("not a directory")
    _set_current(tmp_path, "gen-0002")

    with caplog.at_level(logging.DEBUG):
        assert _gen().current_annotations_dir(tmp_path) is None

    assert len(_errors(caplog)) >= 1


# --------------------------------------------------------------------------------------------------------------------
# AC1: CURRENT names the generation; queries read CURRENT once and read only <gen>/annotations/*/*.parquet
# --------------------------------------------------------------------------------------------------------------------
@pytest.fixture
def generations_root(tmp_path: Path) -> Path:
    """gen-0003 is current; gen-0002 and the legacy root annotations/ hold decoy rows that must never be counted."""
    _write_parquet(tmp_path / "gen-0003" / "annotations" / "job-1" / "part.parquet", 1, JOB_1)
    _write_parquet(tmp_path / "gen-0003" / "annotations" / "job-2" / "part.parquet", 2, JOB_2)
    _write_parquet(tmp_path / "gen-0002" / "annotations" / "job-1" / "part.parquet", 1, DECOY)
    _write_parquet(tmp_path / "annotations" / "job-9" / "part.parquet", 9, LEGACY)
    # A parquet file directly under <gen>/annotations/ (not in a job dir) is outside the */*.parquet pattern.
    _write_parquet(tmp_path / "gen-0003" / "annotations" / "stray.parquet", 8, DECOY)
    _set_current(tmp_path, "gen-0003\n")
    return tmp_path


@pytest.mark.anyio
async def test_ac1_counts_read_only_the_current_generation(generations_root: Path):
    assert await _counts(generations_root, group_by=["type", "value"]) == [
        {"type": "entity", "value": "PERSON", "mention_count": 4, "sentence_count": 4, "document_count": 3},
        {"type": "token", "value": "the", "mention_count": 3, "sentence_count": 3, "document_count": 3},
        {"type": "entity", "value": "ORG", "mention_count": 2, "sentence_count": 2, "document_count": 2},
    ]


def test_ac1_route_counts_read_only_the_current_generation(generations_root: Path):
    response = _client(generations_root).get(URL, params=COUNTS_PARAMS)

    assert _items(response) == [("Person", 4)]


@pytest.mark.anyio
async def test_ac1_switching_current_switches_the_corpus(generations_root: Path):
    _set_current(generations_root, "gen-0002")

    assert await _counts(generations_root, group_by=["type"]) == [
        {"type": "decoy", "mention_count": 7, "sentence_count": 7, "document_count": 2}
    ]


@pytest.mark.anyio
async def test_ac1_current_generation_without_annotations_is_empty(tmp_path: Path):
    (tmp_path / "gen-0004").mkdir()
    _write_parquet(tmp_path / "annotations" / "job-1" / "part.parquet", 1, DECOY)
    _write_parquet(tmp_path / "gen-0003" / "annotations" / "job-1" / "part.parquet", 1, DECOY)
    _set_current(tmp_path, "gen-0004")

    assert await _counts(tmp_path, group_by=["type"]) == []


@pytest.mark.anyio
async def test_ac1_current_is_read_exactly_once_per_query(generations_root: Path, monkeypatch: pytest.MonkeyPatch):
    _gen()  # fail clearly when the module does not exist yet
    opens = _count_current_opens(monkeypatch, generations_root / "CURRENT")

    await _counts(generations_root, group_by=["type"])
    assert len(opens) == 1, opens

    await _counts(generations_root, group_by=["value"], type="entity")
    assert len(opens) == 2, opens


@pytest.mark.anyio
async def test_ac1_sources_resolve_the_generation_once_per_query(
    generations_root: Path, monkeypatch: pytest.MonkeyPatch
):
    generations = _gen()
    calls: list[Path] = []
    real_read_current = generations.read_current

    def counting_read_current(root: Path) -> str | None:
        calls.append(Path(root))
        return real_read_current(root)

    monkeypatch.setattr(generations, "read_current", counting_read_current)

    rows = await _counts(generations_root, group_by=["type"])

    assert rows == [
        {"type": "entity", "mention_count": 6, "sentence_count": 6, "document_count": 4},
        {"type": "token", "mention_count": 3, "sentence_count": 3, "document_count": 3},
    ]
    assert calls == [generations_root]


# --------------------------------------------------------------------------------------------------------------------
# AC2: CURRENT is only replaced by os.replace of a fully written temporary file
# --------------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("existing", [None, "gen-0001\n"])
def test_ac2_write_current_replaces_a_fully_written_temp_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, existing: str | None
):
    generations = _gen()
    if existing is not None:
        _set_current(tmp_path, existing)
    calls: list[tuple[Path, Path, str]] = []
    real_replace = os.replace

    def recording_replace(src: Any, dst: Any, *args: Any, **kwargs: Any) -> None:
        calls.append((Path(src), Path(dst), Path(src).read_text()))
        real_replace(src, dst, *args, **kwargs)

    monkeypatch.setattr(generations.os, "replace", recording_replace)

    generations.write_current(tmp_path, "gen-0002")

    assert len(calls) == 1
    src, dst, content_at_replace = calls[0]
    assert dst == tmp_path / "CURRENT"
    assert src.parent == tmp_path
    assert src != dst
    assert content_at_replace.strip() == "gen-0002"
    assert (tmp_path / "CURRENT").read_text().strip() == "gen-0002"
    assert generations.read_current(tmp_path) == "gen-0002"


def test_ac2_write_current_writes_utf8_with_mode_0o644(tmp_path: Path):
    generations = _gen()

    generations.write_current(tmp_path, "gen-0002")

    current = tmp_path / "CURRENT"
    assert current.read_bytes().decode("utf-8").strip() == "gen-0002"
    assert current.read_bytes().rstrip(b"\r\n") == "gen-0002".encode("utf-8")
    assert stat.S_IMODE(current.stat().st_mode) == 0o644


def test_ac2_write_current_mode_is_0o644_when_replacing_existing_current(tmp_path: Path):
    generations = _gen()
    generations.write_current(tmp_path, "gen-0001")

    generations.write_current(tmp_path, "gen-0002")

    assert stat.S_IMODE((tmp_path / "CURRENT").stat().st_mode) == 0o644


def test_ac2_write_current_failed_replace_leaves_no_temp_files_and_keeps_current(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    generations = _gen()
    generations.write_current(tmp_path, "gen-0001")
    before = (tmp_path / "CURRENT").read_bytes()

    def failing_replace(*args: Any, **kwargs: Any) -> None:
        raise OSError("replace failed")

    monkeypatch.setattr(generations.os, "replace", failing_replace)

    with pytest.raises(OSError, match="replace failed"):
        generations.write_current(tmp_path, "gen-0002")

    assert [p.name for p in tmp_path.iterdir()] == ["CURRENT"]
    assert (tmp_path / "CURRENT").read_bytes() == before


def test_ac2_write_current_failed_replace_without_existing_current_leaves_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    generations = _gen()

    def failing_replace(*args: Any, **kwargs: Any) -> None:
        raise OSError("replace failed")

    monkeypatch.setattr(generations.os, "replace", failing_replace)

    with pytest.raises(OSError, match="replace failed"):
        generations.write_current(tmp_path, "gen-0002")

    assert list(tmp_path.iterdir()) == []


def test_ac2_write_current_leaves_no_temp_files(tmp_path: Path):
    generations = _gen()

    for name in ["gen-0001", "gen-0002", "gen-0003"]:
        generations.write_current(tmp_path, name)

    assert [p.name for p in tmp_path.iterdir()] == ["CURRENT"]
    assert generations.read_current(tmp_path) == "gen-0003"


@pytest.mark.parametrize("name", ["", "gen-1", "gen-abc", "../gen-0001", "/tmp/x", "gen-0001/../..", "gen-0001\n"])
def test_ac2_write_current_rejects_invalid_name_and_writes_nothing(tmp_path: Path, name: str):
    generations = _gen()

    with pytest.raises(ValueError):
        generations.write_current(tmp_path, name)

    assert list(tmp_path.iterdir()) == []


def test_ac2_write_current_invalid_name_keeps_existing_current(tmp_path: Path):
    generations = _gen()
    generations.write_current(tmp_path, "gen-0001")

    with pytest.raises(ValueError):
        generations.write_current(tmp_path, "../outside")

    assert [p.name for p in tmp_path.iterdir()] == ["CURRENT"]
    assert generations.read_current(tmp_path) == "gen-0001"


def test_ac2_concurrent_reader_never_sees_partial_or_empty_current(tmp_path: Path):
    generations = _gen()
    names = ("gen-0001", "gen-0002")
    generations.write_current(tmp_path, names[0])
    current = tmp_path / "CURRENT"
    done = threading.Event()
    start = threading.Barrier(2)
    raw_seen: list[str] = []
    parsed_seen: list[str | None] = []
    errors: list[BaseException] = []

    def writer() -> None:
        try:
            start.wait(timeout=30)
            for i in range(500):
                generations.write_current(tmp_path, names[i % 2])
        except BaseException as exc:  # surfaced in the main thread
            errors.append(exc)
        finally:
            done.set()

    def reader() -> None:
        try:
            start.wait(timeout=30)
            while not done.is_set():
                raw_seen.append(current.read_text())
                parsed_seen.append(generations.read_current(tmp_path))
        except BaseException as exc:
            errors.append(exc)

    threads = [threading.Thread(target=writer), threading.Thread(target=reader)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=60)

    assert not any(t.is_alive() for t in threads)
    assert errors == []
    assert raw_seen, "the reader never ran"
    assert {raw.strip() for raw in raw_seen} <= set(names)
    assert set(parsed_seen) <= set(names)
    assert generations.read_current(tmp_path) == names[1]
    assert [p.name for p in tmp_path.iterdir()] == ["CURRENT"]


# --------------------------------------------------------------------------------------------------------------------
# AC3: publish moves the staged job into the current generation's annotations/ with one rename
# --------------------------------------------------------------------------------------------------------------------
def test_ac3_publish_into_current_generation_with_one_rename(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    _write_parquet(tmp_path / "gen-0002" / "annotations" / "job-1" / "part.parquet", 1, JOB_1)
    _set_current(tmp_path, "gen-0002")
    first = snapshots.write_batch_snapshot(tmp_path, 5, [_doc("d1", ["PERSON"])])
    second = snapshots.write_batch_snapshot(tmp_path, 5, [_doc("d2", ["ORG"])])
    assert first is not None and second is not None
    staging = tmp_path / "_staging" / "job_id=5"
    assert Path(first).parent == staging
    calls = _record_renames(monkeypatch)

    dest = snapshots.publish_job_snapshot(tmp_path, 5)

    expected = tmp_path / "gen-0002" / "annotations" / "job-5"
    assert dest is not None and Path(dest) == expected
    assert calls == [(staging, expected)]
    # Story 076: the job directory also holds documents/ and sentences/ subdirectories.
    assert sorted(p.name for p in expected.iterdir() if p.is_file()) == sorted([Path(first).name, Path(second).name])
    assert not staging.exists()
    assert not (tmp_path / "annotations").exists()
    assert not (tmp_path / "gen-0001").exists()
    assert (tmp_path / "CURRENT").read_text().strip() == "gen-0002"


def test_ac3_publish_creates_annotations_dir_in_existing_empty_generation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    (tmp_path / "gen-0007").mkdir()
    _set_current(tmp_path, "gen-0007")
    snapshots.write_batch_snapshot(tmp_path, 3, [_doc("d1", ["PERSON"])])
    calls = _record_renames(monkeypatch)

    dest = snapshots.publish_job_snapshot(tmp_path, 3)

    expected = tmp_path / "gen-0007" / "annotations" / "job-3"
    assert dest is not None and Path(dest) == expected
    assert calls == [(tmp_path / "_staging" / "job_id=3", expected)]


def test_ac3_staging_stays_at_root_staging_and_other_jobs_stay_staged(tmp_path: Path):
    (tmp_path / "gen-0002").mkdir()
    _set_current(tmp_path, "gen-0002")
    staged_1 = snapshots.write_batch_snapshot(tmp_path, 1, [_doc("d1", ["PERSON"])])
    staged_2 = snapshots.write_batch_snapshot(tmp_path, 2, [_doc("d2", ["ORG"])])
    assert staged_1 is not None and staged_2 is not None
    assert Path(staged_1).parent == tmp_path / "_staging" / "job_id=1"
    assert Path(staged_2).parent == tmp_path / "_staging" / "job_id=2"

    snapshots.publish_job_snapshot(tmp_path, 1)

    assert not (tmp_path / "gen-0002" / "_staging").exists()
    assert [p for p in _files_under(tmp_path / "_staging") if p.parent.name.startswith("job_id=")] == [Path(staged_2)]
    assert all(tmp_path / "_staging" / "job_id=2" in p.parents for p in _files_under(tmp_path / "_staging"))
    assert not (tmp_path / "gen-0002" / "annotations" / "job-2").exists()


@pytest.mark.anyio
async def test_ac1_ac3_published_job_is_counted_in_current_generation(tmp_path: Path):
    _write_parquet(tmp_path / "gen-0002" / "annotations" / "job-1" / "part.parquet", 1, [("entity", "PERSON", None, 2)])
    _write_parquet(tmp_path / "annotations" / "job-9" / "part.parquet", 9, DECOY)
    _set_current(tmp_path, "gen-0002")
    snapshots.write_batch_snapshot(tmp_path, 5, [_doc("d1", ["PERSON", "ORG"])])

    assert await _counts(tmp_path, group_by=["value"], type="entity") == [
        {"value": "PERSON", "mention_count": 2, "sentence_count": 2, "document_count": 2}
    ]

    snapshots.publish_job_snapshot(tmp_path, 5)

    # The published document d1 is one sentence holding PERSON and ORG.
    assert await _counts(tmp_path, group_by=["value"], type="entity") == [
        {"value": "PERSON", "mention_count": 3, "sentence_count": 3, "document_count": 3},
        {"value": "ORG", "mention_count": 1, "sentence_count": 1, "document_count": 1},
    ]


def test_ac3_publish_with_nothing_staged_creates_nothing_in_current_generation(tmp_path: Path):
    (tmp_path / "gen-0002").mkdir()
    _set_current(tmp_path, "gen-0002")

    assert snapshots.publish_job_snapshot(tmp_path, 5) is None
    assert not (tmp_path / "gen-0002" / "annotations" / "job-5").exists()
    assert (tmp_path / "CURRENT").read_text() == "gen-0002"


# --------------------------------------------------------------------------------------------------------------------
# AC4: with no CURRENT, the next publish migrates the legacy root annotations/ into gen-0001/ and then writes CURRENT
# --------------------------------------------------------------------------------------------------------------------
@pytest.fixture
def legacy_root(tmp_path: Path) -> Path:
    """The layout from stories 050 and 057: annotations/ at the root and no CURRENT."""
    _write_parquet(tmp_path / "annotations" / "job-1" / "part.parquet", 1, JOB_1)
    _write_parquet(tmp_path / "annotations" / "job_id=2" / "part.parquet", 2, JOB_2)
    return tmp_path


@pytest.mark.anyio
async def test_ac4_migration_moves_legacy_annotations_and_writes_current(legacy_root: Path):
    before = await _counts(legacy_root, group_by=["type", "value"])
    assert before == [
        {"type": "entity", "value": "PERSON", "mention_count": 4, "sentence_count": 4, "document_count": 3},
        {"type": "token", "value": "the", "mention_count": 3, "sentence_count": 3, "document_count": 3},
        {"type": "entity", "value": "ORG", "mention_count": 2, "sentence_count": 2, "document_count": 2},
    ]
    legacy_files = {p.relative_to(legacy_root / "annotations"): p.read_bytes() for p in _files_under(legacy_root)}
    snapshots.write_batch_snapshot(legacy_root, 3, [_doc("d1", ["LOC"])])

    dest = snapshots.publish_job_snapshot(legacy_root, 3)

    gen_annotations = legacy_root / "gen-0001" / "annotations"
    assert dest is not None and Path(dest) == gen_annotations / "job-3"
    assert (legacy_root / "CURRENT").read_text().strip() == "gen-0001"
    assert _gen().read_current(legacy_root) == "gen-0001"
    assert not (legacy_root / "annotations").exists()
    assert sorted(p.name for p in gen_annotations.iterdir()) == ["job-1", "job-3", "job_id=2"]
    for rel, data in legacy_files.items():
        assert (gen_annotations / rel).read_bytes() == data
    assert not (legacy_root / "_staging" / "job_id=3").exists()


@pytest.mark.anyio
async def test_ac4_counts_before_and_after_migration_match(legacy_root: Path):
    before = await _counts(legacy_root, group_by=["type", "value"])
    snapshots.write_batch_snapshot(legacy_root, 3, [_doc("d1", ["LOC"])])

    snapshots.publish_job_snapshot(legacy_root, 3)

    assert (legacy_root / "CURRENT").exists()
    after = await _counts(legacy_root, group_by=["type", "value"])
    assert after == [
        {"type": "entity", "value": "PERSON", "mention_count": 4, "sentence_count": 4, "document_count": 3},
        {"type": "token", "value": "the", "mention_count": 3, "sentence_count": 3, "document_count": 3},
        {"type": "entity", "value": "ORG", "mention_count": 2, "sentence_count": 2, "document_count": 2},
        {"type": "entity", "value": "LOC", "mention_count": 1, "sentence_count": 1, "document_count": 1},
        {"type": "sentence", "value": "sentence", "mention_count": 1, "sentence_count": 1, "document_count": 1},
    ]
    # The legacy rows are unchanged: removing the new job's rows from ``after`` gives ``before``.
    new_job = [
        {"type": "entity", "value": "LOC", "mention_count": 1, "sentence_count": 1, "document_count": 1},
        {"type": "sentence", "value": "sentence", "mention_count": 1, "sentence_count": 1, "document_count": 1},
    ]
    assert [row for row in after if row not in new_job] == before


def test_ac4_route_counts_before_and_after_migration_match(legacy_root: Path):
    client = _client(legacy_root)
    before = client.get(URL, params=COUNTS_PARAMS)
    snapshots.write_batch_snapshot(legacy_root, 3, [_doc("d1", ["PERSON"])])

    snapshots.publish_job_snapshot(legacy_root, 3)

    after = client.get(URL, params=COUNTS_PARAMS)
    assert (legacy_root / "CURRENT").exists()
    assert _items(before) == [("Person", 4)]
    # The published document d1 holds one PERSON, mapped to ALL.Person.
    assert _items(after) == [("Person", 5)]


def test_ac4_migration_renames_the_annotations_dir_then_the_staged_job(
    legacy_root: Path, monkeypatch: pytest.MonkeyPatch
):
    snapshots.write_batch_snapshot(legacy_root, 3, [_doc("d1", ["LOC"])])
    calls = _record_renames(monkeypatch)

    snapshots.publish_job_snapshot(legacy_root, 3)

    gen_annotations = legacy_root / "gen-0001" / "annotations"
    assert calls == [
        (legacy_root / "annotations", gen_annotations),
        (legacy_root / "_staging" / "job_id=3", gen_annotations / "job-3"),
    ]


def test_ac4_current_is_written_after_the_annotations_dir_moved(legacy_root: Path, monkeypatch: pytest.MonkeyPatch):
    _gen()
    snapshots.write_batch_snapshot(legacy_root, 3, [_doc("d1", ["LOC"])])
    states: list[tuple[bool, bool]] = []
    real_replace = os.replace

    def recording_replace(src: Any, dst: Any, *args: Any, **kwargs: Any) -> None:
        if Path(dst) == legacy_root / "CURRENT":
            states.append(
                ((legacy_root / "annotations").exists(), (legacy_root / "gen-0001" / "annotations" / "job-1").is_dir())
            )
        real_replace(src, dst, *args, **kwargs)

    monkeypatch.setattr(os, "replace", recording_replace)

    snapshots.publish_job_snapshot(legacy_root, 3)

    assert states == [(False, True)]


def test_ac4_publish_with_nothing_staged_does_not_migrate(legacy_root: Path):
    before = _files_under(legacy_root)

    assert snapshots.publish_job_snapshot(legacy_root, 3) is None

    assert _files_under(legacy_root) == before
    assert not (legacy_root / "CURRENT").exists()
    assert not (legacy_root / "gen-0001").exists()


def test_ac4_second_publish_after_migration_goes_into_gen_0001(legacy_root: Path, monkeypatch: pytest.MonkeyPatch):
    snapshots.write_batch_snapshot(legacy_root, 3, [_doc("d1", ["LOC"])])
    snapshots.publish_job_snapshot(legacy_root, 3)
    snapshots.write_batch_snapshot(legacy_root, 4, [_doc("d2", ["ORG"])])
    calls = _record_renames(monkeypatch)

    dest = snapshots.publish_job_snapshot(legacy_root, 4)

    expected = legacy_root / "gen-0001" / "annotations" / "job-4"
    assert dest is not None and Path(dest) == expected
    assert calls == [(legacy_root / "_staging" / "job_id=4", expected)]
    assert (legacy_root / "CURRENT").read_text().strip() == "gen-0001"


@pytest.mark.anyio
async def test_ac4_ac5_first_publish_on_empty_root_creates_gen_0001_and_current(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    snapshots.write_batch_snapshot(tmp_path, 1, [_doc("d1", ["PERSON"])])
    calls = _record_renames(monkeypatch)

    dest = snapshots.publish_job_snapshot(tmp_path, 1)

    expected = tmp_path / "gen-0001" / "annotations" / "job-1"
    assert dest is not None and Path(dest) == expected
    assert calls == [(tmp_path / "_staging" / "job_id=1", expected)]
    assert (tmp_path / "CURRENT").read_text().strip() == "gen-0001"
    assert not (tmp_path / "annotations").exists()
    assert await _counts(tmp_path, group_by=["type"]) == [
        {"type": "entity", "mention_count": 1, "sentence_count": 1, "document_count": 1},
        {"type": "sentence", "mention_count": 1, "sentence_count": 1, "document_count": 1},
    ]


# --------------------------------------------------------------------------------------------------------------------
# AC5: CURRENT missing and nothing published -> no counts
# --------------------------------------------------------------------------------------------------------------------
@pytest.mark.anyio
async def test_ac5_empty_root_counts_are_empty(tmp_path: Path):
    assert await _counts(tmp_path, group_by=["type"]) == []


def test_ac5_empty_root_route_returns_empty_rows(tmp_path: Path):
    response = _client(tmp_path).get(URL, params=COUNTS_PARAMS)

    assert _items(response) == []


def test_ac5_missing_root_route_returns_empty_rows(tmp_path: Path):
    response = _client(tmp_path / "does-not-exist").get(URL, params=COUNTS_PARAMS)

    assert _items(response) == []


def test_ac5_staged_but_unpublished_job_route_returns_empty_rows(tmp_path: Path):
    snapshots.write_batch_snapshot(tmp_path, 1, [_doc("d1", ["PERSON"])])

    response = _client(tmp_path).get(URL, params=COUNTS_PARAMS)

    assert _items(response) == []
    assert not (tmp_path / "CURRENT").exists()


def test_ac5_publish_with_nothing_staged_on_empty_root_creates_nothing(tmp_path: Path):
    assert snapshots.publish_job_snapshot(tmp_path, 42) is None

    assert list(tmp_path.iterdir()) == []


# --------------------------------------------------------------------------------------------------------------------
# AC6: an invalid CURRENT, or one naming a missing directory, is logged as an error and treated as an empty corpus
# --------------------------------------------------------------------------------------------------------------------
@pytest.fixture
def decoy_root(tmp_path: Path) -> Path:
    """A root whose legacy annotations/ and gen-0001/ both have data, plus data outside the root."""
    root = tmp_path / "root"
    _write_parquet(root / "annotations" / "job-1" / "part.parquet", 1, DECOY)
    _write_parquet(root / "gen-0001" / "annotations" / "job-1" / "part.parquet", 1, DECOY)
    _write_parquet(tmp_path / "outside" / "annotations" / "job-1" / "part.parquet", 1, DECOY)
    _write_parquet(tmp_path / "gen-0001" / "annotations" / "job-1" / "part.parquet", 1, DECOY)
    return root


@pytest.mark.anyio
@pytest.mark.parametrize("content", INVALID_CURRENT)
async def test_ac6_invalid_current_logs_error_and_counts_are_empty(
    decoy_root: Path, caplog: pytest.LogCaptureFixture, content: str
):
    _set_current(decoy_root, content)

    with caplog.at_level(logging.DEBUG):
        rows = await _counts(decoy_root, group_by=["type"])

    assert rows == []
    assert len(_errors(caplog)) >= 1


@pytest.mark.parametrize("content", ["gen-1", "../outside", "../gen-0001", "gen-0001/../.."])
def test_ac6_invalid_current_route_returns_empty_rows(decoy_root: Path, caplog: pytest.LogCaptureFixture, content: str):
    _set_current(decoy_root, content)

    with caplog.at_level(logging.DEBUG):
        response = _client(decoy_root).get(URL, params=COUNTS_PARAMS)

    assert _items(response) == []
    assert len(_errors(caplog)) >= 1


@pytest.mark.anyio
async def test_ac6_current_naming_missing_directory_logs_error_and_counts_are_empty(
    decoy_root: Path, caplog: pytest.LogCaptureFixture
):
    _set_current(decoy_root, "gen-0002")

    with caplog.at_level(logging.DEBUG):
        rows = await _counts(decoy_root, group_by=["type"])

    assert rows == []
    assert len(_errors(caplog)) >= 1


def test_ac6_current_naming_missing_directory_route_returns_empty_rows(
    decoy_root: Path, caplog: pytest.LogCaptureFixture
):
    _set_current(decoy_root, "gen-0002")

    with caplog.at_level(logging.DEBUG):
        response = _client(decoy_root).get(URL, params=COUNTS_PARAMS)

    assert _items(response) == []
    assert len(_errors(caplog)) >= 1


@pytest.mark.parametrize("content", ["../outside", "../gen-0001", "..", "gen-0001/../..", "gen-0001/../../outside"])
def test_ac6_current_never_resolves_outside_root(decoy_root: Path, caplog: pytest.LogCaptureFixture, content: str):
    _set_current(decoy_root, content)

    with caplog.at_level(logging.DEBUG):
        resolved = _gen().current_annotations_dir(decoy_root)

    assert resolved is None
    assert len(_errors(caplog)) >= 1


def test_ac6_absolute_path_in_current_is_rejected(decoy_root: Path, caplog: pytest.LogCaptureFixture):
    outside = decoy_root.parent / "outside"
    _set_current(decoy_root, str(outside))

    with caplog.at_level(logging.DEBUG):
        resolved = _gen().current_annotations_dir(decoy_root)

    assert resolved is None
    assert len(_errors(caplog)) >= 1


@pytest.mark.parametrize("content", ["gen-1", "../outside", "", "gen-0001/annotations", "gen-0002"])
def test_ac6_publish_with_invalid_current_raises_and_keeps_staging(decoy_root: Path, content: str):
    # "gen-0002" is a valid name, but decoy_root has no gen-0002/ directory.
    _set_current(decoy_root, content)
    staged = snapshots.write_batch_snapshot(decoy_root, 5, [_doc("d1", ["PERSON"])])
    assert staged is not None
    before = _files_under(decoy_root.parent)

    with pytest.raises(ValueError):
        snapshots.publish_job_snapshot(decoy_root, 5)

    assert _files_under(decoy_root.parent) == before
    assert Path(staged).is_file()
    assert (decoy_root / "CURRENT").read_text() == content


# --------------------------------------------------------------------------------------------------------------------
# AC6: a CURRENT that is a directory, or that is not valid UTF-8, is invalid (error logged, empty corpus)
# --------------------------------------------------------------------------------------------------------------------
def _make_current_a_directory(root: Path) -> None:
    (root / "CURRENT").mkdir(parents=True)


def _make_current_invalid_utf8(root: Path) -> None:
    root.mkdir(parents=True, exist_ok=True)
    (root / "CURRENT").write_bytes(b"\xff\xfe")


def _make_current_invalid_utf8_after_valid_name(root: Path) -> None:
    root.mkdir(parents=True, exist_ok=True)
    (root / "CURRENT").write_bytes(b"gen-0001\xff")


UNREADABLE_CURRENT = [
    pytest.param(_make_current_a_directory, id="directory"),
    pytest.param(_make_current_invalid_utf8, id="invalid-utf8"),
    pytest.param(_make_current_invalid_utf8_after_valid_name, id="valid-name-then-invalid-utf8"),
]


@pytest.mark.parametrize("make_current", UNREADABLE_CURRENT)
def test_ac6_read_current_unreadable_current_logs_error_and_returns_none(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, make_current: Any
):
    make_current(tmp_path)

    with caplog.at_level(logging.DEBUG):
        assert _gen().read_current(tmp_path) is None

    assert len(_errors(caplog)) >= 1


@pytest.mark.parametrize("make_current", UNREADABLE_CURRENT)
def test_ac6_current_annotations_dir_unreadable_current_logs_error_and_returns_none(
    decoy_root: Path, caplog: pytest.LogCaptureFixture, make_current: Any
):
    make_current(decoy_root)

    with caplog.at_level(logging.DEBUG):
        assert _gen().current_annotations_dir(decoy_root) is None

    assert len(_errors(caplog)) >= 1


@pytest.mark.anyio
@pytest.mark.parametrize("make_current", UNREADABLE_CURRENT)
async def test_ac6_unreadable_current_logs_error_and_counts_are_empty(
    decoy_root: Path, caplog: pytest.LogCaptureFixture, make_current: Any
):
    make_current(decoy_root)

    with caplog.at_level(logging.DEBUG):
        rows = await _counts(decoy_root, group_by=["type"])

    assert rows == []
    assert len(_errors(caplog)) >= 1


@pytest.mark.parametrize("make_current", UNREADABLE_CURRENT)
def test_ac6_unreadable_current_route_returns_empty_rows(
    decoy_root: Path, caplog: pytest.LogCaptureFixture, make_current: Any
):
    make_current(decoy_root)

    with caplog.at_level(logging.DEBUG):
        response = _client(decoy_root).get(URL, params=COUNTS_PARAMS)

    assert _items(response) == []
    assert len(_errors(caplog)) >= 1
