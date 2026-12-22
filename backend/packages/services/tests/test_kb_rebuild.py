"""Tests for story 161: incremental post-annotation KB resolution and full KB rebuild job."""

from __future__ import annotations

from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import numpy as np
import pytest
from alembic.config import Config as AlembicConfig
from alembic.script import ScriptDirectory
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.dialects import postgresql

from lang3s.core.parallel import Event
from lang3s.core.parallel.core import JobCompleteEvent
from lang3s.core.schema import File, Job, JobStatus, JobType, JobUpdateRequest
from lang3s.nlp.ontology.core import Ontology
from lang3s.nlp.ontology.json_provider import json_ontology_provider
from lang3s.nlp.pipeline.kb import KBCandidate, generate_blocking_keys_for_aliases
from lang3s.nlp.schema import Document, Text
from lang3s.services.apps import annotation as annotation_app
from lang3s.services.apps.main import app as main_app
from lang3s.services.common.deps import get_redis_client
from lang3s.services.common.event import EventType
from lang3s.services.common.exceptions import CodedException, ErrorDetail
from lang3s.services.common.security import AuthedUser, require_auth
from lang3s.services.domain.job.router import get_jobs_repository
from lang3s.services.domain.kb.repository import KBRepository

SERVICES_ROOT = Path(__file__).resolve().parents[1]
MIGRATIONS_DIR = SERVICES_ROOT / "migrations"


PERSON_PATH = "ALL.Entity.Physical.Animate.Person"
ORG_PATH = "ALL.Entity.Abstract.Social_And_Collective.Organization"


def _make_ontology() -> Ontology:
    return json_ontology_provider()


def _make_doc(doc_id: str, entities: list[tuple[str, str, str, list[float]]]) -> Document:
    """Build a minimal Document with entity annotations: (ann_id, content, value, embedding)."""
    content = " ".join(c for _, c, _, _ in entities) or "Empty document"
    text = Text(id=f"txt-{doc_id}", document_id=doc_id, content=content, start=0, end=len(content))
    doc = Document(id=doc_id, title=f"Doc {doc_id}", text=text)
    offset = 0
    for ann_id, surface, value, emb in entities:
        start = offset
        end = start + len(surface)
        text.add_annotation(
            id=ann_id,
            start=start,
            end=end,
            content=surface,
            value=value,
            type_="entity",
            source="ner",
            sentence_index=0,
            embedding=np.asarray(emb, dtype=np.float32),
        )
        offset = end + 1
    return doc


def _make_job(**overrides: Any) -> Job:
    data: dict[str, Any] = {
        "id": 42,
        "name": "Annotation job",
        "status": JobStatus.Running,
        "type_": JobType.Annotation,
        "user_id": "admin-1",
        "total": 2,
        "completed": 0,
        "failed": 0,
        "created_at": "2026-12-22T12:00:00+00:00",
    }
    data.update(overrides)
    return Job.model_validate(data)


def _fake_lock(acquired: bool = True, *, events: list[str] | None = None) -> MagicMock:
    lock = MagicMock(name="kb-lock")

    async def _acquire(*_args: Any, **_kwargs: Any) -> bool:
        if events is not None:
            events.append("kb_lock:acquire")
        return acquired

    async def _release() -> None:
        if events is not None:
            events.append("kb_lock:release")

    async def _extend(*_args: Any, **_kwargs: Any) -> bool:
        if events is not None:
            events.append("kb_lock:extend")
        return True

    lock.acquire = AsyncMock(side_effect=_acquire)
    lock.release = AsyncMock(side_effect=_release)
    lock.extend = AsyncMock(side_effect=_extend)
    return lock


class _FakeKBStore:
    """In-memory fake behind KBRepository methods for end-to-end resolution tests."""

    def __init__(self, initial_entities: list[KBCandidate] | None = None) -> None:
        self.entities: dict[int, KBCandidate] = {}
        self.mentions: dict[str, tuple[str, int, float]] = {}  # ann_id -> (doc_id, entity_id, conf)
        self._next_id = 1
        self.cleared = 0
        self.removed_doc_calls: list[list[str]] = []
        self.apply_calls = 0
        self.blocking_lookup_calls: list[list[str]] = []
        self.vector_lookup_calls: int = 0
        for ent in initial_entities or []:
            eid = int(ent.id)
            self.entities[eid] = ent.model_copy(deep=True)
            self._next_id = max(self._next_id, eid + 1)

    async def existing_mention_annotation_ids(self, document_ids: Sequence[str]) -> set[str]:
        doc_set = set(document_ids)
        return {ann_id for ann_id, (did, _, _) in self.mentions.items() if did in doc_set}

    async def lookup_candidates(
        self,
        blocking_keys: Sequence[str],
        embedding: Sequence[float] | None = None,
        *,
        top_k: int = 20,
        min_similarity: float = 0.5,
    ) -> list[KBCandidate]:
        del embedding, top_k, min_similarity
        key_set = set(blocking_keys)
        return [
            e.model_copy(deep=True)
            for e in self.entities.values()
            if not key_set or key_set.intersection(e.blocking_keys)
        ]

    async def lookup_candidates_by_blocking_keys(
        self,
        blocking_keys: Sequence[str],
    ) -> dict[str, list[KBCandidate]]:
        cleaned = list(dict.fromkeys(k for k in blocking_keys if k))
        self.blocking_lookup_calls.append(cleaned)
        result: dict[str, list[KBCandidate]] = {}
        for key in cleaned:
            matches = [e.model_copy(deep=True) for e in self.entities.values() if key in e.blocking_keys]
            if matches:
                result[key] = matches
        return result

    async def lookup_vector_candidates(
        self,
        embedding: Sequence[float] | None,
        *,
        top_k: int = 20,
        min_similarity: float = 0.5,
    ) -> list[KBCandidate]:
        del embedding, top_k, min_similarity
        self.vector_lookup_calls += 1
        return []

    async def apply_resolution(self, result: Any, **_kwargs: Any) -> dict[int | str, int]:
        self.apply_calls += 1
        id_map: dict[int | str, int] = {}
        for created in result.created:
            eid = self._next_id
            self._next_id += 1
            id_map[created.id] = eid
            stored = created.model_copy(deep=True)
            stored.id = eid
            self.entities[eid] = stored
        for updated in result.updated:
            eid = int(updated.id)
            id_map[updated.id] = eid
            self.entities[eid] = updated.model_copy(deep=True)
        for link in result.links:
            eid = id_map[link.kb_entity_id] if link.kb_entity_id in id_map else int(link.kb_entity_id)
            self.mentions[link.annotation_id] = (link.document_id, eid, link.confidence)
        return id_map

    async def remove_documents(self, document_ids: Sequence[str], *, commit: bool = True) -> int:
        del commit
        doc_set = set(document_ids)
        self.removed_doc_calls.append(list(document_ids))
        to_delete = [ann_id for ann_id, (did, _, _) in self.mentions.items() if did in doc_set]
        entity_deltas: dict[int, int] = {}
        for ann_id in to_delete:
            _, eid, _ = self.mentions.pop(ann_id)
            entity_deltas[eid] = entity_deltas.get(eid, 0) + 1
        for eid, delta in entity_deltas.items():
            ent = self.entities.get(eid)
            if ent is not None:
                ent.mention_count = max(ent.mention_count - delta, 0)
                if ent.mention_count <= 0:
                    self.entities.pop(eid, None)
        return len(to_delete)

    async def clear_all(self) -> None:
        self.cleared += 1
        self.entities.clear()
        self.mentions.clear()


