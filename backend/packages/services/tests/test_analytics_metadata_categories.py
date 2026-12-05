"""Story 077-analytics-metadata-categories: count and pair document, sentence and annotation metadata values.

Interface under test (agreed design), under ``lang3s.services.domain``:

- ``analytics.schemas``: ``IMPLEMENTED_CATEGORIES`` is ``node`` plus ``annotation_metadata``, ``sentence_metadata`` and
  ``document_metadata`` (``topic`` stays unsupported). ``CategorySpec`` requires ``key`` (1 to 255 characters) for the
  metadata categories. ``CATEGORY_UNITS`` is unchanged.
- ``metadata.repository.MetadataRepository.exists(source: MetadataSource, name: str) -> bool``, read through the
  request's ``AsyncSession``. Route tests override ``metadata.router.get_metadata_repository`` with a fake.
- ``analytics.router``: ``counts`` and ``cooccurrence`` inject ``MetadataRepositoryDep`` and call ``exists(source,
  key)`` for each metadata axis before the DuckDB query (``annotation_metadata`` -> ``annotation``,
  ``sentence_metadata`` -> ``sentence``, ``document_metadata`` -> ``document``). ``False`` gives a 404 ``ErrorDetail``.
- ``analytics.queries.metadata_units(table, key, unit) -> ir.Table``: distinct string columns ``item``, ``label``
  (== ``item``) and ``unit_id`` (the ids of ``unit_id`` / ``sentence_key``).
- ``AnalyticsRepository.counts`` / ``cooccurrence``: ``annotation_metadata`` reads ``sources.annotations``,
  ``sentence_metadata`` reads ``sources.sentences`` and ``document_metadata`` reads ``sources.documents``. A missing
  source gives that axis an empty page. Ordering and paging are the same as for nodes.

Fixture snapshot (``CURRENT`` -> ``gen-0001``; ``gen-0001/annotations/job-1/`` holds annotations, ``documents/`` and
``sentences/``; ``job-2/`` holds only the ``documents/`` and ``sentences/`` rows of d4 and d5, which have no
annotations). The ontology is the one of story 074. The key ``lang`` exists in all three sources with a different
value in each, so reading the wrong source shows up.

Expected counts are computed by a brute-force Python oracle over the fixture rows, and a few are spelled out by hand
(``test_oracle_matches_the_documented_counts``)::

    document_metadata source   (document)  news 2, 3 1, blog 1
    document_metadata year     (document)  2020 2, 2.5 1
    document_metadata tags     (document)  3 2, a 2, b 2, true 1
    sentence_metadata topic    (sentence)  politics 3, sports 3, x.y 1
    sentence_metadata topic    (document)  politics 3, sports 2, x.y 1
    annotation_metadata sentiment (mention)  pos 4, neg 3, neu 2
    annotation_metadata sentiment (document) neg 3, pos 3, neu 2

Parquet files live in ``tmp_path``; the ontology and metadata repositories are fakes. No models, GPU, network or
database are used.
"""

import json
from collections.abc import Callable, Iterable, Sequence
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import ibis
import pyarrow as pa
import pyarrow.parquet as pq
import pytest
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.testclient import TestClient
from pydantic import ValidationError

from lang3s.services.apps.main import global_coded_exception_handler, validation_exception_handler
from lang3s.services.common.exceptions import CodedException
from lang3s.services.common.security import AuthedUser, require_auth
from lang3s.services.domain.analytics import generations, queries, schemas
from lang3s.services.domain.analytics.repository import AnalyticsRepository, get_analytics_repository
from lang3s.services.domain.analytics.router import analytics_router
from lang3s.services.domain.analytics.runner import DuckDBRunner
from lang3s.services.domain.analytics.snapshots import ANNOTATION_SCHEMA, DOCUMENT_SCHEMA, SENTENCE_SCHEMA
from lang3s.services.domain.metadata.models import MetadataSource
from lang3s.services.domain.metadata.repository import MetadataRepository
from lang3s.services.domain.metadata.router import get_metadata_repository
from lang3s.services.domain.ontology import schemas as ontology_schemas
from lang3s.services.domain.ontology.router import get_ontology_repository

USER = AuthedUser(user_id="user-1", role="user", permissions={})
COUNTS_URL = "/analytics/counts"
COOC_URL = "/analytics/cooccurrence"
GEN = "gen-0001"

METADATA_CATEGORIES = ["annotation_metadata", "sentence_metadata", "document_metadata"]
SOURCE_OF = {
    "annotation_metadata": "annotation",
    "sentence_metadata": "sentence",
    "document_metadata": "document",
}
ALLOWED_UNITS = {
    "node": ["mention", "sentence", "document"],
    "annotation_metadata": ["mention", "sentence", "document"],
    "sentence_metadata": ["sentence", "document"],
    "document_metadata": ["document"],
}
METADATA_PAIRS = [(category, unit) for category in METADATA_CATEGORIES for unit in ALLOWED_UNITS[category]]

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

# Keys that a JSON path would misread: a ``.``, a quote, a space, ``$``, brackets and non-ASCII text.
DOT_KEY = "a.b"
QUOTE_KEY = 'q"uote'
SPACE_KEY = "with space"
DOLLAR_KEY = "$cost"
BRACKET_KEY = "x[0]"
UNICODE_KEY = "café"
# Keys that a JSON pointer must escape (``~`` as ``~0``, then ``/`` as ``~1``). Each has a decoy key that a broken
# escape reads instead: no ``/`` escape reads ``a/b`` as ``a`` -> ``b`` and ``a~b/c`` as ``a~b`` -> ``c``; no ``~``
# escape reads ``~1`` as ``/`` and ``~0`` as ``~``; escaping ``/`` before ``~`` reads ``/`` as ``~1`` and ``a~b/c`` as
# ``a~b~1c``.
SLASH_KEY = "a/b"
TILDE_ONE_KEY = "~1"
TILDE_ZERO_KEY = "~0"
TILDE_SLASH_KEY = "a~b/c"
ROOT_SLASH_KEY = "/"
POINTER_KEYS = [SLASH_KEY, TILDE_ONE_KEY, TILDE_ZERO_KEY, TILDE_SLASH_KEY, ROOT_SLASH_KEY]
POINTER_VALUES: dict[str, Any] = {
    SLASH_KEY: "slash",
    TILDE_ONE_KEY: "tilde-one",
    TILDE_ZERO_KEY: "tilde-zero",
    TILDE_SLASH_KEY: "tilde-slash",
    ROOT_SLASH_KEY: "root-slash",
}
POINTER_DECOYS: dict[str, Any] = {
    "a": {"b": "WRONG"},
    "~": "WRONG",
    "a~b": {"c": "WRONG"},
    "a~b~1c": "WRONG",
}
SPECIAL_KEYS = [DOT_KEY, QUOTE_KEY, SPACE_KEY, DOLLAR_KEY, BRACKET_KEY, UNICODE_KEY, *POINTER_KEYS]

AnnotationRow = tuple[str, str, str | None, dict[str, Any]]
"""``(document_id, sentence_id, mapping, metadata)``; the annotation id is ``a<index>``."""

ANNOTATIONS: list[AnnotationRow] = [
    ("d1", "s0", "entity:person", {"sentiment": "pos", "conf": 3, "lang": "ann-en", DOT_KEY: "ann-dot"}),
    ("d1", "s0", "entity:politician", {"sentiment": "neg", "conf": "3"}),
    ("d1", "s1", "entity:politician", {"sentiment": ["pos", "pos", None], "conf": 2.5}),
    ("d2", "s0", "entity:person", {"sentiment": None, "conf": {"v": 1}, "ok": True}),
    ("d2", "s0", "entity:org", {"ok": False}),
    ("d2", "s1", "entity:company", {"sentiment": "pos", "conf": [3, "3"]}),
    ("d2", "s1", "event:attack", {"sentiment": ["neu", "neg"]}),
    ("d3", "s0", "entity:group", {"sentiment": "neg", "lang": "ann-fr"}),
    # Not mapped to any node: it is still an annotation, so its metadata counts.
    ("d3", "s0", "entity:loc", {"sentiment": "pos"}),
    ("d3", "s1", None, {}),
    ("d1", "s2", "entity:person", {"sentiment": "neu"}),
]

SentenceRow = tuple[str, str, dict[str, Any]]
"""``(document_id, sentence_id, metadata)``."""

