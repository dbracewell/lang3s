"""Story 012 regression guard: the core logger silences transformers without importing it.

core does not depend on transformers, so transformers is only ever imported inside the subprocess scripts.
"""

import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

# Imports lang3s.core.logger and reports whether transformers was loaded as a side effect.
_IMPORT_SCRIPT = """
import json, sys
import lang3s.core.logger
print("@@RESULT@@" + json.dumps("transformers" in sys.modules))
"""

# Imports lang3s.core.logger first, then transformers, and reports the transformers verbosity levels.
_VERBOSITY_SCRIPT = """
import json
import lang3s.core.logger
import transformers
print("@@RESULT@@" + json.dumps({
    "verbosity": transformers.logging.get_verbosity(),
    "error": transformers.logging.ERROR,
}))
"""


# Imports transformers first, then lang3s.core.logger (whose module-level get_logger() call runs the logging setup
# that sets the "transformers" logger to ERROR), and reports the transformers verbosity levels.
_TRANSFORMERS_FIRST_SCRIPT = """
import json
import transformers
import lang3s.core.logger
print("@@RESULT@@" + json.dumps({
    "verbosity": transformers.logging.get_verbosity(),
    "error": transformers.logging.ERROR,
}))
"""


def _run_script(script: str, tmp_path: Path) -> object:
    env = dict(os.environ)
    # The logger must set this itself; don't let the parent's environment satisfy the check.
    env.pop("TRANSFORMERS_VERBOSITY", None)
    # Isolate from host config: ROOT_DIR points at a missing directory, no env-file override, no .env in cwd.
    env["ROOT_DIR"] = str(tmp_path / "does-not-exist")
    env.pop("LANG3S_ENV_FILE", None)
    workdir = tmp_path / "cwd"
    workdir.mkdir()
    proc = subprocess.run(
        [sys.executable, "-c", script],
        capture_output=True,
        text=True,
        env=env,
        cwd=workdir,
        timeout=120,
    )
    assert proc.returncode == 0, f"subprocess exited {proc.returncode}:\n{proc.stderr[-4000:]}"
    marker = [line for line in proc.stdout.splitlines() if line.startswith("@@RESULT@@")]
    assert marker, f"subprocess printed no result:\n{proc.stderr[-4000:]}"
    return json.loads(marker[-1].removeprefix("@@RESULT@@"))


def test_importing_logger_does_not_load_transformers(tmp_path: Path):
    """AC1/AC2 root cause: importing lang3s.core.logger must not import transformers."""
    assert _run_script(_IMPORT_SCRIPT, tmp_path) is False, "import lang3s.core.logger loaded transformers"


def test_transformers_verbosity_is_error_after_logger_import(tmp_path: Path):
    """Regression guard: transformers imported after the logger still logs at ERROR verbosity."""
    if importlib.util.find_spec("transformers") is None:
        pytest.skip("transformers is not installed")
    result = _run_script(_VERBOSITY_SCRIPT, tmp_path)
    assert isinstance(result, dict)
    assert result["verbosity"] == result["error"], f"transformers verbosity is {result}"


def test_transformers_verbosity_is_error_when_transformers_imported_first(tmp_path: Path):
    """Regression guard: transformers imported before the logger is still set to ERROR by the logger setup."""
    if importlib.util.find_spec("transformers") is None:
        pytest.skip("transformers is not installed")
    result = _run_script(_TRANSFORMERS_FIRST_SCRIPT, tmp_path)
    assert isinstance(result, dict)
    assert result["verbosity"] == result["error"], f"transformers verbosity is {result}"
