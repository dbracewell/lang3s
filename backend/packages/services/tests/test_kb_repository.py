"""Story 160: KB database schema, Alembic migration 0009, KBRepository, and TextAnnotation kb_id hydration."""

from __future__ import annotations

import importlib
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy.dialects import postgresql

from lang3s.nlp.pipeline.kb import KBCandidate, KBMentionLink, KBResolutionResult
from lang3s.nlp.schema import AnnotationTypes, Document, TextAnnotation
from lang3s.services.common.adapters import annotations_to_db
from lang3s.services.common.base_model import Base
from lang3s.services.common.text_models import DocumentModel, TextAnnotationModel, TextModel
from lang3s.services.domain.text.repository import TextRepository

SERVICES_DIR = Path(__file__).resolve().parents[1]
ALEMBIC_INI = SERVICES_DIR / "alembic.ini"
REVISION_ID = "0009_add_kb_tables"


def _kb_models() -> Any:
    return importlib.import_module("lang3s.services.domain.kb.models")


def _kb_repo_module() -> Any:
    return importlib.import_module("lang3s.services.domain.kb.repository")


def _script() -> ScriptDirectory:
    return ScriptDirectory.from_config(Config(str(ALEMBIC_INI)))


def _sql(stmt: Any) -> str:
    try:
        compiled = stmt.compile(dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True})
    except Exception:
        compiled = stmt.compile(dialect=postgresql.dialect())
    return " ".join(str(compiled).split())


# --------------------------------------------------------------------------------------------------------------------
# Criterion 1: Alembic migration 0009 and KB SQLAlchemy models
# --------------------------------------------------------------------------------------------------------------------


def test_migration_0009_is_single_head_revising_0008():
    script = _script()
    rev = script.get_revision(REVISION_ID)
    assert rev is not None, f"missing revision {REVISION_ID}"
    assert rev.down_revision == "0008_backfill_ontology_include_in_kb"
    assert len(script.get_heads()) == 1


def test_kb_models_schema_indexes_and_foreign_keys():
    models = _kb_models()
    entities_table = models.KBEntityModel.__table__
    aliases_table = models.KBEntityAliasModel.__table__
    mentions_table = models.KBEntityMentionModel.__table__

    assert entities_table.name == "kb_entities"
    assert aliases_table.name == "kb_entity_aliases"
    assert mentions_table.name == "kb_entity_mentions"

    # Required columns on kb_entities
    assert {
        "id",
        "canonical_name",
        "normalized_name",
        "ontology_id",
        "ontology_path",
        "type_counts",
        "aliases",
        "embedding",
        "cluster_count",
        "mention_count",
        "document_count",
        "created_at",
        "updated_at",
    } <= set(entities_table.columns.keys())

    # PGroonga FTS index on canonical_name and HNSW cosine index on embedding
    entity_indexes = {idx.name: idx for idx in entities_table.indexes}
    assert any(
        idx.dialect_options["postgresql"].get("using") == "pgroonga"
        and [c.name for c in idx.columns] == ["canonical_name"]
        for idx in entity_indexes.values()
    ), entity_indexes
    assert any(
        idx.dialect_options["postgresql"].get("using") == "hnsw"
        and [c.name for c in idx.columns] == ["embedding"]
        and idx.dialect_options["postgresql"].get("ops", {}).get("embedding") == "halfvec_cosine_ops"
        for idx in entity_indexes.values()
    ), entity_indexes
    assert entities_table.c.normalized_name.index is True

    # ontology_id FK -> ontology.id ON DELETE SET NULL
    ont_fks = list(entities_table.c.ontology_id.foreign_keys)
    assert len(ont_fks) == 1
    assert ont_fks[0].target_fullname == "ontology.id"
    assert ont_fks[0].ondelete == "SET NULL"

    # kb_entity_aliases columns, FK, index, and unique constraint
    assert {"id", "kb_entity_id", "normalized_alias", "blocking_key"} <= set(aliases_table.columns.keys())
    assert aliases_table.c.blocking_key.index is True
    alias_fks = list(aliases_table.c.kb_entity_id.foreign_keys)
    assert len(alias_fks) == 1 and alias_fks[0].target_fullname == "kb_entities.id"
    assert alias_fks[0].ondelete == "CASCADE"
    unique_col_sets = [
        {c.name for c in uc.columns}
        for uc in aliases_table.constraints
        if uc.__class__.__name__ == "UniqueConstraint"
    ]
    assert {"kb_entity_id", "blocking_key"} in unique_col_sets

    # kb_entity_mentions columns, PK, FKs, and indexes
    assert {"annotation_id", "document_id", "kb_entity_id", "confidence"} <= set(mentions_table.columns.keys())
    assert [c.name for c in mentions_table.primary_key.columns] == ["annotation_id"]
    assert mentions_table.c.document_id.index is True
    assert mentions_table.c.kb_entity_id.index is True
    fk_targets = {
        (fk.parent.name, fk.target_fullname, fk.ondelete)
        for fk in mentions_table.foreign_keys
    }
    assert ("annotation_id", "text_annotations.id", "CASCADE") in fk_targets
    assert ("document_id", "documents.id", "CASCADE") in fk_targets
    assert ("kb_entity_id", "kb_entities.id", "CASCADE") in fk_targets


