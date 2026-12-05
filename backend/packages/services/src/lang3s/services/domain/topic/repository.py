from collections.abc import Iterable

import numpy as np
from sqlalchemy import delete, insert, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from lang3s.nlp.pipeline.topic.typedefs import TopicInfo
from lang3s.nlp.schema.topic import Topic

from .models import TopicModel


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
