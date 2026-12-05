from collections.abc import Iterable

import numpy as np
from sqlalchemy import Float, String, cast, delete, func, insert, literal, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from lang3s.core import config
from lang3s.nlp.pipeline.topic.typedefs import TopicInfo
from lang3s.nlp.schema.topic import Topic
from lang3s.services.common.text_models import TextAnnotationModel

from .models import SentenceTopicModel, TopicModel


def _values(topic: TopicInfo) -> dict:
    return {
        "name": topic.name,
        "is_fixed": topic.is_fixed,
        "embedding": np.asarray(topic.embedding, dtype=np.float32),
        "sentence_count": topic.sentence_count,
        "document_count": topic.document_count,
    }


class TopicRepository:
    def __init__(self, session: AsyncSession):
        self.session: AsyncSession = session

    async def read_topics(self) -> list[Topic]:
        result = await self.session.execute(select(TopicModel))
        return [Topic.model_validate(row) for row in result.scalars().all()]

    async def write_topics(
        self,
        to_update: Iterable[TopicInfo],
        to_remove: Iterable[TopicInfo],
    ) -> list[TopicInfo]:
        """Insert new topics, update stored ones and delete removed stored ones in one transaction."""
        written: list[TopicInfo] = []
        try:
            for topic in list(to_update):
                if topic.is_existing:
                    await self.session.execute(
                        update(TopicModel).where(TopicModel.id == topic.id).values(**_values(topic))
                    )
                    topic_id = topic.id
                else:
                    result = await self.session.execute(
                        insert(TopicModel).values(**_values(topic)).returning(TopicModel.id)
                    )
                    topic_id = result.scalar_one()
                written.append(topic.model_copy(update={"id": topic_id, "is_existing": True}))

            remove_ids = [topic.id for topic in to_remove if topic.is_existing and topic.id is not None]
            if remove_ids:
                await self.session.execute(delete(TopicModel).where(TopicModel.id.in_(remove_ids)))
            await self.session.commit()
        except Exception:
            await self.session.rollback()
            raise
        return written

    async def recompute_sentence_topics(self) -> None:
        """Rebuild every sentence-topic assignment and the topic counts in one transaction."""
        threshold = config.topic_model_similarity_threshold
        similarity = 1 - TextAnnotationModel.embedding.cosine_distance(TopicModel.embedding)
        # A zero-vector embedding makes `<=>` return NaN, and PostgreSQL orders NaN above every float, so
        # `similarity >= threshold` alone would assign such sentences to every topic. Exclude NaN explicitly.
        # The 'NaN' string is cast server-side so every driver (asyncpg included) binds it as plain text.
        nan = cast(literal("NaN", String), Float)
        assignments = select(
            TextAnnotationModel.document_id,
            TextAnnotationModel.id,
            TopicModel.id,
            similarity,
        ).where(
            TextAnnotationModel.type_ == "sentence",
            TextAnnotationModel.is_stopword.is_(False),
            similarity >= threshold,
            similarity != nan,
        )
        sentence_count = (
            select(func.count())
            .select_from(SentenceTopicModel)
            .where(SentenceTopicModel.topic_id == TopicModel.id)
            .scalar_subquery()
        )
        document_count = (
            select(func.count(SentenceTopicModel.document_id.distinct()))
            .where(SentenceTopicModel.topic_id == TopicModel.id)
            .scalar_subquery()
        )
        try:
            await self.session.execute(delete(SentenceTopicModel))
            await self.session.execute(
                insert(SentenceTopicModel).from_select(
                    [
                        SentenceTopicModel.document_id,
                        SentenceTopicModel.sentence_id,
                        SentenceTopicModel.topic_id,
                        SentenceTopicModel.similarity,
                    ],
                    assignments,
                )
            )
            await self.session.execute(
                update(TopicModel).values(sentence_count=sentence_count, document_count=document_count)
            )
            await self.session.commit()
        except Exception:
            await self.session.rollback()
            raise
