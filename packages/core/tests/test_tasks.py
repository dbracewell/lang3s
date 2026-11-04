import time

import pytest

from lang3s.core.tasks.mprocess import MultiprocessTaskRunner


def sample_task(x: int) -> None:
    time.sleep(0.01)


def failing_task() -> None:
    raise ValueError("task failure")


def test_multiprocess_runner_basic():
    runner = MultiprocessTaskRunner(max_workers=2)
    runner.submit(sample_task, 1)
    runner.submit(sample_task, 2)
    runner.wait()
    assert runner.active_tasks == 0
    runner.shutdown()


def test_multiprocess_runner_reuse_across_batches():
    runner = MultiprocessTaskRunner(max_workers=2)
    runner.submit(sample_task, 1)
    runner.wait()
    assert runner.active_tasks == 0

    # Submit second batch - should work and not raise shutdown error
    runner.submit(sample_task, 2)
    runner.wait()
    assert runner.active_tasks == 0
    runner.shutdown()


def test_multiprocess_runner_propagates_exception():
    runner = MultiprocessTaskRunner(max_workers=2)
    runner.submit(failing_task)
    with pytest.raises(ValueError, match="task failure"):
        runner.wait()
    runner.shutdown()


def test_multiprocess_runner_shutdown():
    runner = MultiprocessTaskRunner(max_workers=2)
    runner.submit(sample_task, 1)
    runner.shutdown()
    with pytest.raises(RuntimeError):
        runner.submit(sample_task, 2)
    runner.wait()


def test_multiprocess_runner_custom_context():
    runner = MultiprocessTaskRunner(max_workers=1, mp_context="spawn")
    runner.submit(sample_task, 1)
    runner.wait()
    assert runner.active_tasks == 0
    runner.shutdown()

