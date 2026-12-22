"""Read the annotations, documents, sentences and sentence topics stored in Postgres in the column layout of the
analytics snapshots.

Documents are paged by keyset (``WHERE id > :last ORDER BY id LIMIT n``), so each page is an index range scan and no
server-side cursor or ``OFFSET`` is needed. Every query uses the SQLAlchemy expression API.
"""

from collections.abc import AsyncIterator
from typing import Any

from sqlalchemy import Select, String, Text, cast, func, select, type_coerce
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from lang3s.services.common.text_models import DocumentModel, TextAnnotationModel
from lang3s.services.domain.kb.models import KBEntityMentionModel, KBEntityModel
from lang3s.services.domain.topic.models import SentenceTopicModel, TopicModel

from .snapshots import (
    ANNOTATION_SCHEMA,
    DOCUMENT_SCHEMA,
    KB_ENTITY_SCHEMA,
    KB_MENTION_SCHEMA,
    SENTENCE_SCHEMA,
    SENTENCE_TOPIC_SCHEMA,
)


async def document_id_page(session: AsyncSession, batch_size: int, after: str | None = None) -> list[str]:
    """Return up to ``batch_size`` document ids in ascending order, all greater than ``after`` when it is given."""
    stmt = select(DocumentModel.id).order_by(DocumentModel.id).limit(batch_size)
    if after is not None:
        stmt = stmt.where(DocumentModel.id > after)
    return [str(i) for i in (await session.scalars(stmt)).all()]


async def document_id_batches(session: AsyncSession, batch_size: int) -> AsyncIterator[list[str]]:
    """Yield every document id in ascending order, in batches of at most ``batch_size`` ids. Never yields ``[]``."""
    last: str | None = None
    while True:
        ids = await document_id_page(session, batch_size, after=last)
        if not ids:
            return
        yield ids
        if len(ids) < batch_size:
            return
        last = ids[-1]


async def document_count(session: AsyncSession) -> int:
    """Return the number of documents in Postgres."""
    count = await session.scalar(select(func.count()).select_from(DocumentModel))
    return int(count or 0)


def annotation_rows_query(document_ids: list[str]) -> Select[*tuple[Any, ...]]:
    """Select the snapshot columns of every annotation of ``document_ids``, labelled as ``ANNOTATION_SCHEMA.names``.

    ``content`` and ``normalized`` come from the annotation's coreference target (``metadata ->> 'coref'``) when it has
    one, as in the published snapshots, and the metadata is selected as JSON text.
    """
    a = aliased(TextAnnotationModel, name="a")
    coref = aliased(TextAnnotationModel, name="coref")
    columns = [
        type_coerce(a.id, String).label("annotation_id"),
        type_coerce(a.document_id, String).label("document_id"),
        type_coerce(a.sentence_id, String).label("sentence_id"),
        type_coerce(a.type_, String).label("type"),
        type_coerce(a.value, String).label("value"),
        type_coerce(a.mapping, String).label("mapping"),
        type_coerce(func.coalesce(coref.content, a.content), Text).label("content"),
        type_coerce(func.coalesce(coref.normalized, a.normalized), Text).label("normalized"),
        cast(a.metadata_json, Text).label("metadata_json"),
        type_coerce(a.source, String).label("source"),
    ]
    return (
        select(*columns)
        .select_from(a)
        .outerjoin(coref, coref.id == a.metadata_json["coref"].astext)
        .where(a.document_id.in_(document_ids))
    )


async def annotation_rows(session: AsyncSession, document_ids: list[str]) -> list[dict[str, str | None]]:
    """Return the snapshot rows of the annotations of ``document_ids``, keyed by ``ANNOTATION_SCHEMA.names``."""
    result = await session.execute(annotation_rows_query(document_ids))
    names = ANNOTATION_SCHEMA.names
    return [{name: row[name] for name in names} for row in result.mappings().all()]


async def document_rows(session: AsyncSession, document_ids: list[str]) -> list[dict[str, str | None]]:
    """Return a snapshot row per document of ``document_ids``, keyed by ``DOCUMENT_SCHEMA.names``.

    The metadata (``documents.metadata``) is selected as JSON text.
    """
    stmt = select(
        type_coerce(DocumentModel.id, String).label("document_id"),
        cast(DocumentModel.metadata_json, Text).label("metadata_json"),
    ).where(DocumentModel.id.in_(document_ids))
    result = await session.execute(stmt)
    names = DOCUMENT_SCHEMA.names
    return [{name: row[name] for name in names} for row in result.mappings().all()]


