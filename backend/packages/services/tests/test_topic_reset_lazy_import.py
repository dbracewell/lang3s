"""Story 102-topic-worker-reset-on-delete-all, review fix C1: the topic reset helpers are cheap to import.

``lang3s.services.domain.topic.reset`` is imported by the text router to clear the topic model after a delete-all. It
needs only config, the Redis client, the task schemas and the reducer file name, so importing it must not load the
topic model's heavy libraries.

The import check runs in a fresh subprocess so modules already imported by pytest or other tests can't hide a leak.
"""

import json
import os
import subprocess
import sys
from pathlib import Path

HEAVY_MODULES = ["numpy", "sklearn", "hnswlib", "pydantic_ai", "torch", "spacy"]

_LOADED_SCRIPT = """
import importlib, json, sys
importlib.import_module(sys.argv[1])
watch = json.loads(sys.argv[2])
print("@@RESULT@@" + json.dumps([m for m in watch if m in sys.modules]))
"""


def _loaded_after_import(tmp_path: Path, module: str, watch: list[str]) -> list[str]:
    """Import ``module`` in a fresh interpreter and return which of ``watch`` ended up in ``sys.modules``."""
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


def test_c1_topic_reset_module_loads_no_heavy_library(tmp_path: Path):
    assert _loaded_after_import(tmp_path, "lang3s.services.domain.topic.reset", HEAVY_MODULES) == []