def test_migration_0009_upgrade_and_downgrade_offline(monkeypatch: pytest.MonkeyPatch):
    import alembic.context as alembic_context
    import alembic.op as alembic_op

    rev = _script().get_revision(REVISION_ID)
    assert rev is not None

    created_tables: list[str] = []
    dropped_tables: list[str] = []

    monkeypatch.setattr(alembic_context, "is_offline_mode", lambda: True)
    monkeypatch.setattr(alembic_op, "get_bind", lambda: MagicMock(dialect=postgresql.dialect()))
    monkeypatch.setattr(alembic_op, "drop_table", lambda name: dropped_tables.append(name))

    for table_name in ("kb_entities", "kb_entity_aliases", "kb_entity_mentions"):
        _kb_models()
        table = Base.metadata.tables[table_name]
        monkeypatch.setattr(
            table,
            "create",
            lambda bind=None, checkfirst=True, _n=table_name: created_tables.append(_n),
        )

    rev.module.upgrade()
    assert created_tables == ["kb_entities", "kb_entity_aliases", "kb_entity_mentions"]

    rev.module.downgrade()
    assert dropped_tables == ["kb_entity_mentions", "kb_entity_aliases", "kb_entities"]


# --------------------------------------------------------------------------------------------------------------------
# Criterion 2: TextAnnotation.kb_id field and TextRepository.get_document() hydration
# --------------------------------------------------------------------------------------------------------------------


def test_text_annotation_has_optional_kb_id_and_annotations_to_db_excludes_it():
    doc = Document.create_text_document(
        document_id="doc-kb",
        document_title="KB Test",
        text_content="Alice",
    )
    sent = doc.text.add_annotation(
        id="sent-1",
        content="Alice",
        start=0,
        end=1,
        sentence_index=0,
        type_=AnnotationTypes.SENTENCE,
        value="SENTENCE",
        source="test",
    )
    ann = doc.text.add_annotation(
        id="ent-1",
        content="Alice",
        start=0,
        end=1,
        sentence_index=0,
        type_=AnnotationTypes.ENTITY,
        value="ALL.Entity.Physical.Animate.Person",
        source="test",
    )
    assert isinstance(ann, TextAnnotation)
    assert sent.kb_id is None
    assert ann.kb_id is None

    ann.kb_id = 42
    assert ann.kb_id == 42

    # Persisting a hydrated Document must not pass kb_id into TextAnnotationModel.
    db_rows = annotations_to_db(doc.text)
    assert len(db_rows) == 2


