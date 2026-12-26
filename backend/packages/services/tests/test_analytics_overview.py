"""Tests for ``GET /analytics/overview`` (story 169).

Parquet files live in ``tmp_path``; the ontology repository is a fake that serves a real ``Ontology``. No models, GPU,
network or database are used.
"""

from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pyarrow as pa
import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

from lang3s.nlp.ontology import Ontology, OntologyEntry
from lang3s.services.apps.main import app as main_app
from lang3s.services.apps.main import global_coded_exception_handler
from lang3s.services.common.exceptions import CodedException
from lang3s.services.common.security import AuthedUser, require_auth
from lang3s.services.domain.analytics import generations, snapshots
from lang3s.services.domain.analytics.repository import AnalyticsRepository, get_analytics_repository
from lang3s.services.domain.analytics.router import analytics_router
from lang3s.services.domain.ontology.router import get_ontology_repository

USER = AuthedUser(user_id="user-1", role="user", permissions={})
OVERVIEW_URL = "/analytics/overview"
GEN = "gen-0001"
COUNT_FIELDS = (
    "document_count",
    "sentence_count",
    "entity_mention_count",
    "event_mention_count",
    "kb_entity_count",
    "topic_sentence_count",
    "kb_eligible_mention_count",
    "kb_linked_mention_count",
)

type AnnotationTuple = tuple[str | None, str | None, str | None, str, str | None]
"""``(annotation_id, document_id, sentence_id, type, mapping)``."""
type SentenceTuple = tuple[str | None, str | None]
"""``(document_id, sentence_id)``."""


def _node(
    path: str,
    *children: OntologyEntry,
    mappings: Sequence[str] = (),
    include_in_kb: bool | None = None,
    inherit: bool = True,
) -> OntologyEntry:
    properties: dict[str, Any] = {}
    if include_in_kb is not None:
        properties["includeInKb"] = {"value": include_in_kb, "dataType": "boolean", "inherit": inherit}
    return OntologyEntry.model_validate(
        {
            "name": path.rsplit(".", 1)[-1],
            "path": path,
            "description": path,
            "mappings": list(mappings),
            "properties": properties,
            "children": list(children),
        }
    )


def _ontology() -> Ontology:
    return Ontology(
        root=_node(
            "ALL",
            _node(
                "ALL.Entity",
                _node(
                    "ALL.Entity.Physical",
                    _node(
                        "ALL.Entity.Physical.Animate",
                        _node("ALL.Entity.Physical.Animate.Person", mappings=["entity:person", "entity:human"]),
                    ),
                    _node("ALL.Entity.Physical.Place", mappings=["entity:place"], include_in_kb=False),
                    mappings=["entity:physical"],
                    include_in_kb=True,
                ),
                _node(
                    "ALL.Entity.Organization",
                    _node("ALL.Entity.Organization.Company", mappings=["entity:company"]),
                    mappings=["entity:org"],
                    include_in_kb=True,
                    inherit=False,
                ),
                _node("ALL.Entity.Date", mappings=["entity:date"]),
                mappings=["entity:thing"],
            ),
            _node("ALL.EntityOther", mappings=["entityother:thing"], include_in_kb=True),
            _node("ALL.State", _node("ALL.State.Emotion", mappings=["state:emotion"], include_in_kb=True)),
            _node("ALL.Event", _node("ALL.Event.Attack", mappings=["event:attack"])),
        )
    )


class FakeOntologyRepository:
    """Stands in for ``OntologyRepository``."""

    def __init__(self, ontology: Ontology) -> None:
        self.ontology = ontology

    async def get_ontology(self) -> Ontology:
        return self.ontology


# ====================================================================================================================
# Snapshot writers
# ====================================================================================================================
def _new_generation(root: Path, name: str = GEN) -> Path:
    generation = root / name
    (generation / "annotations").mkdir(parents=True)
    generations.write_current(root, name)
    return generation


