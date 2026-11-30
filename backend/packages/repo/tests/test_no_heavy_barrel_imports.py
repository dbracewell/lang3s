"""Story 049: no backend file imports a name from the ``lang3s.nlp.pipeline`` or ``lang3s.ml.cluster`` package itself.

Callers import from the module that defines a name (``from lang3s.nlp.pipeline.core import build_pipeline``,
``import lang3s.nlp.pipeline.core as pipeline_core``), never from the package ``__init__`` (``from lang3s.nlp.pipeline
import X`` or a relative ``from .. import X`` that resolves to it), and never from a ``lang3s.ml.cluster._*`` module.
Every ``.py`` file under ``backend/packages/*/src`` and ``backend/packages/*/tests`` is parsed with ``ast``; relative
imports in ``src`` are resolved against the file's own package.
"""

import ast
from collections.abc import Iterator
from pathlib import Path

import pytest

# tests -> repo -> packages
PACKAGES_DIR = Path(__file__).resolve().parents[2]
BARREL_PACKAGES = {"lang3s.nlp.pipeline", "lang3s.ml.cluster"}
PRIVATE_CLUSTER_PREFIX = "lang3s.ml.cluster._"
SKIPPED_DIRS = {"__pycache__", ".venv"}


def _python_files() -> Iterator[Path]:
    for root_name in ("src", "tests"):
        for root in sorted(PACKAGES_DIR.glob(f"*/{root_name}")):
            for path in sorted(root.rglob("*.py")):
                if SKIPPED_DIRS.intersection(path.relative_to(root).parts):
                    continue
                yield path


def _package_of(path: Path) -> str | None:
    """Dotted package that holds ``path`` when it lives under a ``src`` root, else ``None``."""
    parts = path.relative_to(PACKAGES_DIR).parts
    # parts: (<pkg>, "src", "lang3s", ..., "<file>.py")
    if len(parts) < 3 or parts[1] != "src":
        return None
    return ".".join(parts[2:-1]) or None


def _resolve_from(node: ast.ImportFrom, package: str | None) -> str | None:
    if node.level == 0:
        return node.module
    if package is None:
        return None
    base = package.split(".")
    if node.level - 1 > len(base) - 1:
        return None
    base = base[: len(base) - (node.level - 1)]
    return ".".join(base + ([node.module] if node.module else []))


def _is_private_cluster(module: str) -> bool:
    return module.startswith(PRIVATE_CLUSTER_PREFIX)


def _violations_in_source(source: str, label: str, package: str | None = None) -> list[str]:
    tree = ast.parse(source, filename=label)
    hits: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            module = _resolve_from(node, package)
            if module is None:
                continue
            names = ", ".join(alias.name for alias in node.names)
            if module in BARREL_PACKAGES:
                hits.append(f"{label}:{node.lineno} from {module} import {names} (package __init__)")
            elif _is_private_cluster(module):
                hits.append(f"{label}:{node.lineno} from {module} import {names} (private cluster module)")
        elif isinstance(node, ast.Import):
            for alias in node.names:
                if _is_private_cluster(alias.name):
                    hits.append(f"{label}:{node.lineno} import {alias.name} (private cluster module)")
    return hits


def _violations(path: Path) -> list[str]:
    return _violations_in_source(
        path.read_text(encoding="utf-8"), str(path.relative_to(PACKAGES_DIR)), _package_of(path)
    )