@pytest.mark.anyio
async def test_text_repository_get_document_hydrates_kb_id_via_one_indexed_query():
    _kb_models()  # ensure kb_entity_mentions model exists

    doc_model = DocumentModel(
        id="doc-42",
        title="Hydration Doc",
        metadata_json={},
        text=TextModel(
            id="txt-42",
            document_id="doc-42",
            content="Alice met Bob.",
            embedding=[0.0, 0.0, 0.0, 0.0],
            metadata_json={},
            annotations=[
                TextAnnotationModel(
                    id="ann-alice",
                    content="Alice",
                    cleaned="alice",
                    normalized="ALICE",
                    start=0,
                    end=1,
                    type_="entity",
                    value="ALL.Entity.Physical.Animate.Person",
                    source="test",
                    mapping="entity:person",
                    sentence_index=0,
                    sentence_id="ann-sent",
                    is_stopword=False,
                    embedding=[0.0, 0.0, 0.0, 0.0],
                    metadata_json={},
                    document_id="doc-42",
                    owner_id="txt-42",
                ),
                TextAnnotationModel(
                    id="ann-bob",
                    content="Bob",
                    cleaned="bob",
                    normalized="BOB",
                    start=2,
                    end=3,
                    type_="entity",
                    value="ALL.Entity.Physical.Animate.Person",
                    source="test",
                    mapping="entity:person",
                    sentence_index=0,
                    sentence_id="ann-sent",
                    is_stopword=False,
                    embedding=[0.0, 0.0, 0.0, 0.0],
                    metadata_json={},
                    document_id="doc-42",
                    owner_id="txt-42",
                ),
            ],
        ),
    )

    session = AsyncMock()
    session.scalars.return_value = SimpleNamespace(first=lambda: doc_model)

    executed_sqls: list[str] = []

    async def _execute(stmt: Any, *_a: Any, **_kw: Any) -> Any:
        executed_sqls.append(_sql(stmt))
        return SimpleNamespace(all=lambda: [("ann-alice", 77)])

    session.execute.side_effect = _execute

    doc = await TextRepository(session).get_document("doc-42")
    assert len(executed_sqls) == 1
    assert "kb_entity_mentions" in executed_sqls[0]
    assert "kb_entity_mentions.document_id = 'doc-42'" in executed_sqls[0]

    by_id = {a.id: a for a in doc.text.annotations}
    assert by_id["ann-alice"].kb_id == 77
    assert by_id["ann-bob"].kb_id is None


# --------------------------------------------------------------------------------------------------------------------
# Criterion 3: KBRepository.lookup_candidates (blocking + HNSW cosine with NaN exclusion)
# --------------------------------------------------------------------------------------------------------------------


@pytest.mark.anyio
async def test_kb_repository_lookup_candidates_queries_blocking_and_hnsw_excluding_nan():
    models = _kb_models()
    repo_mod = _kb_repo_module()

    row_block = models.KBEntityModel(
        id=1,
        canonical_name="United Nations",
        normalized_name="united nations",
        ontology_id=10,
        ontology_path="ALL.Entity.Abstract.Social_And_Collective.Organization",
        type_counts={"ALL.Entity.Abstract.Social_And_Collective.Organization": 2},
        aliases=["United Nations", "UN"],
        embedding=[1.0, 0.0, 0.0, 0.0],
        cluster_count=2,
        mention_count=4,
        document_count=2,
    )
    row_vec = models.KBEntityModel(
        id=2,
        canonical_name="UNICEF",
        normalized_name="unicef",
        ontology_id=10,
        ontology_path="ALL.Entity.Abstract.Social_And_Collective.Organization",
        type_counts={"ALL.Entity.Abstract.Social_And_Collective.Organization": 1},
        aliases=["UNICEF"],
        embedding=[0.9, 0.1, 0.0, 0.0],
        cluster_count=1,
        mention_count=1,
        document_count=1,
    )

    session = AsyncMock()
    queries: list[str] = []

    async def _scalars(stmt: Any, *_a: Any, **_kw: Any) -> Any:
        sql = _sql(stmt)
        queries.append(sql)
        if "kb_entity_aliases" in sql:
            return SimpleNamespace(all=lambda: [row_block])
        # Return row_block again to verify deduplication alongside row_vec
        return SimpleNamespace(all=lambda: [row_block, row_vec])

    session.scalars.side_effect = _scalars

    repo = repo_mod.KBRepository(session)
    candidates = await repo.lookup_candidates(
        blocking_keys=["un", "united nations"],
        embedding=[1.0, 0.0, 0.0, 0.0],
        top_k=10,
        min_similarity=0.5,
    )

    assert len(queries) == 2
    assert "kb_entity_aliases" in queries[0]
    assert "blocking_key IN" in queries[0]
    assert "<=>" in queries[1]
    assert "CAST('NaN' AS FLOAT)" in queries[1] or "NaN" in queries[1]
    assert "LIMIT 10" in queries[1]

    assert [c.id for c in candidates] == [1, 2]
    assert candidates[0].canonical_name == "United Nations"
    assert candidates[0].embedding == pytest.approx([1.0, 0.0, 0.0, 0.0])


