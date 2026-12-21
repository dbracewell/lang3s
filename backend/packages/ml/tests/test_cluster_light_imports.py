"""Fresh-subprocess lazy-import checks for `lang3s.ml.cluster`."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

_LEAK_SCRIPT = """
import importlib, json, sys
importlib.import_module(sys.argv[1])
watched = json.loads(sys.argv[2])
print("@@RESULT@@" + json.dumps([m for m in watched if m in sys.modules]))
"""


def _leaked_modules(module: str, watched: list[str], tmp_path: Path) -> list[str]:
    env = dict(os.environ)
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
        timeout=120,
    )
    marker = [line for line in proc.stdout.splitlines() if line.startswith("@@RESULT@@")]
    assert proc.returncode == 0 and marker, (
        f"import of {module} failed (exit {proc.returncode}):\n{proc.stderr[-4000:]}"
    )
    return json.loads(marker[-1].removeprefix("@@RESULT@@"))


@pytest.mark.parametrize(
    ("module", "forbidden"),
    [
        ("lang3s.ml.cluster.base", ["sklearn", "umap"]),
        ("lang3s.ml.cluster.online", ["umap"]),
    ],
)
def test_cluster_module_loads_no_unused_heavy_libraries(tmp_path: Path, module: str, forbidden: list[str]):
    leaked = _leaked_modules(module, forbidden, tmp_path)
    assert leaked == [], f"importing {module} loaded: {leaked}"