SENTENCES: list[SentenceRow] = [
    ("d1", "s0", {"topic": "sports", "len": 3, "lang": "sent-en"}),
    ("d1", "s1", {"topic": ["sports", "politics", "sports"], "len": 2.5}),
    ("d1", "s2", {"topic": None, "len": "3"}),
    ("d2", "s0", {"topic": "politics", "len": {"a": 1}, "neg": True}),
    ("d2", "s1", {"topic": "sports", "neg": False, "lang": "sent-fr"}),
    ("d3", "s0", {}),
    ("d3", "s1", {"topic": "x.y"}),
]
# Sentences of documents with no annotations, published in job-2.
SENTENCES_JOB_2: list[SentenceRow] = [
    ("d4", "s0", {"topic": "politics"}),
]

DocumentRow = tuple[str, dict[str, Any]]
"""``(document_id, metadata)``."""

DOCUMENTS: list[DocumentRow] = [
    (
        "d1",
        {
            "source": "news",
            "year": 2020,
            "tags": ["a", "b", "a"],
            "flag": True,
            "lang": "doc-en",
            # A JSON path reading of ``a.b`` or ``x[0]`` would find these instead of the literal keys.
            DOT_KEY: "dot",
            "a": {"b": "WRONG"},
            BRACKET_KEY: "bracket",
            "x": ["WRONG"],
        },
    ),
    (
        "d2",
        {
            "source": "blog",
            "year": 2.5,
            "tags": ["b", None, 3, True],
            "flag": False,
            "lang": "doc-fr",
            "score": {},
            # The keys a JSON pointer escapes, next to the decoys a broken escape would read (d1 holds "a" -> "b").
            **POINTER_VALUES,
            **{key: value for key, value in POINTER_DECOYS.items() if key != "a"},
        },
    ),
    (
        "d3",
        {
            "source": "news",
            "year": None,
            "tags": [],
            "lang": "doc-en",
            QUOTE_KEY: 'say "hi"',
            SPACE_KEY: "spaced",
            DOLLAR_KEY: 3,
            UNICODE_KEY: "über",
            "score": {"x": 1},
        },
    ),
]
# Documents with no annotations, published in job-2.
DOCUMENTS_JOB_2: list[DocumentRow] = [
    # The string "3" and the number 3 are the same item, so d4 counts once for tags item 3.
    ("d4", {"source": "3", "year": "2020", "tags": ["3", 3, "a"], "flag": "true", DOLLAR_KEY: 2.5}),
    ("d5", {}),
]

KEYS = {
    "annotation_metadata": ["sentiment", "conf", "ok", "lang", DOT_KEY, "missing"],
    "sentence_metadata": ["topic", "len", "neg", "lang", "missing"],
    "document_metadata": ["source", "year", "tags", "flag", "lang", "score", *SPECIAL_KEYS, "missing"],
}


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


# --------------------------------------------------------------------------------------------------------------------
# Parquet fixtures
# --------------------------------------------------------------------------------------------------------------------
def _annotation_table(rows: Sequence[AnnotationRow], first: int = 0) -> pa.Table:
    columns: dict[str, list[Any]] = {name: [] for name in ANNOTATION_SCHEMA.names}
    for i, (document_id, sentence_id, mapping, metadata) in enumerate(rows, start=first):
        columns["annotation_id"].append(f"a{i}")
        columns["document_id"].append(document_id)
        columns["sentence_id"].append(sentence_id)
        columns["type"].append("entity")
        columns["value"].append(f"v{i}")
        columns["mapping"].append(mapping)
        columns["content"].append(f"v{i}")
        columns["normalized"].append(f"v{i}")
        columns["metadata_json"].append(json.dumps(metadata))
        columns["source"].append(None)
    return pa.Table.from_pydict(columns, schema=ANNOTATION_SCHEMA)


def _sentence_table(rows: Sequence[SentenceRow]) -> pa.Table:
    return pa.Table.from_pylist(
        [{"document_id": d, "sentence_id": s, "metadata_json": json.dumps(m)} for d, s, m in rows],
        schema=SENTENCE_SCHEMA,
    )


def _document_table(rows: Sequence[DocumentRow]) -> pa.Table:
    return pa.Table.from_pylist(
        [{"document_id": d, "metadata_json": json.dumps(m)} for d, m in rows],
        schema=DOCUMENT_SCHEMA,
    )


def _write_job(
    root: Path,
    job: str,
    annotations: Sequence[AnnotationRow] | None,
    documents: Sequence[DocumentRow] | None,
    sentences: Sequence[SentenceRow] | None,
) -> None:
    job_dir = root / GEN / "annotations" / job
    job_dir.mkdir(parents=True, exist_ok=True)
    if annotations is not None:
        pq.write_table(_annotation_table(annotations), job_dir / "part.parquet")
    if documents is not None:
        (job_dir / generations.DOCUMENTS_DIR).mkdir(exist_ok=True)
        pq.write_table(_document_table(documents), job_dir / generations.DOCUMENTS_DIR / "part.parquet")
    if sentences is not None:
        (job_dir / generations.SENTENCES_DIR).mkdir(exist_ok=True)
        pq.write_table(_sentence_table(sentences), job_dir / generations.SENTENCES_DIR / "part.parquet")
    generations.write_current(root, GEN)


@pytest.fixture
def root(tmp_path: Path) -> Path:
    _write_job(tmp_path, "job-1", ANNOTATIONS, DOCUMENTS, SENTENCES)
    _write_job(tmp_path, "job-2", None, DOCUMENTS_JOB_2, SENTENCES_JOB_2)
    return tmp_path


# --------------------------------------------------------------------------------------------------------------------
# Fakes and HTTP helpers
# --------------------------------------------------------------------------------------------------------------------
class FakeOntologyRepository:
    def __init__(self, rows: Sequence[OntologyRow] = ONTOLOGY) -> None:
        self.rows = list(rows)

    async def nodes_with_mappings(self) -> list[Any]:
        return [ontology_schemas.OntologyNodeMapping(*row) for row in self.rows]


class FakeMetadataRepository:
    """Stands in for ``MetadataRepository``: ``exists`` answers from ``entries`` and records each call.

    ``entries`` holds ``(source, name)`` pairs; ``None`` means every entry exists.
    """

    def __init__(self, entries: Iterable[tuple[str, str]] | None = None, events: list[str] | None = None) -> None:
        self.entries = set(entries) if entries is not None else None
        self.calls: list[tuple[str, str]] = []
        self.events = events

    async def exists(self, source: Any, name: str) -> bool:
        source_value = MetadataSource(source).value
        self.calls.append((source_value, name))
        if self.events is not None:
            self.events.append(f"exists:{source_value}:{name}")
        return self.entries is None or (source_value, name) in self.entries