# ====================================================================================================================
# AC4: JobType.KBRebuild & migration 0010
# ====================================================================================================================


def test_job_type_has_kb_rebuild_and_migration_0010_is_single_head():
    assert hasattr(JobType, "KBRebuild")
    assert JobType.KBRebuild.value == "kbrebuild"

    cfg = AlembicConfig()
    cfg.set_main_option("script_location", str(MIGRATIONS_DIR))
    script = ScriptDirectory.from_config(cfg)
    rev = script.get_revision("0010_add_kb_rebuild_job_type")
    assert rev is not None, "missing migration 0010_add_kb_rebuild_job_type"
    assert rev.down_revision == "0009_add_kb_tables"
    assert len(script.get_heads()) == 1


@pytest.mark.anyio
async def test_kb_repository_clear_all_deletes_kb_tables_in_order_and_commits():
    executed_sql: list[str] = []
    session = MagicMock()

    async def _execute(stmt: Any) -> MagicMock:
        compiled = str(stmt.compile(dialect=postgresql.dialect()))
        executed_sql.append(compiled)
        return MagicMock()

    session.execute = AsyncMock(side_effect=_execute)
    session.commit = AsyncMock()
    session.rollback = AsyncMock()

    repo = KBRepository(session)
    await repo.clear_all()

    assert len(executed_sql) == 3
    assert "DELETE FROM kb_entity_mentions" in executed_sql[0]
    assert "DELETE FROM kb_entity_aliases" in executed_sql[1]
    assert "DELETE FROM kb_entities" in executed_sql[2]
    session.commit.assert_awaited_once()
    session.rollback.assert_not_awaited()


# ====================================================================================================================
# AC1: Incremental post-annotation resolution (only newly saved documents read, serialized by KB_LOCK_KEY after HNSW)
# ====================================================================================================================


@pytest.mark.anyio
async def test_ac1_annotation_worker_records_only_saved_document_ids(monkeypatch: pytest.MonkeyPatch):
    job = _make_job(id=77, type_=JobType.Annotation)
    saved_doc = _make_doc("doc-new-1", [("a1", "Barack Obama", "PERSON", [1.0, 0.0, 0.0, 0.0])])
    failed_doc = _make_doc("doc-dup-2", [])

    recorded: list[tuple[int, list[str]]] = []

    async def _record_ids(job_id: int, doc_ids: Sequence[str], **_kwargs: Any) -> None:
        recorded.append((job_id, list(doc_ids)))

    @asynccontextmanager
    async def _fake_session() -> AsyncIterator[Any]:
        yield MagicMock()

    job_repo = MagicMock()
    job_repo.get = AsyncMock(return_value=job)
    job_repo.update = AsyncMock(return_value=job)

    monkeypatch.setattr(annotation_app, "pipeline", MagicMock())
    monkeypatch.setattr(annotation_app, "async_db_session", _fake_session)
    monkeypatch.setattr(annotation_app, "JobRepository", lambda _s: job_repo)
    monkeypatch.setattr(annotation_app, "_run_pipeline", lambda _files, _tasks: [saved_doc, failed_doc])
    monkeypatch.setattr(
        annotation_app,
        "save_docs_to_db",
        AsyncMock(return_value=annotation_app.SaveResult(saved=[saved_doc], failed=[failed_doc])),
    )
    monkeypatch.setattr(annotation_app, "write_batch_snapshot", MagicMock())
    monkeypatch.setattr(annotation_app, "send_to_topic_model", AsyncMock())
    monkeypatch.setattr(annotation_app, "publish_event", AsyncMock())
    monkeypatch.setattr(annotation_app, "record_job_document_ids", _record_ids)

    files = [
        File(id="doc-new-1", title="New", content="Barack Obama"),
        File(id="doc-dup-2", title="Dup", content="Dup"),
    ]
    res = await annotation_app.annotation_worker(Event(payload=annotation_app.AnnotationTask(job_id=77, files=files)))

    assert res.payload is not None
    assert res.payload.completed == 1
    assert res.payload.failed == 1
    assert recorded == [(77, ["doc-new-1"])]


