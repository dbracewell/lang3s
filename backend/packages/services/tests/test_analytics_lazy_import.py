"""Story 051-analytics-annotation-counts-api, AC1: the analytics domain uses Ibis + DuckDB without heavy re-exports.

The import checks run in a fresh subprocess so modules already imported by pytest or other tests can't hide a leak.
This file imports nothing from the new modules at the top, so each test fails on its own merits.
"""

import json
import os
import subprocess
import sys
import tomllib
from pathlib import Path

_LOADED_SCRIPT = """
import importlib, json, sys
importlib.import_module(sys.argv[1])
watch = json.loads(sys.argv[2])
print("@@RESULT@@" + json.dumps([m for m in watch if m in sys.modules]))
"""


def _loaded_after_import(tmp_path: Path, module: str, watch: list[str]) -> list[str]:
    """Import ``module`` in a fresh interpreter and return which of ``watch`` ended up in ``sys.modules``."""
    # Isolate from host config: ROOT_DIR points at a missing directory, no env-file override, no .env in cwd.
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


def test_ac1_analytics_package_init_does_not_load_ibis_or_duckdb(tmp_path: Path):
    """``import lang3s.services.domain.analytics`` must not re-export a module that loads Ibis or DuckDB."""
    assert _loaded_after_import(tmp_path, "lang3s.services.domain.analytics", ["ibis", "duckdb"]) == []


def test_ac1_analytics_schemas_do_not_load_ibis_or_duckdb(tmp_path: Path):
    """The request/response schemas are plain Pydantic models."""
    loaded = _loaded_after_import(tmp_path, "lang3s.services.domain.analytics.schemas", ["ibis", "duckdb"])
    assert loaded == []


def test_ac1_analytics_repository_uses_ibis(tmp_path: Path):
    loaded = _loaded_after_import(tmp_path, "lang3s.services.domain.analytics.repository", ["ibis"])
    assert loaded == ["ibis"]


def test_ac1_services_package_declares_ibis_framework_with_duckdb_extra():
    pyproject = Path(__file__).resolve().parents[1] / "pyproject.toml"
    deps = tomllib.loads(pyproject.read_text(encoding="utf-8"))["project"]["dependencies"]
    assert any(d.replace(" ", "").startswith("ibis-framework[duckdb]") for d in deps), deps
