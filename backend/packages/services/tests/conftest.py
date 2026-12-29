import signal
import sys
from collections.abc import Iterator

import pytest
from redis_standin import FakeRedis, Fuse, patch_redis_pools

_REAL_REDIS_MESSAGE = (
    "This test tried to connect to a real Redis. Use a fake instead: inject a mock client, or patch the function "
    "or RedisClient/RedisAsyncClient name that the code under test uses."
)


@pytest.fixture(autouse=True)
def _refuse_real_redis(request: pytest.FixtureRequest) -> Iterator[None]:
    """Fail any test that opens a real Redis connection, before redis-py touches the network (story 194).

    ``connect_check_health`` is the one method that every redis-py connect path goes through. ``pytest.fail`` raises
    a BaseException, so redis-py does not retry it and ``except Exception`` in the code under test does not catch it.
    Attempts are also recorded, because the exception can still get lost in a thread or a background task.
    """
    attempts: list[str] = []

    def refuse(connection: object, *_args: object, **_kwargs: object) -> None:
        attempts.append(repr(connection))
        pytest.fail(_REAL_REDIS_MESSAGE)

    async def refuse_async(connection: object, *_args: object, **_kwargs: object) -> None:
        refuse(connection)

    failed_before = request.session.testsfailed
    # A private MonkeyPatch, so that a test calling monkeypatch.undo() keeps the guard.
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr("redis.connection.AbstractConnection.connect_check_health", refuse)
        patch.setattr("redis.asyncio.connection.AbstractConnection.connect_check_health", refuse_async)
        yield
    # A test that already failed needs no second report.
    if attempts and request.session.testsfailed == failed_before:
        pytest.fail(f"{_REAL_REDIS_MESSAGE} Refused: {', '.join(attempts)}")


@pytest.fixture
def fake_redis(monkeypatch: pytest.MonkeyPatch) -> FakeRedis:
    """An empty in-memory Redis behind every ``RedisClient`` and ``RedisAsyncClient`` that the test creates."""
    fake = FakeRedis()
    patch_redis_pools(monkeypatch.setattr, fake.sync_pool(Fuse()), fake.async_pool_factory(Fuse()))
    return fake


@pytest.fixture
def restore_signal_handlers() -> Iterator[None]:
    """For tests that call an app's ``main()``, which may install signal handlers in the test process."""
    handlers = {number: signal.getsignal(number) for number in (signal.SIGTERM, signal.SIGINT)}
    yield
    for number, handler in handlers.items():
        signal.signal(number, handler)


def pytest_collectstart(collector: pytest.Collector) -> None:
    # Every backend package has a tests/test_imports.py (story 001). The tests folders are rootless, so pytest's
    # default prepend import mode imports each one as the top-level module ``test_imports``. Drop the previous
    # package's copy from sys.modules right before this one is imported so collection doesn't hit a mismatch.
    if isinstance(collector, pytest.Module) and collector.path.name == "test_imports.py":
        sys.modules.pop("test_imports", None)