@pytest.mark.anyio
async def test_ac1_on_annotation_job_complete_resolves_only_new_job_docs_after_hnsw_under_kb_lock(
    monkeypatch: pytest.MonkeyPatch,
):
    from lang3s.services.domain.kb import rebuild as kb_rebuild

    events: list[str] = []
    lock_keys: list[str] = []
    read_doc_ids: list[list[str]] = []

    old_doc = _make_doc("doc-old-0", [("a0", "Angela Merkel", "Person", [0.0, 1.0, 0.0, 0.0])])
    new_doc = _make_doc("doc-new-1", [("a1", "Barack Obama", "Person", [1.0, 0.0, 0.0, 0.0])])
    docs_by_id = {old_doc.id: old_doc, new_doc.id: new_doc}

    store = _FakeKBStore(
        initial_entities=[
            KBCandidate(
                id=10,
                canonical_name="Barack Obama",
                ontology_path=PERSON_PATH,
                aliases=["Barack Obama"],
                type_counts={PERSON_PATH: 1},
                embedding=[1.0, 0.0, 0.0, 0.0],
                cluster_count=1,
                mention_count=1,
                blocking_keys=generate_blocking_keys_for_aliases(["Barack Obama"]),
            )
        ]
    )

    job = _make_job(id=55, type_=JobType.Annotation)
    completed_job = _make_job(id=55, type_=JobType.Annotation, status=JobStatus.Completed)

    async def _create_indexes(*_args: Any, **_kwargs: Any) -> None:
        events.append("create_indexes")

    async def _load_docs(_session: Any, doc_ids: Sequence[str]) -> list[Document]:
        events.append("load_docs")
        ids = list(doc_ids)
        read_doc_ids.append(ids)
        return [docs_by_id[i] for i in ids if i in docs_by_id]

    fake_lock = _fake_lock(events=events)
    redis_client = MagicMock()

    def _lock(key: str, **_kwargs: Any) -> MagicMock:
        lock_keys.append(key)
        return fake_lock

    redis_client.lock = _lock

    @asynccontextmanager
    async def _fake_redis() -> AsyncIterator[Any]:
        yield redis_client

    @asynccontextmanager
    async def _fake_session() -> AsyncIterator[Any]:
        yield MagicMock()

    job_repo = MagicMock()
    job_repo.get = AsyncMock(return_value=job)
    job_repo.update = AsyncMock(return_value=completed_job)

    cleared_job_ids: list[int] = []

    async def _read_ids(job_id: int, **_kwargs: Any) -> list[str]:
        return ["doc-new-1"]

    async def _clear_ids(job_id: int, **_kwargs: Any) -> None:
        events.append("clear_job_docs")
        cleared_job_ids.append(job_id)

    monkeypatch.setattr(annotation_app, "create_indexes", _create_indexes)
    monkeypatch.setattr(annotation_app, "_publish_analytics_snapshot", AsyncMock())
    monkeypatch.setattr(annotation_app, "_finalize_topics", AsyncMock())
    monkeypatch.setattr(annotation_app, "_publish_topics_snapshot", AsyncMock())
    monkeypatch.setattr(annotation_app, "async_db_session", _fake_session)
    monkeypatch.setattr(annotation_app, "JobRepository", lambda _s: job_repo)
    monkeypatch.setattr(annotation_app, "publish_event", AsyncMock())
    monkeypatch.setattr(annotation_app, "RedisAsyncClient", _fake_redis)
    monkeypatch.setattr(kb_rebuild, "read_job_document_ids", _read_ids)
    monkeypatch.setattr(kb_rebuild, "clear_job_document_ids", _clear_ids)
    monkeypatch.setattr(kb_rebuild, "load_documents_by_ids", _load_docs)
    monkeypatch.setattr(kb_rebuild, "KBRepository", lambda _s: store)
    monkeypatch.setattr(kb_rebuild, "get_ontology", _make_ontology)

    await annotation_app.on_annotation_job_complete(JobCompleteEvent(job_id=55))

    # KB lock acquired after HNSW index creation and released cleanly; Redis job-docs key cleared after resolution.
    assert kb_rebuild.KB_LOCK_KEY in lock_keys
    assert events.index("create_indexes") < events.index("kb_lock:acquire")
    assert events.index("kb_lock:acquire") < events.index("load_docs") < events.index("clear_job_docs")
    assert events.index("clear_job_docs") < events.index("kb_lock:release")
    # Previously stored doc-old-0 was NEVER read.
    assert read_doc_ids == [["doc-new-1"]]
    assert cleared_job_ids == [55]
    # Entity merged incrementally into existing KB entity 10.
    assert store.entities[10].mention_count == 2
    assert store.mentions["a1"][1] == 10
    assert store.cleared == 0


# ====================================================================================================================
# AC2: Failure isolation in on_annotation_job_complete
# ====================================================================================================================


@pytest.mark.anyio
async def test_ac2_kb_resolution_failure_is_logged_and_annotation_job_still_completes(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
):
    job = _make_job(id=66, type_=JobType.Annotation)
    completed_job = _make_job(id=66, type_=JobType.Annotation, status=JobStatus.Completed)

    @asynccontextmanager
    async def _fake_session() -> AsyncIterator[Any]:
        yield MagicMock()

    job_repo = MagicMock()
    job_repo.get = AsyncMock(return_value=job)
    job_repo.update = AsyncMock(return_value=completed_job)
    publish_mock = AsyncMock()

    async def _failing_resolve(*_args: Any, **_kwargs: Any) -> None:
        raise RuntimeError("KB database transient error")

    monkeypatch.setattr(annotation_app, "create_indexes", AsyncMock())
    monkeypatch.setattr(annotation_app, "_publish_analytics_snapshot", AsyncMock())
    monkeypatch.setattr(annotation_app, "_finalize_topics", AsyncMock())
    monkeypatch.setattr(annotation_app, "_publish_topics_snapshot", AsyncMock())
    monkeypatch.setattr(annotation_app, "async_db_session", _fake_session)
    monkeypatch.setattr(annotation_app, "JobRepository", lambda _s: job_repo)
    monkeypatch.setattr(annotation_app, "publish_event", publish_mock)
    monkeypatch.setattr(annotation_app, "resolve_job_documents", _failing_resolve)

    # Must not raise
    await annotation_app.on_annotation_job_complete(JobCompleteEvent(job_id=66))

    job_repo.update.assert_awaited_once_with(JobUpdateRequest(id=66, status=JobStatus.Completed))
    publish_mock.assert_awaited_once()
    assert any("KB" in rec.getMessage() or "kb" in rec.getMessage().lower() for rec in caplog.records)


# ====================================================================================================================
# AC3: Partial reannotation incremental KB update
# ====================================================================================================================