def _client(
    root: Path,
    metadata: FakeMetadataRepository | None = None,
    ontology: FakeOntologyRepository | None = None,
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


def _get(root: Path, url: str, params: Params, metadata: FakeMetadataRepository | None = None) -> Any:
    return _client(root, metadata).get(url, params=list(params))


def _ok(root: Path, url: str, params: Params, metadata: FakeMetadataRepository | None = None) -> dict[str, Any]:
    response = _get(root, url, params, metadata)
    assert response.status_code == 200, response.text
    return response.json()


def _counts_params(category: str, key: str | None, unit: str, *extra: tuple[str, str]) -> list[tuple[str, str]]:
    params = [("category", category), ("unit", unit)]
    if key is not None:
        params.append(("key", key))
    return [*params, *extra]


def _axis(axis: str, category: str, key: str | None) -> list[tuple[str, str]]:
    params = [(f"{axis}_category", category)]
    if key is not None:
        params.append((f"{axis}_key", key))
    return params


def _cooc_params(
    row: tuple[str, str | None], col: tuple[str, str | None], unit: str, *extra: tuple[str, str]
) -> list[tuple[str, str]]:
    return [*_axis("row", *row), *_axis("col", *col), ("unit", unit), *extra]


def _assert_validation_error(response: Any) -> str:
    assert response.status_code == 422, response.text
    body = response.json()
    assert body["code"] == 422
    assert body["reason"] == "validation_error"
    assert isinstance(body["detail"], str)
    return body["detail"]


def _assert_not_found(response: Any) -> None:
    assert response.status_code == 404, response.text
    body = response.json()
    assert body["code"] == 404
    assert isinstance(body["detail"], str)
    assert "items" not in body and "cells" not in body


EMPTY_PAGE = {"items": [], "total": 0, "total_pages": 0, "next_cursor": None, "previous_cursor": None}


# --------------------------------------------------------------------------------------------------------------------
# Brute-force oracle over the fixture rows
# --------------------------------------------------------------------------------------------------------------------
def _value_items(metadata: dict[str, Any], key: str) -> set[str]:
    """The items of ``metadata[key]`` by the rules of AC3."""
    if key not in metadata:
        return set()
    value = metadata[key]
    elements = value if isinstance(value, list) else [value]
    items: set[str] = set()
    for element in elements:
        if element is None or isinstance(element, dict | list):
            continue
        items.add(element if isinstance(element, str) else json.dumps(element))
    return items


def _all_annotations() -> list[tuple[str, str, str, str | None, dict[str, Any]]]:
    return [(f"a{i}", d, s, m, meta) for i, (d, s, m, meta) in enumerate(ANNOTATIONS)]


def _unit_key(unit: str, annotation_id: str | None, document_id: str, sentence_id: str | None) -> Any:
    if unit == "mention":
        return annotation_id
    if unit == "sentence":
        return (document_id, sentence_id)
    return document_id


def _metadata_unit_items(
    category: str,
    key: str,
    unit: str,
    *,
    annotations: bool = True,
    sentences: bool = True,
    documents: bool = True,
) -> dict[Any, set[str]]:
    """Map each counted unit to the metadata items it holds."""
    result: dict[Any, set[str]] = {}

    def add(unit_key: Any, items: set[str]) -> None:
        if items:
            result.setdefault(unit_key, set()).update(items)

    if category == "annotation_metadata" and annotations:
        for annotation_id, d, s, _, meta in _all_annotations():
            add(_unit_key(unit, annotation_id, d, s), _value_items(meta, key))
    elif category == "sentence_metadata" and sentences:
        for d, s, meta in [*SENTENCES, *SENTENCES_JOB_2]:
            add(_unit_key(unit, None, d, s), _value_items(meta, key))
    elif category == "document_metadata" and documents:
        for d, meta in [*DOCUMENTS, *DOCUMENTS_JOB_2]:
            add(_unit_key(unit, None, d, None), _value_items(meta, key))
    return result


def _node_unit_items(unit: str, *, annotations: bool = True) -> dict[Any, set[str]]:
    """Map each counted unit to the ontology nodes (with ancestors) that its annotations count toward."""
    paths = set(NAMES)
    mapped: dict[str, set[str]] = {}
    for _, path, _, mapping in ONTOLOGY:
        if mapping is None:
            continue
        labels = path.split(".")
        mapped.setdefault(mapping, set()).update(
            {".".join(labels[:depth]) for depth in range(1, len(labels) + 1)} & paths
        )
    result: dict[Any, set[str]] = {}
    if not annotations:
        return result
    for annotation_id, d, s, mapping, _ in _all_annotations():
        if mapping is None or mapping not in mapped:
            continue
        result.setdefault(_unit_key(unit, annotation_id, d, s), set()).update(mapped[mapping])
    return result


def _unit_items(spec: tuple[str, str | None], unit: str, **sources: bool) -> dict[Any, set[str]]:
    category, key = spec
    if category == "node":
        return _node_unit_items(unit, annotations=sources.get("annotations", True))
    assert key is not None
    return _metadata_unit_items(category, key, unit, **sources)


def _expected_items(category: str, unit_items: dict[Any, set[str]]) -> list[dict[str, Any]]:
    counts: dict[str, int] = {}
    for items in unit_items.values():
        for item in items:
            counts[item] = counts.get(item, 0) + 1
    ordered = sorted(counts.items(), key=lambda pair: (-pair[1], pair[0]))
    return [
        {"item": item, "label": NAMES[item] if category == "node" else item, "count": count} for item, count in ordered
    ]


def _expected_counts(category: str, key: str | None, unit: str, **sources: bool) -> list[dict[str, Any]]:
    return _expected_items(category, _unit_items((category, key), unit, **sources))


def _expected_cells(
    row_units: dict[Any, set[str]],
    col_units: dict[Any, set[str]],
    row_items: Sequence[str],
    col_items: Sequence[str],
    min_count: int = 1,
) -> list[dict[str, Any]]:
    cells = []
    for r in row_items:
        for c in col_items:
            count = sum(1 for u, items in row_units.items() if r in items and c in col_units.get(u, set()))
            if count >= min_count:
                cells.append({"row": r, "column": c, "count": count})
    return cells


def _items_only(items: list[dict[str, Any]]) -> list[tuple[str, int]]:
    return [(item["item"], item["count"]) for item in items]


def test_oracle_matches_the_documented_counts():
    assert _items_only(_expected_counts("document_metadata", "source", "document")) == [
        ("news", 2),
        ("3", 1),
        ("blog", 1),
    ]
    assert _items_only(_expected_counts("document_metadata", "year", "document")) == [("2020", 2), ("2.5", 1)]
    assert _items_only(_expected_counts("document_metadata", "tags", "document")) == [
        ("3", 2),
        ("a", 2),
        ("b", 2),
        ("true", 1),
    ]
    assert _items_only(_expected_counts("sentence_metadata", "topic", "sentence")) == [
        ("politics", 3),
        ("sports", 3),
        ("x.y", 1),
    ]
    assert _items_only(_expected_counts("sentence_metadata", "topic", "document")) == [
        ("politics", 3),
        ("sports", 2),
        ("x.y", 1),
    ]
    assert _items_only(_expected_counts("annotation_metadata", "sentiment", "mention")) == [
        ("pos", 4),
        ("neg", 3),
        ("neu", 2),
    ]
    assert _items_only(_expected_counts("annotation_metadata", "sentiment", "document")) == [
        ("neg", 3),
        ("pos", 3),
        ("neu", 2),
    ]


# --------------------------------------------------------------------------------------------------------------------
# AC1: schema (implemented categories, required key, key length, units)
# --------------------------------------------------------------------------------------------------------------------
def test_ac1_metadata_categories_are_implemented_and_topic_is_not():
    assert schemas.IMPLEMENTED_CATEGORIES == frozenset(
        {"node", "annotation_metadata", "sentence_metadata", "document_metadata"}
    )


def test_ac1_category_units_are_unchanged():
    assert schemas.CATEGORY_UNITS == {
        "node": frozenset({"mention", "sentence", "document"}),
        "annotation_metadata": frozenset({"mention", "sentence", "document"}),
        "topic": frozenset({"sentence", "document"}),
        "sentence_metadata": frozenset({"sentence", "document"}),
        "document_metadata": frozenset({"document"}),
    }


@pytest.mark.parametrize("category", METADATA_CATEGORIES)
def test_ac1_category_spec_accepts_a_metadata_category_with_a_key(category: str):
    spec = schemas.CategorySpec(category=category, key="lang")
    assert (spec.category, spec.key, spec.nodes) == (category, "lang", None)


@pytest.mark.parametrize("category", METADATA_CATEGORIES)
def test_ac1_category_spec_requires_a_key_for_a_metadata_category(category: str):
    with pytest.raises(ValidationError) as excinfo:
        schemas.CategorySpec(category=category)
    message = " | ".join(e["msg"] for e in excinfo.value.errors())
    assert "key" in message
    assert "not supported yet" not in message


def test_ac1_topic_is_still_rejected_as_not_supported():
    with pytest.raises(ValidationError) as excinfo:
        schemas.CategorySpec(category="topic")
    assert "not supported yet" in " | ".join(e["msg"] for e in excinfo.value.errors())


@pytest.mark.parametrize("category", METADATA_CATEGORIES)
@pytest.mark.parametrize("key", [pytest.param("", id="empty"), pytest.param("k" * 256, id="256-chars")])
def test_ac1_category_spec_rejects_a_key_of_bad_length(category: str, key: str):
    with pytest.raises(ValidationError):
        schemas.CategorySpec(category=category, key=key)


@pytest.mark.parametrize("category", METADATA_CATEGORIES)
@pytest.mark.parametrize("key", [pytest.param("k", id="1-char"), pytest.param("k" * 255, id="255-chars")])
def test_ac1_category_spec_accepts_a_key_at_the_length_bounds(category: str, key: str):
    assert schemas.CategorySpec(category=category, key=key).key == key


@pytest.mark.parametrize(("category", "unit"), METADATA_PAIRS)
def test_ac1_counts_query_accepts_every_allowed_unit(category: str, unit: str):
    query = schemas.CountsQuery(category=category, key="lang", unit=unit)
    assert (query.category, query.key, query.unit) == (category, "lang", unit)


@pytest.mark.parametrize(
    ("category", "unit"),
    [("sentence_metadata", "mention"), ("document_metadata", "mention"), ("document_metadata", "sentence")],
)
def test_ac1_counts_query_rejects_a_unit_outside_the_story_074_table(category: str, unit: str):
    with pytest.raises(ValidationError) as excinfo:
        schemas.CountsQuery(category=category, key="lang", unit=unit)
    message = " | ".join(e["msg"] for e in excinfo.value.errors())
    assert f"unit {unit}" in message
    assert "not supported yet" not in message


@pytest.mark.parametrize("axis", ["row", "col"])
@pytest.mark.parametrize("category", METADATA_CATEGORIES)
def test_ac1_cooccurrence_query_requires_a_key_on_a_metadata_axis(axis: str, category: str):
    other = "col" if axis == "row" else "row"
    with pytest.raises(ValidationError) as excinfo:
        schemas.CooccurrenceQuery(**{f"{axis}_category": category, f"{other}_category": "node"}, unit="document")
    message = " | ".join(e["msg"] for e in excinfo.value.errors())
    assert f"{axis} axis" in message
    assert "key" in message


def test_ac1_cooccurrence_query_accepts_two_metadata_axes():
    query = schemas.CooccurrenceQuery(
        row_category="annotation_metadata",
        row_key="sentiment",
        col_category="document_metadata",
        col_key="source",
        unit="document",
    )
    assert (query.row_spec.category, query.row_spec.key) == ("annotation_metadata", "sentiment")
    assert (query.col_spec.category, query.col_spec.key) == ("document_metadata", "source")


# --------------------------------------------------------------------------------------------------------------------
# AC1: 422 with an ErrorDetail from the routes, before the metadata repository is read
# --------------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize(
    "params",
    [
        *(pytest.param(_counts_params(c, None, u), id=f"{c}-{u}-missing-key") for c, u in METADATA_PAIRS),
        pytest.param(_counts_params("annotation_metadata", "", "mention"), id="empty-key"),
        pytest.param(_counts_params("annotation_metadata", "k" * 256, "mention"), id="256-char-key"),
        pytest.param(_counts_params("sentence_metadata", "topic", "mention"), id="sentence_metadata-mention"),
        pytest.param(_counts_params("document_metadata", "source", "mention"), id="document_metadata-mention"),
        pytest.param(_counts_params("document_metadata", "source", "sentence"), id="document_metadata-sentence"),
        pytest.param(_counts_params("topic", "x", "sentence"), id="topic-unsupported"),
        pytest.param(
            _counts_params("document_metadata", "source", "document", ("nodes", PERSON)), id="nodes-with-metadata"
        ),
    ],
)
def test_ac1_counts_invalid_metadata_requests_return_422_error_detail(root: Path, params: list[tuple[str, str]]):
    metadata = FakeMetadataRepository()
    _assert_validation_error(_get(root, COUNTS_URL, params, metadata))
    assert metadata.calls == []