async def sentence_rows(session: AsyncSession, document_ids: list[str]) -> list[dict[str, str | None]]:
    """Return a snapshot row per sentence annotation of ``document_ids``, keyed by ``SENTENCE_SCHEMA.names``.

    Sentences are the ``text_annotations`` rows whose ``type`` is ``sentence``; ``sentence_id`` is the annotation's id,
    and its metadata is selected as JSON text.
    """
    stmt = select(
        type_coerce(TextAnnotationModel.document_id, String).label("document_id"),
        type_coerce(TextAnnotationModel.id, String).label("sentence_id"),
        cast(TextAnnotationModel.metadata_json, Text).label("metadata_json"),
    ).where(TextAnnotationModel.document_id.in_(document_ids), TextAnnotationModel.type_ == "sentence")
    result = await session.execute(stmt)
    names = SENTENCE_SCHEMA.names
    return [{name: row[name] for name in names} for row in result.mappings().all()]


async def sentence_topic_rows(session: AsyncSession, document_ids: list[str]) -> list[dict[str, Any]]:
    """Return a snapshot row per sentence topic of ``document_ids``, keyed by ``SENTENCE_TOPIC_SCHEMA.names``.

    Each ``sentence_topics`` row is joined to its ``topics`` row for the topic name.
    """
    stmt = (
        select(
            type_coerce(SentenceTopicModel.document_id, String).label("document_id"),
            type_coerce(SentenceTopicModel.sentence_id, String).label("sentence_id"),
            SentenceTopicModel.topic_id.label("topic_id"),
            type_coerce(TopicModel.name, Text).label("topic_name"),
        )
        .select_from(SentenceTopicModel)
        .join(TopicModel, TopicModel.id == SentenceTopicModel.topic_id)
        .where(SentenceTopicModel.document_id.in_(document_ids))
    )
    result = await session.execute(stmt)
    names = SENTENCE_TOPIC_SCHEMA.names
    return [{name: row[name] for name in names} for row in result.mappings().all()]


async def kb_mention_rows(session: AsyncSession, document_ids: list[str]) -> list[dict[str, Any]]:
    """Return a snapshot row per KB mention of ``document_ids``, keyed by ``KB_MENTION_SCHEMA.names``."""
    if not document_ids:
        return []
    stmt = (
        select(
            type_coerce(KBEntityMentionModel.annotation_id, String).label("annotation_id"),
            type_coerce(KBEntityMentionModel.document_id, String).label("document_id"),
            type_coerce(TextAnnotationModel.sentence_id, String).label("sentence_id"),
            KBEntityMentionModel.kb_entity_id.label("kb_entity_id"),
        )
        .select_from(KBEntityMentionModel)
        .join(TextAnnotationModel, TextAnnotationModel.id == KBEntityMentionModel.annotation_id)
        .where(KBEntityMentionModel.document_id.in_(document_ids))
    )
    result = await session.execute(stmt)
    names = KB_MENTION_SCHEMA.names
    return [{name: row[name] for name in names} for row in result.mappings().all()]


async def kb_entity_id_page(session: AsyncSession, batch_size: int, after: int | None = None) -> list[int]:
    """Return up to ``batch_size`` KB entity IDs in ascending order, all greater than ``after`` when given."""
    stmt = select(KBEntityModel.id).order_by(KBEntityModel.id).limit(batch_size)
    if after is not None:
        stmt = stmt.where(KBEntityModel.id > after)
    return [int(i) for i in (await session.scalars(stmt)).all()]


async def kb_entity_rows(session: AsyncSession, entity_ids: list[int]) -> list[dict[str, Any]]:
    """Return a snapshot row per KB entity of ``entity_ids``, keyed by ``KB_ENTITY_SCHEMA.names``."""
    if not entity_ids:
        return []
    stmt = select(
        KBEntityModel.id.label("kb_entity_id"),
        type_coerce(KBEntityModel.canonical_name, Text).label("canonical_name"),
        type_coerce(KBEntityModel.ontology_path, String).label("ontology_path"),
    ).where(KBEntityModel.id.in_(entity_ids))
    result = await session.execute(stmt)
    names = KB_ENTITY_SCHEMA.names
    return [{name: row[name] for name in names} for row in result.mappings().all()]