@pytest.mark.anyio
async def test_ac3_reannotation_removes_old_mentions_and_reresolves_only_reannotated_docs(
    monkeypatch: pytest.MonkeyPatch,
):
    from lang3s.services.domain.kb import rebuild as kb_rebuild

    # Existing KB has entity 1 (only in doc-reann, will be pruned) and entity 2 (in doc-other, must stay untouched).
    store = _FakeKBStore(
        initial_entities=[
            KBCandidate(
                id=1,
                canonical_name="Old Name",
                ontology_path=PERSON_PATH,
                aliases=["Old Name"],
                type_counts={PERSON_PATH: 1},
                embedding=[1.0, 0.0, 0.0, 0.0],
                cluster_count=1,
                mention_count=1,
                blocking_keys=["exact:old name", "tok:name"],
            ),
            KBCandidate(
                id=2,
                canonical_name="Unrelated Org",
                ontology_path=ORG_PATH,
                aliases=["Unrelated Org"],
                type_counts={ORG_PATH: 1},
                embedding=[0.0, 1.0, 0.0, 0.0],
                cluster_count=1,
                mention_count=1,
                blocking_keys=["exact:unrelated org", "tok:org"],
            ),
        ]
    )
    store.mentions["a-old"] = ("doc-reann", 1, 1.0)
    store.mentions["a-other"] = ("doc-other", 2, 1.0)

    reannotated_doc = _make_doc("doc-reann", [("a-new", "New Name", "Person", [0.0, 0.0, 1.0, 0.0])])
    other_doc = _make_doc("doc-other", [("a-other", "Unrelated Org", "Organization", [0.0, 1.0, 0.0, 0.0])])
    docs_by_id = {reannotated_doc.id: reannotated_doc, other_doc.id: other_doc}
    read_doc_ids: list[list[str]] = []

    async def _load_docs(_session: Any, doc_ids: Sequence[str]) -> list[Document]:
        read_doc_ids.append(list(doc_ids))
        return [docs_by_id[i] for i in doc_ids if i in docs_by_id]

    job = _make_job(id=88, type_=JobType.Reannotation)
    completed_job = _make_job(id=88, type_=JobType.Reannotation, status=JobStatus.Completed)

    @asynccontextmanager
    async def _fake_session() -> AsyncIterator[Any]:
        yield MagicMock()

    job_repo = MagicMock()
    job_repo.get = AsyncMock(return_value=job)
    job_repo.update = AsyncMock(return_value=completed_job)

    fake_lock = _fake_lock()
    redis_client = MagicMock()
    redis_client.lock = MagicMock(return_value=fake_lock)

    @asynccontextmanager
    async def _fake_redis() -> AsyncIterator[Any]:
        yield redis_client

    monkeypatch.setattr(annotation_app, "create_indexes", AsyncMock())
    monkeypatch.setattr(annotation_app, "_publish_analytics_snapshot", AsyncMock())
    monkeypatch.setattr(annotation_app, "_finalize_topics", AsyncMock())
    monkeypatch.setattr(annotation_app, "_publish_topics_snapshot", AsyncMock())
    monkeypatch.setattr(annotation_app, "_schedule_rebuild", MagicMock())
    monkeypatch.setattr(annotation_app, "async_db_session", _fake_session)
    monkeypatch.setattr(annotation_app, "JobRepository", lambda _s: job_repo)
    monkeypatch.setattr(annotation_app, "publish_event", AsyncMock())
    monkeypatch.setattr(annotation_app, "RedisAsyncClient", _fake_redis)
    monkeypatch.setattr(kb_rebuild, "read_job_document_ids", AsyncMock(return_value=["doc-reann"]))
    monkeypatch.setattr(kb_rebuild, "clear_job_document_ids", AsyncMock())
    monkeypatch.setattr(kb_rebuild, "load_documents_by_ids", _load_docs)
    monkeypatch.setattr(kb_rebuild, "KBRepository", lambda _s: store)
    monkeypatch.setattr(kb_rebuild, "get_ontology", _make_ontology)

    await annotation_app.on_annotation_job_complete(JobCompleteEvent(job_id=88))

    # Did NOT clear full KB; removed only doc-reann and read only doc-reann.
    assert store.cleared == 0
    assert store.removed_doc_calls == [["doc-reann"]]
    assert read_doc_ids == [["doc-reann"]]
    # Old entity 1 pruned, unrelated entity 2 preserved, new entity created for "New Name".
    assert 1 not in store.entities
    assert 2 in store.entities
    assert "a-old" not in store.mentions
    assert "a-other" in store.mentions
    assert "a-new" in store.mentions
    new_eid = store.mentions["a-new"][1]
    assert store.entities[new_eid].canonical_name == "New Name"


# ====================================================================================================================
# AC4: run_kb_rebuild keyset-paged full rebuild with JOB_UPDATE progress events
# ====================================================================================================================


@pytest.mark.anyio
async def test_ac4_run_kb_rebuild_clears_kb_pages_batches_updates_job_and_releases_lock(
    monkeypatch: pytest.MonkeyPatch,
):
    from lang3s.services.domain.kb import rebuild as kb_rebuild

    docs = {
        "d1": _make_doc("d1", [("a1", "Barack Obama", "Person", [1.0, 0.0, 0.0, 0.0])]),
        "d2": _make_doc("d2", [("a2", "Barack Obama", "Person", [1.0, 0.0, 0.0, 0.0])]),
        "d3": _make_doc("d3", [("a3", "United Nations", "Organization", [0.0, 1.0, 0.0, 0.0])]),
    }
    sorted_ids = sorted(docs.keys())
    paged_cursors: list[str | None] = []

    store = _FakeKBStore(
        initial_entities=[
            KBCandidate(
                id=99,
                canonical_name="Stale Entity",
                ontology_path=PERSON_PATH,
                aliases=["Stale Entity"],
                type_counts={PERSON_PATH: 1},
                embedding=[0.0, 0.0, 1.0, 0.0],
                cluster_count=1,
                mention_count=1,
                blocking_keys=["exact:stale entity"],
            )
        ]
    )

    job = _make_job(id=91, name="KB rebuild", status=JobStatus.Waiting, type_=JobType.KBRebuild, total=0)
    updates: list[JobUpdateRequest] = []
    published: list[dict[str, Any]] = []

    async def _update_job(req: JobUpdateRequest) -> Job:
        nonlocal job
        updates.append(req)
        data = job.model_dump()
        data["total"] += req.total
        data["completed"] += req.completed
        data["failed"] += req.failed
        if req.status is not None:
            data["status"] = req.status
        job = Job.model_validate(data)
        return job

    async def _publish(*_args: Any, **kwargs: Any) -> int:
        published.append(kwargs)
        return 1

    async def _doc_count(_session: Any) -> int:
        return len(sorted_ids)

    async def _doc_id_page(_session: Any, batch_size: int, after: str | None = None) -> list[str]:
        paged_cursors.append(after)
        remaining = [i for i in sorted_ids if after is None or i > after]
        return remaining[:batch_size]

    async def _load_docs(_session: Any, doc_ids: Sequence[str]) -> list[Document]:
        return [docs[i] for i in doc_ids]

    @asynccontextmanager
    async def _session_factory() -> AsyncIterator[Any]:
        yield MagicMock()

    job_repo = MagicMock()
    job_repo.update = AsyncMock(side_effect=_update_job)
    lock = _fake_lock()

    monkeypatch.setattr(kb_rebuild, "JobRepository", lambda _s: job_repo)
    monkeypatch.setattr(kb_rebuild, "KBRepository", lambda _s: store)
    monkeypatch.setattr(kb_rebuild, "publish_event", _publish)
    monkeypatch.setattr(kb_rebuild, "document_count", _doc_count)
    monkeypatch.setattr(kb_rebuild, "document_id_page", _doc_id_page)
    monkeypatch.setattr(kb_rebuild, "load_documents_by_ids", _load_docs)
    monkeypatch.setattr(kb_rebuild, "get_ontology", _make_ontology)

    await kb_rebuild.run_kb_rebuild(job, lock, batch_size=2, session_factory=_session_factory)

    # Cleared stale KB before resolving.
    assert store.cleared == 1
    assert 99 not in store.entities
    # Keyset-paged batches: [None] -> ["d1", "d2"], ["d2"] -> ["d3"]
    assert paged_cursors == [None, "d2"]
    # Barack Obama merged across d1 & d2; United Nations in d3.
    names = sorted(e.canonical_name for e in store.entities.values())
    assert names == ["Barack Obama", "United Nations"]
    # Job lifecycle: Running(total=3) -> completed=2 -> completed=1 -> Completed.
    assert updates[0].status == JobStatus.Running and updates[0].total == 3
    assert [u.completed for u in updates if u.completed > 0] == [2, 1]
    assert updates[-1].status == JobStatus.Completed
    assert len(published) == len(updates)
    assert all(p["event_type"] == EventType.JOB_UPDATE for p in published)
    # Lock extended per batch and always released.
    assert lock.extend.await_count == 2
    lock.release.assert_awaited_once()