@pytest.mark.parametrize("category", METADATA_CATEGORIES)
def test_ac1_counts_missing_key_names_the_key_in_the_detail(root: Path, category: str):
    detail = _assert_validation_error(_get(root, COUNTS_URL, _counts_params(category, None, "document")))
    assert "key" in detail
    assert "not supported yet" not in detail


@pytest.mark.parametrize(
    "params",
    [
        pytest.param(_cooc_params(("document_metadata", None), ("node", None), "document"), id="row-missing-key"),
        pytest.param(_cooc_params(("node", None), ("sentence_metadata", None), "sentence"), id="col-missing-key"),
        pytest.param(
            _cooc_params(("annotation_metadata", None), ("annotation_metadata", None), "mention"), id="both-missing"
        ),
        pytest.param(
            _cooc_params(("node", None), ("document_metadata", "source"), "sentence"), id="node-x-document-sentence"
        ),
        pytest.param(
            _cooc_params(("sentence_metadata", "topic"), ("annotation_metadata", "sentiment"), "mention"),
            id="sentence-x-annotation-mention",
        ),
        pytest.param(
            _cooc_params(("document_metadata", "source"), ("document_metadata", "year"), "mention"),
            id="document-x-document-mention",
        ),
        pytest.param(_cooc_params(("topic", "x"), ("document_metadata", "source"), "document"), id="row-topic"),
        pytest.param(_cooc_params(("node", None), ("annotation_metadata", ""), "mention"), id="col-empty-key"),
        pytest.param(_cooc_params(("annotation_metadata", "k" * 256), ("node", None), "mention"), id="row-long-key"),
    ],
)
def test_ac1_cooccurrence_invalid_metadata_requests_return_422_error_detail(root: Path, params: list[tuple[str, str]]):
    metadata = FakeMetadataRepository()
    _assert_validation_error(_get(root, COOC_URL, params, metadata))
    assert metadata.calls == []


# --------------------------------------------------------------------------------------------------------------------
# AC2: the key must name a global_metadata entry of the matching source; 404 otherwise; read before DuckDB
# --------------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize(("category", "unit"), METADATA_PAIRS)
def test_ac2_counts_checks_the_key_against_the_matching_source(root: Path, category: str, unit: str):
    metadata = FakeMetadataRepository()
    _ok(root, COUNTS_URL, _counts_params(category, "lang", unit), metadata)
    assert metadata.calls == [(SOURCE_OF[category], "lang")]


@pytest.mark.parametrize(("category", "unit"), METADATA_PAIRS)
def test_ac2_counts_unknown_key_returns_404_and_skips_the_query(
    root: Path, category: str, unit: str, monkeypatch: pytest.MonkeyPatch
):
    runs: list[Any] = []
    real_run = DuckDBRunner.run

    async def spy_run(self: DuckDBRunner, fn: Any) -> Any:
        runs.append(fn)
        return await real_run(self, fn)

    monkeypatch.setattr(DuckDBRunner, "run", spy_run)
    metadata = FakeMetadataRepository(entries=set())
    _assert_not_found(_get(root, COUNTS_URL, _counts_params(category, "lang", unit), metadata))
    assert metadata.calls == [(SOURCE_OF[category], "lang")]
    assert runs == []


@pytest.mark.parametrize(
    ("category", "wrong_source"),
    [
        ("annotation_metadata", "document"),
        ("annotation_metadata", "sentence"),
        ("sentence_metadata", "annotation"),
        ("sentence_metadata", "document"),
        ("document_metadata", "annotation"),
        ("document_metadata", "sentence"),
    ],
)
def test_ac2_a_key_of_another_source_returns_404(root: Path, category: str, wrong_source: str):
    metadata = FakeMetadataRepository(entries={(wrong_source, "lang")})
    unit = ALLOWED_UNITS[category][-1]
    _assert_not_found(_get(root, COUNTS_URL, _counts_params(category, "lang", unit), metadata))


@pytest.mark.parametrize("key", SPECIAL_KEYS)
def test_ac2_the_key_is_passed_to_exists_verbatim(root: Path, key: str):
    metadata = FakeMetadataRepository()
    _ok(root, COUNTS_URL, _counts_params("document_metadata", key, "document"), metadata)
    assert metadata.calls == [("document", key)]


def test_ac2_node_counts_do_not_read_the_metadata_repository(root: Path):
    metadata = FakeMetadataRepository()
    _ok(root, COUNTS_URL, [("category", "node"), ("unit", "document")], metadata)
    assert metadata.calls == []


@pytest.mark.parametrize(("category", "unit"), METADATA_PAIRS)
def test_ac2_counts_reads_the_metadata_entry_before_the_duckdb_query(
    root: Path, category: str, unit: str, monkeypatch: pytest.MonkeyPatch
):
    events: list[str] = []
    real_run = DuckDBRunner.run

    async def spy_run(self: DuckDBRunner, fn: Any) -> Any:
        events.append("run")
        return await real_run(self, fn)

    monkeypatch.setattr(DuckDBRunner, "run", spy_run)
    metadata = FakeMetadataRepository(events=events)
    _ok(root, COUNTS_URL, _counts_params(category, "lang", unit), metadata)
    assert events == [f"exists:{SOURCE_OF[category]}:lang", "run"]


def test_ac2_cooccurrence_checks_both_metadata_axes_before_the_duckdb_query(
    root: Path, monkeypatch: pytest.MonkeyPatch
):
    events: list[str] = []
    real_run = DuckDBRunner.run

    async def spy_run(self: DuckDBRunner, fn: Any) -> Any:
        events.append("run")
        return await real_run(self, fn)

    monkeypatch.setattr(DuckDBRunner, "run", spy_run)
    metadata = FakeMetadataRepository(events=events)
    params = _cooc_params(("annotation_metadata", "sentiment"), ("document_metadata", "source"), "document")
    _ok(root, COOC_URL, params, metadata)
    assert set(metadata.calls) == {("annotation", "sentiment"), ("document", "source")}
    assert events.count("run") == 1
    assert events[-1] == "run"


