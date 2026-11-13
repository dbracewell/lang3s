"""Task registry for managing, loading, and caching multitask tagger heads."""

from typing import Dict, Iterable, Optional

from lang3s.core import config
from lang3s.core.extra.typing import SingletonMeta

from .task import Task


class TaskRegistry(metaclass=SingletonMeta):
    """Singleton registry of tagger tasks and their lazily loaded model heads.

    Allows dynamic registration, filtering by language and task subset, and
    lazy loading of PyTorch head weights from configured adapter directories.
    """

    def __init__(self) -> None:
        """Initialize empty task storage."""
        self.registry: Dict[str, Task] = {}

    def register_task(self, task: Task) -> Task:
        """Register or replace a task by name.

        Args:
            task: Task definition instance.

        Returns:
            The registered Task instance.
        """
        self.registry[task.name] = task
        return task

    def list_tasks(
        self,
        language: Optional[str] = None,
        task_filter: Optional[Iterable[str]] = None,
    ) -> list[str]:
        """List task names matching the optional language and task filters.

        Args:
            language: Optional language code to filter tasks by language compatibility.
            task_filter: Optional subset of task names to select.

        Returns:
            List of matching registered task names.
        """
        if language is None and task_filter is None:
            return list(self.registry.keys())

        if task_filter is None:
            task_set = set(self.registry.keys())
        else:
            task_set = set(task_filter)

        if len(task_set) == 0:
            return []

        tasks = []

        for task_name, task_def in self.registry.items():
            in_task_set = task_name in task_set
            is_lang_match = (
                language is None or task_def.language is None or language.lower() == task_def.language.lower()
            )

            if in_task_set and is_lang_match:
                tasks.append(task_name)

        return tasks

    def load_task(self, task_name: str) -> Task:
        """Load a registered task head from its adapter directory if needed.

        Args:
            task_name: Name of the registered task to load.

        Returns:
            The Task instance with its PyTorch `head` instantiated and weights loaded.

        Raises:
            ValueError: If the adapter directory for the task does not exist.
        """
        task = self.registry[task_name]

        if task.head is not None:
            return task

        path = config.adapters_dir / task.name
        if not path.exists():
            raise ValueError(f"{path} does not exist")

        task.load_model_head(path=path)  # type:ignore
        return task

    def unload_task(self, task_name: str) -> None:
        """Discard the loaded head for a registered task to free GPU/CPU memory.

        Args:
            task_name: Name of the task to unload.
        """
        task = self.registry[task_name]
        task.head = None