@pytest.mark.anyio
async def test_ac4_run_kb_rebuild_failure_marks_job_failed_and_releases_lock(monkeypatch: pytest.MonkeyPatch):
    from lang3s.services.domain.kb import rebuild as kb_rebuild

    job = _make_job(id=92, name="KB rebuild", status=JobStatus.Waiting, type_=JobType.KBRebuild, total=0)
    updates: list[JobUpdateRequest] = []

    async def _update_job(req: JobUpdateRequest) -> Job:
        nonlocal job
        updates.append(req)
        data = job.model_dump()
        if req.status is not None:
            data["status"] = req.status
        job = Job.model_validate(data)
        return job

    @asynccontextmanager
    async def _session_factory() -> AsyncIterator[Any]:
        yield MagicMock()

    job_repo = MagicMock()
    job_repo.update = AsyncMock(side_effect=_update_job)
    lock = _fake_lock()

    monkeypatch.setattr(kb_rebuild, "JobRepository", lambda _s: job_repo)
    monkeypatch.setattr(kb_rebuild, "publish_event", AsyncMock())
    monkeypatch.setattr(kb_rebuild, "document_count", AsyncMock(side_effect=RuntimeError("db down")))

    await kb_rebuild.run_kb_rebuild(job, lock, batch_size=2, session_factory=_session_factory)

    assert updates[-1].status == JobStatus.Failed
    lock.release.assert_awaited_once()


# ====================================================================================================================
# AC4 & AC5: POST /kb/rebuild endpoint (202, 409, 403, 401)
# ====================================================================================================================


def _build_kb_test_app(
    *,
    user: AuthedUser | None,
    lock_acquired: bool = True,
    job_repo: Any = None,
) -> tuple[FastAPI, MagicMock]:
    from fastapi.responses import JSONResponse

    from lang3s.services.domain.kb.router import kb_router

    app = FastAPI()

    @app.exception_handler(CodedException)
    async def _coded_handler(_req: Any, exc: CodedException) -> JSONResponse:
        return JSONResponse(
            status_code=exc.code,
            content=ErrorDetail(code=exc.code, detail=str(exc), reason=exc.reason).model_dump(exclude_none=True),
        )

    app.include_router(kb_router)

    lock = _fake_lock(acquired=lock_acquired)
    redis = MagicMock()
    redis.lock = MagicMock(return_value=lock)

    async def _override_redis() -> AsyncIterator[Any]:
        yield redis

    if user is not None:
        app.dependency_overrides[require_auth] = lambda: user
    app.dependency_overrides[get_redis_client] = _override_redis
    if job_repo is not None:
        app.dependency_overrides[get_jobs_repository] = lambda: job_repo
    return app, lock


def test_ac4_main_app_mounts_kb_rebuild_with_operation_id():
    paths = main_app.openapi()["paths"]
    assert "/kb/rebuild" in paths, "POST /kb/rebuild is not registered on main app"
    assert "post" in paths["/kb/rebuild"]
    assert paths["/kb/rebuild"]["post"]["operationId"] == "kbRebuild"


def test_ac4_post_kb_rebuild_returns_202_creates_job_and_starts_background_rebuild(monkeypatch: pytest.MonkeyPatch):
    from lang3s.services.domain.kb import router as kb_router_mod

    created_job = _make_job(id=101, name="KB rebuild", status=JobStatus.Waiting, type_=JobType.KBRebuild, total=0)
    job_repo = MagicMock()
    job_repo.create = AsyncMock(return_value=created_job)
    started: list[tuple[Job, Any]] = []

    def _start(job: Job, lock: Any) -> Any:
        started.append((job, lock))
        return MagicMock()

    monkeypatch.setattr(kb_router_mod, "start_kb_rebuild", _start)
    monkeypatch.setattr(kb_router_mod, "publish_event", AsyncMock())

    admin_user = AuthedUser(user_id="admin-1", role="admin", permissions={"kb": ["rebuild"]})
    app, lock = _build_kb_test_app(user=admin_user, lock_acquired=True, job_repo=job_repo)

    with TestClient(app) as client:
        resp = client.post("/kb/rebuild")

    assert resp.status_code == 202
    body = resp.json()
    assert body["id"] == 101
    assert body["type_"] == JobType.KBRebuild.value
    assert len(started) == 1
    assert started[0][0].id == 101
    assert started[0][1] is lock
    lock.release.assert_not_awaited()


def test_ac5_post_kb_rebuild_returns_409_when_lock_already_held():
    job_repo = MagicMock()
    job_repo.create = AsyncMock()
    admin_user = AuthedUser(user_id="admin-1", role="admin", permissions={"kb": ["rebuild"]})
    app, _lock = _build_kb_test_app(user=admin_user, lock_acquired=False, job_repo=job_repo)

    with TestClient(app) as client:
        resp = client.post("/kb/rebuild")

    assert resp.status_code == 409
    job_repo.create.assert_not_awaited()


def test_ac5_post_kb_rebuild_returns_403_without_kb_rebuild_permission():
    job_repo = MagicMock()
    job_repo.create = AsyncMock()
    non_admin = AuthedUser(user_id="user-1", role="analyst", permissions={"analytics": ["rebuild"]})
    app, _lock = _build_kb_test_app(user=non_admin, lock_acquired=True, job_repo=job_repo)

    with TestClient(app) as client:
        resp = client.post("/kb/rebuild")

    assert resp.status_code == 403
    job_repo.create.assert_not_awaited()


def test_ac5_post_kb_rebuild_returns_401_when_unauthenticated():
    job_repo = MagicMock()
    job_repo.create = AsyncMock()
    app, _lock = _build_kb_test_app(user=None, lock_acquired=True, job_repo=job_repo)

    with TestClient(app) as client:
        resp = client.post("/kb/rebuild")

    assert resp.status_code == 401
    job_repo.create.assert_not_awaited()


# ====================================================================================================================
# Phase 5 Review Fixes: C1 (CASCADE ordering), C2 (idempotency/no double-count), D1 (TTL + delete-after), D3, T1
# ====================================================================================================================