def _write_job(
    base: Path,
    annotations: Sequence[AnnotationTuple] = (),
    *,
    documents: Sequence[str | None] = (),
    sentences: Sequence[SentenceTuple] = (),
    job: str = "job-1",
) -> None:
    """Write one job below ``<base>/annotations/``. Like production, no file is written for an empty table."""
    job_dir = base / "annotations" / job
    tables = [
        (
            job_dir,
            snapshots.ANNOTATION_SCHEMA,
            [
                {
                    "annotation_id": annotation_id,
                    "document_id": document_id,
                    "sentence_id": sentence_id,
                    "type": type_,
                    "value": "x",
                    "mapping": mapping,
                    "content": "x",
                    "normalized": "x",
                    "metadata_json": "{}",
                    "source": "test",
                }
                for annotation_id, document_id, sentence_id, type_, mapping in annotations
            ],
        ),
        (
            job_dir / generations.DOCUMENTS_DIR,
            snapshots.DOCUMENT_SCHEMA,
            [{"document_id": d, "metadata_json": "{}"} for d in documents],
        ),
        (
            job_dir / generations.SENTENCES_DIR,
            snapshots.SENTENCE_SCHEMA,
            [{"document_id": d, "sentence_id": s, "metadata_json": "{}"} for d, s in sentences],
        ),
    ]
    for directory, schema, rows in tables:
        if rows:
            snapshots.write_annotation_file(directory, pa.Table.from_pylist(rows, schema=schema))


def _write_topics(generation: Path, rows: Sequence[tuple[str | None, str | None, int]]) -> None:
    """Write ``(document_id, sentence_id, topic_id)`` rows as the generation's topics."""
    target = snapshots.new_topics_dir(generation)
    snapshots.write_topic_rows(
        target,
        [{"document_id": d, "sentence_id": s, "topic_id": t, "topic_name": f"topic {t}"} for d, s, t in rows],
    )
    snapshots.link_topics_dir(generation, target)


def _write_kb(
    generation: Path, entity_ids: Sequence[int | None], links: Sequence[tuple[str | None, int | None]] = ()
) -> None:
    """Write the KB entities, and ``(annotation_id, kb_entity_id)`` rows as the KB mentions (no files without rows)."""
    entities = snapshots.new_kb_entities_dir(generation)
    snapshots.write_kb_entity_rows(
        entities, [{"kb_entity_id": i, "canonical_name": f"e{i}", "ontology_path": "ALL.Entity"} for i in entity_ids]
    )
    snapshots.link_kb_entities_dir(generation, entities)
    if not links:
        return
    mentions = snapshots.new_kb_mentions_dir(generation)
    snapshots.write_kb_mention_rows(
        mentions / "job-1",
        [{"annotation_id": a, "document_id": "d1", "sentence_id": "s1", "kb_entity_id": k} for a, k in links],
    )
    snapshots.link_kb_mentions_dir(generation, mentions)


# ====================================================================================================================
# Requests
# ====================================================================================================================
def _client(root: Path, *, authenticated: bool = True, ontology: Ontology | None = None) -> TestClient:
    app = FastAPI()

    @app.exception_handler(CodedException)
    async def _coded(request: Request, exc: CodedException):
        return await global_coded_exception_handler(request, exc)

    app.include_router(analytics_router)
    if authenticated:
        app.dependency_overrides[require_auth] = lambda: USER
    app.dependency_overrides[get_analytics_repository] = lambda: AnalyticsRepository(root)
    app.dependency_overrides[get_ontology_repository] = lambda: FakeOntologyRepository(ontology or _ontology())
    return TestClient(app, raise_server_exceptions=False)


def _overview(root: Path, *, ontology: Ontology | None = None) -> dict[str, Any]:
    response = _client(root, ontology=ontology).get(OVERVIEW_URL)
    assert response.status_code == 200, response.text
    return response.json()


def _assert_counts(root: Path, **expected: int) -> None:
    """Assert the counts named in ``expected``; the others are not checked."""
    body = _overview(root)
    assert {name: body[name] for name in expected} == expected


# ====================================================================================================================
# AC1 and AC9: contract and authentication
# ====================================================================================================================
def test_ac1_openapi_registers_analytics_overview():
    paths = main_app.openapi()["paths"]
    assert OVERVIEW_URL in paths
    assert paths[OVERVIEW_URL]["get"]["operationId"] == "analyticsOverview"


