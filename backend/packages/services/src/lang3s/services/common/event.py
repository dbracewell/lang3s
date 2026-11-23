import enum
from typing import Any

from lang3s.core.redis import RedisAsyncClient


class EventType(enum.StrEnum):
    JOB_UPDATE = "job:update"
    AGENT_UPDATE = "agent:update"
    ANALYTICS_UPDATE = "analytics:update"


async def publish_event(
    event_type: EventType,
    user_id: str,
    payload: Any,
    client: RedisAsyncClient | None = None,
) -> int:
    """
    Publish an event to the Redis pub/sub channel.

    Args:
        event_type (EventType): The type of the event.
        user_id (str): The ID of the user associated with the event.
        payload (Any): The payload of the event.
        client (RedisAsyncClient, optional): An existing Redis client. If not provided, a new client will be created.

    Returns:
        int: The number of subscribers that received the message.
    """
    if client is None:
        async with RedisAsyncClient() as redis_client:
            return await redis_client.publish_message(
                "lang3s-events",
                {
                    "type": event_type.value,
                    "userId": user_id,
                    "payload": payload,
                },
            )
    else:
        return await client.publish_message(
            "lang3s-events",
            {
                "type": event_type.value,
                "userId": user_id,
                "payload": payload,
            },
        )
