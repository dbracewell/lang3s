import sys

import pytest


def pytest_collectstart(collector: pytest.Collector) -> None:
    # Every backend package has a tests/test_imports.py (story 001). The tests folders are rootless, so pytest's
    # default prepend import mode imports each one as the top-level module ``test_imports``. Drop the previous
    # package's copy from sys.modules right before this one is imported so collection doesn't hit a mismatch.
    if isinstance(collector, pytest.Module) and collector.path.name == "test_imports.py":
        sys.modules.pop("test_imports", None)