@pytest.mark.parametrize(
    ("source", "package"),
    [
        ("from lang3s.nlp.pipeline import build_pipeline", None),
        ("from lang3s.nlp.pipeline import Pipeline, PipelineStep", None),
        ("from lang3s.nlp.pipeline import (\n    ner_pipeline_step,\n    heavy_tagger_step,\n)", None),
        ("from lang3s.nlp.pipeline import core as pipeline_core", None),
        ("from lang3s.nlp.pipeline import coref", None),
        ("def f():\n    from lang3s.nlp.pipeline import ner_pipeline_step\n", None),
        ("from lang3s.ml.cluster import Cluster", None),
        ("from lang3s.ml.cluster import DefaultOnlineClusterer, ReducedCentroidCluster", None),
        ("from lang3s.ml.cluster import online", None),
        ("from lang3s.ml.cluster import _base", None),
        ("from lang3s.ml.cluster._online import DefaultOnlineClusterer", None),
        ("from lang3s.ml.cluster._base import Cluster", None),
        ("import lang3s.ml.cluster._base", None),
        ("import lang3s.ml.cluster._offline as offline", None),
        ("from .. import build_pipeline", "lang3s.nlp.pipeline.heavy_tagger"),
        ("from . import ner", "lang3s.nlp.pipeline"),
        ("from ... import Pipeline", "lang3s.nlp.pipeline.coref.inner"),
        ("from . import Cluster", "lang3s.ml.cluster"),
        ("from ._base import Cluster", "lang3s.ml.cluster"),
        ("from .._online import DefaultOnlineClusterer", "lang3s.ml.cluster.sub"),
    ],
)
def test_scanner_flags_barrel_and_private_cluster_imports(source: str, package: str | None):
    assert _violations_in_source(source, "snippet.py", package)


@pytest.mark.parametrize(
    ("source", "package"),
    [
        ("from lang3s.nlp.pipeline.core import build_pipeline", None),
        ("import lang3s.nlp.pipeline.core", None),
        ("import lang3s.nlp.pipeline.core as pipeline_core", None),
        ("from lang3s.nlp.pipeline.heavy_tagger import heavy_tagger_step", None),
        ("from lang3s.nlp.pipeline.coref import coref_pipeline_step", None),
        ("from lang3s.nlp.pipeline.topic import model as model_module", None),
        ("from lang3s.nlp.pipeline.typedefs import Pipeline, PipelineStep", None),
        ("from lang3s.ml.cluster.base import Cluster", None),
        ("from lang3s.ml.cluster.online import DefaultOnlineClusterer", None),
        ("import lang3s.ml.cluster.offline", None),
        ("from lang3s.nlp.pipeline_extra import build_pipeline", None),
        ("from lang3s.ml.clustering import _base", None),
        ("from lang3s.nlp import pipeline", None),
        ("from .base import Cluster", "lang3s.ml.cluster"),
        ("from ..typedefs import PipelineStep", "lang3s.nlp.pipeline.heavy_tagger"),
        ("from . import task", "lang3s.nlp.pipeline.heavy_tagger"),
        ("from .core import build_pipeline", "lang3s.nlp.pipeline"),
        ("from . import main", "lang3s.services.db"),
        ("from .. import build_pipeline", None),
    ],
)
def test_scanner_ignores_module_and_unrelated_imports(source: str, package: str | None):
    assert _violations_in_source(source, "snippet.py", package) == []


def test_package_of_resolves_src_files_and_skips_tests():
    nlp_src = PACKAGES_DIR / "nlp" / "src" / "lang3s" / "nlp"
    assert _package_of(nlp_src / "pipeline" / "heavy_tagger" / "__init__.py") == "lang3s.nlp.pipeline.heavy_tagger"
    assert _package_of(nlp_src / "pipeline" / "core.py") == "lang3s.nlp.pipeline"
    assert _package_of(PACKAGES_DIR / "nlp" / "tests" / "test_doc_builder.py") is None


def test_scan_covers_src_and_tests_of_several_packages():
    files = list(_python_files())
    assert Path(__file__).resolve() in files
    covered = {path.relative_to(PACKAGES_DIR).parts[:2] for path in files}
    for pkg in ("core", "ml", "nlp", "services"):
        assert (pkg, "src") in covered, f"scan misses packages/{pkg}/src"
        assert (pkg, "tests") in covered, f"scan misses packages/{pkg}/tests"
    assert not any(SKIPPED_DIRS.intersection(path.parts) for path in files)


def test_no_backend_file_imports_from_heavy_barrels_or_private_cluster_modules():
    # AC6: every backend source and test file imports pipeline steps and clusterers from their own modules.
    violations = [hit for path in _python_files() for hit in _violations(path)]
    assert not violations, "Barrel or private cluster imports found:\n" + "\n".join(violations)