@pytest.mark.parametrize(
    ("row", "col", "entries"),
    [
        pytest.param(
            ("annotation_metadata", "sentiment"),
            ("node", None),
            set(),
            id="row-metadata-unknown",
        ),
        pytest.param(
            ("node", None),
            ("document_metadata", "source"),
            set(),
            id="col-metadata-unknown",
        ),
        pytest.param(
            ("sentence_metadata", "topic"),
            ("document_metadata", "source"),
            {("sentence", "topic")},
            id="col-unknown-row-known",
        ),
        pytest.param(
            ("sentence_metadata", "topic"),
            ("document_metadata", "source"),
            {("document", "source")},
            id="row-unknown-col-known",
        ),
        pytest.param(
            ("document_metadata", "topic"),
            ("document_metadata", "source"),
            {("sentence", "topic"), ("document", "source")},
            id="row-key-of-another-source",
        ),
    ],
)
def test_ac2_cooccurrence_unknown_key_returns_404_and_skips_the_query(
    root: Path,
    row: tuple[str, str | None],
    col: tuple[str, str | None],
    entries: set[tuple[str, str]],
    monkeypatch: pytest.MonkeyPatch,
):
    runs: list[Any] = []
    real_run = DuckDBRunner.run

    async def spy_run(self: DuckDBRunner, fn: Any) -> Any:
        runs.append(fn)
        return await real_run(self, fn)

    monkeypatch.setattr(DuckDBRunner, "run", spy_run)
    metadata = FakeMetadataRepository(entries=entries)
    _assert_not_found(_get(root, COOC_URL, _cooc_params(row, col, "document"), metadata))
    assert metadata.calls, "the metadata repository was not read"
    assert runs == []


def test_ac2_node_cooccurrence_does_not_read_the_metadata_repository(root: Path):
    metadata = FakeMetadataRepository()
    _ok(root, COOC_URL, _cooc_params(("node", None), ("node", None), "sentence"), metadata)
    assert metadata.calls == []


# MetadataRepository.exists, through a fake AsyncSession -------------------------------------------------------------
def _fake_session(found: bool) -> tuple[Any, list[Any]]:
    """An ``AsyncSession`` stand-in that records statements and answers as if the entry was (not) found.

    The answer suits the common query shapes: ``select(exists(...))`` gives a bool, a ``count`` gives 1 or 0, and a
    select of a row or column gives a value or ``None``.
    """
    statements: list[Any] = []

    def answer(stmt: Any) -> Any:
        statements.append(stmt)
        sql = str(stmt).upper()
        if "EXISTS" in sql:
            return found
        if "COUNT(" in sql:
            return 1 if found else 0
        return MagicMock(name="row") if found else None

    def result_for(stmt: Any) -> Any:
        value = answer(stmt)
        result = MagicMock()
        for method in ("scalar", "scalar_one", "scalar_one_or_none", "first", "one_or_none"):
            getattr(result, method).return_value = value
        result.scalars.return_value.first.return_value = value
        result.scalars.return_value.one_or_none.return_value = value
        result.scalars.return_value.all.return_value = [value] if value else []
        result.all.return_value = [value] if value else []
        return result

    session = MagicMock()

    async def scalar(stmt: Any, *args: Any, **kwargs: Any) -> Any:
        return answer(stmt)

    async def execute(stmt: Any, *args: Any, **kwargs: Any) -> Any:
        return result_for(stmt)

    async def scalars(stmt: Any, *args: Any, **kwargs: Any) -> Any:
        return result_for(stmt).scalars()

    session.scalar = scalar
    session.execute = execute
    session.scalars = scalars
    session.commit = AsyncMock()
    session.flush = AsyncMock()
    return session, statements


def _exists(repository: MetadataRepository) -> Callable[..., Any]:
    exists = getattr(repository, "exists", None)
    assert exists is not None, "MetadataRepository.exists is not implemented"
    return exists


@pytest.mark.anyio
@pytest.mark.parametrize("found", [True, False])
@pytest.mark.parametrize("source", list(MetadataSource))
async def test_ac2_metadata_repository_exists_reads_global_metadata_through_the_session(
    found: bool, source: MetadataSource
):
    session, statements = _fake_session(found)
    repository = MetadataRepository(session)
    result = await _exists(repository)(source, DOT_KEY)
    assert result is found
    assert len(statements) == 1
    compiled = statements[0].compile()
    assert "global_metadata" in str(compiled)
    values = list(compiled.params.values())
    assert DOT_KEY in values
    assert any(value == source.value for value in values)
    session.commit.assert_not_awaited()


# --------------------------------------------------------------------------------------------------------------------
# AC3: queries.metadata_units value rules (pure Ibis)
# --------------------------------------------------------------------------------------------------------------------
def _metadata_units(table: Any, key: str, unit: str) -> Any:
    metadata_units = getattr(queries, "metadata_units", None)
    assert metadata_units is not None, "queries.metadata_units is not implemented"
    return metadata_units(table, key, unit)


def _execute(table: Any) -> list[dict[str, Any]]:
    return ibis.duckdb.connect().to_pyarrow(table).to_pylist()


def _document_memtable(rows: Sequence[DocumentRow]) -> Any:
    return ibis.memtable(
        {"document_id": [d for d, _ in rows], "metadata_json": [json.dumps(m) for _, m in rows]},
        schema={"document_id": "string", "metadata_json": "string"},
    )


def _sentence_memtable(rows: Sequence[SentenceRow]) -> Any:
    return ibis.memtable(
        {
            "document_id": [d for d, _, _ in rows],
            "sentence_id": [s for _, s, _ in rows],
            "metadata_json": [json.dumps(m) for _, _, m in rows],
        },
        schema={"document_id": "string", "sentence_id": "string", "metadata_json": "string"},
    )


def _annotation_memtable(rows: Sequence[AnnotationRow]) -> Any:
    return ibis.memtable(
        {
            "annotation_id": [f"a{i}" for i in range(len(rows))],
            "document_id": [d for d, _, _, _ in rows],
            "sentence_id": [s for _, s, _, _ in rows],
            "mapping": [m for _, _, m, _ in rows],
            "metadata_json": [json.dumps(meta) for _, _, _, meta in rows],
        },
        schema={
            "annotation_id": "string",
            "document_id": "string",
            "sentence_id": "string",
            "mapping": "string",
            "metadata_json": "string",
        },
    )


def _rows(table: Any) -> list[tuple[str, str, str]]:
    return sorted((r["item"], r["label"], r["unit_id"]) for r in _execute(table))


@pytest.mark.parametrize(
    ("value", "items"),
    [
        pytest.param("news", ["news"], id="string"),
        pytest.param("3", ["3"], id="string-that-looks-like-a-number"),
        pytest.param("true", ["true"], id="string-that-looks-like-a-boolean"),
        pytest.param("null", ["null"], id="string-null"),
        pytest.param('say "hi"', ['say "hi"'], id="string-with-quotes"),
        pytest.param("[1, 2]", ["[1, 2]"], id="string-that-looks-like-an-array"),
        pytest.param("über café", ["über café"], id="string-non-ascii"),
        pytest.param(3, ["3"], id="int"),
        pytest.param(0, ["0"], id="zero"),
        pytest.param(-7, ["-7"], id="negative-int"),
        pytest.param(12345678901, ["12345678901"], id="big-int"),
        pytest.param(2.5, ["2.5"], id="float"),
        pytest.param(-0.25, ["-0.25"], id="negative-float"),
        pytest.param(True, ["true"], id="true"),
        pytest.param(False, ["false"], id="false"),
        pytest.param(None, [], id="null"),
        pytest.param({"a": 1}, [], id="object"),
        pytest.param({}, [], id="empty-object"),
        pytest.param([], [], id="empty-array"),
        pytest.param(["a", "b"], ["a", "b"], id="array"),
        pytest.param(["a", "b", "a"], ["a", "b"], id="array-with-a-repeated-value"),
        pytest.param([1, 2.5, True, False, "x"], ["1", "2.5", "false", "true", "x"], id="array-of-mixed-scalars"),
        pytest.param(["3", 3], ["3"], id="array-with-string-3-and-number-3"),
        pytest.param([None, "a", None], ["a"], id="array-with-nulls"),
        pytest.param("", [""], id="empty-string"),
        pytest.param(["", "a"], ["", "a"], id="array-with-an-empty-string"),
        pytest.param([{"a": 1}, "x"], ["x"], id="array-with-an-object-element"),
        pytest.param([["a", "b"], "x"], ["x"], id="array-with-an-array-element"),
        pytest.param([[], "x"], ["x"], id="array-with-an-empty-array-element"),
        pytest.param([None, {}, []], [], id="array-of-only-skipped-elements"),
    ],
)
def test_ac3_metadata_units_value_rules(value: Any, items: list[str]):
    table = _document_memtable([("d1", {"k": value, "other": "ignored"})])
    assert _rows(_metadata_units(table, "k", "document")) == [(item, item, "d1") for item in items]


