"""Snapshot generations of the analytics data directory.

``<root>/CURRENT`` holds the name of the current generation (``gen-`` followed by four or more digits, for example
``gen-0003``), and analytics reads only ``<root>/<gen>/annotations/``. ``CURRENT`` is only ever replaced with
``os.replace`` of a fully written temporary file, so a reader sees either the old or the new name, never a partial
one. A root without ``CURRENT`` uses the layout from before generations, with ``annotations/`` at the root.
"""

import os
import re
import tempfile
from pathlib import Path

from lang3s.core import get_logger

logger = get_logger(__name__)

CURRENT_FILE = "CURRENT"
"""Name of the file in the analytics data directory that holds the current generation's name."""

DOCUMENTS_DIR = "documents"
"""Directory under each job (or rebuild) directory that holds the document snapshot files (from story 076)."""

SENTENCES_DIR = "sentences"
"""Directory under each job (or rebuild) directory that holds the sentence snapshot files (from story 076)."""

TOPICS_DIR = "topics"
"""Entry in each generation directory that holds its corpus-wide sentence topic files (from story 078).

It is a symlink to a hidden ``.topics-<uuid>/`` directory of the same generation, so the whole set of topic files is
replaced by swapping the link (see ``snapshots.replace_topics_dir``).
"""

KB_DIR = "kb"
"""Subdirectory in each generation holding Knowledge Base analytics Parquet snapshots (from story 163)."""

KB_ENTITIES_DIR = "entities"
"""Symlink under ``<gen>/kb/`` pointing to ``.kb-entities-<uuid>/`` (or ``kb-entities-<uuid>/`` from a rebuild)."""

KB_MENTIONS_DIR = "mentions"
"""Directory/symlink under ``<gen>/kb/`` holding per-job ``job-<id>/*.parquet`` or ``rebuild/*.parquet`` files."""

_GENERATION_PATTERN = re.compile(r"gen-[0-9]{4,}")


def _is_generation_name(name: str) -> bool:
    return _GENERATION_PATTERN.fullmatch(name) is not None


def generation_number(name: str) -> int:
    """Return the number of generation ``name`` (``gen-0012`` is 12).

    Raises:
        ValueError: If ``name`` is not ``gen-`` followed by four or more digits.
    """
    if not _is_generation_name(name):
        raise ValueError(f"invalid generation name {name!r}")
    return int(name.removeprefix("gen-"))


def generation_name(number: int) -> str:
    """Return the name of generation ``number``, zero-padded to at least four digits (12 is ``gen-0012``)."""
    return f"gen-{number:04d}"


def list_generations(root: Path) -> list[str]:
    """Return the names of the generation directories in ``root``, in numeric order. Other entries are ignored."""
    if not root.is_dir():
        return []
    names = [p.name for p in root.iterdir() if _is_generation_name(p.name) and p.is_dir()]
    return sorted(names, key=generation_number)


def next_generation_name(root: Path) -> str:
    """Return the name after the highest existing generation directory (``gen-0001`` when there is none)."""
    existing = list_generations(root)
    return generation_name(generation_number(existing[-1]) + 1 if existing else 1)


def read_current(root: Path) -> str | None:
    """Read ``<root>/CURRENT`` once and return the generation name it holds.

    Returns:
        The stripped name, or ``None`` when ``CURRENT`` is missing (not logged), or is unreadable (a directory, not
        permitted, or not UTF-8) or does not hold a valid generation name (logged as an error).
    """
    try:
        content = (root / CURRENT_FILE).read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    except (IsADirectoryError, PermissionError, UnicodeDecodeError) as exc:
        logger.error("Cannot read analytics %s file in %s: %s", CURRENT_FILE, root, type(exc).__name__)
        return None
    name = content.strip()
    if not _is_generation_name(name):
        logger.error("Ignoring invalid analytics %s file in %s", CURRENT_FILE, root)
        return None
    return name


def write_current(root: Path, name: str) -> None:
    """Atomically point ``<root>/CURRENT`` at generation ``name``.

    The name is written to a temporary file in ``root``, flushed to disk, and moved onto ``CURRENT`` with
    ``os.replace``. The file is UTF-8 with mode ``0o644``.

    Raises:
        ValueError: If ``name`` is not ``gen-`` followed by four or more digits. Nothing is written.
    """
    if not _is_generation_name(name):
        raise ValueError(f"invalid generation name {name!r}")
    fd, tmp_name = tempfile.mkstemp(prefix=f".{CURRENT_FILE}.", suffix=".tmp", dir=root)
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            os.fchmod(f.fileno(), 0o644)
            f.write(f"{name}\n")
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_path, root / CURRENT_FILE)
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise


def current_annotations_dir(root: Path) -> Path | None:
    """Return the ``annotations/`` directory that analytics reads, reading ``CURRENT`` once.

    Returns:
        ``<root>/annotations`` when there is no ``CURRENT``; ``<root>/<gen>/annotations`` when ``CURRENT`` names an
        existing generation directory; otherwise ``None`` (logged as an error). Never a path outside ``root``.
    """
    if not (root / CURRENT_FILE).exists():
        return root / "annotations"
    name = read_current(root)
    if name is None:
        return None
    generation = root / name
    if not generation.is_dir():
        logger.error("Analytics %s names missing generation directory %s", CURRENT_FILE, name)
        return None
    return generation / "annotations"


def current_generation_dir(root: Path) -> Path | None:
    """Return the current generation's directory, reading ``CURRENT`` once.

    Returns:
        ``<root>/<gen>`` when ``CURRENT`` names an existing generation directory; otherwise ``None`` (a missing
        ``CURRENT`` is not logged, an invalid one or a missing generation directory is logged as an error).
    """
    name = read_current(root)
    if name is None:
        return None
    generation = root / name
    if not generation.is_dir():
        logger.error("Analytics %s names missing generation directory %s", CURRENT_FILE, name)
        return None
    return generation