@pytest.mark.anyio
async def test_kb_repository_lookup_candidates_skips_vector_query_for_zero_embedding():
    repo_mod = _kb_repo_module()
    session = AsyncMock()
    queries: list[str] = []

    async def _scalars(stmt: Any, *_a: Any, **_kw: Any) -> Any:
        queries.append(_sql(stmt))
        return SimpleNamespace(all=lambda: [])

    session.scalars.side_effect = _scalars

    repo = repo_mod.KBRepository(session)
    candidates = await repo.lookup_candidates(blocking_keys=["alice"], embedding=[0.0, 0.0, 0.0, 0.0])
    assert candidates == []
    assert len(queries) == 1
    assert "kb_entity_aliases" in queries[0]


# --------------------------------------------------------------------------------------------------------------------
# Criterion 4: KBRepository.apply_resolution (incremental upsert of entities, aliases, mentions)
# --------------------------------------------------------------------------------------------------------------------


@pytest.mark.anyio
async def test_kb_repository_apply_resolution_upserts_created_updated_aliases_and_mentions():
    repo_mod = _kb_repo_module()

    created_entity = KBCandidate(
        id="new:0",
        canonical_name="Barack Obama",
        ontology_path="ALL.Entity.Physical.Animate.Person",
        aliases=["Barack Obama", "Obama"],
        type_counts={"ALL.Entity.Physical.Animate.Person": 1},
        embedding=[1.0, 0.0, 0.0, 0.0],
        cluster_count=1,
        mention_count=2,
        blocking_keys=["barack obama", "obama", "bo"],
    )
    updated_entity = KBCandidate(
        id=5,
        canonical_name="United Nations",
        ontology_path="ALL.Entity.Abstract.Social_And_Collective.Organization",
        aliases=["United Nations", "UN"],
        type_counts={"ALL.Entity.Abstract.Social_And_Collective.Organization": 3},
        embedding=[0.0, 1.0, 0.0, 0.0],
        cluster_count=3,
        mention_count=6,
        blocking_keys=["united nations", "nations", "un"],
    )
    resolution = KBResolutionResult(
        created=[created_entity],
        updated=[updated_entity],
        links=[
            KBMentionLink(annotation_id="a1", document_id="d1", kb_entity_id="new:0", confidence=1.0),
            KBMentionLink(annotation_id="a2", document_id="d1", kb_entity_id="new:0", confidence=1.0),
            KBMentionLink(annotation_id="a3", document_id="d1", kb_entity_id=5, confidence=0.91),
        ],
    )

    session = AsyncMock()
    executed: list[str] = []

    async def _execute(stmt: Any, *_a: Any, **_kw: Any) -> Any:
        sql = _sql(stmt)
        executed.append(sql)
        if sql.startswith("INSERT INTO kb_entities"):
            return SimpleNamespace(scalar_one=lambda: 101)
        return SimpleNamespace(rowcount=1, all=lambda: [])

    session.execute.side_effect = _execute

    repo = repo_mod.KBRepository(session)
    id_map = await repo.apply_resolution(
        resolution,
        ontology_ids_by_path={
            "ALL.Entity.Physical.Animate.Person": 11,
            "ALL.Entity.Abstract.Social_And_Collective.Organization": 12,
        },
    )

    assert id_map["new:0"] == 101
    assert id_map[5] == 5
    session.commit.assert_awaited_once()
    session.rollback.assert_not_awaited()

    assert any(s.startswith("INSERT INTO kb_entities") for s in executed), executed
    assert any(s.startswith("UPDATE kb_entities") for s in executed), executed
    assert any("INSERT INTO kb_entity_aliases" in s and "ON CONFLICT" in s for s in executed), executed
    assert any("INSERT INTO kb_entity_mentions" in s for s in executed), executed