def test_ac3_metadata_units_skips_missing_keys_and_reads_keys_literally():
    table = _document_memtable(
        [
            ("d1", {"a": {"b": "WRONG"}, "x": ["WRONG"]}),
            ("d2", {DOT_KEY: "dot", BRACKET_KEY: "bracket", QUOTE_KEY: "quote", DOLLAR_KEY: 1, SPACE_KEY: "s"}),
            ("d3", {UNICODE_KEY: "ü"}),
        ]
    )
    assert _rows(_metadata_units(table, DOT_KEY, "document")) == [("dot", "dot", "d2")]
    assert _rows(_metadata_units(table, BRACKET_KEY, "document")) == [("bracket", "bracket", "d2")]
    assert _rows(_metadata_units(table, QUOTE_KEY, "document")) == [("quote", "quote", "d2")]
    assert _rows(_metadata_units(table, DOLLAR_KEY, "document")) == [("1", "1", "d2")]
    assert _rows(_metadata_units(table, SPACE_KEY, "document")) == [("s", "s", "d2")]
    assert _rows(_metadata_units(table, UNICODE_KEY, "document")) == [("ü", "ü", "d3")]
    assert _rows(_metadata_units(table, "nope", "document")) == []


@pytest.mark.parametrize("key", POINTER_KEYS)
def test_ac3_metadata_units_reads_slash_and_tilde_keys_literally(key: str):
    # Every pointer key and every decoy sit in one document: a wrong escape reads a decoy (or another pointer key).
    table = _document_memtable([("d1", {**POINTER_DECOYS, **POINTER_VALUES})])
    value = POINTER_VALUES[key]
    assert _rows(_metadata_units(table, key, "document")) == [(value, value, "d1")]


def test_ac3_metadata_units_does_not_read_a_decoy_when_the_pointer_key_is_missing():
    # Only the decoys exist: a wrong escape would find "WRONG", the literal key finds nothing.
    table = _document_memtable([("d1", {**POINTER_DECOYS, ROOT_SLASH_KEY: "WRONG", TILDE_ONE_KEY: "WRONG"})])
    for key in [SLASH_KEY, TILDE_ZERO_KEY, TILDE_SLASH_KEY]:
        assert _rows(_metadata_units(table, key, "document")) == [], key


def test_ac3_metadata_units_counts_a_document_once_per_item_across_its_rows():
    # The same document in two jobs, or a value repeated in an array: still one unit per item.
    table = _document_memtable([("d1", {"k": ["a", "a"]}), ("d1", {"k": "a"}), ("d2", {"k": "a"})])
    assert _rows(_metadata_units(table, "k", "document")) == [("a", "a", "d1"), ("a", "a", "d2")]


def test_ac3_metadata_units_returns_string_columns_item_label_unit_id():
    table = _document_memtable([("d1", {"k": 3})])
    expr = _metadata_units(table, "k", "document")
    assert list(expr.columns) == ["item", "label", "unit_id"]
    assert all(expr.schema()[name].is_string() for name in expr.columns)


@pytest.mark.parametrize("unit", ["mention", "sentence", "document"])
def test_ac3_ac4_metadata_units_of_annotations_use_the_node_unit_ids(unit: str):
    table = _annotation_memtable(ANNOTATIONS)
    expected_ids = {r["unit_id"] for r in _execute(table.select(unit_id=queries.unit_id(table, unit)))}
    rows = _rows(_metadata_units(table, "sentiment", unit))
    assert {unit_id for _, _, unit_id in rows} <= expected_ids
    oracle = _metadata_unit_items("annotation_metadata", "sentiment", unit)
    assert len(rows) == sum(len(items) for items in oracle.values())


@pytest.mark.parametrize("unit", ["sentence", "document"])
def test_ac4_metadata_units_of_sentences_use_the_sentence_key(unit: str):
    table = _sentence_memtable(SENTENCES)
    rows = _rows(_metadata_units(table, "topic", unit))
    expected_ids = {r["unit_id"] for r in _execute(table.select(unit_id=queries.unit_id(table, unit)))}
    assert {unit_id for _, _, unit_id in rows} <= expected_ids
    if unit == "sentence":
        # d1 s1 holds ["sports", "politics", "sports"]: one row per distinct item.
        d1_s1 = _execute(
            table.filter(table.sentence_id == "s1")
            .filter(table.document_id == "d1")
            .select(unit_id=queries.sentence_key(table))
        )[0]["unit_id"]
        assert [item for item, _, unit_id in rows if unit_id == d1_s1] == ["politics", "sports"]


def test_ac4_same_sentence_id_in_two_documents_is_two_sentences():
    table = _sentence_memtable([("d1", "s0", {"k": "a"}), ("d2", "s0", {"k": "a"})])
    assert len(_rows(_metadata_units(table, "k", "sentence"))) == 2
    assert len(_rows(_metadata_units(table, "k", "document"))) == 2


# --------------------------------------------------------------------------------------------------------------------
# AC3 / AC4: counts through the route, every category with every allowed unit
# --------------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("category", "unit", "key"),
    [(c, u, k) for c, u in METADATA_PAIRS for k in KEYS[c]],
)
def test_ac3_ac4_counts_match_the_oracle(root: Path, category: str, unit: str, key: str):
    body = _ok(root, COUNTS_URL, _counts_params(category, key, unit, ("limit", "100")))
    expected = _expected_counts(category, key, unit)
    assert body["items"] == expected
    assert body["total"] == len(expected)


@pytest.mark.parametrize(
    ("category", "unit", "key", "expected"),
    [
        pytest.param(
            "document_metadata", "document", "year", [("2020", 2), ("2.5", 1)], id="document-number-text-and-string"
        ),
        pytest.param("document_metadata", "document", "flag", [("true", 2), ("false", 1)], id="document-booleans"),
        pytest.param(
            "document_metadata", "document", "tags", [("3", 2), ("a", 2), ("b", 2), ("true", 1)], id="document-array"
        ),
        pytest.param("document_metadata", "document", "score", [], id="document-objects-skipped"),
        pytest.param("document_metadata", "document", "missing", [], id="document-missing-key"),
        pytest.param("document_metadata", "document", DOT_KEY, [("dot", 1)], id="document-dot-key"),
        pytest.param("document_metadata", "document", BRACKET_KEY, [("bracket", 1)], id="document-bracket-key"),
        pytest.param("document_metadata", "document", QUOTE_KEY, [('say "hi"', 1)], id="document-quote-key"),
        pytest.param("document_metadata", "document", SPACE_KEY, [("spaced", 1)], id="document-space-key"),
        pytest.param("document_metadata", "document", DOLLAR_KEY, [("2.5", 1), ("3", 1)], id="document-dollar-key"),
        pytest.param("document_metadata", "document", UNICODE_KEY, [("über", 1)], id="document-unicode-key"),
        pytest.param("document_metadata", "document", SLASH_KEY, [("slash", 1)], id="document-slash-key"),
        pytest.param("document_metadata", "document", TILDE_ONE_KEY, [("tilde-one", 1)], id="document-tilde-one-key"),
        pytest.param(
            "document_metadata", "document", TILDE_ZERO_KEY, [("tilde-zero", 1)], id="document-tilde-zero-key"
        ),
        pytest.param(
            "document_metadata", "document", TILDE_SLASH_KEY, [("tilde-slash", 1)], id="document-tilde-slash-key"
        ),
        pytest.param("document_metadata", "document", ROOT_SLASH_KEY, [("root-slash", 1)], id="document-root-slash"),
        pytest.param("document_metadata", "document", "lang", [("doc-en", 2), ("doc-fr", 1)], id="document-lang"),
        pytest.param("sentence_metadata", "sentence", "len", [("3", 2), ("2.5", 1)], id="sentence-number"),
        pytest.param("sentence_metadata", "sentence", "neg", [("false", 1), ("true", 1)], id="sentence-booleans"),
        pytest.param("sentence_metadata", "document", "lang", [("sent-en", 1), ("sent-fr", 1)], id="sentence-lang"),
        pytest.param(
            "sentence_metadata", "sentence", "topic", [("politics", 3), ("sports", 3), ("x.y", 1)], id="sentence-array"
        ),
        pytest.param(
            "annotation_metadata", "mention", "sentiment", [("pos", 4), ("neg", 3), ("neu", 2)], id="annotation-mention"
        ),
        pytest.param(
            "annotation_metadata", "sentence", "sentiment", [("pos", 4), ("neg", 3), ("neu", 2)], id="annotation-sent"
        ),
        pytest.param(
            "annotation_metadata", "document", "sentiment", [("neg", 3), ("pos", 3), ("neu", 2)], id="annotation-doc"
        ),
        # a0 conf 3, a1 conf "3", a5 conf [3, "3"] (once), a2 conf 2.5; a3 conf is an object.
        pytest.param("annotation_metadata", "mention", "conf", [("3", 3), ("2.5", 1)], id="annotation-number"),
        pytest.param("annotation_metadata", "document", "conf", [("3", 2), ("2.5", 1)], id="annotation-number-doc"),
        pytest.param("annotation_metadata", "mention", "ok", [("false", 1), ("true", 1)], id="annotation-booleans"),
        pytest.param("annotation_metadata", "mention", "lang", [("ann-en", 1), ("ann-fr", 1)], id="annotation-lang"),
        pytest.param("annotation_metadata", "mention", DOT_KEY, [("ann-dot", 1)], id="annotation-dot-key"),
    ],
)
def test_ac3_counts_exact_items(root: Path, category: str, unit: str, key: str, expected: list[tuple[str, int]]):
    body = _ok(root, COUNTS_URL, _counts_params(category, key, unit, ("limit", "100")))
    assert body["items"] == [{"item": item, "label": item, "count": count} for item, count in expected]
    assert body["total"] == len(expected)


