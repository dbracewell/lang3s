"""Behavioral shell tests for the root `pnpm db:seed` script."""

import json
import os
import stat
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[4]
ROOT_PACKAGE_JSON = REPO_ROOT / "package.json"


def _root_db_seed() -> str:
    scripts = json.loads(ROOT_PACKAGE_JSON.read_text(encoding="utf-8"))["scripts"]
    assert "db:seed" in scripts
    return scripts["db:seed"]


@pytest.mark.skipif(sys.platform == "win32", reason="needs a POSIX shell")
@pytest.mark.parametrize(("fail", "expect_zero"), [("", True), ("db:seed", False)], ids=["succeeds", "fails"])
def test_root_db_seed_runs_the_backend_and_passes_its_exit_code(tmp_path: Path, fail: str, expect_zero: bool):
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
        "PNPM_FAIL_MATCH": fail,
    }
    result = subprocess.run(["/bin/sh", "-c", _root_db_seed()], env=env, cwd=tmp_path, check=False, timeout=30)
    calls = log.read_text(encoding="utf-8").splitlines() if log.exists() else []
    assert len(calls) == 1 and "@lang3s/backend" in calls[0] and "db:seed" in calls[0], calls
    assert (result.returncode == 0) is expect_zero