# --------------------------------------------------------------------------------------------------------------------
# Criterion 5: KBRepository.remove_documents (partial reannotation incremental cleanup & pruning)
# --------------------------------------------------------------------------------------------------------------------


@pytest.mark.anyio
async def test_kb_repository_remove_documents_decrements_counts_and_prunes_zero_mention_entities():
    repo_mod = _kb_repo_module()

    session = AsyncMock()
    executed: list[str] = []

    async def _execute(stmt: Any, *_a: Any, **_kw: Any) -> Any:
        sql = _sql(stmt)
        executed.append(sql)
        if sql.startswith("SELECT kb_entity_mentions.kb_entity_id"):
            # Entity 10 loses 2 mentions across 1 doc; Entity 20 loses 1 mention across 1 doc.
            return SimpleNamespace(all=lambda: [(10, 2, 1), (20, 1, 1)])
        if sql.startswith("DELETE FROM kb_entity_mentions"):
            return SimpleNamespace(rowcount=3)
        if sql.startswith("UPDATE kb_entities"):
            # Simulate returning remaining mention_count: entity 10 keeps 3, entity 20 drops to 0.
            return SimpleNamespace(all=lambda: [(10, 3), (20, 0)])
        return SimpleNamespace(rowcount=1, all=lambda: [])

    session.execute.side_effect = _execute

    repo = repo_mod.KBRepository(session)
    removed = await repo.remove_documents(["doc-1"])

    assert removed == 3
    session.commit.assert_awaited_once()
    session.rollback.assert_not_awaited()

    assert any(s.startswith("DELETE FROM kb_entity_mentions") for s in executed), executed
    assert any(s.startswith("UPDATE kb_entities") for s in executed), executed
    assert any(s.startswith("DELETE FROM kb_entities") and "kb_entities.id IN (20)" in s for s in executed), executed
    # Entity 10 still has mentions > 0 so it must NOT be pruned.
    assert not any(
        s.startswith("DELETE FROM kb_entities") and "10" in s for s in executed
    ), executed


# --------------------------------------------------------------------------------------------------------------------
# Story 165: Chunked bulk upserts and batched blocking-key candidate lookup
# --------------------------------------------------------------------------------------------------------------------


@pytest.mark.anyio
async def test_kb_repository_apply_resolution_chunks_large_mention_and_alias_upserts():
    repo_mod = _kb_repo_module()

    session = AsyncMock()
    mention_stmts: list[Any] = []
    alias_stmts: list[Any] = []

    async def _execute(stmt: Any, *_a: Any, **_kw: Any) -> Any:
        sql = _sql(stmt)
        if sql.startswith("INSERT INTO kb_entities"):
            return SimpleNamespace(scalar_one=lambda: 101)
        if sql.startswith("INSERT INTO kb_entity_mentions"):
            mention_stmts.append(stmt)
        elif sql.startswith("INSERT INTO kb_entity_aliases"):
            alias_stmts.append(stmt)
        return SimpleNamespace(rowcount=1)

    session.execute.side_effect = _execute

    total_mentions = 11_000
    total_aliases = 11_000
    created_entity = KBCandidate(
        id="new:0",
        canonical_name="Mega Corp",
        ontology_path="ALL.Entity.Abstract.Social_And_Collective.Organization",
        aliases=["Mega Corp"],
        type_counts={"ALL.Entity.Abstract.Social_And_Collective.Organization": total_mentions},
        embedding=[1.0, 0.0, 0.0, 0.0],
        cluster_count=1,
        mention_count=total_mentions,
        blocking_keys=[f"key_{i}" for i in range(total_aliases)],
    )
    links = [
        KBMentionLink(
            annotation_id=f"ann-{i}",
            document_id=f"doc-{i % 10}",
            kb_entity_id="new:0",
            confidence=0.95,
        )
        for i in range(total_mentions)
    ]
    resolution = KBResolutionResult(created=[created_entity], updated=[], links=links)

    repo = repo_mod.KBRepository(session)
    await repo.apply_resolution(
        resolution,
        ontology_ids_by_path={"ALL.Entity.Abstract.Social_And_Collective.Organization": 12},
    )

    assert len(mention_stmts) >= 2
    assert len(alias_stmts) >= 2

    mention_param_total = 0
    for stmt in mention_stmts:
        params = stmt.compile(dialect=postgresql.dialect()).params
        assert len(params) < 32_767
        mention_param_total += len(params)
    assert mention_param_total == total_mentions * 4

    alias_param_total = 0
    for stmt in alias_stmts:
        params = stmt.compile(dialect=postgresql.dialect()).params
        assert len(params) < 32_767
        alias_param_total += len(params)
    assert alias_param_total == total_aliases * 3


