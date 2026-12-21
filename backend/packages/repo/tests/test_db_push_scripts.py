"""Behavioral shell tests for the root `pnpm db:push` script."""

import json
import os
import stat
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[4]
ROOT_PACKAGE_JSON = REPO_ROOT / "package.json"

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="needs a POSIX shell")


def _root_db_push() -> str:
    scripts = json.loads(ROOT_PACKAGE_JSON.read_text(encoding="utf-8"))["scripts"]
    assert "db:push" in scripts
    return scripts["db:push"]


def _run_root_script(tmp_path: Path, fail_match: str) -> tuple[int, list[str]]:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    log = tmp_path / "pnpm.log"
    stub = bin_dir / "pnpm"
    stub.write_text(
        '#!/bin/sh\necho "$*" >> "$PNPM_LOG"\n'
        'if [ -n "$PNPM_FAIL_MATCH" ]; then case "$*" in *"$PNPM_FAIL_MATCH"*) exit 3;; esac; fi\n'
        "exit 0\n",
        encoding="utf-8",
    )
    stub.chmod(stub.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    env = {
        **os.environ,
        "PATH": f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}",
        "PNPM_LOG": str(log),
        "PNPM_FAIL_MATCH": fail_match,
    }
    result = subprocess.run(["/bin/sh", "-c", _root_db_push()], env=env, cwd=tmp_path, check=False, timeout=30)
    calls = log.read_text(encoding="utf-8").splitlines() if log.exists() else []
    return result.returncode, calls


def test_root_db_push_runs_both_steps_in_order_when_they_succeed(tmp_path: Path):
    code, calls = _run_root_script(tmp_path, fail_match="")
    assert code == 0
    assert len(calls) == 2, calls
    assert "@lang3s/backend" in calls[0] and "db:push" in calls[0]
    assert "@lang3s/frontend" in calls[1] and "auth:migrate" in calls[1]


def test_root_db_push_stops_when_the_backend_step_fails(tmp_path: Path):
    code, calls = _run_root_script(tmp_path, fail_match="db:push")
    assert code != 0
    assert len(calls) == 1 and "@lang3s/backend" in calls[0], calls


def test_root_db_push_exits_non_zero_when_auth_migrate_fails(tmp_path: Path):
    code, calls = _run_root_script(tmp_path, fail_match="auth:migrate")
    assert code != 0
    assert len(calls) == 2, calls
