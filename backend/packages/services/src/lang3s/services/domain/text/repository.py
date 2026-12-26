import datetime
import typing

import numpy as np
from sqlalchemy import Boolean, ColumnElement, cast, delete, func, not_, select, text
from sqlalchemy.engine import CursorResult
from sqlalchemy.ext.asyncio import AsyncSession

from lang3s.nlp.schema import Document as DocumentSchema
from lang3s.nlp.schema import TextAnnotation as TextAnnotationSchema
from lang3s.services.common.adapters import db_to_document
from lang3s.services.common.exceptions import NotFoundException
from lang3s.services.common.text_models import DocumentModel, TextAnnotationModel, TextModel
from lang3s.services.domain.kb.models import KBEntityAliasModel, KBEntityMentionModel, KBEntityModel
from lang3s.services.domain.topic.models import SentenceTopicModel, TopicModel

from .schemas import DocumentInfo, DocumentListQuery, DocumentListResponse

_POSTGRES_INTEGER_MAX = 2_147_483_647


class TextRepository:
    def __init__(self, session: AsyncSession):
        self.session = session

    async def get_document(self, document_id: str) -> DocumentSchema:
        doc_model: DocumentModel | None = (
            await self.session.scalars(select(DocumentModel).where(DocumentModel.id == document_id))
        ).first()
        if not doc_model:
            raise NotFoundException()
        doc = db_to_document(doc_model)
        kb_rows = (
            await self.session.execute(
                select(KBEntityMentionModel.annotation_id, KBEntityMentionModel.kb_entity_id).where(
                    KBEntityMentionModel.document_id == document_id
                )
            )
        ).all()
        if kb_rows:
            kb_by_annotation = {str(ann_id): int(kb_id) for ann_id, kb_id in kb_rows}
            for annotation in doc.text.annotations:
                annotation.kb_id = kb_by_annotation.get(annotation.id)
        return doc

    async def list_documents(self, query: DocumentListQuery) -> DocumentListResponse:
        """Return a page of the documents that match every filter in ``query``, ordered by id."""
        # Postgres rejects these values with an error, so no stored row can match them.
        if (query.topic is not None and "\x00" in query.topic) or (
            query.kb_id is not None and query.kb_id > _POSTGRES_INTEGER_MAX
        ):
            return DocumentListResponse(items=[])

        filters: list[ColumnElement[bool]] = []
        if query.topic is not None:
            filters.append(
                DocumentModel.id.in_(
                    select(SentenceTopicModel.document_id)
                    .join(TopicModel, TopicModel.id == SentenceTopicModel.topic_id)
                    .where(TopicModel.name == query.topic)
                )
            )
        if query.kb_id is not None:
            filters.append(
                DocumentModel.id.in_(
                    select(KBEntityMentionModel.document_id).where(KBEntityMentionModel.kb_entity_id == query.kb_id)
                )
            )

        if query.cursor == 1:
            total_docs = await self.session.scalar(select(func.count(DocumentModel.id)).where(*filters)) or 0
        else:
            total_docs = 0

        stmt = (
            select(DocumentModel.id, DocumentModel.title, TextModel.content)
            .join(TextModel)
            .where(*filters)
            .order_by(DocumentModel.id)
            .offset(query.offset)
            .limit(query.limit + 1)
        )
        result = await self.session.execute(stmt)
        next_cursor, docs = query.generate_page(
            [
                DocumentInfo(
                    id=doc_id,
                    title=title,
                    snippet=f"{snippet[:512]}...",
                )
                for doc_id, title, snippet in result
            ]
        )
        return DocumentListResponse(
            items=docs,
            total=total_docs,
            next_cursor=next_cursor,
        )

    async def database_now(self) -> datetime.datetime:
        """Return the database clock's current time (``now()``), the clock ``created_at`` is set from."""
        now = await self.session.scalar(select(func.now()))
        if now is None:
            raise RuntimeError("The database returned no current time")
        return now

    async def missing_document_ids(self, document_ids: list[str]) -> list[str]:
        """Return the ids in ``document_ids`` that no stored document has, in the order given."""
        result = await self.session.scalars(select(DocumentModel.id).where(DocumentModel.id.in_(document_ids)))
        stored = set(result.all())
        return [document_id for document_id in document_ids if document_id not in stored]

    async def count_documents(self, created_before: datetime.datetime | None = None) -> int:
        """Return the number of stored documents, only counting those created at or before ``created_before``."""
        stmt = select(func.count(DocumentModel.id))
        if created_before is not None:
            stmt = stmt.where(DocumentModel.created_at <= created_before)
        return await self.session.scalar(stmt) or 0

    async def delete_all_documents(self) -> int:
        """Delete every document with its texts, annotations, KB rows, topics and sentence topics.

        Children are deleted before the tables they reference. ``kb_entities`` and ``topics`` have no foreign key
        to ``documents``, so they are deleted explicitly. On any error the transaction is rolled back and re-raised.
        """
        try:
            for model in (
                KBEntityMentionModel,
                KBEntityAliasModel,
                KBEntityModel,
                SentenceTopicModel,
                TopicModel,
                TextAnnotationModel,
                TextModel,
            ):
                await self.session.execute(delete(model))
            result = await self.session.execute(delete(DocumentModel))
            deleted = typing.cast(CursorResult[typing.Any], result).rowcount
            await self.session.commit()
        except BaseException:
            await self.session.rollback()
            raise
        return deleted

    async def reannotation_documents(
        self,
        *,
        after_id: str | None,
        limit: int,
        document_ids: list[str] | None = None,
        created_before: datetime.datetime | None = None,
    ) -> list[tuple[str, str, str]]:
        """Return a keyset page of ``(id, title, content)`` rows ordered by document id.

        Args:
            after_id: Only documents whose id sorts after this one (``None`` for the first page).
            limit: The most rows returned.
            document_ids: Only these documents, when given.
            created_before: Only documents created at or before this time, when given.
        """
        stmt = select(DocumentModel.id, DocumentModel.title, TextModel.content).join(TextModel)
        if after_id is not None:
            stmt = stmt.where(DocumentModel.id > after_id)
        if document_ids is not None:
            stmt = stmt.where(DocumentModel.id.in_(document_ids))
        if created_before is not None:
            stmt = stmt.where(DocumentModel.created_at <= created_before)
        result = await self.session.execute(stmt.order_by(DocumentModel.id).limit(limit))
        return [(doc_id, title, content) for doc_id, title, content in result.all()]

    async def get_semantically_similar_sentences(
        self,
        embedding: np.ndarray | list[float],
        randomize: bool = False,
        limit: int = 500,
        min_similarity: float = 0.1,
    ) -> list[TextAnnotationSchema]:

        embedding_list = embedding if isinstance(embedding, list) else embedding.tolist()
        similarity_score = 1 - TextAnnotationModel.embedding.cosine_distance(embedding_list)
        stmt = (
            select(TextAnnotationModel)
            .where(
                TextAnnotationModel.type_ == "sentence",
                similarity_score >= min_similarity,
                not_(cast(TextAnnotationModel.metadata_json["is_stopword"], Boolean)),
            )
            .order_by(func.random() if randomize else similarity_score.desc())
            .limit(limit)
        )
        result = await self.session.scalars(stmt)
        sentences = []
        annotation: TextAnnotationModel
        for annotation in result.all():
            sentences.append(annotation)
        return sentences

    async def get_random_sentences(
        self,
        limit: int = 500,
    ) -> list[TextAnnotationSchema]:
        stmt = (
            select(TextAnnotationModel)
            .where(
                TextAnnotationModel.type_ == "sentence",
                not_(cast(TextAnnotationModel.metadata_json["is_stopword"], Boolean)),
            )
            .order_by(func.random())
            .limit(limit)
        )
        result = await self.session.scalars(stmt)
        return [TextAnnotationSchema.model_validate(a) for a in result.all()]

    async def full_text_sentence_search(
        self,
        query: str,
        limit: int = 500,
    ) -> list[TextAnnotationSchema]:
        stmt = (
            select(TextAnnotationModel)
            .where(
                not_(TextAnnotationModel.is_stopword),
                TextAnnotationModel.type_ == "sentence",
                TextAnnotationModel.content.op("&@~")(query),
            )
            .order_by(func.dense_rank().over(order_by=func.pgroonga_score(text("tableoid"), text("ctid")).desc()))
            .limit(limit)
        )
        result = await self.session.scalars(stmt)
        return [TextAnnotationSchema.model_validate(a) for a in result.all()]
