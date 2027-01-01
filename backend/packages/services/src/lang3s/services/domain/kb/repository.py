"""Repository for Knowledge Base candidate lookup, incremental upsert, and partial document removal."""

from __future__ import annotations

import math
import typing
from collections import defaultdict
from collections.abc import Mapping, Sequence
from typing import Any

import numpy as np
from pgvector import HalfVector
from sqlalchemy import Float, String, and_, cast, delete, exists, func, insert, literal, or_, select, union_all, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.engine import CursorResult
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased
from sqlalchemy_utils import Ltree

from lang3s.core import config
from lang3s.nlp.pipeline.kb import (
    KBCandidate,
    KBResolutionResult,
    generate_blocking_keys_for_aliases,
    normalize_surface_form,
)
from lang3s.services.common.exceptions import NotFoundException
from lang3s.services.common.schemas import PaginatedQuery
from lang3s.services.common.text_models import DocumentModel, TextAnnotationModel
from lang3s.services.domain.ontology.models import OntologyModel

from .models import KBEntityAliasModel, KBEntityMentionModel, KBEntityModel
from .schemas import (
    KBCoOccurringEntity,
    KBEntityEventItem,
    KBEntityEventListResponse,
    KBEntityListQuery,
    KBEntityListResponse,
    KBEntityProfile,
    KBEntitySummary,
    KBEventRole,
    KBLinkedDocument,
    KBSampleSentence,
)


def _to_float_list(vec: Any) -> list[float]:
    if vec is None:
        return []
    if isinstance(vec, HalfVector):
        return [float(x) for x in vec.to_list()]
    return [float(x) for x in vec]


def _to_embedding_array(vec: Sequence[float]) -> np.ndarray:
    if vec:
        return np.asarray(vec, dtype=np.float32)
    return np.zeros(config.semantic_embedding_dimension, dtype=np.float32)


def _is_non_zero_embedding(vec: Sequence[float] | None) -> bool:
    if not vec:
        return False
    return math.sqrt(sum(float(v) * float(v) for v in vec)) > 0.0


def _escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def ontology_name_or_fallback(ontology_name: str | None, ontology_path: str) -> str:
    """Return the name of an entity's type, or the last part of its path if the ontology no longer has the type."""
    if ontology_name:
        return str(ontology_name)
    return ontology_path.rsplit(".", 1)[-1]


def _pagination_meta(total: int, query: PaginatedQuery) -> tuple[int, int | None, int | None]:
    total_pages = math.ceil(total / query.limit) if total > 0 else 0
    next_cursor = query.cursor + 1 if query.cursor < total_pages else None
    previous_cursor = min(query.cursor - 1, total_pages) if query.cursor > 1 and total_pages > 0 else None
    return total_pages, next_cursor, previous_cursor


def _model_to_candidate(model: KBEntityModel) -> KBCandidate:
    aliases = [str(a) for a in (model.aliases or [])]
    return KBCandidate(
        id=model.id,
        canonical_name=model.canonical_name,
        ontology_path=model.ontology_path,
        aliases=aliases,
        alias_counts={str(k): int(v) for k, v in (getattr(model, "alias_counts", None) or {}).items()},
        type_counts=dict(model.type_counts or {}),
        embedding=_to_float_list(model.embedding),
        cluster_count=model.cluster_count,
        mention_count=model.mention_count,
        blocking_keys=generate_blocking_keys_for_aliases([model.canonical_name, *aliases]),
        genders=[str(g) for g in (getattr(model, "genders", None) or [])],
    )


BULK_UPSERT_CHUNK_SIZE = 5_000
"""Max rows per bulk INSERT/IN statement (5,000 * 4 columns = 20,000 params, safely under Postgres's 32,767 limit)."""


