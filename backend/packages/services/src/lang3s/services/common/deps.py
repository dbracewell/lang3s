from typing import Annotated

from fastapi import Depends
from lang3s.services.common.db import get_db_session
from sqlalchemy.ext.asyncio import AsyncSession

from lang3s.core.redis import RedisAsyncClient


async def get_redist_client():
    async with RedisAsyncClient() as client:
        yield client


type DBSessionDep = Annotated[AsyncSession, Depends(get_db_session)]
type RedisDep = Annotated[RedisAsyncClient, Depends(get_redist_client)]
