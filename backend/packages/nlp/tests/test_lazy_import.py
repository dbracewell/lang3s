"""Story 012: importing the ontology (or the bare package) does not load the NLP model libraries.

Each check runs in a fresh subprocess so modules already imported by pytest or other tests can't hide a leak.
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

# Prints whether lang3s.nlp.download_models is lang3s.nlp.download.download_models.
_IDENTITY_SCRIPT = """
import json
from lang3s.nlp import download_models
import lang3s.nlp
import lang3s.nlp.download
print("@@RESULT@@" + json.dumps({
    "same": download_models is lang3s.nlp.download.download_models,
    "attr_same": lang3s.nlp.download_models is lang3s.nlp.download.download_models,
}))
"""

# After a bare `import lang3s.nlp` (download_models never touched), prints the package __all__, whether
# download_models appears in dir(lang3s.nlp), and which heavy modules (JSON list in argv[1]) were loaded.
_PACKAGE_SURFACE_SCRIPT = """
import json, sys
import lang3s.nlp
all_names = list(lang3s.nlp.__all__)
in_dir = "download_models" in dir(lang3s.nlp)
heavy = json.loads(sys.argv[1])
print("@@RESULT@@" + json.dumps({
    "all": all_names,
    "in_dir": in_dir,
    "leaked": [m for m in heavy if m in sys.modules],
}))
"""

# Prints the exception type raised when reading an attribute lang3s.nlp does not define.
_UNKNOWN_ATTR_SCRIPT = """
import json
import lang3s.nlp
try:
    lang3s.nlp.definitely_not_a_real_attribute
    result = None
except AttributeError as exc:
    result = {"type": "AttributeError", "message": str(exc)}
except BaseException as exc:
    result = {"type": type(exc).__name__, "message": str(exc)}
print("@@RESULT@@" + json.dumps(result))
"""


def _isolated_env(tmp_path: Path) -> dict[str, str]:
    """Environment that points ROOT_DIR at a missing directory and drops any env-file override."""
    env = dict(os.environ)
    env["ROOT_DIR"] = str(tmp_path / "does-not-exist")
    env.pop("LANG3S_ENV_FILE", None)
    return env


def _workdir(tmp_path: Path) -> Path:
    """An empty working directory (no .env) for the subprocess."""
    workdir = tmp_path / "cwd"
    workdir.mkdir(exist_ok=True)
    return workdir


def _run_script(script: str, *args: str, tmp_path: Path) -> object:
    proc = subprocess.run(
        [sys.executable, "-c", script, *args],
        capture_output=True,
        text=True,
        env=_isolated_env(tmp_path),
        cwd=_workdir(tmp_path),
        timeout=120,
    )
    assert proc.returncode == 0, f"subprocess exited {proc.returncode}:\n{proc.stderr[-4000:]}"
    marker = [line for line in proc.stdout.splitlines() if line.startswith("@@RESULT@@")]
    assert marker, f"subprocess printed no result:\n{proc.stderr[-4000:]}"
    return json.loads(marker[-1].removeprefix("@@RESULT@@"))


def _leaked_modules(module: str, tmp_path: Path) -> list[str]:
    leaked = _run_script(_LEAK_SCRIPT, module, json.dumps(HEAVY_MODULES), tmp_path=tmp_path)
    assert isinstance(leaked, list)
    return [str(m) for m in leaked]


def test_importing_ontology_does_not_load_model_libraries(tmp_path: Path):
    """AC1: a fresh `import lang3s.nlp.ontology` leaves gliner, spacy, transformers and torch unloaded."""
    leaked = _leaked_modules("lang3s.nlp.ontology", tmp_path)
    assert leaked == [], f"import lang3s.nlp.ontology loaded model libraries: {leaked}"


def test_importing_nlp_package_does_not_load_model_libraries(tmp_path: Path):
    """AC1 (root cause): a fresh bare `import lang3s.nlp` leaves the four model libraries unloaded."""
    leaked = _leaked_modules("lang3s.nlp", tmp_path)
    assert leaked == [], f"import lang3s.nlp loaded model libraries: {leaked}"


def test_download_models_is_reexported_from_package(tmp_path: Path):
    """AC3: `from lang3s.nlp import download_models` returns lang3s.nlp.download.download_models."""
    result = _run_script(_IDENTITY_SCRIPT, tmp_path=tmp_path)
    assert isinstance(result, dict)
    assert result["same"] is True
    assert result["attr_same"] is True


def test_download_cli_help_exits_zero(tmp_path: Path):
    """AC3: `python -m lang3s.nlp download --help` still exits 0."""
    proc = subprocess.run(
        [sys.executable, "-m", "lang3s.nlp", "download", "--help"],
        capture_output=True,
        text=True,
        env=_isolated_env(tmp_path),
        cwd=_workdir(tmp_path),
        timeout=120,
    )
    assert proc.returncode == 0, f"exit {proc.returncode}:\n{proc.stderr[-4000:]}"
    assert "Usage" in proc.stdout


def _package_surface(tmp_path: Path) -> dict[str, object]:
    result = _run_script(_PACKAGE_SURFACE_SCRIPT, json.dumps(HEAVY_MODULES), tmp_path=tmp_path)
    assert isinstance(result, dict)
    return result


def test_all_lists_download_models(tmp_path: Path):
    """AC4: after a bare `import lang3s.nlp`, __all__ lists download_models and no model library is loaded."""
    result = _package_surface(tmp_path)
    all_names = result["all"]
    assert isinstance(all_names, list)
    assert "download_models" in all_names
    assert result["leaked"] == [], f"reading lang3s.nlp.__all__ loaded model libraries: {result['leaked']}"


def test_dir_lists_download_models_without_loading_model_libraries(tmp_path: Path):
    """AC3/AC4: dir(lang3s.nlp) lists the lazy download_models export, and calling dir() loads no model library."""
    result = _package_surface(tmp_path)
    assert result["in_dir"] is True, "download_models is missing from dir(lang3s.nlp)"
    assert result["leaked"] == [], f"dir(lang3s.nlp) loaded model libraries: {result['leaked']}"


def test_unknown_attribute_raises_attribute_error(tmp_path: Path):
    """AC3 edge case: a lazy module __getattr__ must still raise AttributeError for names it does not provide."""
    result = _run_script(_UNKNOWN_ATTR_SCRIPT, tmp_path=tmp_path)
    assert isinstance(result, dict), "reading an unknown attribute on lang3s.nlp did not raise"
    assert result["type"] == "AttributeError", f"expected AttributeError, got {result}"
    assert "definitely_not_a_real_attribute" in result["message"]
