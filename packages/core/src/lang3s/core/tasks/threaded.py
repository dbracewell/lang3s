from typing import Callable

from .core import TaskRunner


class ThreadedTaskRunner(TaskRunner):
    def __init__(self, max_workers: int | None = None):
        from concurrent.futures import ThreadPoolExecutor

        self.executor = ThreadPoolExecutor(max_workers=max_workers)

    def submit(self, task: Callable[..., None], *args, **kwargs) -> None:
        self.executor.submit(task, *args, **kwargs)

    def shutdown(self) -> None:
        if self.executor._shutdown:
            return
        self.executor.shutdown(wait=False)

    def wait(self) -> None:
        if self.executor._shutdown:
            return
        self.executor.shutdown(wait=True)

    @property
    def active_tasks(self) -> int:
        return len(self.executor._threads)
