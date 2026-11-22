"""Story 012: importing the database CLI module does not load the NLP model libraries.

The check runs in a fresh subprocess so modules already imported by pytest or other tests can't hide a leak.
"""

import json
import os
import subprocess
import sys
from pathlib import Path

HEAVY_MODULES = ["gliner", "spacy", "transformers", "torch"]

# Imports the module named in argv[1], then prints a JSON list of the heavy modules that ended up in sys.modules.
_LEAK_SCRIPT = """
import importlib, json, sys
importlib.import_module(sys.argv[1])
heavy = json.loads(sys.argv[2])
print("@@RESULT@@" + json.dumps([m for m in heavy if m in sys.modules]))
"""


def test_importing_services_db_does_not_load_model_libraries(tmp_path: Path):
    """AC2: a fresh `import lang3s.services.db` leaves gliner, spacy, transformers and torch unloaded."""
    # Isolate from host config: ROOT_DIR points at a missing directory, no env-file override, no .env in cwd.
    env = dict(os.environ)
    env["ROOT_DIR"] = str(tmp_path / "does-not-exist")
    env.pop("LANG3S_ENV_FILE", None)
    workdir = tmp_path / "cwd"
    workdir.mkdir()
    proc = subprocess.run(
        [sys.executable, "-c", _LEAK_SCRIPT, "lang3s.services.db", json.dumps(HEAVY_MODULES)],
        capture_output=True,
        text=True,
        env=env,
        cwd=workdir,
        timeout=120,
    )
    assert proc.returncode == 0, f"import subprocess exited {proc.returncode}:\n{proc.stderr[-4000:]}"
    marker = [line for line in proc.stdout.splitlines() if line.startswith("@@RESULT@@")]
    assert marker, f"import subprocess printed no result:\n{proc.stderr[-4000:]}"
    leaked = json.loads(marker[-1].removeprefix("@@RESULT@@"))
    assert leaked == [], f"import lang3s.services.db loaded model libraries: {leaked}"
