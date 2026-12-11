"""Remove the analytics data files when every document is deleted."""

import shutil
from pathlib import Path

from .generations import CURRENT_FILE


def clear_analytics_data(root: Path) -> None:
    """Remove every entry under ``root``, keeping ``root`` itself. Symlinks are removed, never followed.

    ``CURRENT`` is removed first, so readers never see it pointing at a half-deleted generation. A missing ``root`` is a
    no-op.
    """
    if not root.is_dir():
        return
    (root / CURRENT_FILE).unlink(missing_ok=True)
    for entry in root.iterdir():
        if entry.is_dir() and not entry.is_symlink():
            shutil.rmtree(entry)
        else:
            entry.unlink()
