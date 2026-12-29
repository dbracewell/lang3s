"""Tests for story 163: incremental KB analytics snapshots and DuckDB/Ibis entity rollup."""

from __future__ import annotations

import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import ibis
import pyarrow as pa
import pytest
from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient

from lang3s.core.parallel.core import JobCompleteEvent
from lang3s.core.schema import Job, JobStatus, JobType
from lang3s.services.apps import annotation as annotation_app
from lang3s.services.common.exceptions import CodedException, ErrorDetail
from lang3s.services.common.security import AuthedUser, require_auth
from lang3s.services.domain.analytics import generations, queries, snapshots, sources
from lang3s.services.domain.analytics.rebuild import rebuild_generation
from lang3s.services.domain.analytics.repository import AnalyticsRepository, get_analytics_repository
from lang3s.services.domain.analytics.router import analytics_router
from lang3s.services.domain.analytics.schemas import (
    EntityCoOccurrenceQuery,
    EntityCoOccurrenceResponse,
    EntityCountItem,
    EntityCountQuery,
    EntityCountResponse,
)
from lang3s.services.domain.ontology.router import get_ontology_repository

ONTOLOGY_ROWS: list[queries.OntologyRow] = [
    (1, "ALL.Entity.Abstract.Social_And_Collective.Organization", "Organization", "entity::organization"),
    (2, "ALL.Entity.Physical.Animate.Person", "Person", "entity::person"),
]


def _init_generation(root: Path, gen_name: str = "gen-0001") -> Path:
    gen = root / gen_name
    (gen / "annotations").mkdir(parents=True, exist_ok=True)
    generations.write_current(root, gen_name)
    return gen


def _write_annotations(root: Path, job_dir: str, rows: list[dict[str, Any]]) -> Path:
    gen = generations.current_generation_dir(root)
    assert gen is not None
    table = pa.Table.from_pylist(rows, schema=snapshots.ANNOTATION_SCHEMA)
    return snapshots.write_annotation_file(gen / "annotations" / job_dir, table)


def _ann_row(
    ann_id: str,
    doc_id: str,
    sent_id: str,
    content: str,
    *,
    mapping: str = "entity::organization",
    value: str = "Organization",
) -> dict[str, Any]:
    return {
        "annotation_id": ann_id,
        "document_id": doc_id,
        "sentence_id": sent_id,
        "type": "entity",
        "value": value,
        "mapping": mapping,
        "content": content,
        "normalized": content,
        "metadata_json": "{}",
        "source": "ner",
    }


def _fake_lock() -> MagicMock:
    lock = MagicMock(name="lock")
    lock.acquire = AsyncMock(return_value=True)
    lock.release = AsyncMock(return_value=None)
    lock.extend = AsyncMock(return_value=True)
    return lock


# ====================================================================================================================
# AC1: KB schemas, per-job kb/mentions append, and atomic kb/entities symlink swap
# ====================================================================================================================


def test_ac1_kb_schemas_and_per_job_mentions_append_without_rewriting_existing_jobs(tmp_path: Path):
    assert snapshots.KB_ENTITY_SCHEMA.names == ["kb_entity_id", "canonical_name", "ontology_path"]
    assert snapshots.KB_MENTION_SCHEMA.names == ["annotation_id", "document_id", "sentence_id", "kb_entity_id"]

    gen = _init_generation(tmp_path)
    p1 = snapshots.write_kb_job_mentions(
        tmp_path,
        10,
        [{"annotation_id": "a1", "document_id": "d1", "sentence_id": "s1", "kb_entity_id": 1}],
    )
    assert p1 is not None
    assert p1.parent == gen / "kb" / "mentions" / "job-10"
    mtime_before = p1.stat().st_mtime_ns

    p2 = snapshots.write_kb_job_mentions(
        tmp_path,
        11,
        [{"annotation_id": "a2", "document_id": "d2", "sentence_id": "s2", "kb_entity_id": 1}],
    )
    assert p2 is not None
    assert p2.parent == gen / "kb" / "mentions" / "job-11"
    # Existing job-10 file was not rewritten.
    assert p1.exists()
    assert p1.stat().st_mtime_ns == mtime_before