def test_ac1_returns_the_eight_integer_counts(tmp_path: Path):
    generation = _new_generation(tmp_path)
    _write_job(
        generation,
        [
            ("a1", "d1", "s1", "entity", "entity:person"),
            ("a2", "d1", "s1", "entity", "entity:org"),
            ("a3", "d1", "s2", "entity", "entity:human"),
            ("a4", "d1", "s3", "entity", "entity:date"),
            ("a5", "d1", "s3", "event", "event:attack"),
            ("a6", "d1", "s4", "event", None),
        ],
        documents=["d1", "d2"],
        sentences=[("d1", "s1"), ("d1", "s2"), ("d1", "s3"), ("d1", "s4"), ("d2", "s1")],
    )
    _write_job(
        generation,
        [
            ("a7", "d3", "s1", "entity", "entity:person"),
            ("a8", "d3", "s2", "entity", "entity:physical"),
            ("a9", "d3", "s2", "entity", "entity:org"),
            ("a10", "d3", "s3", "entity", "entity:person"),
            ("a11", "d3", "s3", "event", "event:attack"),
            ("a12", "d3", "s3", "emotion", "state:emotion"),
        ],
        documents=["d3", "d4"],
        sentences=[("d3", "s1"), ("d3", "s2"), ("d3", "s3"), ("d4", "s1")],
        job="job-2",
    )
    _write_topics(
        generation,
        [("d1", "s1", 1), ("d1", "s2", 1), ("d1", "s2", 2), ("d2", "s1", 2), ("d3", "s1", 1), ("d4", "s1", 3)],
    )
    _write_kb(generation, [1, 2], [("a1", 1), ("a2", 2), ("a3", 1), ("a7", 1), ("a9", 2), ("a10", 1)])

    body = _overview(tmp_path)

    # Every value is different, so a swapped field fails.
    assert body == {
        "document_count": 4,
        "sentence_count": 9,
        "entity_mention_count": 8,
        "event_mention_count": 3,
        "kb_entity_count": 2,
        "topic_sentence_count": 5,
        "kb_eligible_mention_count": 7,
        "kb_linked_mention_count": 6,
    }
    assert all(type(value) is int for value in body.values())


def test_ac9_request_without_a_token_returns_401(tmp_path: Path):
    assert _client(tmp_path, authenticated=False).get(OVERVIEW_URL).status_code == 401


# ====================================================================================================================
# AC2 and AC8: documents and sentences
# ====================================================================================================================
def test_ac2_counts_distinct_documents_and_sentences_including_unannotated_ones(tmp_path: Path):
    generation = _new_generation(tmp_path)
    _write_job(
        generation,
        [("a1", "d1", "s1", "entity", "entity:person")],
        documents=["d1", "d2"],
        sentences=[("d1", "s1"), ("d1", "s2"), ("d2", "s1")],
    )
    # d1 is in both jobs. Sentence ids are unique only within a document, so d3's s1 is another sentence.
    _write_job(
        generation,
        [("a2", "d1", "s1", "entity", "entity:person")],
        documents=["d1", "d3", "d4"],
        sentences=[("d1", "s1"), ("d3", "s1")],
        job="job-2",
    )
    _assert_counts(tmp_path, document_count=4, sentence_count=4)


def test_ac2_counts_documents_and_sentences_when_nothing_is_annotated(tmp_path: Path):
    _write_job(_new_generation(tmp_path), documents=["d1", "d2"], sentences=[("d1", "s1"), ("d1", "s2"), ("d2", "s1")])
    assert _overview(tmp_path) == dict.fromkeys(COUNT_FIELDS, 0) | {"document_count": 2, "sentence_count": 3}


