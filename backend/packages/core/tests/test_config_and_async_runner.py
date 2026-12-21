import threading

import pytest

from lang3s.core.extra.asyncio import BackgroundAsyncRunner


def test_background_runner_result_exception_and_shutdown():
    runner = BackgroundAsyncRunner()

    async def result():
        return 42

    async def error():
        raise ValueError("worker error")

    try:
        ready = threading.Event()
        runner._loop.call_soon_threadsafe(ready.set)
        assert ready.wait(timeout=2)
        assert runner.submit(result()).result(timeout=2) == 42
        with pytest.raises(ValueError, match="worker error"):
            runner.submit(error()).result(timeout=2)
    finally:
        runner.shutdown()
    assert not runner._thread.is_alive()
