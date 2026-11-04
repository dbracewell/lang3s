import multiprocessing
from concurrent.futures import Future, ProcessPoolExecutor, wait
from multiprocessing.context import BaseContext
from typing import Callable

from .core import TaskRunner


class MultiprocessTaskRunner(TaskRunner):
    def __init__(
        self,
        max_workers: int | None = None,
        mp_context: BaseContext | str | None = None,
    ):
        if isinstance(mp_context, str):
            mp_context = multiprocessing.get_context(mp_context)
        self.executor = ProcessPoolExecutor(max_workers=max_workers, mp_context=mp_context)
        self.futures: list[Future] = []
        self._shutdown = False

    def submit(self, task: Callable[..., None], *args, **kwargs) -> None:
        if self._shutdown:
            raise RuntimeError("Cannot schedule new futures after shutdown")
        self.futures.append(self.executor.submit(task, *args, **kwargs))

    def shutdown(self) -> None:
        if self._shutdown:
            return
        self._shutdown = True
        self.executor.shutdown(wait=False)
        self.futures.clear()

    def wait(self) -> None:
        if not self.futures:
            if self._shutdown:
                self.executor.shutdown(wait=True)
            return

        wait(self.futures)
        try:
            for f in self.futures:
                f.result()
        finally:
            self.futures.clear()
            if self._shutdown:
                self.executor.shutdown(wait=True)

    @property
    def active_tasks(self) -> int:
        return sum(1 if f.running() else 0 for f in self.futures)