def test_ac3_items_have_exactly_three_keys_and_int_counts(root: Path):
    body = _ok(root, COUNTS_URL, _counts_params("document_metadata", "tags", "document"))
    assert body["items"]
    for item in body["items"]:
        assert set(item) == {"item", "label", "count"}
        assert isinstance(item["item"], str) and item["label"] == item["item"]
        assert isinstance(item["count"], int) and not isinstance(item["count"], bool)


def test_ac4_metadata_counts_page_like_node_counts(tmp_path: Path):
    docs: list[DocumentRow] = [(f"d{i}", {"n": [str(j) for j in range(i + 1)]}) for i in range(7)]
    _write_job(tmp_path, "job-1", None, docs, None)
    # Item "0" is in 7 documents, "1" in 6, ... "6" in 1.
    first = _ok(tmp_path, COUNTS_URL, _counts_params("document_metadata", "n", "document", ("limit", "5")))
    assert _items_only(first["items"]) == [("0", 7), ("1", 6), ("2", 5), ("3", 4), ("4", 3)]
    assert (first["total"], first["total_pages"], first["next_cursor"], first["previous_cursor"]) == (7, 2, 2, None)
    second = _ok(
        tmp_path, COUNTS_URL, _counts_params("document_metadata", "n", "document", ("limit", "5"), ("cursor", "2"))
    )
    assert _items_only(second["items"]) == [("5", 2), ("6", 1)]
    assert (second["total"], second["total_pages"], second["next_cursor"], second["previous_cursor"]) == (7, 2, None, 1)


def test_ac4_ties_sort_by_item_ascending(tmp_path: Path):
    _write_job(tmp_path, "job-1", None, [("d1", {"k": ["b", "B", "a", "10", "9"]})], None)
    body = _ok(tmp_path, COUNTS_URL, _counts_params("document_metadata", "k", "document"))
    assert [item["item"] for item in body["items"]] == ["10", "9", "B", "a", "b"]


@pytest.mark.anyio
@pytest.mark.parametrize(("category", "unit"), METADATA_PAIRS)
async def test_ac4_repository_counts_metadata(root: Path, category: str, unit: str):
    key = {"annotation_metadata": "sentiment", "sentence_metadata": "topic", "document_metadata": "source"}[category]
    query = schemas.CountsQuery(category=category, key=key, unit=unit, limit=100)
    response = await AnalyticsRepository(root).counts(query, [])
    assert [item.model_dump() for item in response.items] == _expected_counts(category, key, unit)


# --------------------------------------------------------------------------------------------------------------------
# AC4: co-occurrence pairs any two categories on the shared unit keys
# --------------------------------------------------------------------------------------------------------------------
def _cooc_expected(
    row: tuple[str, str | None], col: tuple[str, str | None], unit: str, min_count: int = 1, **sources: bool
) -> dict[str, Any]:
    row_units = _unit_items(row, unit, **sources)
    col_units = _unit_items(col, unit, **sources)
    row_items = _expected_items(row[0], row_units)
    col_items = _expected_items(col[0], col_units)

    def page(items: list[dict[str, Any]]) -> dict[str, Any]:
        if not items:
            return EMPTY_PAGE
        return {"items": items, "total": len(items), "total_pages": 1, "next_cursor": None, "previous_cursor": None}

    cells = _expected_cells(
        row_units, col_units, [i["item"] for i in row_items], [i["item"] for i in col_items], min_count
    )
    if not row_items or not col_items:
        cells = []
    return {"rows": page(row_items), "columns": page(col_items), "cells": cells}


SPECS: dict[str, list[tuple[str, str | None]]] = {
    "node": [("node", None)],
    "annotation_metadata": [("annotation_metadata", "sentiment"), ("annotation_metadata", "conf")],
    "sentence_metadata": [("sentence_metadata", "topic"), ("sentence_metadata", "len")],
    "document_metadata": [("document_metadata", "source"), ("document_metadata", "tags")],
}
COOC_CASES = [
    pytest.param(row, col, unit, id=f"{row[0]}:{row[1]}-x-{col[0]}:{col[1]}-{unit}")
    for row_category, row_specs in SPECS.items()
    for col_category, col_specs in SPECS.items()
    for row in row_specs
    for col in col_specs
    for unit in ALLOWED_UNITS[row_category]
    if unit in ALLOWED_UNITS[col_category] and not (row_category == col_category == "node")
]


@pytest.mark.parametrize(("row", "col", "unit"), COOC_CASES)
def test_ac4_cooccurrence_of_any_two_categories_matches_the_oracle(
    root: Path, row: tuple[str, str | None], col: tuple[str, str | None], unit: str
):
    params = _cooc_params(row, col, unit, ("row_limit", "100"), ("col_limit", "100"))
    assert _ok(root, COOC_URL, params) == _cooc_expected(row, col, unit)


def test_ac4_nodes_against_document_source_count_documents_with_both(root: Path):
    params = _cooc_params(("node", None), ("document_metadata", "source"), "document", ("row_limit", "100"))
    body = _ok(root, COOC_URL, params)
    cells = {(c["row"], c["column"]): c["count"] for c in body["cells"]}
    # Person subtree: d1 (news) and d2 (blog). ALL: d1, d2, d3 (news, blog, news). Attack: d2 (blog).
    assert cells[(PERSON, "news")] == 1
    assert cells[(PERSON, "blog")] == 1
    assert cells[(ALL, "news")] == 2
    assert cells[(ATTACK, "blog")] == 1
    assert (ATTACK, "news") not in cells
    # d4 has source "3" but no annotations, so no node pairs with it.
    assert not any(column == "3" for _, column in cells)
    assert [item["item"] for item in body["columns"]["items"]] == ["news", "3", "blog"]


def test_ac4_annotation_metadata_against_document_metadata(root: Path):
    params = _cooc_params(("annotation_metadata", "sentiment"), ("document_metadata", "source"), "document")
    body = _ok(root, COOC_URL, params)
    cells = {(c["row"], c["column"]): c["count"] for c in body["cells"]}
    # sentiment pos: d1, d2, d3; neg: d1, d2, d3; neu: d1, d2. source news: d1, d3; blog: d2.
    assert cells == {
        ("neg", "news"): 2,
        ("neg", "blog"): 1,
        ("pos", "news"): 2,
        ("pos", "blog"): 1,
        ("neu", "news"): 1,
        ("neu", "blog"): 1,
    }


