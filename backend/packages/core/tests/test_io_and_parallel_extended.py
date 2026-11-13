import queue

import pytest

from lang3s.core.formatters import format_duration, format_seconds
from lang3s.core.io.format.parser.text.plain_text_parser import plain_text_parser
from lang3s.core.io.mime_type import detect_mime_type
from lang3s.core.parallel.asyncm import AsyncManager, AsyncQueueSource
from lang3s.core.parallel.core import Event
from lang3s.core.parallel.thread import BasicQueueSource


def test_detect_mime_type_known_extensions():
    assert detect_mime_type(extension="html", content="", default="text/plain") == "text/html"
    assert detect_mime_type(extension=".JSON", content="", default="text/plain") == "application/json"
    assert detect_mime_type(extension="csv", content="", default="text/plain") == "text/csv"
    assert detect_mime_type(extension=".png", content=b"", default="text/plain") == "image/png"


def test_detect_mime_type_fallback_and_sniffing():
    # Unknown extension with plain text falls back to default
    assert detect_mime_type(extension="unknownext", content="hello world", default="text/plain") == "text/plain"
    # Content magic bytes for PNG
    png_header = b"\x89PNG\r\n\x1a\n" + b"\x00" * 20
    assert (
        detect_mime_type(extension="unknownext", content=png_header, default="application/octet-stream") == "image/png"
    )


def test_format_seconds_and_duration():
    assert format_seconds(0) == "00:00:00"
    assert format_seconds(45) == "00:00:45"
    assert format_seconds(125) == "00:02:05"
    assert format_seconds(3665) == "01:01:05"
    assert format_duration(10.0, 75.5) == "00:01:05"


def test_plain_text_parser():
    # Empty inputs
    assert plain_text_parser("").content == ""
    assert plain_text_parser(b"").content == ""

    # Normal text with entity unescaping and whitespace collapsing
    res = plain_text_parser("  Hello &amp; world \n  ")
    assert res.content == "Hello & world"

    # Bytes input
    res_bytes = plain_text_parser(b"UTF-8 \xc3\xa9clair")
    assert res_bytes.content == "UTF-8 éclair"

    # Base64 encoded input
    import base64

    b64_str = base64.b64encode(b"Secret message").decode("utf-8")
    res_b64 = plain_text_parser(b64_str, encoding="base64")
    assert res_b64.content == "Secret message"


def test_async_queue_source_get_timeout_raises_empty():
    q = AsyncQueueSource(workers=1, maxsize=1)
    with pytest.raises(queue.Empty):
        q.get(timeout=0.01)


@pytest.mark.anyio
async def test_async_queue_source_get_async_timeout_raises_empty():
    q = AsyncQueueSource(workers=1, maxsize=1)
    with pytest.raises(queue.Empty):
        await q.get_async(timeout=0.01)


@pytest.mark.anyio
async def test_async_manager_rejects_sync_functions():
    manager = AsyncManager(workers=1)
    queue = manager.create_queue()

    def sync_fn(x):
        return x

    with pytest.raises(TypeError, match="Expected an async function"):
        async for _ in manager.imap(sync_fn, queue):
            pass

    async def async_fn(x):
        return x

    with pytest.raises(TypeError, match="Expected an async function"):
        async for _ in manager.imap(async_fn, queue, on_job_complete=sync_fn):
            pass


@pytest.mark.anyio
async def test_basic_queue_source_async_methods():
    q = BasicQueueSource(workers=1, maxsize=2)
    ev = Event(payload="test_payload")
    await q.put_async(ev)
    result = await q.get_async(timeout=1.0)
    assert result.payload == "test_payload"


@pytest.mark.anyio
async def test_async_manager_job_complete_receives_event_once():
    from lang3s.core.parallel.asyncm import AsyncManager, AsyncQueueSource
    from lang3s.core.parallel.core import JobCompleteEvent

    q: AsyncQueueSource[int] = AsyncQueueSource(workers=3, maxsize=10)
    await q.put_async(Event(payload=1))
    await q.put_async(Event(payload=2))
    await q.job_complete_async(1)
    await q.stop_async()

    completed_events: list[JobCompleteEvent] = []

    async def worker(ev: Event[int]) -> Event[int]:
        return Event(payload=ev.payload * 2)

    async def on_complete(ev: JobCompleteEvent) -> None:
        completed_events.append(ev)

    manager = AsyncManager(workers=3)
    results = [res.payload async for res in manager.imap(worker, q, on_job_complete=on_complete) if res is not None]
    assert sorted(results) == [2, 4]
    assert len(completed_events) == 1
    assert isinstance(completed_events[0], JobCompleteEvent)


@pytest.mark.anyio
async def test_redis_queue_source_reconstruct_and_empty_async():
    import queue
    from unittest.mock import AsyncMock, MagicMock

    from pydantic import BaseModel

    from lang3s.core.parallel.core import RedisQueueSource

    class Item(BaseModel):
        x: int

    rqs = RedisQueueSource.__new__(RedisQueueSource)
    rqs.queue_name = "test"
    rqs._workers = 1
    rqs._payload_model = Item
    rqs._queue = MagicMock()
    rqs._async_queue = MagicMock()
    rqs._async_queue.dequeue = AsyncMock(return_value=None)

    assert rqs._reconstruct_event([]).payload == []
    ev = rqs._reconstruct_event({"payload": {"x": 7}, "is_terminated": False})
    assert isinstance(ev.payload, Item)
    assert ev.payload.x == 7

    with pytest.raises(queue.Empty):
        await rqs.get_async(timeout=0.1)


def test_format_seconds_negative_and_config_placeholder():
    from lang3s.core.config import Config, ConfigValidationError
    from lang3s.core.formatters import format_seconds

    assert format_seconds(-65) == "-00:01:05"
    assert format_seconds(3661) == "01:01:01"

    cfg = Config(system_key="replace-with-real-key")
    with pytest.raises(ConfigValidationError, match="placeholder"):
        cfg.validate_runtime()