@pytest.mark.anyio
async def test_kb_repository_lookup_candidates_by_blocking_keys_batches_keys():
    repo_mod = _kb_repo_module()
    models = _kb_models()

    ent_alice = models.KBEntityModel(
        id=1,
        canonical_name="Alice Smith",
        normalized_name="alice smith",
        ontology_path="ALL.Entity.Physical.Animate.Person",
        aliases=["Alice Smith"],
        type_counts={"ALL.Entity.Physical.Animate.Person": 2},
        embedding=[1.0, 0.0, 0.0, 0.0],
        cluster_count=1,
        mention_count=2,
        document_count=1,
    )
    ent_bob = models.KBEntityModel(
        id=2,
        canonical_name="Bob Jones",
        normalized_name="bob jones",
        ontology_path="ALL.Entity.Physical.Animate.Person",
        aliases=["Bob Jones"],
        type_counts={"ALL.Entity.Physical.Animate.Person": 1},
        embedding=[0.0, 1.0, 0.0, 0.0],
        cluster_count=1,
        mention_count=1,
        document_count=1,
    )

    session = AsyncMock()
    executed: list[str] = []

    async def _execute(stmt: Any, *_a: Any, **_kw: Any) -> Any:
        executed.append(_sql(stmt))
        return SimpleNamespace(
            all=lambda: [
                ("alice", ent_alice),
                ("alice smith", ent_alice),
                ("bob", ent_bob),
            ]
        )

    session.execute.side_effect = _execute

    repo = repo_mod.KBRepository(session)
    by_key = await repo.lookup_candidates_by_blocking_keys(["alice", "alice smith", "bob", "alice"])

    assert len(executed) == 1
    assert "kb_entity_aliases.blocking_key IN" in executed[0]
    assert [c.id for c in by_key["alice"]] == [1]
    assert [c.id for c in by_key["alice smith"]] == [1]
    assert [c.id for c in by_key["bob"]] == [2]


# --------------------------------------------------------------------------------------------------------------------
# Story 166: Alembic migration 0011 and KBEntityModel genders persistence
# --------------------------------------------------------------------------------------------------------------------


def test_migration_0011_is_single_head_revising_0010():
    script = _script()
    rev = script.get_revision("0011_add_kb_entity_genders")
    assert rev is not None, "missing revision 0011_add_kb_entity_genders"
    assert rev.down_revision == "0010_add_kb_rebuild_job_type"
    assert len(script.get_heads()) == 1