def test_ac4_annotation_metadata_against_sentence_metadata_by_sentence(root: Path):
    params = _cooc_params(("annotation_metadata", "sentiment"), ("sentence_metadata", "topic"), "sentence")
    body = _ok(root, COOC_URL, params)
    cells = {(c["row"], c["column"]): c["count"] for c in body["cells"]}
    # pos sentences: d1s0 (sports), d1s1 (sports, politics), d2s1 (sports), d3s0 (none).
    assert cells[("pos", "sports")] == 3
    assert cells[("pos", "politics")] == 1
    assert ("pos", "x.y") not in cells


def test_ac4_the_same_metadata_on_both_axes(root: Path):
    params = _cooc_params(("document_metadata", "tags"), ("document_metadata", "tags"), "document")
    body = _ok(root, COOC_URL, params)
    cells = {(c["row"], c["column"]): c["count"] for c in body["cells"]}
    assert cells[("a", "a")] == 2
    assert cells[("3", "a")] == 1
    assert cells[("a", "b")] == 1


def test_ac4_cooccurrence_min_count_applies_to_metadata_cells(root: Path):
    row, col = ("annotation_metadata", "sentiment"), ("document_metadata", "source")
    body = _ok(root, COOC_URL, _cooc_params(row, col, "document", ("min_count", "2")))
    assert body == _cooc_expected(row, col, "document", min_count=2)
    assert all(cell["count"] >= 2 for cell in body["cells"])
    assert body["cells"]


@pytest.mark.anyio
async def test_ac4_repository_cooccurrence_of_two_metadata_axes(root: Path):
    query = schemas.CooccurrenceQuery(
        row_category="sentence_metadata",
        row_key="topic",
        col_category="document_metadata",
        col_key="source",
        unit="document",
    )
    response = await AnalyticsRepository(root).cooccurrence(query, [])
    expected = _cooc_expected(("sentence_metadata", "topic"), ("document_metadata", "source"), "document")
    assert response.model_dump() == expected


def test_ac4_cooccurrence_metadata_axes_fit_on_one_page_with_limit_5(root: Path):
    row, col = ("document_metadata", "tags"), ("annotation_metadata", "sentiment")
    params = _cooc_params(row, col, "document", ("row_limit", "5"), ("col_limit", "5"))
    body = _ok(root, COOC_URL, params)
    assert body == _cooc_expected(row, col, "document")


# Seven documents: row key "n" holds items "0".."6" ("0" in 7 documents, ... "6" in 1); column key "c" holds items
# "c0".."c5" ("c0" in 6 documents, ... "c5" in 1). Both axes have more than one page of 5.
PAGING_DOCUMENTS: list[DocumentRow] = [
    (f"d{i}", {"n": [str(j) for j in range(i + 1)], "c": [f"c{j}" for j in range(6 - i)]}) for i in range(7)
]


def _paging_units(key: str) -> dict[Any, set[str]]:
    return {d: items for d, meta in PAGING_DOCUMENTS if (items := _value_items(meta, key))}


@pytest.mark.parametrize(
    ("row_cursor", "col_cursor", "rows", "columns"),
    [
        pytest.param(
            1,
            1,
            [("0", 7), ("1", 6), ("2", 5), ("3", 4), ("4", 3)],
            [("c0", 6), ("c1", 5), ("c2", 4), ("c3", 3), ("c4", 2)],
            id="page-1-x-page-1",
        ),
        pytest.param(2, 1, [("5", 2), ("6", 1)], [("c0", 6), ("c1", 5), ("c2", 4), ("c3", 3), ("c4", 2)], id="2-x-1"),
        pytest.param(1, 2, [("0", 7), ("1", 6), ("2", 5), ("3", 4), ("4", 3)], [("c5", 1)], id="page-1-x-page-2"),
        pytest.param(2, 2, [("5", 2), ("6", 1)], [("c5", 1)], id="page-2-x-page-2"),
    ],
)
def test_ac4_cooccurrence_metadata_axes_page_on_their_own(
    tmp_path: Path,
    row_cursor: int,
    col_cursor: int,
    rows: list[tuple[str, int]],
    columns: list[tuple[str, int]],
):
    _write_job(tmp_path, "job-1", None, PAGING_DOCUMENTS, None)
    params = _cooc_params(
        ("document_metadata", "n"),
        ("document_metadata", "c"),
        "document",
        ("row_limit", "5"),
        ("col_limit", "5"),
        ("row_cursor", str(row_cursor)),
        ("col_cursor", str(col_cursor)),
    )
    body = _ok(tmp_path, COOC_URL, params)

    assert _items_only(body["rows"]["items"]) == rows
    assert (body["rows"]["total"], body["rows"]["total_pages"]) == (7, 2)
    assert (body["rows"]["next_cursor"], body["rows"]["previous_cursor"]) == (
        (2, None) if row_cursor == 1 else (None, 1)
    )
    assert _items_only(body["columns"]["items"]) == columns
    assert (body["columns"]["total"], body["columns"]["total_pages"]) == (6, 2)
    assert (body["columns"]["next_cursor"], body["columns"]["previous_cursor"]) == (
        (2, None) if col_cursor == 1 else (None, 1)
    )

    # The cells cover only the paged row and column items, with the counts of the oracle.
    expected = _expected_cells(
        _paging_units("n"), _paging_units("c"), [item for item, _ in rows], [item for item, _ in columns]
    )
    assert body["cells"] == expected
    assert {cell["row"] for cell in body["cells"]} <= {item for item, _ in rows}
    assert {cell["column"] for cell in body["cells"]} <= {item for item, _ in columns}


# --------------------------------------------------------------------------------------------------------------------
# AC5: no document or sentence rows give no items, total 0
# --------------------------------------------------------------------------------------------------------------------
@pytest.fixture
def annotations_only(tmp_path: Path) -> Path:
    """A snapshot published before story 076: annotation files, no documents/ or sentences/."""
    _write_job(tmp_path, "job-1", ANNOTATIONS, None, None)
    return tmp_path


@pytest.mark.parametrize(
    ("category", "key", "unit"),
    [
        ("document_metadata", "source", "document"),
        ("sentence_metadata", "topic", "sentence"),
        ("sentence_metadata", "topic", "document"),
    ],
)
def test_ac5_without_document_or_sentence_rows_the_category_is_empty(
    annotations_only: Path, category: str, key: str, unit: str
):
    assert _ok(annotations_only, COUNTS_URL, _counts_params(category, key, unit, ("cursor", "2"))) == EMPTY_PAGE


def test_ac5_annotation_metadata_still_counts_without_document_or_sentence_rows(annotations_only: Path):
    body = _ok(annotations_only, COUNTS_URL, _counts_params("annotation_metadata", "sentiment", "document"))
    assert body["items"] == _expected_counts("annotation_metadata", "sentiment", "document")


@pytest.mark.parametrize(("category", "unit"), METADATA_PAIRS)
def test_ac5_no_snapshot_gives_no_items(tmp_path: Path, category: str, unit: str):
    assert _ok(tmp_path, COUNTS_URL, _counts_params(category, "lang", unit)) == EMPTY_PAGE


def test_ac5_cooccurrence_against_a_missing_source_has_an_empty_axis_and_no_cells(annotations_only: Path):
    params = _cooc_params(("node", None), ("document_metadata", "source"), "document", ("row_limit", "100"))
    body = _ok(annotations_only, COOC_URL, params)
    assert body["columns"] == EMPTY_PAGE
    assert body["cells"] == []
    assert body["rows"] == _cooc_expected(("node", None), ("document_metadata", "source"), "document")["rows"]


def test_ac5_cooccurrence_of_two_missing_sources_is_empty(annotations_only: Path):
    params = _cooc_params(("sentence_metadata", "topic"), ("document_metadata", "source"), "document")
    assert _ok(annotations_only, COOC_URL, params) == {"rows": EMPTY_PAGE, "columns": EMPTY_PAGE, "cells": []}


def test_ac4_ac5_document_and_sentence_rows_count_without_annotation_files(tmp_path: Path):
    # Documents with no annotations publish document and sentence rows but no annotation file.
    _write_job(tmp_path, "job-1", None, DOCUMENTS, SENTENCES)
    documents = _ok(tmp_path, COUNTS_URL, _counts_params("document_metadata", "source", "document"))
    assert _items_only(documents["items"]) == [("news", 2), ("blog", 1)]
    sentences = _ok(tmp_path, COUNTS_URL, _counts_params("sentence_metadata", "topic", "sentence"))
    assert _items_only(sentences["items"]) == [("sports", 3), ("politics", 2), ("x.y", 1)]
    annotations = _ok(tmp_path, COUNTS_URL, _counts_params("annotation_metadata", "sentiment", "mention"))
    assert annotations == EMPTY_PAGE
