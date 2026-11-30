"""Story 048: the services package never imports private ``lang3s.core.schema`` modules."""

import ast
from pathlib import Path

import pytest

SERVICES_DIR = Path(__file__).resolve().parents[1]
PRIVATE_MODULES = {"lang3s.core.schema._job", "lang3s.core.schema._file"}
SKIPPED_DIRS = {"__pycache__", ".venv"}


def _python_files(root: Path):
    for path in sorted(root.rglob("*.py")):
        if SKIPPED_DIRS.intersection(path.relative_to(root).parts):
            continue
        yield path


def _is_private_module(module: str | None) -> bool:
    # module is None for relative imports such as ``from . import x``.
    if module is None:
        return False
    return module in PRIVATE_MODULES or any(module.startswith(f"{m}.") for m in PRIVATE_MODULES)


def _private_imports_in_source(source: str, label: str) -> list[str]:
    tree = ast.parse(source, filename=label)
    hits: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.level == 0 and _is_private_module(node.module):
            hits.append(f"{label}:{node.lineno} from {node.module} import ...")
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module == "lang3s.core.schema":
            for alias in node.names:
                if f"lang3s.core.schema.{alias.name}" in PRIVATE_MODULES:
                    hits.append(f"{label}:{node.lineno} from {node.module} import {alias.name}")
        elif isinstance(node, ast.Import):
            for alias in node.names:
                if _is_private_module(alias.name):
                    hits.append(f"{label}:{node.lineno} import {alias.name}")
    return hits


def _private_imports(path: Path) -> list[str]:
    return _private_imports_in_source(path.read_text(encoding="utf-8"), str(path.relative_to(SERVICES_DIR)))


@pytest.mark.parametrize(
    "source",
    [
        "from lang3s.core.schema._job import X",
        "from lang3s.core.schema._file import Y",
        "from lang3s.core.schema._job.sub import z",
        "from lang3s.core.schema import _job",
        "from lang3s.core.schema import _file as f",
        "import lang3s.core.schema._job",
        "import lang3s.core.schema._file as f",
        "import lang3s.core.schema._job.sub",
    ],
)
def test_scanner_flags_private_imports(source: str):
    assert _private_imports_in_source(source, "snippet.py")


@pytest.mark.parametrize(
    "source",
    [
        "from lang3s.core.schema import MAX_ANNOTATE_FILES_PER_REQUEST",
        "from lang3s.core.schema import Job, File",
        "import lang3s.core.schema",
        "from lang3s.core import schema",
        "from lang3s.core.schema_extra import _job",
        "from . import _job",
    ],
)
def test_scanner_ignores_public_and_unrelated_imports(source: str):
    assert _private_imports_in_source(source, "snippet.py") == []


def test_scan_covers_services_src_and_tests():
    files = list(_python_files(SERVICES_DIR))
    assert Path(__file__).resolve() in files
    assert any("src" in p.relative_to(SERVICES_DIR).parts for p in files)


def test_services_do_not_import_private_core_schema_modules():
    # AC3: no file under backend/packages/services/ imports _job or _file.
    violations = [hit for path in _python_files(SERVICES_DIR) for hit in _private_imports(path)]
    assert not violations, "Private lang3s.core.schema imports found:\n" + "\n".join(violations)