def test_ac1_kb_entities_atomic_symlink_swap_and_cleanup(tmp_path: Path):
    gen = _init_generation(tmp_path)
    d1 = snapshots.replace_kb_entities_dir(
        tmp_path,
        [[{"kb_entity_id": 1, "canonical_name": "Apple Inc.", "ontology_path": "ALL.Entity.Organization"}]],
    )
    assert d1 is not None
    link = gen / "kb" / "entities"
    assert link.is_symlink()
    assert os.readlink(link) == d1.name
    assert d1.name.startswith(".kb-entities-")

    d2 = snapshots.replace_kb_entities_dir(
        tmp_path,
        [[{"kb_entity_id": 1, "canonical_name": "Apple Inc.", "ontology_path": "ALL.Entity.Organization"}]],
    )
    assert d2 is not None and d2 != d1
    assert os.readlink(link) == d2.name
    # Previous directory d1 is kept for in-flight readers.
    assert d1.is_dir()

    d3 = snapshots.replace_kb_entities_dir(
        tmp_path,
        [[{"kb_entity_id": 2, "canonical_name": "Google", "ontology_path": "ALL.Entity.Organization"}]],
    )
    assert d3 is not None
    assert os.readlink(link) == d3.name
    # d2 kept, older d1 pruned.
    assert d2.is_dir()
    assert not d1.exists()


# ====================================================================================================================
# AC2: Incremental post-annotation KB snapshot publish in on_annotation_job_complete
# ====================================================================================================================


