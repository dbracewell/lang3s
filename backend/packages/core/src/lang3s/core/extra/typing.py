"""Typing protocols and metaclass primitives.

Defines core structural typing protocols (such as `ShutdownEvent`) and advanced
metaclasses (such as the thread-safe `SingletonMeta`).
"""

from threading import RLock
from typing import Any, Protocol


class ShutdownEvent(Protocol):
    """Structural subtyping protocol for cooperative shutdown notification events.

    Compatible with `threading.Event`, `multiprocessing.Event`, and similar flags.
    """

    def is_set(self) -> bool:
        """Check whether the shutdown signal has been triggered.

        Returns:
            True if the event has been signaled, False otherwise.
        """
        ...

    def set(self) -> None:
        """Signal the shutdown event to notify listening workers or threads."""
        ...


class SingletonMeta(type):
    """Thread-safe Singleton metaclass implementing the Double-Checked Locking pattern.

    Each class utilizing `SingletonMeta` maintains its own dedicated reentrant lock
    (`RLock`) and single instance reference `_instance`.
    """

    def __init__(cls, name: str, bases: tuple[type, ...], dct: dict[str, Any]) -> None:
        """Initialize the class object and attach an instance holder and lock.

        Args:
            name: Name of the class being created.
            bases: Base classes of the class being created.
            dct: Class attributes and methods dictionary.
        """
        super().__init__(name, bases, dct)
        cls._instance = None
        cls._lock = RLock()

    def __call__(cls, *args: Any, **kwargs: Any) -> Any:
        """Retrieve the existing singleton instance or instantiate it thread-safely.

        Uses double-checked locking: the first check is lock-free for fast path
        reads, followed by acquiring `_lock` and checking again before instantiating.

        Args:
            *args: Positional arguments forwarded to `__init__` on first creation.
            **kwargs: Keyword arguments forwarded to `__init__` on first creation.

        Returns:
            The single shared instance of the class.
        """
        if cls._instance is None:
            with cls._lock:
                if cls._instance is None:
                    cls._instance = super().__call__(*args, **kwargs)
        return cls._instance