@pytest.mark.anyio
async def test_c1_replace_one_removes_kb_mentions_before_deleting_text_annotations(monkeypatch: pytest.MonkeyPatch):
    """_replace_one must decrement/prune KB rows BEFORE deleting TextAnnotationModel rows (ON DELETE CASCADE)."""
    order: list[str] = []
    doc = _make_doc("doc-reann-1", [("a-new", "Barack Obama", "Person", [1.0, 0.0, 0.0, 0.0])])
    doc.text.add_annotation(
        id="s-0",
        start=0,
        end=len(doc.text.content),
        content=doc.text.content,
        value="sentence",
        type_="sentence",
        source="spacy",
        sentence_index=0,
    )

    session = MagicMock()
    session.add = MagicMock()
    session.flush = AsyncMock()
    session.commit = AsyncMock()

    async def _execute(stmt: Any) -> MagicMock:
        sql = str(stmt.compile(dialect=postgresql.dialect()))
        if "DELETE FROM text_annotations" in sql:
            order.append("delete_text_annotations")
        result = MagicMock()
        result.rowcount = 1
        return result

    session.execute = AsyncMock(side_effect=_execute)

    fake_kb_repo = MagicMock()

    async def _remove_documents(doc_ids: Sequence[str], *, commit: bool = True) -> int:
        order.append(f"kb_remove:{list(doc_ids)}:commit={commit}")
        return 1

    fake_kb_repo.remove_documents = AsyncMock(side_effect=_remove_documents)
    monkeypatch.setattr(annotation_app, "KBRepository", lambda _s: fake_kb_repo)

    await annotation_app._replace_one(doc, "txt-doc-reann-1", session)

    assert order == ["kb_remove:['doc-reann-1']:commit=False", "delete_text_annotations"]
    session.commit.assert_awaited_once()


@pytest.mark.anyio
async def test_c2_resolve_documents_batch_is_idempotent_and_does_not_double_count(monkeypatch: pytest.MonkeyPatch):
    """Resolving the same document twice (e.g. concurrent KBRebuild + annotation completion) does not double-count."""
    from lang3s.services.domain.kb import rebuild as kb_rebuild

    doc = _make_doc("d1", [("a1", "Barack Obama", "Person", [1.0, 0.0, 0.0, 0.0])])
    store = _FakeKBStore()

    monkeypatch.setattr(kb_rebuild, "load_documents_by_ids", AsyncMock(return_value=[doc]))
    monkeypatch.setattr(kb_rebuild, "KBRepository", lambda _s: store)
    monkeypatch.setattr(kb_rebuild, "get_ontology", _make_ontology)

    await kb_rebuild.resolve_documents_batch(MagicMock(), ["d1"])
    assert len(store.entities) == 1
    entity_id = next(iter(store.entities))
    assert store.entities[entity_id].mention_count == 1
    assert store.entities[entity_id].cluster_count == 1

    # Second resolution on the same document (simulating concurrent KBRebuild + on_annotation_job_complete)
    await kb_rebuild.resolve_documents_batch(MagicMock(), ["d1"])
    assert len(store.entities) == 1
    assert store.entities[entity_id].mention_count == 1
    assert store.entities[entity_id].cluster_count == 1
    assert store.apply_calls == 1


@pytest.mark.anyio
async def test_d1_job_doc_id_helpers_set_ttl_read_sorted_and_delete():
    from lang3s.services.domain.kb import rebuild as kb_rebuild

    fake_redis = MagicMock()
    fake_redis.sadd = AsyncMock(return_value=2)
    fake_redis.expire = AsyncMock(return_value=True)
    fake_redis.smembers = AsyncMock(return_value={"d2", "d1"})
    fake_redis.delete = AsyncMock(return_value=1)

    await kb_rebuild.record_job_document_ids(12, ["d2", "d1"], redis_client=fake_redis)
    fake_redis.sadd.assert_awaited_once_with("lang3s:kb:job-docs:12", "d2", "d1")
    fake_redis.expire.assert_awaited_once_with("lang3s:kb:job-docs:12", kb_rebuild.KB_JOB_DOCS_TTL_SECONDS)

    # Empty list is a no-op
    fake_redis.sadd.reset_mock()
    await kb_rebuild.record_job_document_ids(12, [], redis_client=fake_redis)
    fake_redis.sadd.assert_not_awaited()

    ids = await kb_rebuild.read_job_document_ids(12, redis_client=fake_redis)
    assert ids == ["d1", "d2"]
    fake_redis.delete.assert_not_awaited()

    await kb_rebuild.clear_job_document_ids(12, redis_client=fake_redis)
    fake_redis.delete.assert_awaited_once_with("lang3s:kb:job-docs:12")


@pytest.mark.anyio
async def test_t1_redis_async_client_set_helpers_handle_empty_args_and_bytes():
    from lang3s.core.redis import RedisAsyncClient

    client = RedisAsyncClient.__new__(RedisAsyncClient)
    underlying = MagicMock()
    underlying.sadd = AsyncMock(return_value=2)
    underlying.smembers = AsyncMock(return_value={b"doc-b", "doc-a"})
    underlying.delete = AsyncMock(return_value=1)
    underlying.expire = AsyncMock(return_value=True)
    client._client = underlying

    assert await client.sadd("k") == 0
    underlying.sadd.assert_not_awaited()
    assert await client.sadd("k", "doc-a", "doc-b") == 2
    assert await client.smembers("k") == {"doc-a", "doc-b"}
    assert await client.expire("k", 60) is True
    assert await client.delete() == 0
    underlying.delete.assert_not_awaited()
    assert await client.delete("k") == 1


@pytest.mark.anyio
async def test_t1_resolve_job_documents_empty_ids_skips_lock(monkeypatch: pytest.MonkeyPatch):
    from lang3s.services.domain.kb import rebuild as kb_rebuild

    lock = _fake_lock()
    redis_client = MagicMock()
    redis_client.lock = MagicMock(return_value=lock)

    @asynccontextmanager
    async def _fake_redis() -> AsyncIterator[Any]:
        yield redis_client

    monkeypatch.setattr(kb_rebuild, "read_job_document_ids", AsyncMock(return_value=[]))

    count = await kb_rebuild.resolve_job_documents(99, redis_client_factory=_fake_redis)
    assert count == 0
    lock.acquire.assert_not_awaited()


