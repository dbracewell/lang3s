import abc
from typing import Callable


class TaskRunner(abc.ABC):
    @abc.abstractmethod
    def submit(self, task: Callable[..., None], *args, **kwargs) -> None: ...

    @abc.abstractmethod
    def shutdown(self) -> None: ...

    @abc.abstractmethod
    def wait(self) -> None: ...

    @property
    @abc.abstractmethod
    def active_tasks(self) -> int: ...


class DefaultTaskRunner(TaskRunner):
    def submit(self, task: Callable[..., None], *args, **kwargs) -> None:
        task(*args, **kwargs)

    def shutdown(self) -> None:
        pass

    def wait(self) -> None:
        pass

    @property
    def active_tasks(self) -> int:
        return 0
