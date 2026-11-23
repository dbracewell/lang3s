import enum
from typing import Any

from lang3s.core import config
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
    """Publish an event to the configured Redis pub/sub channel (``config.events_channel``).

    Args:
        event_type: The type of the event.
        user_id: The ID of the user associated with the event.
        payload: The payload of the event.
        client: An existing Redis client. If not provided, a new client is created.

    Returns:
        The number of subscribers that received the message.
    """
    message = {
        "type": event_type.value,
        "userId": user_id,
        "payload": payload,
    }
    if client is None:
        async with RedisAsyncClient() as redis_client:
            return await redis_client.publish_message(config.events_channel, message)
    return await client.publish_message(config.events_channel, message)