@pytest.mark.parametrize(
    ("with_newer_job", "document_count", "sentence_count"),
    [
        pytest.param(False, 2, 3, id="annotation-files-only"),
        pytest.param(True, 4, 6, id="older-job-mixed-with-newer-job"),
    ],
)
def test_ac8_jobs_without_document_and_sentence_files_count_their_annotations_ids(
    tmp_path: Path, with_newer_job: bool, document_count: int, sentence_count: int
):
    generation = _new_generation(tmp_path)
    _write_job(
        generation,
        [
            ("a1", "d1", "s1", "entity", "entity:person"),
            ("a2", "d1", "s1", "entity", None),
            ("a3", "d1", "s2", "event", None),
            ("a4", "d2", "s1", "entity", "entity:person"),
        ],
    )
    if with_newer_job:
        _write_job(
            generation,
            [("a5", "d3", "s1", "entity", "entity:person")],
            documents=["d3", "d4"],
            sentences=[("d3", "s1"), ("d3", "s2"), ("d4", "s1")],
            job="job-2",
        )
    _assert_counts(tmp_path, document_count=document_count, sentence_count=sentence_count)


# ====================================================================================================================
# AC3 and AC5: entity, event, KB-eligible and KB-linked mentions
# ====================================================================================================================
@pytest.mark.parametrize(
    ("mapping", "is_entity", "is_eligible"),
    [
        pytest.param("entity:thing", True, False, id="entity-node-itself-without-property"),
        pytest.param("entity:date", True, False, id="descendant-without-property"),
        pytest.param("entity:org", True, True, id="own-property"),
        pytest.param("entity:company", True, False, id="parent-property-not-inheritable"),
        pytest.param("entity:person", True, True, id="deep-descendant-inherits-property"),
        pytest.param("entity:human", True, True, id="second-mapping-of-a-node"),
        pytest.param("entity:place", True, False, id="inherited-property-overridden-with-false"),
        pytest.param("state:emotion", False, False, id="eligible-node-outside-entity"),
        pytest.param("entityother:thing", False, False, id="eligible-node-with-entity-name-prefix"),
        pytest.param("entity:unknown", False, False, id="mapping-not-in-ontology"),
        pytest.param(None, False, False, id="null-mapping"),
    ],
)
def test_ac3_ac5_mention_counts_follow_the_ontology_node(
    tmp_path: Path, mapping: str | None, is_entity: bool, is_eligible: bool
):
    generation = _new_generation(tmp_path)
    _write_job(generation, [("a1", "d1", "s1", "entity", mapping)])
    # Always linked: a coref cluster is linked when only its root is eligible, so ineligible mentions have links too.
    _write_kb(generation, [1], [("a1", 1)])
    _assert_counts(
        tmp_path,
        entity_mention_count=int(is_entity),
        event_mention_count=0,
        kb_eligible_mention_count=int(is_eligible),
        kb_linked_mention_count=int(is_eligible),
    )


def test_ac3_events_count_whether_or_not_they_are_mapped(tmp_path: Path):
    events: list[AnnotationTuple] = [
        ("v1", "d1", "s1", "event", "event:attack"),
        ("v2", "d1", "s1", "event", "event:unknown"),
        ("v3", "d1", "s1", "event", None),
        ("a1", "d1", "s1", "entity", "entity:person"),
    ]
    _write_job(_new_generation(tmp_path), events)
    _assert_counts(tmp_path, event_mention_count=3, entity_mention_count=1)


def test_ac3_ac5_duplicate_annotation_and_link_rows_count_once(tmp_path: Path):
    generation = _new_generation(tmp_path)
    rows: list[AnnotationTuple] = [
        ("a1", "d1", "s1", "entity", "entity:person"),
        ("a2", "d1", "s1", "entity", "entity:org"),
        ("v1", "d1", "s1", "event", None),
    ]
    _write_job(generation, rows)
    _write_job(generation, rows, job="job-2")
    _write_kb(generation, [1, 2], [("a1", 1), ("a1", 1), ("a1", 2)])
    _assert_counts(
        tmp_path,
        entity_mention_count=2,
        event_mention_count=1,
        kb_eligible_mention_count=2,
        kb_linked_mention_count=1,
    )