@pytest.mark.anyio
async def test_t1_resolve_job_documents_error_releases_lock_and_preserves_redis_key(monkeypatch: pytest.MonkeyPatch):
    from lang3s.services.domain.kb import rebuild as kb_rebuild

    lock = _fake_lock()
    redis_client = MagicMock()
    redis_client.lock = MagicMock(return_value=lock)

    @asynccontextmanager
    async def _fake_redis() -> AsyncIterator[Any]:
        yield redis_client

    @asynccontextmanager
    async def _fake_session() -> AsyncIterator[Any]:
        yield MagicMock()

    clear_mock = AsyncMock()
    monkeypatch.setattr(kb_rebuild, "read_job_document_ids", AsyncMock(return_value=["d1"]))
    monkeypatch.setattr(kb_rebuild, "clear_job_document_ids", clear_mock)
    monkeypatch.setattr(kb_rebuild, "get_ontology", _make_ontology)
    monkeypatch.setattr(kb_rebuild, "resolve_documents_batch", AsyncMock(side_effect=RuntimeError("boom")))

    with pytest.raises(RuntimeError, match="boom"):
        await kb_rebuild.resolve_job_documents(99, session_factory=_fake_session, redis_client_factory=_fake_redis)

    lock.release.assert_awaited_once()
    clear_mock.assert_not_awaited()


@pytest.mark.anyio
async def test_d3_resolve_job_documents_chunks_remove_documents_on_reannotation(monkeypatch: pytest.MonkeyPatch):
    from lang3s.services.domain.kb import rebuild as kb_rebuild

    store = _FakeKBStore()
    lock = _fake_lock()
    redis_client = MagicMock()
    redis_client.lock = MagicMock(return_value=lock)

    @asynccontextmanager
    async def _fake_redis() -> AsyncIterator[Any]:
        yield redis_client

    @asynccontextmanager
    async def _fake_session() -> AsyncIterator[Any]:
        yield MagicMock()

    monkeypatch.setattr(kb_rebuild, "read_job_document_ids", AsyncMock(return_value=["d1", "d2", "d3"]))
    monkeypatch.setattr(kb_rebuild, "clear_job_document_ids", AsyncMock())
    monkeypatch.setattr(kb_rebuild, "KBRepository", lambda _s: store)
    monkeypatch.setattr(kb_rebuild, "get_ontology", _make_ontology)
    monkeypatch.setattr(kb_rebuild, "resolve_documents_batch", AsyncMock(return_value=1))

    await kb_rebuild.resolve_job_documents(
        99,
        reannotation=True,
        batch_size=2,
        session_factory=_fake_session,
        redis_client_factory=_fake_redis,
    )

    assert store.removed_doc_calls == [["d1", "d2"], ["d3"]]


@pytest.mark.anyio
async def test_t1_annotation_worker_isolates_record_job_document_ids_failure(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
):
    job = _make_job(id=78, type_=JobType.Annotation)
    saved_doc = _make_doc("doc-ok-1", [("a1", "Barack Obama", "Person", [1.0, 0.0, 0.0, 0.0])])

    @asynccontextmanager
    async def _fake_session() -> AsyncIterator[Any]:
        yield MagicMock()

    job_repo = MagicMock()
    job_repo.get = AsyncMock(return_value=job)
    job_repo.update = AsyncMock(return_value=job)

    monkeypatch.setattr(annotation_app, "pipeline", MagicMock())
    monkeypatch.setattr(annotation_app, "async_db_session", _fake_session)
    monkeypatch.setattr(annotation_app, "JobRepository", lambda _s: job_repo)
    monkeypatch.setattr(annotation_app, "_run_pipeline", lambda _files, _tasks: [saved_doc])
    monkeypatch.setattr(
        annotation_app,
        "save_docs_to_db",
        AsyncMock(return_value=annotation_app.SaveResult(saved=[saved_doc], failed=[])),
    )
    monkeypatch.setattr(annotation_app, "write_batch_snapshot", MagicMock())
    monkeypatch.setattr(annotation_app, "send_to_topic_model", AsyncMock())
    monkeypatch.setattr(annotation_app, "publish_event", AsyncMock())
    monkeypatch.setattr(
        annotation_app,
        "record_job_document_ids",
        AsyncMock(side_effect=RuntimeError("redis down")),
    )

    files = [File(id="doc-ok-1", title="Ok", content="Barack Obama")]
    res = await annotation_app.annotation_worker(Event(payload=annotation_app.AnnotationTask(job_id=78, files=files)))

    assert res.payload is not None
    assert res.payload.completed == 1
    assert res.payload.failed == 0
    assert any("KB document IDs" in rec.getMessage() for rec in caplog.records)


def test_t1_post_kb_rebuild_releases_lock_when_job_creation_fails():
    job_repo = MagicMock()
    job_repo.create = AsyncMock(side_effect=RuntimeError("db error"))
    admin_user = AuthedUser(user_id="admin-1", role="admin", permissions={"kb": ["rebuild"]})
    app, lock = _build_kb_test_app(user=admin_user, lock_acquired=True, job_repo=job_repo)

    with TestClient(app, raise_server_exceptions=False) as client:
        resp = client.post("/kb/rebuild")

    assert resp.status_code == 500
    lock.release.assert_awaited_once()


@pytest.mark.anyio
async def test_t1_run_kb_rebuild_on_empty_corpus_clears_kb_and_completes(monkeypatch: pytest.MonkeyPatch):
    from lang3s.services.domain.kb import rebuild as kb_rebuild

    store = _FakeKBStore(
        initial_entities=[
            KBCandidate(
                id=5,
                canonical_name="Old",
                ontology_path=PERSON_PATH,
                aliases=["Old"],
                type_counts={PERSON_PATH: 1},
                embedding=[1.0, 0.0, 0.0, 0.0],
                cluster_count=1,
                mention_count=1,
                blocking_keys=generate_blocking_keys_for_aliases(["Old"]),
            )
        ]
    )
    job = _make_job(id=93, name="KB rebuild", status=JobStatus.Waiting, type_=JobType.KBRebuild, total=0)
    updates: list[JobUpdateRequest] = []

    async def _update_job(req: JobUpdateRequest) -> Job:
        nonlocal job
        updates.append(req)
        data = job.model_dump()
        data["total"] += req.total
        if req.status is not None:
            data["status"] = req.status
        job = Job.model_validate(data)
        return job

    @asynccontextmanager
    async def _session_factory() -> AsyncIterator[Any]:
        yield MagicMock()

    job_repo = MagicMock()
    job_repo.update = AsyncMock(side_effect=_update_job)
    lock = _fake_lock()

    monkeypatch.setattr(kb_rebuild, "JobRepository", lambda _s: job_repo)
    monkeypatch.setattr(kb_rebuild, "KBRepository", lambda _s: store)
    monkeypatch.setattr(kb_rebuild, "publish_event", AsyncMock())
    monkeypatch.setattr(kb_rebuild, "document_count", AsyncMock(return_value=0))
    monkeypatch.setattr(kb_rebuild, "document_id_page", AsyncMock(return_value=[]))
    monkeypatch.setattr(kb_rebuild, "get_ontology", _make_ontology)

    await kb_rebuild.run_kb_rebuild(job, lock, batch_size=2, session_factory=_session_factory)

    assert store.cleared == 1
    assert store.entities == {}
    assert updates[0].status == JobStatus.Running and updates[0].total == 0
    assert updates[-1].status == JobStatus.Completed
    lock.release.assert_awaited_once()


