from sqlalchemy.ext.asyncio import AsyncSession

from lang3s.nlp.pipeline.topic.typedefs import TopicInfo


class TopicRepository:
    def __init__(self, session: AsyncSession):
        self.session: AsyncSession = session

    async def read_topics(self) -> list[TopicInfo]:
        return []