def test_ac5_linked_mentions_are_annotations_with_a_kb_entity_id(tmp_path: Path):
    generation = _new_generation(tmp_path)
    _write_job(generation, [(f"a{i}", "d1", "s1", "entity", "entity:person") for i in range(1, 5)])
    _write_kb(
        generation,
        [1],
        [
            ("a1", 1),
            ("a2", 99),  # Linked, although the entity is not in the entities snapshot.
            ("a3", None),  # Not linked. a4 has no row at all.
            ("deleted", 1),  # Not an annotation of this corpus.
        ],
    )
    _assert_counts(tmp_path, kb_entity_count=1, kb_eligible_mention_count=4, kb_linked_mention_count=2)


@pytest.mark.parametrize(
    ("entity_node", "entity_mention_count"),
    [
        pytest.param(_node("ALL.Entity", include_in_kb=True), 0, id="no-entity-mappings"),
        pytest.param(_node("ALL.Entity", mappings=["entity:person"]), 2, id="no-kb-eligible-node"),
    ],
)
def test_ac3_ac5_ontology_without_entity_mappings_or_eligible_nodes_zeroes_only_those_counts(
    tmp_path: Path, entity_node: OntologyEntry, entity_mention_count: int
):
    generation = _new_generation(tmp_path)
    _write_job(
        generation,
        [
            ("a1", "d1", "s1", "entity", "entity:person"),
            ("a2", "d1", "s2", "entity", "entity:person"),
            ("v1", "d1", "s1", "event", "event:attack"),
        ],
        documents=["d1", "d2"],
        sentences=[("d1", "s1"), ("d1", "s2"), ("d2", "s1")],
    )
    _write_topics(generation, [("d1", "s1", 1)])
    _write_kb(generation, [1], [("a1", 1)])
    ontology = Ontology(root=_node("ALL", entity_node, _node("ALL.Event", mappings=["event:attack"])))
    assert _overview(tmp_path, ontology=ontology) == {
        "document_count": 2,
        "sentence_count": 3,
        "entity_mention_count": entity_mention_count,
        "event_mention_count": 1,
        "kb_entity_count": 1,
        "topic_sentence_count": 1,
        "kb_eligible_mention_count": 0,
        "kb_linked_mention_count": 0,
    }


# ====================================================================================================================
# AC2 to AC5: null ids
# ====================================================================================================================
def test_ac2_to_ac5_null_ids_are_not_counted(tmp_path: Path):
    generation = _new_generation(tmp_path)
    _write_job(
        generation,
        [
            ("a1", "d1", "s1", "entity", "entity:person"),
            ("v1", "d1", "s1", "event", None),
            (None, "d1", "s1", "entity", "entity:person"),
            (None, "d1", "s1", "event", None),
            # Mentions with an id, but in no known document or sentence.
            ("a2", None, "s1", "entity", "entity:person"),
            ("a3", "d1", None, "entity", "entity:person"),
        ],
        documents=["d1", "d2", None],
        sentences=[("d1", "s1"), ("d2", "s1"), (None, "s1"), ("d1", None)],
    )
    _write_topics(generation, [("d1", "s1", 1), (None, "s1", 1), ("d1", None, 1)])
    _write_kb(generation, [1, None], [("a1", 1), (None, 1)])
    assert _overview(tmp_path) == {
        "document_count": 2,
        "sentence_count": 2,
        "entity_mention_count": 3,
        "event_mention_count": 1,
        "kb_entity_count": 1,
        "topic_sentence_count": 1,
        "kb_eligible_mention_count": 3,
        "kb_linked_mention_count": 1,
    }


# ====================================================================================================================
# AC4: sentences with topics
# ====================================================================================================================
def test_ac4_counts_distinct_sentences_with_a_topic(tmp_path: Path):
    generation = _new_generation(tmp_path)
    _write_job(generation, documents=["d1", "d2"], sentences=[("d1", "s1"), ("d1", "s2"), ("d2", "s1")])
    _write_topics(generation, [("d1", "s1", 1), ("d1", "s1", 2), ("d2", "s1", 1)])
    _assert_counts(tmp_path, topic_sentence_count=2)


