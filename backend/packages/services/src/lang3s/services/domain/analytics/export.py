"""Read the annotations stored in Postgres in the column layout of the analytics snapshots.

Documents are paged by keyset (``WHERE id > :last ORDER BY id LIMIT n``), so each page is an index range scan and no
server-side cursor or ``OFFSET`` is needed. Every query uses the SQLAlchemy expression API.
"""

from collections.abc import AsyncIterator
from typing import Any

from sqlalchemy import Select, String, Text, cast, func, select, type_coerce
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from lang3s.services.common.text_models import DocumentModel, TextAnnotationModel

from .snapshots import ANNOTATION_SCHEMA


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
