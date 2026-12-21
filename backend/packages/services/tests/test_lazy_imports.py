"""Fresh-subprocess lazy-import checks for lightweight `lang3s.services` modules."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

_LOADED_SCRIPT = """
import importlib, json, sys
importlib.import_module(sys.argv[1])
watch = json.loads(sys.argv[2])
print("@@RESULT@@" + json.dumps([m for m in watch if m in sys.modules]))
"""


def _loaded_after_import(tmp_path: Path, module: str, watch: list[str]) -> list[str]:
    env = dict(os.environ)
    env["ROOT_DIR"] = str(tmp_path / "does-not-exist")
    env.pop("LANG3S_ENV_FILE", None)
    workdir = tmp_path / "cwd"
    workdir.mkdir(exist_ok=True)
    proc = subprocess.run(
        [sys.executable, "-c", _LOADED_SCRIPT, module, json.dumps(watch)],
        capture_output=True,
        text=True,
        env=env,
        cwd=workdir,
        timeout=120,
    )
    assert proc.returncode == 0, f"import {module} exited {proc.returncode}:\n{proc.stderr[-4000:]}"
    marker = [line for line in proc.stdout.splitlines() if line.startswith("@@RESULT@@")]
    assert marker, f"import {module} printed no result:\n{proc.stderr[-4000:]}"
    return json.loads(marker[-1].removeprefix("@@RESULT@@"))


@pytest.mark.parametrize(
    ("module", "forbidden"),
    [
        ("lang3s.services.db", ["gliner", "spacy", "transformers", "torch"]),
        ("lang3s.services.domain.topic.reset", ["numpy", "sklearn", "hnswlib", "pydantic_ai", "torch", "spacy"]),
        ("lang3s.services.domain.analytics", ["ibis", "duckdb"]),
        ("lang3s.services.domain.analytics.schemas", ["ibis", "duckdb"]),
    ],
)
def test_lightweight_services_module_loads_no_heavy_libraries(tmp_path: Path, module: str, forbidden: list[str]):
    leaked = _loaded_after_import(tmp_path, module, forbidden)
    assert leaked == [], f"importing {module} loaded: {leaked}"
