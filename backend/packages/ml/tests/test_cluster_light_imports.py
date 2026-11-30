"""Story 049: the ``lang3s.ml.cluster`` modules are public and importing one loads only the libraries it uses.

The leak checks run in a fresh subprocess (``ROOT_DIR`` pointing at a missing directory, a working directory without
``.env``) so modules already imported by pytest or other tests can't hide a leak.
"""

import ast
import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

CLUSTER_INIT = Path(__file__).resolve().parents[1] / "src" / "lang3s" / "ml" / "cluster" / "__init__.py"
PUBLIC_NAMES = ["base", "hierarchical", "offline", "online"]
FORMER_CLUSTER_EXPORTS = [
    "Cluster",
    "ClusterNode",
    "DivisiveKMeans",
    "DefaultOfflineClusterer",
    "DefaultOnlineClusterer",
    "ReducedCentroidCluster",
]

# Imports the module named in argv[1], then prints a JSON list of the modules in argv[2] that ended up in sys.modules.
_LEAK_SCRIPT = """
import importlib, json, sys
importlib.import_module(sys.argv[1])
watched = json.loads(sys.argv[2])
print("@@RESULT@@" + json.dumps([m for m in watched if m in sys.modules]))
"""


def _leaked_modules(module: str, watched: list[str], tmp_path: Path) -> list[str]:
    env = dict(os.environ)
    # A relative LANG3S_ENV_FILE (e.g. `../.env` from `pnpm uv`) does not resolve from the temp cwd below.
    env.pop("LANG3S_ENV_FILE", None)
    env["ROOT_DIR"] = str(tmp_path / "does-not-exist")
    workdir = tmp_path / "cwd"
    workdir.mkdir()
    proc = subprocess.run(
        [sys.executable, "-c", _LEAK_SCRIPT, module, json.dumps(watched)],
        capture_output=True,
        text=True,
        env=env,
        cwd=workdir,
        timeout=600,
    )
    marker = [line for line in proc.stdout.splitlines() if line.startswith("@@RESULT@@")]
    assert proc.returncode == 0 and marker, (
        f"import of {module} failed (exit {proc.returncode}, marker found: {bool(marker)}):\n"
        f"--- stdout ---\n{proc.stdout[-2000:]}\n--- stderr ---\n{proc.stderr[-4000:]}"
    )
    return json.loads(marker[-1].removeprefix("@@RESULT@@"))


# --- AC4: modules drop their leading underscore and the package re-exports nothing ---------------------------------


@pytest.mark.parametrize("name", PUBLIC_NAMES)
def test_public_cluster_module_exists(name: str):
    assert importlib.util.find_spec(f"lang3s.ml.cluster.{name}") is not None, f"lang3s.ml.cluster.{name} is missing"


@pytest.mark.parametrize("name", PUBLIC_NAMES)
def test_private_cluster_module_is_gone(name: str):
    assert importlib.util.find_spec(f"lang3s.ml.cluster._{name}") is None, f"lang3s.ml.cluster._{name} still exists"


def _is_docstring(stmt: ast.stmt) -> bool:
    return isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Constant) and isinstance(stmt.value.value, str)


def test_cluster_init_has_no_imports_or_all():
    tree = ast.parse(CLUSTER_INIT.read_text(encoding="utf-8"), filename=str(CLUSTER_INIT))
    imports = [f"line {n.lineno}" for n in ast.walk(tree) if isinstance(n, (ast.Import, ast.ImportFrom))]
    assert imports == [], f"lang3s/ml/cluster/__init__.py still imports at {imports}"
    other = [f"line {s.lineno}: {type(s).__name__}" for s in tree.body if not _is_docstring(s)]
    assert other == [], f"lang3s/ml/cluster/__init__.py should hold at most a docstring, found {other}"


def test_cluster_init_defines_no_all_at_runtime():
    import lang3s.ml.cluster as cluster_pkg

    assert not hasattr(cluster_pkg, "__all__")
    # Submodules (``base``, ``online``, ...) become attributes once imported; only the former re-exports are checked.
    # ``hasattr`` (not ``vars``) also catches lazy re-exports through a module-level ``__getattr__``.
    exposed = [name for name in FORMER_CLUSTER_EXPORTS if hasattr(cluster_pkg, name)]
    assert exposed == [], f"lang3s.ml.cluster still exposes {exposed}"


# --- AC5: base loads neither scikit-learn nor umap; online does not load umap ---------------------------------------


def test_base_import_does_not_load_sklearn_or_umap(tmp_path: Path):
    leaked = _leaked_modules("lang3s.ml.cluster.base", ["sklearn", "umap"], tmp_path)
    assert leaked == [], f"importing lang3s.ml.cluster.base loaded: {leaked}"


def test_online_import_does_not_load_umap(tmp_path: Path):
    leaked = _leaked_modules("lang3s.ml.cluster.online", ["umap"], tmp_path)
    assert leaked == [], f"importing lang3s.ml.cluster.online loaded: {leaked}"
