"""Task registry for managing, loading, and caching multitask tagger heads."""

import threading
from typing import Dict, Iterable, Optional

from lang3s.core import config
from lang3s.core.extra.typing import SingletonMeta

from .task import Task


class TaskRegistry(metaclass=SingletonMeta):
    """Singleton registry of tagger tasks and their lazily loaded model heads.

    Allows dynamic registration, filtering by language and task subset, and
    lazy loading of PyTorch head weights from configured adapter directories.
    Loading and unloading are guarded by a lock so each task head is loaded at most once,
    even when several threads ask for the same unloaded task.
    """

    def __init__(self) -> None:
        """Initialize empty task storage and the lock that guards head loading."""
        self.registry: Dict[str, Task] = {}
        self._load_lock = threading.Lock()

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

        The head is loaded at most once under a lock and moved to the configured inference
        device. Concurrent callers for the same unloaded task wait and receive the same head.

        Args:
            task_name: Name of the registered task to load.

        Returns:
            The Task instance with its PyTorch `head` instantiated and weights loaded.

        Raises:
            ValueError: If the adapter directory for the task does not exist.
            FileNotFoundError, RuntimeError: If the head weights cannot be loaded. The task head
                stays None, so a later call can retry.
        """
        task = self.registry[task_name]

        if task.head is not None:
            return task

        with self._load_lock:
            if task.head is not None:
                return task

            path = config.adapters_dir / task.name
            if not path.exists():
                raise ValueError(f"{path} does not exist")

            task.load_model_head(path=path, device=config.tagger_inference_device)
        return task

    def unload_task(self, task_name: str) -> None:
        """Discard the loaded head for a registered task to free GPU/CPU memory.

        Args:
            task_name: Name of the task to unload.
        """
        task = self.registry[task_name]
        with self._load_lock:
            task.head = None