@pytest.mark.usefixtures("fake_redis")
@pytest.mark.anyio
async def test_ac2_on_annotation_job_complete_publishes_only_new_job_kb_mentions_and_refreshes_entities(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    from lang3s.services.domain.analytics import export as analytics_export

    gen = _init_generation(tmp_path)
    existing = snapshots.write_kb_job_mentions(
        tmp_path,
        50,
        [{"annotation_id": "a0", "document_id": "d0", "sentence_id": "s0", "kb_entity_id": 1}],
    )
    assert existing is not None
    existing_mtime = existing.stat().st_mtime_ns

    job = Job.model_validate(
        {
            "id": 51,
            "name": "Ingest",
            "status": JobStatus.Running,
            "type_": JobType.Annotation,
            "user_id": "u1",
            "total": 1,
            "completed": 1,
            "failed": 0,
            "created_at": "2026-12-22T12:00:00+00:00",
        }
    )
    completed_job = job.model_copy(update={"status": JobStatus.Completed})

    lock_keys: list[str] = []
    lock = _fake_lock()
    redis_client = MagicMock()

    def _lock(key: str, **_kwargs: Any) -> MagicMock:
        lock_keys.append(key)
        return lock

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

    mention_doc_queries: list[list[str]] = []

    async def _kb_mention_rows(_session: Any, doc_ids: list[str]) -> list[dict[str, Any]]:
        mention_doc_queries.append(list(doc_ids))
        return [{"annotation_id": "a1", "document_id": "d1", "sentence_id": "s1", "kb_entity_id": 1}]

    async def _kb_entity_id_page(_session: Any, _batch_size: int, after: int | None = None) -> list[int]:
        return [1] if after is None else []

    async def _kb_entity_rows(_session: Any, _ids: list[int]) -> list[dict[str, Any]]:
        return [{"kb_entity_id": 1, "canonical_name": "Apple Inc.", "ontology_path": "ALL.Entity.Organization"}]

    async def _fake_resolve_job_documents(
        _job_id: int, *, resolved_ids: list[str] | None = None, **_kwargs: Any
    ) -> int:
        if resolved_ids is not None:
            resolved_ids.append("d1")
        return 1

    monkeypatch.setattr(
        annotation_app,
        "config",
        SimpleNamespace(analytics_data_dir=tmp_path, analytics_rebuild_batch_size=500),
    )
    monkeypatch.setattr(annotation_app, "create_indexes", AsyncMock())
    monkeypatch.setattr(annotation_app, "_publish_analytics_snapshot", AsyncMock())
    monkeypatch.setattr(annotation_app, "_finalize_topics", AsyncMock())
    monkeypatch.setattr(annotation_app, "_publish_topics_snapshot", AsyncMock())
    monkeypatch.setattr(annotation_app, "resolve_job_documents", AsyncMock(side_effect=_fake_resolve_job_documents))
    monkeypatch.setattr(annotation_app, "async_db_session", _fake_session)
    monkeypatch.setattr(annotation_app, "JobRepository", lambda _s: job_repo)
    monkeypatch.setattr(annotation_app, "publish_event", AsyncMock())
    monkeypatch.setattr(annotation_app, "RedisAsyncClient", _fake_redis)
    monkeypatch.setattr(analytics_export, "kb_mention_rows", _kb_mention_rows)
    monkeypatch.setattr(analytics_export, "kb_entity_id_page", _kb_entity_id_page)
    monkeypatch.setattr(analytics_export, "kb_entity_rows", _kb_entity_rows)

    await annotation_app.on_annotation_job_complete(JobCompleteEvent(job_id=51))

    assert annotation_app.ANALYTICS_LOCK_KEY in lock_keys
    assert mention_doc_queries == [["d1"]]
    assert any((gen / "kb" / "mentions" / "job-51").glob("*.parquet"))
    assert existing.stat().st_mtime_ns == existing_mtime
    assert (gen / "kb" / "entities").is_symlink()


# ====================================================================================================================
# AC3: Full analytics rebuild & full KBRebuild export both kb/mentions and kb/entities
# ====================================================================================================================


class _FakeRebuildSource:
    def __init__(self) -> None:
        self.docs = ["d1", "d2"]

    async def document_id_batches(self, batch_size: int) -> AsyncIterator[list[str]]:
        for i in range(0, len(self.docs), batch_size):
            yield self.docs[i : i + batch_size]

    async def annotation_rows(self, document_ids: list[str]) -> list[dict[str, str | None]]:
        return [_ann_row(f"a-{d}", d, f"s-{d}", "Apple") for d in document_ids]

    async def document_rows(self, document_ids: list[str]) -> list[dict[str, str | None]]:
        return [{"document_id": d, "metadata_json": "{}"} for d in document_ids]

    async def sentence_rows(self, document_ids: list[str]) -> list[dict[str, str | None]]:
        return [{"document_id": d, "sentence_id": f"s-{d}", "metadata_json": "{}"} for d in document_ids]

    async def sentence_topic_rows(self, _document_ids: list[str]) -> list[dict[str, Any]]:
        return []

    async def kb_mention_rows(self, document_ids: list[str]) -> list[dict[str, Any]]:
        return [
            {"annotation_id": f"a-{d}", "document_id": d, "sentence_id": f"s-{d}", "kb_entity_id": 10}
            for d in document_ids
        ]

    async def kb_entity_batches(self, _batch_size: int) -> AsyncIterator[list[dict[str, Any]]]:
        yield [{"kb_entity_id": 10, "canonical_name": "Apple Inc.", "ontology_path": "ALL.Entity.Organization"}]

    async def document_count(self) -> int:
        return len(self.docs)


@pytest.mark.anyio
async def test_ac3_analytics_rebuild_exports_kb_mentions_and_entities_to_new_generation(tmp_path: Path):
    gen_name = await rebuild_generation(tmp_path, _FakeRebuildSource(), batch_size=1)
    assert gen_name == "gen-0001"

    con = ibis.duckdb.connect()
    mentions = sources.kb_mentions(con, tmp_path)
    entities = sources.kb_entities(con, tmp_path)
    assert mentions is not None
    assert entities is not None
    assert len(mentions.execute()) == 2
    assert entities.execute()["canonical_name"].tolist() == ["Apple Inc."]


# ====================================================================================================================
# AC4: DuckDB/Ibis KB rollup across aliases + graceful fallback when kb/ is absent
# ====================================================================================================================


@pytest.mark.anyio
async def test_ac4_entity_counts_rolls_up_aliases_under_kb_entity_and_preserves_non_kb_default(tmp_path: Path):
    _init_generation(tmp_path)
    _write_annotations(
        tmp_path,
        "job-1",
        [
            _ann_row("a1", "d1", "s1", "Apple"),
            _ann_row("a2", "d2", "s2", "Apple Inc."),
            _ann_row("a3", "d2", "s2", "It"),
        ],
    )
    snapshots.write_kb_job_mentions(
        tmp_path,
        1,
        [
            {"annotation_id": "a1", "document_id": "d1", "sentence_id": "s1", "kb_entity_id": 101},
            {"annotation_id": "a2", "document_id": "d2", "sentence_id": "s2", "kb_entity_id": 101},
            {"annotation_id": "a3", "document_id": "d2", "sentence_id": "s2", "kb_entity_id": 101},
        ],
    )
    snapshots.replace_kb_entities_dir(
        tmp_path,
        [
            [
                {
                    "kb_entity_id": 101,
                    "canonical_name": "Apple Inc.",
                    "ontology_path": "ALL.Entity.Abstract.Social_And_Collective.Organization",
                }
            ]
        ],
    )

    repo = AnalyticsRepository(tmp_path)

    # With use_kb=True: all 3 mentions roll up into 1 KB entity row.
    kb_resp = await repo.entity_counts(EntityCountQuery(use_kb=True), ONTOLOGY_ROWS)
    assert kb_resp.total == 1
    assert len(kb_resp.items) == 1
    item = kb_resp.items[0]
    assert item.entity == "Apple Inc."
    assert item.kb_id == 101
    assert item.entity_type == "Organization"
    assert item.mention_count == 3
    assert item.sentence_count == 2
    assert item.document_count == 2
    assert item.mentions_per_document == pytest.approx(1.5)

    # With use_kb=False (default): surface forms remain separate with kb_id=None.
    raw_resp = await repo.entity_counts(EntityCountQuery(use_kb=False), ONTOLOGY_ROWS)
    assert raw_resp.total == 3
    assert all(i.kb_id is None for i in raw_resp.items)


@pytest.mark.anyio
async def test_ac4_entity_cooccurrence_rolls_up_aliases_under_kb_entity(tmp_path: Path):
    _init_generation(tmp_path)
    ann_rows: list[dict[str, Any]] = []
    kb_mention_rows: list[dict[str, Any]] = []
    # 12 sentences: 6 use "Apple" + "Tim Cook", 6 use "Apple Inc." + "Tim Cook".
    # Without KB rollup, neither "Apple" (df=6) nor "Apple Inc." (df=6) clears df > 10!
    # With KB rollup, "Apple Inc." has df=12 and co-occurs with "Tim Cook" 12 times.
    for idx in range(12):
        doc_id = f"d-{idx}"
        sent_id = f"s-{idx}"
        org_surface = "Apple" if idx < 6 else "Apple Inc."
        ann_rows.append(_ann_row(f"a-org-{idx}", doc_id, sent_id, org_surface))
        ann_rows.append(
            _ann_row(
                f"a-per-{idx}",
                doc_id,
                sent_id,
                "Tim Cook",
                mapping="entity::person",
                value="Person",
            )
        )
        kb_mention_rows.append(
            {"annotation_id": f"a-org-{idx}", "document_id": doc_id, "sentence_id": sent_id, "kb_entity_id": 101}
        )
        kb_mention_rows.append(
            {"annotation_id": f"a-per-{idx}", "document_id": doc_id, "sentence_id": sent_id, "kb_entity_id": 202}
        )
    # Add 20 unrelated sentences so NPMI is well-defined and > 0.2.
    for idx in range(20):
        doc_id = f"u-{idx}"
        sent_id = f"su-{idx}"
        ann_rows.append(_ann_row(f"a-unrel-{idx}", doc_id, sent_id, "Google"))
        kb_mention_rows.append(
            {"annotation_id": f"a-unrel-{idx}", "document_id": doc_id, "sentence_id": sent_id, "kb_entity_id": 303}
        )

    _write_annotations(tmp_path, "job-1", ann_rows)
    snapshots.write_kb_job_mentions(tmp_path, 1, kb_mention_rows)
    snapshots.replace_kb_entities_dir(
        tmp_path,
        [
            [
                {
                    "kb_entity_id": 101,
                    "canonical_name": "Apple Inc.",
                    "ontology_path": "ALL.Entity.Abstract.Social_And_Collective.Organization",
                },
                {
                    "kb_entity_id": 202,
                    "canonical_name": "Tim Cook",
                    "ontology_path": "ALL.Entity.Physical.Animate.Person",
                },
                {
                    "kb_entity_id": 303,
                    "canonical_name": "Google",
                    "ontology_path": "ALL.Entity.Abstract.Social_And_Collective.Organization",
                },
            ]
        ],
    )

    repo = AnalyticsRepository(tmp_path)
    raw_cooc = await repo.entity_co_occurrence(EntityCoOccurrenceQuery(use_kb=False), ONTOLOGY_ROWS)
    assert raw_cooc.total == 0

    kb_cooc = await repo.entity_co_occurrence(EntityCoOccurrenceQuery(use_kb=True), ONTOLOGY_ROWS)
    assert kb_cooc.total == 1
    pair = kb_cooc.items[0]
    assert {pair.term_a, pair.term_b} == {"Apple Inc.", "Tim Cook"}
    assert pair.count == 12


@pytest.mark.anyio
async def test_ac4_use_kb_falls_back_gracefully_when_kb_dir_is_absent(tmp_path: Path):
    _init_generation(tmp_path)
    _write_annotations(
        tmp_path,
        "job-1",
        [_ann_row("a1", "d1", "s1", "Apple"), _ann_row("a2", "d2", "s2", "Apple Inc.")],
    )

    repo = AnalyticsRepository(tmp_path)
    counts = await repo.entity_counts(EntityCountQuery(use_kb=True), ONTOLOGY_ROWS)
    assert counts.total == 2
    assert all(i.kb_id is None for i in counts.items)

    cooc = await repo.entity_co_occurrence(EntityCoOccurrenceQuery(use_kb=True), ONTOLOGY_ROWS)
    assert cooc.total == 0


# ====================================================================================================================
# AC5: Router use_kb query parameter & 422 validation
# ====================================================================================================================


def _build_analytics_app(repo: Any) -> FastAPI:
    app = FastAPI()

    @app.exception_handler(CodedException)
    async def _coded(_req: Any, exc: CodedException) -> JSONResponse:
        return JSONResponse(status_code=exc.code, content=ErrorDetail(code=exc.code, detail=str(exc)).model_dump())

    @app.exception_handler(RequestValidationError)
    async def _val(_req: Any, exc: RequestValidationError) -> JSONResponse:
        return JSONResponse(
            status_code=422,
            content=ErrorDetail(code=422, detail=str(exc), reason="validation_error").model_dump(),
        )

    app.include_router(analytics_router)
    app.dependency_overrides[require_auth] = lambda: AuthedUser(user_id="u1", role="analyst", permissions={})
    app.dependency_overrides[get_analytics_repository] = lambda: repo
    ont_repo = MagicMock()
    ont_repo.nodes_with_mappings = AsyncMock(return_value=ONTOLOGY_ROWS)
    app.dependency_overrides[get_ontology_repository] = lambda: ont_repo
    return app


def test_ac5_analytics_routes_accept_use_kb_and_reject_invalid_values():
    repo = MagicMock()
    repo.entity_counts = AsyncMock(
        return_value=EntityCountResponse(
            items=[
                EntityCountItem(
                    entity="Apple Inc.",
                    entity_type="Organization",
                    mention_count=3,
                    sentence_count=2,
                    document_count=2,
                    mentions_per_document=1.5,
                    kb_id=101,
                )
            ],
            total=1,
            total_pages=1,
        )
    )
    repo.entity_co_occurrence = AsyncMock(return_value=EntityCoOccurrenceResponse(items=[], total=0, total_pages=0))
    app = _build_analytics_app(repo)

    with TestClient(app) as client:
        r_counts = client.get("/analytics/entity_counts?use_kb=true")
        r_cooc = client.get("/analytics/entity_co_occurrence?use_kb=true")
        r_bad_counts = client.get("/analytics/entity_counts?use_kb=notabool")
        r_bad_cooc = client.get("/analytics/entity_co_occurrence?use_kb=notabool")

    assert r_counts.status_code == 200
    assert r_counts.json()["items"][0]["kb_id"] == 101
    assert repo.entity_counts.await_args.args[0].use_kb is True
    assert r_cooc.status_code == 200
    assert repo.entity_co_occurrence.await_args.args[0].use_kb is True
    assert r_bad_counts.status_code == 422
    assert r_bad_cooc.status_code == 422


@pytest.mark.anyio
async def test_ac3_kb_rebuild_exports_kb_mentions_and_entities_atomically(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    from lang3s.services.domain.analytics import export as analytics_export
    from lang3s.services.domain.kb import rebuild as kb_rebuild

    gen = _init_generation(tmp_path)
    # Pre-existing stale per-job mentions file that full KBRebuild must replace.
    stale = snapshots.write_kb_job_mentions(
        tmp_path,
        1,
        [{"annotation_id": "stale-a", "document_id": "stale-d", "sentence_id": "stale-s", "kb_entity_id": 999}],
    )
    assert stale is not None

    job = Job.model_validate(
        {
            "id": 200,
            "name": "KB rebuild",
            "status": JobStatus.Waiting,
            "type_": JobType.KBRebuild,
            "user_id": "admin-1",
            "total": 0,
            "completed": 0,
            "failed": 0,
            "created_at": "2026-12-22T12:00:00+00:00",
        }
    )

    async def _update_job(req: Any) -> Job:
        nonlocal job
        data = job.model_dump()
        data["total"] += req.total
        data["completed"] += req.completed
        if req.status is not None:
            data["status"] = req.status
        job = Job.model_validate(data)
        return job

    job_repo = MagicMock()
    job_repo.update = AsyncMock(side_effect=_update_job)
    kb_repo = MagicMock()
    kb_repo.clear_all = AsyncMock()

    @asynccontextmanager
    async def _session_factory() -> AsyncIterator[Any]:
        yield MagicMock()

    analytics_lock = _fake_lock()
    redis_client = MagicMock()
    redis_client.lock = MagicMock(return_value=analytics_lock)

    @asynccontextmanager
    async def _fake_redis() -> AsyncIterator[Any]:
        yield redis_client

    async def _doc_id_page(_session: Any, _batch_size: int, after: str | None = None) -> list[str]:
        return ["d1"] if after is None else []

    async def _kb_mention_rows(_session: Any, doc_ids: list[str]) -> list[dict[str, Any]]:
        return [{"annotation_id": "a1", "document_id": d, "sentence_id": "s1", "kb_entity_id": 42} for d in doc_ids]

    async def _kb_entity_id_page(_session: Any, _batch_size: int, after: int | None = None) -> list[int]:
        return [42] if after is None else []

    async def _kb_entity_rows(_session: Any, _ids: list[int]) -> list[dict[str, Any]]:
        return [{"kb_entity_id": 42, "canonical_name": "Apple Inc.", "ontology_path": "ALL.Entity.Organization"}]

    monkeypatch.setattr(
        kb_rebuild,
        "config",
        SimpleNamespace(analytics_data_dir=tmp_path, analytics_rebuild_batch_size=500),
    )
    monkeypatch.setattr(kb_rebuild, "JobRepository", lambda _s: job_repo)
    monkeypatch.setattr(kb_rebuild, "KBRepository", lambda _s: kb_repo)
    monkeypatch.setattr(kb_rebuild, "publish_event", AsyncMock())
    monkeypatch.setattr(kb_rebuild, "document_count", AsyncMock(return_value=1))
    monkeypatch.setattr(kb_rebuild, "document_id_page", _doc_id_page)
    monkeypatch.setattr(kb_rebuild, "resolve_documents_batch", AsyncMock(return_value=1))
    monkeypatch.setattr(kb_rebuild, "get_ontology", MagicMock())
    monkeypatch.setattr(kb_rebuild, "RedisAsyncClient", _fake_redis)
    monkeypatch.setattr(analytics_export, "kb_mention_rows", _kb_mention_rows)
    monkeypatch.setattr(analytics_export, "kb_entity_id_page", _kb_entity_id_page)
    monkeypatch.setattr(analytics_export, "kb_entity_rows", _kb_entity_rows)

    kb_lock = _fake_lock()
    await kb_rebuild.run_kb_rebuild(job, kb_lock, batch_size=2, session_factory=_session_factory)

    con = ibis.duckdb.connect()
    mentions = sources.kb_mentions(con, tmp_path)
    entities = sources.kb_entities(con, tmp_path)
    assert mentions is not None
    assert entities is not None
    df_mentions = mentions.execute()
    # Stale mention replaced by fresh rebuild mention
    assert df_mentions["annotation_id"].tolist() == ["a1"]
    assert entities.execute()["canonical_name"].tolist() == ["Apple Inc."]
    assert (gen / "kb" / "entities").is_symlink()
    # kb_lock extended during both resolve loop and publish_full_kb_snapshot batches
    assert kb_lock.extend.await_count >= 3


# ====================================================================================================================
# Phase 5 Review Fixes: export.py queries, path safety, partial kb/ fallback, multi-batch append, failure isolation
# ====================================================================================================================


@pytest.mark.anyio
async def test_t1_export_kb_queries_compile_and_short_circuit():
    from sqlalchemy.dialects import postgresql

    from lang3s.services.domain.analytics import export as analytics_export

    executed: list[str] = []
    session = MagicMock()

    async def _execute(stmt: Any) -> MagicMock:
        executed.append(str(stmt.compile(dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True})))
        res = MagicMock()
        res.mappings.return_value.all.return_value = [
            {"annotation_id": "a1", "document_id": "d1", "sentence_id": "s1", "kb_entity_id": 7}
        ]
        return res

    async def _scalars(stmt: Any) -> MagicMock:
        executed.append(str(stmt.compile(dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True})))
        res = MagicMock()
        res.all.return_value = [7, 8]
        return res

    session.execute = AsyncMock(side_effect=_execute)
    session.scalars = AsyncMock(side_effect=_scalars)

    assert await analytics_export.kb_mention_rows(session, []) == []
    assert await analytics_export.kb_entity_rows(session, []) == []
    assert executed == []

    mentions = await analytics_export.kb_mention_rows(session, ["d1"])
    assert mentions == [{"annotation_id": "a1", "document_id": "d1", "sentence_id": "s1", "kb_entity_id": 7}]
    assert "kb_entity_mentions" in executed[-1] and "text_annotations" in executed[-1]

    page = await analytics_export.kb_entity_id_page(session, 50, after=5)
    assert page == [7, 8]
    assert "kb_entities.id > 5" in executed[-1] and "LIMIT 50" in executed[-1]