# --------------------------------------------------------------------------------------------------------------------
# Story 165: kb_rebuild_batch_size, batched blocking-key lookups, and periodic lock extension
# --------------------------------------------------------------------------------------------------------------------


@pytest.mark.anyio
async def test_story_165_kb_rebuild_batch_size_defaults_and_wiring(monkeypatch: pytest.MonkeyPatch):
    import asyncio

    from lang3s.core.config import Config
    from lang3s.services.domain.kb import rebuild as kb_rebuild

    cfg = Config()
    assert cfg.kb_rebuild_batch_size > 0
    assert cfg.kb_rebuild_batch_size < cfg.analytics_rebuild_batch_size

    monkeypatch.setenv("KB_REBUILD_BATCH_SIZE", "25")
    assert Config().kb_rebuild_batch_size == 25

    # Verify resolve_job_documents uses config.kb_rebuild_batch_size when batch_size is omitted.
    batch_sizes_seen: list[int] = []

    async def _fake_resolve_batch(_session: Any, doc_ids: Sequence[str], **_kwargs: Any) -> int:
        batch_sizes_seen.append(len(doc_ids))
        return len(doc_ids)

    @asynccontextmanager
    async def _session_factory() -> AsyncIterator[Any]:
        yield MagicMock()

    lock = _fake_lock()
    fake_redis = MagicMock()
    fake_redis.lock.return_value = lock
    fake_redis.smembers = AsyncMock(return_value={"d1", "d2", "d3", "d4", "d5"})
    fake_redis.delete = AsyncMock()

    @asynccontextmanager
    async def _redis_factory() -> AsyncIterator[Any]:
        yield fake_redis

    monkeypatch.setattr(kb_rebuild.config, "kb_rebuild_batch_size", 2)
    monkeypatch.setattr(kb_rebuild.config, "analytics_rebuild_batch_size", 500)
    monkeypatch.setattr(kb_rebuild, "resolve_documents_batch", _fake_resolve_batch)
    monkeypatch.setattr(kb_rebuild, "get_ontology", _make_ontology)

    resolved = await kb_rebuild.resolve_job_documents(
        77,
        session_factory=_session_factory,
        redis_client_factory=_redis_factory,
    )
    assert resolved == 5
    assert batch_sizes_seen == [2, 2, 1]

    # Verify start_kb_rebuild passes config.kb_rebuild_batch_size to run_kb_rebuild.
    captured_batch_sizes: list[int] = []

    async def _fake_run_kb_rebuild(_job: Any, _lock: Any, *, batch_size: int, **_kwargs: Any) -> None:
        captured_batch_sizes.append(batch_size)

    monkeypatch.setattr(kb_rebuild, "run_kb_rebuild", _fake_run_kb_rebuild)
    task = kb_rebuild.start_kb_rebuild(_make_job(id=88, type_=JobType.KBRebuild), lock)
    await asyncio.wait_for(task, timeout=2.0)
    assert captured_batch_sizes == [2]


@pytest.mark.anyio
async def test_story_165_resolve_documents_batch_batches_blocking_key_lookups(monkeypatch: pytest.MonkeyPatch):
    from lang3s.services.domain.kb import rebuild as kb_rebuild

    store = _FakeKBStore(
        initial_entities=[
            KBCandidate(
                id=1,
                canonical_name="Alice Smith",
                ontology_path=PERSON_PATH,
                aliases=["Alice Smith"],
                type_counts={PERSON_PATH: 1},
                embedding=[1.0, 0.0, 0.0, 0.0],
                cluster_count=1,
                mention_count=1,
                blocking_keys=generate_blocking_keys_for_aliases(["Alice Smith"]),
            )
        ]
    )
    docs = [
        _make_doc(
            "doc-1",
            [
                ("a1", "Alice Smith", PERSON_PATH, [1.0, 0.0, 0.0, 0.0]),
                ("a2", "Acme Corp", ORG_PATH, [0.0, 1.0, 0.0, 0.0]),
            ],
        ),
        _make_doc(
            "doc-2",
            [
                ("a3", "Bob Jones", PERSON_PATH, [0.0, 0.0, 1.0, 0.0]),
                ("a4", "Globex Inc", ORG_PATH, [0.0, 0.0, 0.0, 1.0]),
            ],
        ),
    ]

    monkeypatch.setattr(kb_rebuild, "load_documents_by_ids", AsyncMock(return_value=docs))
    monkeypatch.setattr(kb_rebuild, "KBRepository", lambda _s: store)

    count = await kb_rebuild.resolve_documents_batch(
        MagicMock(),
        ["doc-1", "doc-2"],
        ontology=_make_ontology(),
    )

    assert count == 2
    assert len(store.blocking_lookup_calls) == 1
    assert store.apply_calls == 1


@pytest.mark.anyio
async def test_story_165_periodic_lock_extension_during_slow_batch(monkeypatch: pytest.MonkeyPatch):
    import asyncio

    from lang3s.services.domain.kb import rebuild as kb_rebuild

    events: list[str] = []
    lock = _fake_lock(events=events)
    mid_batch_extends = 0

    async def _slow_resolve_batch(_session: Any, doc_ids: Sequence[str], **_kwargs: Any) -> int:
        nonlocal mid_batch_extends
        await asyncio.sleep(0.06)
        mid_batch_extends = sum(1 for e in events if e == "kb_lock:extend")
        return len(doc_ids)

    @asynccontextmanager
    async def _session_factory() -> AsyncIterator[Any]:
        yield MagicMock()

    fake_redis = MagicMock()
    fake_redis.lock.return_value = lock
    fake_redis.smembers = AsyncMock(return_value={"d1"})
    fake_redis.delete = AsyncMock()

    @asynccontextmanager
    async def _redis_factory() -> AsyncIterator[Any]:
        yield fake_redis

    monkeypatch.setattr(kb_rebuild, "KB_LOCK_EXTEND_INTERVAL", 0.015)
    monkeypatch.setattr(kb_rebuild, "resolve_documents_batch", _slow_resolve_batch)
    monkeypatch.setattr(kb_rebuild, "get_ontology", _make_ontology)

    await kb_rebuild.resolve_job_documents(
        99,
        batch_size=1,
        session_factory=_session_factory,
        redis_client_factory=_redis_factory,
    )

    assert mid_batch_extends >= 2
    lock.release.assert_awaited_once()