class KBRepository:
    """Async repository for Knowledge Base entities, blocking aliases, and mention links."""

    def __init__(self, session: AsyncSession) -> None:
        self.session: AsyncSession = session

    async def lookup_candidates_by_blocking_keys(
        self,
        blocking_keys: Sequence[str],
    ) -> dict[str, list[KBCandidate]]:
        """Batch-lookup candidate KB entities for a set of blocking keys in chunked indexed queries."""
        cleaned_keys = list(dict.fromkeys(k for k in blocking_keys if k))
        if not cleaned_keys:
            return {}

        candidates_by_id: dict[int, KBCandidate] = {}
        by_key: dict[str, list[KBCandidate]] = defaultdict(list)
        seen_per_key: dict[str, set[int]] = defaultdict(set)

        for start in range(0, len(cleaned_keys), BULK_UPSERT_CHUNK_SIZE):
            key_chunk = cleaned_keys[start : start + BULK_UPSERT_CHUNK_SIZE]
            stmt = (
                select(KBEntityAliasModel.blocking_key, KBEntityModel)
                .join(KBEntityModel, KBEntityAliasModel.kb_entity_id == KBEntityModel.id)
                .where(KBEntityAliasModel.blocking_key.in_(key_chunk))
            )
            rows = (await self.session.execute(stmt)).all()
            for bkey, model in rows:
                bkey_str = str(bkey)
                eid = int(model.id)
                if eid not in candidates_by_id:
                    candidates_by_id[eid] = _model_to_candidate(model)
                if eid not in seen_per_key[bkey_str]:
                    seen_per_key[bkey_str].add(eid)
                    by_key[bkey_str].append(candidates_by_id[eid])

        return dict(by_key)

    async def lookup_vector_candidates(
        self,
        embedding: Sequence[float] | None,
        *,
        top_k: int = 20,
        min_similarity: float = 0.5,
    ) -> list[KBCandidate]:
        """Look up top-K candidate KB entities by HNSW cosine similarity, excluding NaN and zero vectors."""
        if embedding is None or not _is_non_zero_embedding(embedding) or top_k <= 0:
            return []

        emb_list = [float(v) for v in embedding]
        distance = KBEntityModel.embedding.cosine_distance(emb_list)
        similarity = 1 - distance
        # A zero-vector stored embedding produces NaN from `<=>`; PostgreSQL sorts NaN above floats.
        nan = cast(literal("NaN", String), Float)
        vec_stmt = (
            select(KBEntityModel)
            .where(similarity >= min_similarity, similarity != nan)
            .order_by(distance)
            .limit(top_k)
        )
        vec_rows = (await self.session.scalars(vec_stmt)).all()
        return [_model_to_candidate(row) for row in vec_rows]

    async def lookup_candidates(
        self,
        blocking_keys: Sequence[str],
        embedding: Sequence[float] | None = None,
        *,
        top_k: int = 20,
        min_similarity: float = 0.5,
    ) -> list[KBCandidate]:
        """Look up candidate KB entities via indexed blocking keys and top-K HNSW cosine similarity.

        Excludes NaN and zero vectors from the cosine similarity query (matching ``TopicRepository``),
        and never loads the full ``kb_entities`` table into memory.
        """
        by_id: dict[int, KBCandidate] = {}
        order: list[int] = []

        cleaned_keys = list(dict.fromkeys(k for k in blocking_keys if k))
        if cleaned_keys:
            block_stmt = (
                select(KBEntityModel)
                .join(KBEntityAliasModel, KBEntityAliasModel.kb_entity_id == KBEntityModel.id)
                .where(KBEntityAliasModel.blocking_key.in_(cleaned_keys))
                .distinct()
            )
            block_rows = (await self.session.scalars(block_stmt)).all()
            for row in block_rows:
                if row.id not in by_id:
                    by_id[row.id] = _model_to_candidate(row)
                    order.append(row.id)

        for candidate in await self.lookup_vector_candidates(
            embedding,
            top_k=top_k,
            min_similarity=min_similarity,
        ):
            cid = int(candidate.id)
            if cid not in by_id:
                by_id[cid] = candidate
                order.append(cid)

        return [by_id[eid] for eid in order]

    async def _resolve_ontology_ids(self, paths: set[str]) -> dict[str, int]:
        if not paths:
            return {}
        stmt = select(OntologyModel.path, OntologyModel.id).where(
            OntologyModel.path.in_([Ltree(p) for p in sorted(paths)])
        )
        rows = (await self.session.execute(stmt)).all()
        return {str(path): int(ont_id) for path, ont_id in rows}

    async def apply_resolution(
        self,
        result: KBResolutionResult,
        *,
        ontology_ids_by_path: Mapping[str, int] | None = None,
    ) -> dict[int | str, int]:
        """Incrementally persist created/updated KB entities, blocking aliases, and mention links in one transaction.

        Returns a mapping from input entity IDs (including temporary ``new:*`` IDs) to persisted Postgres IDs.
        """
        id_map: dict[int | str, int] = {}
        touched_paths = {e.ontology_path for e in (*result.created, *result.updated) if e.ontology_path}
        ont_map: dict[str, int] = (
            dict(ontology_ids_by_path)
            if ontology_ids_by_path is not None
            else await self._resolve_ontology_ids(touched_paths)
        )

        docs_by_entity: dict[int | str, set[str]] = defaultdict(set)
        for link in result.links:
            docs_by_entity[link.kb_entity_id].add(link.document_id)

        try:
            # 1. Insert newly created KB entities.
            for entity in result.created:
                normalized_name = normalize_surface_form(entity.canonical_name) or entity.canonical_name.lower()
                inserted = await self.session.execute(
                    insert(KBEntityModel)
                    .values(
                        canonical_name=entity.canonical_name,
                        normalized_name=normalized_name,
                        ontology_id=ont_map.get(entity.ontology_path),
                        ontology_path=entity.ontology_path,
                        type_counts=dict(entity.type_counts),
                        aliases=list(entity.aliases),
                        alias_counts=dict(entity.alias_counts),
                        genders=list(entity.genders),
                        embedding=_to_embedding_array(entity.embedding),
                        cluster_count=entity.cluster_count,
                        mention_count=entity.mention_count,
                        document_count=len(docs_by_entity.get(entity.id, set())),
                    )
                    .returning(KBEntityModel.id)
                )
                db_id = int(inserted.scalar_one())
                id_map[entity.id] = db_id

            # 2. Record existing entity IDs and bulk insert mention links.
            for entity in result.updated:
                id_map[entity.id] = int(entity.id)

            if result.links:
                mention_rows = [
                    {
                        "annotation_id": link.annotation_id,
                        "document_id": link.document_id,
                        "kb_entity_id": (
                            id_map[link.kb_entity_id] if link.kb_entity_id in id_map else int(link.kb_entity_id)
                        ),
                        "confidence": float(link.confidence),
                    }
                    for link in result.links
                ]
                for start in range(0, len(mention_rows), BULK_UPSERT_CHUNK_SIZE):
                    mention_chunk = mention_rows[start : start + BULK_UPSERT_CHUNK_SIZE]
                    mention_stmt = pg_insert(KBEntityMentionModel).values(mention_chunk)
                    mention_stmt = mention_stmt.on_conflict_do_update(
                        index_elements=["annotation_id"],
                        set_={
                            "kb_entity_id": mention_stmt.excluded.kb_entity_id,
                            "confidence": mention_stmt.excluded.confidence,
                        },
                    )
                    await self.session.execute(mention_stmt)

            # 3. Update existing KB entities in O(1) per touched entity.
            for entity in result.updated:
                db_id = int(entity.id)
                normalized_name = normalize_surface_form(entity.canonical_name) or entity.canonical_name.lower()
                doc_count_subq = (
                    select(func.count(KBEntityMentionModel.document_id.distinct()))
                    .where(KBEntityMentionModel.kb_entity_id == db_id)
                    .scalar_subquery()
                )
                await self.session.execute(
                    update(KBEntityModel)
                    .where(KBEntityModel.id == db_id)
                    .values(
                        canonical_name=entity.canonical_name,
                        normalized_name=normalized_name,
                        ontology_id=ont_map.get(entity.ontology_path),
                        ontology_path=entity.ontology_path,
                        type_counts=dict(entity.type_counts),
                        aliases=list(entity.aliases),
                        alias_counts=dict(entity.alias_counts),
                        genders=list(entity.genders),
                        embedding=_to_embedding_array(entity.embedding),
                        cluster_count=entity.cluster_count,
                        mention_count=entity.mention_count,
                        document_count=doc_count_subq,
                    )
                )

            # 4. Upsert blocking keys for all created and updated entities.
            alias_rows: list[dict[str, Any]] = []
            seen_alias_pairs: set[tuple[int, str]] = set()
            for entity in (*result.created, *result.updated):
                db_id = id_map[entity.id]
                norm_canonical = normalize_surface_form(entity.canonical_name) or entity.canonical_name.lower()
                keys = entity.blocking_keys or generate_blocking_keys_for_aliases(
                    [entity.canonical_name, *entity.aliases]
                )
                for key in keys:
                    pair = (db_id, key)
                    if key and pair not in seen_alias_pairs:
                        seen_alias_pairs.add(pair)
                        alias_rows.append(
                            {
                                "kb_entity_id": db_id,
                                "normalized_alias": norm_canonical,
                                "blocking_key": key,
                            }
                        )

            if alias_rows:
                for start in range(0, len(alias_rows), BULK_UPSERT_CHUNK_SIZE):
                    alias_chunk = alias_rows[start : start + BULK_UPSERT_CHUNK_SIZE]
                    alias_stmt = (
                        pg_insert(KBEntityAliasModel)
                        .values(alias_chunk)
                        .on_conflict_do_nothing(index_elements=["kb_entity_id", "blocking_key"])
                    )
                    await self.session.execute(alias_stmt)

            await self.session.commit()
        except Exception:
            await self.session.rollback()
            raise

        return id_map

    async def existing_mention_annotation_ids(self, document_ids: Sequence[str]) -> set[str]:
        """Return annotation IDs already linked in ``kb_entity_mentions`` for ``document_ids``."""
        doc_ids = list(dict.fromkeys(document_ids))
        if not doc_ids:
            return set()
        stmt = select(KBEntityMentionModel.annotation_id).where(KBEntityMentionModel.document_id.in_(doc_ids))
        return {str(ann_id) for ann_id in (await self.session.scalars(stmt)).all()}

    async def remove_documents(self, document_ids: Sequence[str], *, commit: bool = True) -> int:
        """Remove a set of document IDs from the KB, decrement affected entity counts, and prune empty entities.

        Args:
            document_ids: Document IDs whose KB mention links should be removed.
            commit: When ``True`` (default), commit the transaction (and roll back on error). Pass ``False``
                when running inside a caller-managed transaction such as ``_replace_one``.

        Returns:
            The number of deleted ``kb_entity_mentions`` rows.
        """
        doc_ids = list(dict.fromkeys(document_ids))
        if not doc_ids:
            return 0

        try:
            affected_stmt = (
                select(
                    KBEntityMentionModel.kb_entity_id,
                    func.count(KBEntityMentionModel.annotation_id),
                    func.count(KBEntityMentionModel.document_id.distinct()),
                )
                .where(KBEntityMentionModel.document_id.in_(doc_ids))
                .group_by(KBEntityMentionModel.kb_entity_id)
            )
            affected_rows = (await self.session.execute(affected_stmt)).all()

            delete_result = await self.session.execute(
                delete(KBEntityMentionModel).where(KBEntityMentionModel.document_id.in_(doc_ids))
            )
            removed_mentions = typing.cast(CursorResult[Any], delete_result).rowcount or 0

            prune_ids: set[int] = set()
            for entity_id, mention_delta, doc_delta in affected_rows:
                upd_result = await self.session.execute(
                    update(KBEntityModel)
                    .where(KBEntityModel.id == entity_id)
                    .values(
                        mention_count=func.greatest(KBEntityModel.mention_count - int(mention_delta), 0),
                        document_count=func.greatest(KBEntityModel.document_count - int(doc_delta), 0),
                        cluster_count=func.greatest(KBEntityModel.cluster_count - int(doc_delta), 0),
                    )
                    .returning(KBEntityModel.id, KBEntityModel.mention_count)
                )
                for returned_id, remaining_mentions in upd_result.all():
                    if int(remaining_mentions) <= 0:
                        prune_ids.add(int(returned_id))

            if prune_ids:
                await self.session.execute(delete(KBEntityModel).where(KBEntityModel.id.in_(sorted(prune_ids))))

            if commit:
                await self.session.commit()
        except Exception:
            if commit:
                await self.session.rollback()
            raise

        return removed_mentions

    async def clear_all(self) -> None:
        """Delete all KB mention links, blocking aliases, and entities in a single transaction."""
        try:
            for model in (KBEntityMentionModel, KBEntityAliasModel, KBEntityModel):
                await self.session.execute(delete(model))
            await self.session.commit()
        except Exception:
            await self.session.rollback()
            raise

    async def list_entities(self, query: KBEntityListQuery) -> KBEntityListResponse:
        """Return a paginated, filtered, sorted list of Knowledge Base entities."""
        filters: list[Any] = []

        if query.search and query.search.strip():
            pattern = f"%{_escape_like(query.search.strip())}%"
            alias_elem = func.jsonb_array_elements_text(KBEntityModel.aliases).table_valued("value").alias("kb_alias")
            alias_match = exists(
                select(1).select_from(alias_elem).where(alias_elem.c.value.ilike(pattern, escape="\\"))
            )
            filters.append(or_(KBEntityModel.canonical_name.ilike(pattern, escape="\\"), alias_match))

        if query.nodes:
            node_filters = [
                or_(
                    KBEntityModel.ontology_path == node,
                    KBEntityModel.ontology_path.like(f"{_escape_like(node)}.%", escape="\\"),
                )
                for node in dict.fromkeys(query.nodes)
            ]
            filters.append(or_(*node_filters))

        count_stmt = select(func.count(KBEntityModel.id)).where(*filters)
        total = int(await self.session.scalar(count_stmt) or 0)
        total_pages, next_cursor, previous_cursor = _pagination_meta(total, query)

        if query.order_by == "document_count":
            order_cols = (KBEntityModel.document_count.desc(), KBEntityModel.id.asc())
        elif query.order_by == "canonical_name":
            order_cols = (func.lower(KBEntityModel.canonical_name).asc(), KBEntityModel.id.asc())
        else:
            order_cols = (KBEntityModel.mention_count.desc(), KBEntityModel.id.asc())

        stmt = (
            select(KBEntityModel, OntologyModel.name, OntologyModel.color)
            .outerjoin(OntologyModel, KBEntityModel.ontology_id == OntologyModel.id)
            .where(*filters)
            .order_by(*order_cols)
            .offset(query.offset)
            .limit(query.limit)
        )
        rows = (await self.session.execute(stmt)).all()
        items = [
            KBEntitySummary(
                id=int(entity.id),
                canonical_name=str(entity.canonical_name),
                ontology_path=str(entity.ontology_path),
                ontology_name=ontology_name_or_fallback(ont_name, str(entity.ontology_path)),
                color=str(ont_color) if ont_color is not None else None,
                aliases=[str(a) for a in (entity.aliases or [])],
                mention_count=int(entity.mention_count),
                document_count=int(entity.document_count),
            )
            for entity, ont_name, ont_color in rows
        ]
        return KBEntityListResponse(
            items=items,
            total=total,
            total_pages=total_pages,
            next_cursor=next_cursor,
            previous_cursor=previous_cursor,
        )

    async def get_entity_profile(
        self,
        kb_id: int,
        *,
        top_co_occurring: int = 15,
        top_documents: int = 20,
        sample_sentences: int = 20,
    ) -> KBEntityProfile:
        """Return a detailed Knowledge Base entity profile, raising ``NotFoundException`` if missing."""
        core_stmt = (
            select(KBEntityModel, OntologyModel.name, OntologyModel.color)
            .outerjoin(OntologyModel, KBEntityModel.ontology_id == OntologyModel.id)
            .where(KBEntityModel.id == kb_id)
        )
        core_row = (await self.session.execute(core_stmt)).first()
        if core_row is None:
            raise NotFoundException("KB entity not found")
        entity, ont_name, ont_color = core_row

        # Top co-occurring KB entities by shared sentence count.
        m1 = aliased(KBEntityMentionModel, name="m1")
        m2 = aliased(KBEntityMentionModel, name="m2")
        a1 = aliased(TextAnnotationModel, name="a1")
        a2 = aliased(TextAnnotationModel, name="a2")
        other_ent = aliased(KBEntityModel, name="other_ent")
        other_ont = aliased(OntologyModel, name="other_ont")
        shared_count = func.count(a1.sentence_id.distinct()).label("shared_sentence_count")

        cooc_stmt = (
            select(
                other_ent.id,
                other_ent.canonical_name,
                other_ent.ontology_path,
                other_ont.name,
                other_ont.color,
                shared_count,
            )
            .select_from(m1)
            .join(a1, a1.id == m1.annotation_id)
            .join(a2, a2.sentence_id == a1.sentence_id)
            .join(m2, m2.annotation_id == a2.id)
            .join(other_ent, other_ent.id == m2.kb_entity_id)
            .outerjoin(other_ont, other_ent.ontology_id == other_ont.id)
            .where(m1.kb_entity_id == kb_id, m2.kb_entity_id != kb_id)
            .group_by(
                other_ent.id,
                other_ent.canonical_name,
                other_ent.ontology_path,
                other_ont.name,
                other_ont.color,
            )
            .order_by(shared_count.desc(), other_ent.id.asc())
            .limit(top_co_occurring)
        )
        cooc_rows = (await self.session.execute(cooc_stmt)).all()
        co_occurring = [
            KBCoOccurringEntity(
                id=int(eid),
                canonical_name=str(cname),
                ontology_path=str(opath),
                ontology_name=ontology_name_or_fallback(oname, str(opath)),
                color=str(ocolor) if ocolor is not None else None,
                shared_sentence_count=int(scount),
            )
            for eid, cname, opath, oname, ocolor, scount in cooc_rows
        ]

        # Top linked documents ordered by mention count.
        doc_mention_count = func.count(KBEntityMentionModel.annotation_id).label("mention_count")
        docs_stmt = (
            select(DocumentModel.id, DocumentModel.title, doc_mention_count)
            .join(KBEntityMentionModel, KBEntityMentionModel.document_id == DocumentModel.id)
            .where(KBEntityMentionModel.kb_entity_id == kb_id)
            .group_by(DocumentModel.id, DocumentModel.title)
            .order_by(doc_mention_count.desc(), DocumentModel.id.asc())
            .limit(top_documents)
        )
        doc_rows = (await self.session.execute(docs_stmt)).all()
        linked_documents = [
            KBLinkedDocument(
                document_id=str(doc_id),
                title=str(title),
                mention_count=int(mcount),
            )
            for doc_id, title, mcount in doc_rows
        ]

        # Sample sentences containing mentions of this entity.
        mention_ann = aliased(TextAnnotationModel, name="mention_ann")
        sent_ann = aliased(TextAnnotationModel, name="sent_ann")
        sent_stmt = (
            select(sent_ann.id, sent_ann.document_id, DocumentModel.title, sent_ann.content)
            .select_from(KBEntityMentionModel)
            .join(mention_ann, mention_ann.id == KBEntityMentionModel.annotation_id)
            .join(sent_ann, sent_ann.id == mention_ann.sentence_id)
            .join(DocumentModel, DocumentModel.id == sent_ann.document_id)
            .where(KBEntityMentionModel.kb_entity_id == kb_id)
            .distinct(sent_ann.id)
            .order_by(sent_ann.id)
            .limit(sample_sentences)
        )
        sent_rows = (await self.session.execute(sent_stmt)).all()
        sentences = [
            KBSampleSentence(
                sentence_id=str(sid),
                document_id=str(did),
                document_title=str(dtitle),
                content=str(scontent),
            )
            for sid, did, dtitle, scontent in sent_rows
        ]

        return KBEntityProfile(
            id=int(entity.id),
            canonical_name=str(entity.canonical_name),
            ontology_path=str(entity.ontology_path),
            ontology_name=ontology_name_or_fallback(ont_name, str(entity.ontology_path)),
            color=str(ont_color) if ont_color is not None else None,
            aliases=[str(a) for a in (entity.aliases or [])],
            mention_count=int(entity.mention_count),
            document_count=int(entity.document_count),
            type_counts={str(k): int(v) for k, v in (entity.type_counts or {}).items()},
            co_occurring_entities=co_occurring,
            linked_documents=linked_documents,
            sample_sentences=sentences,
        )

    async def get_entity_events(self, kb_id: int, query: PaginatedQuery) -> KBEntityEventListResponse:
        """Return a paginated list of events where any mention linked to ``kb_id`` fills an argument role."""
        exists_id = await self.session.scalar(select(KBEntityModel.id).where(KBEntityModel.id == kb_id))
        if exists_id is None:
            raise NotFoundException("KB entity not found")

        role_specs: tuple[tuple[KBEventRole, str], ...] = (
            ("agent", "agent_id"),
            ("patient", "patient_id"),
            ("complement", "complement_id"),
            ("location", "location_id"),
            ("time", "time_id"),
        )
        role_queries = []
        for role_name, col_name in role_specs:
            ev = aliased(TextAnnotationModel, name=f"ev_{role_name}")
            mention = aliased(TextAnnotationModel, name=f"mention_{role_name}")
            sent = aliased(TextAnnotationModel, name=f"sent_{role_name}")
            role_col = getattr(ev, col_name)
            role_queries.append(
                select(
                    ev.id.label("event_id"),
                    ev.content.label("predicate"),
                    ev.value.label("event_type"),
                    cast(literal(role_name), String).label("role"),
                    mention.id.label("mention_id"),
                    mention.content.label("mention_text"),
                    sent.id.label("sentence_id"),
                    sent.content.label("sentence_content"),
                    ev.document_id.label("document_id"),
                )
                .select_from(KBEntityMentionModel)
                .join(
                    ev,
                    and_(
                        ev.type_ == "event",
                        ev.document_id == KBEntityMentionModel.document_id,
                        role_col == KBEntityMentionModel.annotation_id,
                    ),
                )
                .join(mention, mention.id == KBEntityMentionModel.annotation_id)
                .join(sent, sent.id == ev.sentence_id)
                .where(KBEntityMentionModel.kb_entity_id == kb_id)
            )

        events_subq = union_all(*role_queries).subquery("kb_entity_events")
        total = int(await self.session.scalar(select(func.count()).select_from(events_subq)) or 0)
        total_pages, next_cursor, previous_cursor = _pagination_meta(total, query)

        page_stmt = (
            select(events_subq)
            .order_by(
                events_subq.c.document_id.asc(),
                events_subq.c.event_id.asc(),
                events_subq.c.role.asc(),
            )
            .offset(query.offset)
            .limit(query.limit)
        )
        rows = (await self.session.execute(page_stmt)).all()
        items = [
            KBEntityEventItem(
                event_id=str(event_id),
                predicate=str(predicate),
                event_type=str(event_type),
                role=typing.cast(KBEventRole, str(role)),
                mention_id=str(mention_id),
                mention_text=str(mention_text),
                sentence_id=str(sentence_id),
                sentence_content=str(sentence_content),
                document_id=str(document_id),
            )
            for (
                event_id,
                predicate,
                event_type,
                role,
                mention_id,
                mention_text,
                sentence_id,
                sentence_content,
                document_id,
            ) in rows
        ]
        return KBEntityEventListResponse(
            items=items,
            total=total,
            total_pages=total_pages,
            next_cursor=next_cursor,
            previous_cursor=previous_cursor,
        )