def test_t1_kb_symlink_helpers_reject_invalid_targets_and_handle_empty_and_multi_batch(tmp_path: Path):
    gen = _init_generation(tmp_path)
    outside = tmp_path / ".kb-entities-0123456789abcdef0123456789abcdef"
    outside.mkdir()
    bad_name = gen / "kb" / "not-a-valid-name"
    bad_name.mkdir(parents=True)

    with pytest.raises(ValueError):
        snapshots.link_kb_entities_dir(gen, outside)
    with pytest.raises(ValueError):
        snapshots.link_kb_entities_dir(gen, bad_name)
    with pytest.raises(ValueError):
        snapshots.link_kb_mentions_dir(gen, outside)
    with pytest.raises(ValueError):
        snapshots.link_kb_mentions_dir(gen, bad_name)

    # Empty rows / missing CURRENT no-op
    assert snapshots.write_kb_job_mentions(tmp_path, 1, []) is None
    assert (
        snapshots.write_kb_job_mentions(
            tmp_path / "missing-root",
            1,
            [{"annotation_id": "a1", "document_id": "d1", "sentence_id": "s1", "kb_entity_id": 1}],
        )
        is None
    )

    # Multi-batch append to the same job dir produces two distinct Parquet files
    f1 = snapshots.write_kb_job_mentions(
        tmp_path, 20, [{"annotation_id": "a1", "document_id": "d1", "sentence_id": "s1", "kb_entity_id": 1}]
    )
    f2 = snapshots.write_kb_job_mentions(
        tmp_path, 20, [{"annotation_id": "a2", "document_id": "d2", "sentence_id": "s2", "kb_entity_id": 1}]
    )
    assert f1 is not None and f2 is not None and f1 != f2
    assert len(list((gen / "kb" / "mentions" / "job-20").glob("*.parquet"))) == 2

    # Discard deletes unlinked target dir
    unlinked = snapshots.new_kb_entities_dir(gen)
    assert unlinked.is_dir()
    snapshots.discard_kb_entities_dir(gen, unlinked)
    assert not unlinked.exists()


