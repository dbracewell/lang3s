"""Single-subprocess import and lazy-loading check across all backend packages.

Runs once in a fresh Python process with a missing ``ROOT_DIR`` and no ``.env``:
1. Verifies lightweight entrypoints do not pull in heavy ML/DB libraries.
2. Verifies every module across ``core``, ``ml``, ``nlp``, ``services``, and ``training`` imports cleanly.
"""

import json
import os
import subprocess
import sys
from pathlib import Path

PACKAGES_DIR = Path(__file__).resolve().parents[2]
PACKAGES = ("core", "ml", "nlp", "services", "training")

LIGHTWEIGHT_CHECKS: list[tuple[str, list[str]]] = [
    ("lang3s.nlp", ["gliner", "spacy", "transformers", "torch"]),
    ("lang3s.nlp.ontology", ["gliner", "spacy", "transformers", "torch"]),
    ("lang3s.nlp.pipeline.topic", ["numpy", "sklearn", "hnswlib", "pydantic_ai", "torch", "spacy"]),
    ("lang3s.ml.cluster.base", ["sklearn", "umap"]),
    ("lang3s.services.db", ["gliner", "spacy", "transformers", "torch"]),
    ("lang3s.services.domain.analytics", ["ibis", "duckdb"]),
]

_IMPORT_SCRIPT = """
import importlib, json, sys
payload = json.load(sys.stdin)
leaks = {}
for mod, forbidden in payload["lightweight"]:
    importlib.import_module(mod)
    found = [f for f in forbidden if f in sys.modules]
    if found:
        leaks[mod] = found

failures = {}
for name in payload["modules"]:
    try:
        importlib.import_module(name)
    except BaseException as exc:
        failures[name] = f"{type(exc).__name__}: {exc}"

print("@@RESULT@@" + json.dumps({"leaks": leaks, "failures": failures}))
"""


def _discover_all_modules() -> list[str]:
    modules: list[str] = []
    for pkg in PACKAGES:
        src_root = PACKAGES_DIR / pkg / "src" / "lang3s" / pkg
        for path in sorted(src_root.rglob("*.py")):
            if path.name == "__main__.py" or "__pycache__" in path.parts:
                continue
            parts = path.relative_to(src_root.parent.parent).with_suffix("").parts
            if parts[-1] == "__init__":
                parts = parts[:-1]
            modules.append(".".join(parts))
    return modules


def test_workspace_imports_cleanly_and_lightweight_modules_stay_lazy(tmp_path: Path):
    env = dict(os.environ)
    env.pop("LANG3S_ENV_FILE", None)
    env["ROOT_DIR"] = str(tmp_path / "does-not-exist")
    workdir = tmp_path / "cwd"
    workdir.mkdir()
    payload = {"lightweight": LIGHTWEIGHT_CHECKS, "modules": _discover_all_modules()}
    proc = subprocess.run(
        [sys.executable, "-c", _IMPORT_SCRIPT],
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        env=env,
        cwd=workdir,
        timeout=300,
    )
    marker = [line for line in proc.stdout.splitlines() if line.startswith("@@RESULT@@")]
    assert marker, f"import subprocess crashed (exit {proc.returncode}):\n{proc.stderr[-4000:]}"
    result = json.loads(marker[-1].removeprefix("@@RESULT@@"))
    assert result["leaks"] == {}, f"lightweight modules pulled in heavy deps: {result['leaks']}"
    assert result["failures"] == {}, "modules failed to import:\n" + "\n".join(
        f"  {m}: {e}" for m, e in result["failures"].items()
    )
