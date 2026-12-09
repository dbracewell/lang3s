import threading

import pytest
from pydantic import ValidationError

from lang3s.core.config import Config
from lang3s.core.extra.asyncio import BackgroundAsyncRunner


@pytest.mark.parametrize("dimension", [-1, 2000])
def test_config_rejects_out_of_range_dimension(dimension):
    with pytest.raises(ValidationError, match="semantic_embedding_dimension|SEMANTIC_EMBEDDING_DIMENSION"):
        Config(semantic_embedding_dimension=dimension)


def test_config_environment_and_paths(monkeypatch, tmp_path):
    monkeypatch.setenv("REDIS_HOST", "redis-test")
    config = Config(root_dir=tmp_path, semantic_embedding_dimension=0)
    assert config.redis_host == "redis-test"
    assert config.models_dir == tmp_path / "models"
    assert config.adapters_dir == tmp_path / "models" / "adapters"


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