@pytest.mark.anyio
async def test_t1_partial_kb_dir_falls_back_gracefully(tmp_path: Path):
    _init_generation(tmp_path)
    _write_annotations(tmp_path, "job-1", [_ann_row("a1", "d1", "s1", "Apple")])
    # Only kb/mentions exists; kb/entities is absent -> must fall back cleanly.
    snapshots.write_kb_job_mentions(
        tmp_path, 1, [{"annotation_id": "a1", "document_id": "d1", "sentence_id": "s1", "kb_entity_id": 101}]
    )

    repo = AnalyticsRepository(tmp_path)
    resp = await repo.entity_counts(EntityCountQuery(use_kb=True), ONTOLOGY_ROWS)
    assert resp.total == 1
    assert resp.items[0].entity == "Apple"
    assert resp.items[0].kb_id is None


@pytest.mark.usefixtures("fake_redis")
@pytest.mark.anyio
async def test_t1_on_annotation_job_complete_skips_kb_snapshot_on_resolve_failure_and_reannotation(
    monkeypatch: pytest.MonkeyPatch,
):
    publish_kb_mock = AsyncMock()
    job_reann = Job.model_validate(
        {
            "id": 60,
            "name": "Reann",
            "status": JobStatus.Running,
            "type_": JobType.Reannotation,
            "user_id": "u1",
            "total": 1,
            "completed": 1,
            "failed": 0,
            "created_at": "2026-12-22T12:00:00+00:00",
        }
    )

    @asynccontextmanager
    async def _fake_session() -> AsyncIterator[Any]:
        yield MagicMock()

    job_repo = MagicMock()
    job_repo.get = AsyncMock(return_value=job_reann)
    job_repo.update = AsyncMock(return_value=job_reann.model_copy(update={"status": JobStatus.Completed}))

    monkeypatch.setattr(annotation_app, "create_indexes", AsyncMock())
    monkeypatch.setattr(annotation_app, "_publish_analytics_snapshot", AsyncMock())
    monkeypatch.setattr(annotation_app, "_finalize_topics", AsyncMock())
    monkeypatch.setattr(annotation_app, "_publish_topics_snapshot", AsyncMock())
    monkeypatch.setattr(annotation_app, "_publish_kb_snapshot", publish_kb_mock)
    monkeypatch.setattr(annotation_app, "_schedule_rebuild", MagicMock())
    monkeypatch.setattr(annotation_app, "resolve_job_documents", AsyncMock(side_effect=RuntimeError("kb fail")))
    monkeypatch.setattr(annotation_app, "async_db_session", _fake_session)
    monkeypatch.setattr(annotation_app, "JobRepository", lambda _s: job_repo)
    monkeypatch.setattr(annotation_app, "publish_event", AsyncMock())

    await annotation_app.on_annotation_job_complete(JobCompleteEvent(job_id=60))
    publish_kb_mock.assert_not_awaited()


@pytest.mark.anyio
async def test_mf1_resolve_job_documents_populates_resolved_ids_out_param(monkeypatch: pytest.MonkeyPatch):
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

    monkeypatch.setattr(kb_rebuild, "read_job_document_ids", AsyncMock(return_value=["d1", "d2"]))
    monkeypatch.setattr(kb_rebuild, "clear_job_document_ids", AsyncMock())
    monkeypatch.setattr(kb_rebuild, "get_ontology", MagicMock())
    monkeypatch.setattr(kb_rebuild, "resolve_documents_batch", AsyncMock(return_value=2))

    resolved_ids: list[str] = []
    count = await kb_rebuild.resolve_job_documents(
        77,
        session_factory=_fake_session,
        redis_client_factory=_fake_redis,
        resolved_ids=resolved_ids,
    )
    assert count == 2
    assert resolved_ids == ["d1", "d2"]
