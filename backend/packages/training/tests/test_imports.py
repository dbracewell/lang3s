"""Story 001: every module in this package imports cleanly on a fresh checkout.

Each criterion-1 check runs in a subprocess whose ``ROOT_DIR`` points at a directory that does not exist
and whose working directory has no ``.env``, so a module that reads model files, a developer filestore,
or local settings at import time fails here.
"""

import json
import os
import subprocess
import sys
from pathlib import Path

PKG = "training"
SRC_ROOT = Path(__file__).resolve().parents[1] / "src" / "lang3s" / PKG
# Sanity check on discovery: modules that must be found, including ones in folders without __init__.py.
EXPECTED_MODULES = [
    "lang3s.training",
    "lang3s.training.event.build_frames",
    "lang3s.training.event.build_verb_ontology",
    "lang3s.training.coref.gender_counts",
    "lang3s.training.coref.dependency_paths",
    "lang3s.training.coref.seeds",
    "lang3s.training.coref.build_gender_data",
    "lang3s.training.coref.build_wiki_bio_corpus",
]

# Imports each module named on stdin and prints a JSON map of module name -> error for every one that raised.
_IMPORT_SCRIPT = """
import importlib, json, sys
failures = {}
for name in json.load(sys.stdin):
    try:
        importlib.import_module(name)
    except BaseException as exc:  # SystemExit and KeyboardInterrupt count as failures too
        failures[name] = f"{type(exc).__name__}: {exc}"
print("@@RESULT@@" + json.dumps(failures))
"""


def _discover_modules() -> list[str]:
    """Find every .py file under src/lang3s/PKG, including namespace folders without __init__.py."""
    modules: list[str] = []
    for path in sorted(SRC_ROOT.rglob("*.py")):
        if path.name == "__main__.py" or "__pycache__" in path.parts:
            continue
        parts = path.relative_to(SRC_ROOT.parent.parent).with_suffix("").parts
        if parts[-1] == "__init__":
            parts = parts[:-1]
        modules.append(".".join(parts))
    return modules


def _import_in_subprocess(modules: list[str], tmp_path: Path) -> dict[str, str]:
    env = dict(os.environ)
    # A relative LANG3S_ENV_FILE (e.g. `../.env` from `pnpm uv`) does not resolve from the temp cwd below.
    env.pop("LANG3S_ENV_FILE", None)
    env["ROOT_DIR"] = str(tmp_path / "does-not-exist")
    workdir = tmp_path / "cwd"
    workdir.mkdir()
    proc = subprocess.run(
        [sys.executable, "-c", _IMPORT_SCRIPT],
        input=json.dumps(modules),
        capture_output=True,
        text=True,
        env=env,
        cwd=workdir,
        timeout=900,
    )
    marker = [line for line in proc.stdout.splitlines() if line.startswith("@@RESULT@@")]
    assert marker, f"import subprocess crashed (exit {proc.returncode}):\n{proc.stderr[-4000:]}"
    return json.loads(marker[-1].removeprefix("@@RESULT@@"))


def test_discovery_finds_package_modules_and_skips_main():
    modules = _discover_modules()
    assert set(EXPECTED_MODULES) <= set(modules)
    assert not any(m.endswith(".__main__") for m in modules)


def test_every_module_imports_with_missing_root_dir(tmp_path: Path):
    """Each module imports with ROOT_DIR set to a missing directory; the failure lists every module that raised."""
    modules = _discover_modules()
    failures = _import_in_subprocess(modules, tmp_path)
    assert failures == {}, "modules failed to import:\n" + "\n".join(f"  {m}: {e}" for m, e in failures.items())