# ====================================================================================================================
# AC6: one generation per response
# ====================================================================================================================
def _write_generation_with_all_counts(root: Path, name: str, count: int) -> None:
    """Write a generation whose eight counts are all ``count``, sharing no document or annotation id with others."""
    generation = _new_generation(root, name)
    documents = [f"{name}-d{i}" for i in range(count)]
    entities = [f"{name}-a{i}" for i in range(count)]
    _write_job(
        generation,
        [
            *((a, d, "s1", "entity", "entity:person") for a, d in zip(entities, documents)),
            *((f"{d}-event", d, "s1", "event", None) for d in documents),
        ],
        documents=documents,
        sentences=[(d, "s1") for d in documents],
    )
    _write_topics(generation, [(d, "s1", 1) for d in documents])
    _write_kb(generation, range(count), [(a, i) for i, a in enumerate(entities)])


def test_ac6_all_counts_come_from_one_generation_when_current_switches_during_the_request(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    counts = {"gen-0001": 2, "gen-0002": 5}
    for name, count in counts.items():
        _write_generation_with_all_counts(tmp_path, name, count)
    generations.write_current(tmp_path, "gen-0001")

    # The other generation is published right after every read of CURRENT, so each further read sees a switch.
    real_read_text = Path.read_text
    reads: list[str] = []

    def read_then_publish_the_other(self: Path, *args: Any, **kwargs: Any) -> str:
        content = real_read_text(self, *args, **kwargs)
        if self == tmp_path / generations.CURRENT_FILE:
            reads.append(content.strip())
            generations.write_current(tmp_path, "gen-0002" if reads[-1] == "gen-0001" else "gen-0001")
        return content

    monkeypatch.setattr(Path, "read_text", read_then_publish_the_other)
    body = _overview(tmp_path)

    assert reads, "CURRENT was never read, so the switch did not happen"
    assert body in [dict.fromkeys(COUNT_FIELDS, count) for count in counts.values()]


# ====================================================================================================================
# AC7: missing snapshots
# ====================================================================================================================
@pytest.mark.parametrize("root_name", [pytest.param("", id="empty-root"), pytest.param("missing", id="missing-root")])
def test_ac7_without_a_published_snapshot_every_count_is_zero(tmp_path: Path, root_name: str):
    assert _overview(tmp_path / root_name) == dict.fromkeys(COUNT_FIELDS, 0)


@pytest.mark.parametrize(
    ("in_generation", "has_topics", "has_kb_entities", "has_kb_mentions"),
    [
        pytest.param(False, False, False, False, id="layout-before-generations"),
        pytest.param(True, False, False, False, id="no-topics-and-no-kb"),
        pytest.param(True, False, True, True, id="no-topics"),
        pytest.param(True, True, False, False, id="no-kb"),
        pytest.param(True, True, True, False, id="no-kb-mentions"),
    ],
)
def test_ac7_without_topic_or_kb_files_only_those_counts_are_zero(
    tmp_path: Path, in_generation: bool, has_topics: bool, has_kb_entities: bool, has_kb_mentions: bool
):
    base = _new_generation(tmp_path) if in_generation else tmp_path
    _write_job(
        base,
        [
            ("a1", "d1", "s1", "entity", "entity:person"),
            ("a2", "d1", "s1", "entity", "entity:date"),
            ("v1", "d1", "s1", "event", None),
        ],
        documents=["d1", "d2"],
        sentences=[("d1", "s1"), ("d1", "s2"), ("d2", "s1")],
    )
    if has_topics:
        _write_topics(base, [("d1", "s1", 1), ("d2", "s1", 1)])
    if has_kb_entities:
        _write_kb(base, [1, 2, 3], [("a1", 1)] if has_kb_mentions else [])
    assert _overview(tmp_path) == {
        "document_count": 2,
        "sentence_count": 3,
        "entity_mention_count": 2,
        "event_mention_count": 1,
        "kb_entity_count": 3 if has_kb_entities else 0,
        "topic_sentence_count": 2 if has_topics else 0,
        "kb_eligible_mention_count": 1,
        "kb_linked_mention_count": int(has_kb_mentions),
    }
