from typing import Annotated

from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from lang3s.core.redis import RedisAsyncClient
from lang3s.services.common.db import get_db_session


async def get_redis_client():
    async with RedisAsyncClient() as client:
        yield client


type DBSessionDep = Annotated[AsyncSession, Depends(get_db_session)]
type RedisDep = Annotated[RedisAsyncClient, Depends(get_redis_client)]