@pytest.mark.anyio
async def test_kb_repository_persists_genders_on_create_and_update():
    repo_mod = _kb_repo_module()
    models = _kb_models()
    assert "genders" in models.KBEntityModel.__table__.columns

    session = AsyncMock()
    executed: list[str] = []

    async def _execute(stmt: Any, *_a: Any, **_kw: Any) -> Any:
        sql = _sql(stmt)
        executed.append(sql)
        if sql.startswith("INSERT INTO kb_entities"):
            return SimpleNamespace(scalar_one=lambda: 201)
        return SimpleNamespace(rowcount=1)

    session.execute.side_effect = _execute

    created = KBCandidate(
        id="new:0",
        canonical_name="Alice Smith",
        ontology_path="ALL.Entity.Physical.Animate.Person",
        aliases=["Alice Smith"],
        type_counts={"ALL.Entity.Physical.Animate.Person": 1},
        embedding=[1.0, 0.0, 0.0, 0.0],
        genders=["Fem"],
    )
    updated = KBCandidate(
        id=7,
        canonical_name="Bob Jones",
        ontology_path="ALL.Entity.Physical.Animate.Person",
        aliases=["Bob Jones"],
        type_counts={"ALL.Entity.Physical.Animate.Person": 2},
        embedding=[0.0, 1.0, 0.0, 0.0],
        genders=["Masc"],
    )
    res = KBResolutionResult(created=[created], updated=[updated], links=[])
    repo = repo_mod.KBRepository(session)
    await repo.apply_resolution(res, ontology_ids_by_path={"ALL.Entity.Physical.Animate.Person": 11})

    assert any(s.startswith("INSERT INTO kb_entities") and "genders" in s for s in executed), executed
    assert any(s.startswith("UPDATE kb_entities") and "genders" in s for s in executed), executed


# --------------------------------------------------------------------------------------------------------------------
# Story 167: Alembic migration 0012 and KBEntityModel alias_counts persistence
# --------------------------------------------------------------------------------------------------------------------


def test_migration_0012_is_single_head_revising_0011():
    script = _script()
    rev = script.get_revision("0012_add_kb_entity_alias_counts")
    assert rev is not None, "missing revision 0012_add_kb_entity_alias_counts"
    assert rev.down_revision == "0011_add_kb_entity_genders"
    assert len(script.get_heads()) == 1


@pytest.mark.anyio
async def test_kb_repository_persists_alias_counts_on_create_and_update():
    repo_mod = _kb_repo_module()
    models = _kb_models()
    assert "alias_counts" in models.KBEntityModel.__table__.columns

    session = AsyncMock()
    executed: list[str] = []

    async def _execute(stmt: Any, *_a: Any, **_kw: Any) -> Any:
        sql = _sql(stmt)
        executed.append(sql)
        if sql.startswith("INSERT INTO kb_entities"):
            return SimpleNamespace(scalar_one=lambda: 301)
        return SimpleNamespace(rowcount=1)

    session.execute.side_effect = _execute

    created = KBCandidate(
        id="new:0",
        canonical_name="Gordon Brown",
        ontology_path="ALL.Entity.Physical.Animate.Person",
        aliases=["Gordon Brown", "Brown"],
        alias_counts={"Gordon Brown": 3, "Brown": 2},
        type_counts={"ALL.Entity.Physical.Animate.Person": 1},
        embedding=[1.0, 0.0, 0.0, 0.0],
    )
    updated = KBCandidate(
        id=9,
        canonical_name="BBC",
        ontology_path="ALL.Entity.Abstract.Social_And_Collective.Organization",
        aliases=["BBC", "BBC News"],
        alias_counts={"BBC": 50, "BBC News": 10},
        type_counts={"ALL.Entity.Abstract.Social_And_Collective.Organization": 2},
        embedding=[0.0, 1.0, 0.0, 0.0],
    )
    res = KBResolutionResult(created=[created], updated=[updated], links=[])
    repo = repo_mod.KBRepository(session)
    await repo.apply_resolution(
        res,
        ontology_ids_by_path={
            "ALL.Entity.Physical.Animate.Person": 11,
            "ALL.Entity.Abstract.Social_And_Collective.Organization": 12,
        },
    )

    assert any(s.startswith("INSERT INTO kb_entities") and "alias_counts" in s for s in executed), executed
    assert any(s.startswith("UPDATE kb_entities") and "alias_counts" in s for s in executed), executed
