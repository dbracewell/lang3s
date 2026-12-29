"""An in-memory Redis for tests, and a way to kill the code under test at any point.

- ``FakeRedis`` is a Redis server in this process (fakeredis). ``patch_redis_pools`` makes ``RedisClient`` and
  ``RedisAsyncClient`` use given connection pools.
- ``Fuse`` simulates a kill: after a number of lasting effects (Redis writes, commits, file renames) every further use
  of Redis, the database or the file system raises ``Killed``, so not even a cleanup handler can leave a trace.
"""

import asyncio
from collections.abc import Callable, Iterable
from typing import Any
from weakref import WeakKeyDictionary

import fakeredis
import redis
import redis.asyncio as async_redis
import redis.asyncio.connection
import redis.connection

LOCK_TIMEOUT_MS = 30_000
"""The annotation service lock's timeout (story 195): a killed service's lock is gone after this time."""


# --------------------------------------------------------------------------------------------------------------------
# Kills
# --------------------------------------------------------------------------------------------------------------------


class Killed(BaseException):
    """The process is gone. Not an ``Exception``, so ``except Exception`` in the code under test does not catch it."""


class Fuse:
    """Kills the code under test right before its lasting effect number ``limit + 1``, or when ``blow`` is called."""

    def __init__(self, limit: int | None = None) -> None:
        self.limit = limit
        self.blown = False
        self.effects: list[str] = []
        self.kill_before: Callable[[str], bool] = lambda _effect: False

    def check(self) -> None:
        if self.blown:
            raise Killed

    def blow(self) -> None:
        self.blown = True
        raise Killed

    def spend(self, effect: str) -> None:
        self.check()
        if self.kill_before(effect) or (self.limit is not None and len(self.effects) >= self.limit):
            self.blow()
        self.effects.append(effect)


# --------------------------------------------------------------------------------------------------------------------
# Redis
# --------------------------------------------------------------------------------------------------------------------

# The conftest guard replaces these methods on redis-py's base classes. In-memory connections keep the originals.
for _fake, _base in (
    (fakeredis.FakeRedisConnection, redis.connection.AbstractConnection),
    (fakeredis.FakeAsyncRedisConnection, redis.asyncio.connection.AbstractConnection),
):
    setattr(_fake, "connect_check_health", _base.connect_check_health)

_READ_ONLY_COMMANDS = frozenset(
    {
        *("HELLO", "CLIENT", "AUTH", "SELECT", "PING", "INFO", "SCRIPT", "COMMAND"),
        *("SUBSCRIBE", "UNSUBSCRIBE", "PSUBSCRIBE", "PUNSUBSCRIBE", "PUBLISH", "WATCH", "UNWATCH"),
        *("GET", "MGET", "EXISTS", "TTL", "PTTL", "TYPE", "KEYS", "SCAN", "LRANGE", "LLEN", "LINDEX", "LPOS"),
        *("HGET", "HMGET", "HGETALL", "HEXISTS", "HLEN", "HKEYS", "HVALS", "HSCAN"),
        *("SMEMBERS", "SISMEMBER", "SCARD", "ZRANGE", "ZSCORE", "ZCARD"),
    }
)


def _command_name(packed: Any) -> str:
    data = packed if isinstance(packed, bytes) else b"".join(bytes(chunk) for chunk in packed)
    return data.split(b"\r\n", 3)[2].decode().upper()


def _spend_command(fuse: Fuse, packed: Any) -> None:
    name = _command_name(packed)
    if name in _READ_ONLY_COMMANDS:
        fuse.check()
    else:
        fuse.spend(f"redis:{name}")


class FakeRedis:
    """An in-memory Redis with one connection pool per simulated process."""

    def __init__(self, server: fakeredis.FakeServer | None = None) -> None:
        self.server = server if server is not None else fakeredis.FakeServer(server_type="redis")
        self.client = redis.Redis(connection_pool=self.sync_pool(Fuse()))

    def sync_pool(self, fuse: Fuse) -> redis.ConnectionPool:
        class Connection(fakeredis.FakeRedisConnection):
            def send_packed_command(self, command: Any, check_health: bool = True) -> None:
                _spend_command(fuse, command)
                super().send_packed_command(command, check_health)

        return redis.ConnectionPool(connection_class=Connection, server=self.server)

    def async_pool_factory(self, fuse: Fuse) -> Callable[[], async_redis.ConnectionPool]:
        class Connection(fakeredis.FakeAsyncRedisConnection):
            async def send_packed_command(self, command: Any, check_health: bool = True) -> None:
                _spend_command(fuse, command)
                await super().send_packed_command(command, check_health)

        return pool_per_loop(
            lambda: async_redis.ConnectionPool(
                connection_class=Connection,
                server=self.server,
            )
        )


def pool_per_loop(make_pool: Callable[[], async_redis.ConnectionPool]) -> Callable[[], async_redis.ConnectionPool]:
    pools: WeakKeyDictionary[asyncio.AbstractEventLoop, async_redis.ConnectionPool] = WeakKeyDictionary()

    def get_pool() -> async_redis.ConnectionPool:
        loop = asyncio.get_running_loop()
        if loop not in pools:
            pools[loop] = make_pool()
        return pools[loop]

    return get_pool


type SetAttr = Callable[[Any, str, Any], None]
"""``setattr`` or ``MonkeyPatch.setattr``."""


def patch_redis_pools(
    set_attribute: SetAttr, sync_pool: redis.ConnectionPool, async_pool: Callable[[], async_redis.ConnectionPool]
) -> None:
    import lang3s.core.redis as core_redis

    set_attribute(core_redis, "get_sync_connection_pool", lambda: sync_pool)
    set_attribute(core_redis, "get_async_connection_pool", async_pool)


def _stored_strings(client: Any, key: bytes) -> Iterable[bytes]:
    match client.type(key):
        case b"list":
            return client.lrange(key, 0, -1)
        case b"hash":
            return [part for item in client.hgetall(key).items() for part in item]
        case b"set":
            return client.smembers(key)
        case b"zset":
            return client.zrange(key, 0, -1)
        case b"string":
            return [client.get(key) or b""]
        case _:
            return []


def stored_messages(client: Any) -> int:
    """How many values in Redis hold a job message, in whatever keys the annotation queue keeps them."""
    return sum(b"job_id" in value for key in client.keys() for value in _stored_strings(client, key))


def lock_keys(client: Any) -> list[bytes]:
    """The keys that expire within the lock timeout."""
    return [key for key in client.keys() if 0 < client.pttl(key) <= LOCK_TIMEOUT_MS]


def expire_locks(client: Any) -> None:
    """Do what 30 seconds do after a kill: the dead service's lock expires."""
    for key in lock_keys(client):
        client.delete(key)
