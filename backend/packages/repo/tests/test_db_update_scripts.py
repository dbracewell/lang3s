"""Behavioral shell tests for the `pnpm db:update` and `pnpm db:revision` scripts."""

import json
import os
import shlex
import stat
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[4]
BACKEND_DIR = REPO_ROOT / "backend"
ROOT_PACKAGE_JSON = REPO_ROOT / "package.json"
BACKEND_PACKAGE_JSON = BACKEND_DIR / "package.json"

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="needs a POSIX shell")

Calls = dict[str, list[tuple[str, list[str]]]]


def _script(path: Path, name: str) -> str:
    scripts = json.loads(path.read_text(encoding="utf-8"))["scripts"]
    assert name in scripts
    return scripts[name]


def _stub(bin_dir: Path, name: str) -> None:
    path = bin_dir / name
    path.write_text(
        "#!/bin/sh\n"
        'line="$LANG3S_ENV_FILE"\n'
        'for arg in "$@"; do line="$line\t$arg"; done\n'
        f'printf "%s\\n" "$line" >> "$STUB_LOG_DIR/{name}.log"\n'
        'if [ -n "$STUB_FAIL_MATCH" ]; then case "$*" in *"$STUB_FAIL_MATCH"*) exit 3;; esac; fi\n'
        "exit 0\n",
        encoding="utf-8",
    )
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


def _run(
    script: str, tmp_path: Path, cwd: Path, extra_args: tuple[str, ...] = (), fail_match: str = ""
) -> tuple[int, Calls]:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    for name in ("pnpm", "uv"):
        _stub(bin_dir, name)
    env = {
        **{k: v for k, v in os.environ.items() if k != "LANG3S_ENV_FILE"},
        "PATH": f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}",
        "STUB_LOG_DIR": str(tmp_path),
        "STUB_FAIL_MATCH": fail_match,
    }
    command = " ".join([script, *(shlex.quote(a) for a in extra_args)])
    result = subprocess.run(["/bin/sh", "-c", command], env=env, cwd=cwd, check=False, timeout=30)
    calls: Calls = {}
    for name in ("pnpm", "uv"):
        log = tmp_path / f"{name}.log"
        lines = log.read_text(encoding="utf-8").splitlines() if log.exists() else []
        calls[name] = [(parts[0], parts[1:]) for parts in (line.split("\t") for line in lines)]
    return result.returncode, calls


def test_root_db_update_runs_both_steps_in_order_when_they_succeed(tmp_path: Path):
    code, calls = _run(_script(ROOT_PACKAGE_JSON, "db:update"), tmp_path, cwd=tmp_path)
    assert code == 0
    pnpm = [" ".join(argv) for _, argv in calls["pnpm"]]
    assert len(pnpm) == 2, pnpm
    assert "@lang3s/backend" in pnpm[0] and "db:update" in pnpm[0]
    assert "@lang3s/frontend" in pnpm[1] and "auth:migrate" in pnpm[1]


def test_root_db_update_stops_when_the_backend_step_fails(tmp_path: Path):
    code, calls = _run(_script(ROOT_PACKAGE_JSON, "db:update"), tmp_path, cwd=tmp_path, fail_match="db:update")
    assert code != 0
    pnpm = [" ".join(argv) for _, argv in calls["pnpm"]]
    assert len(pnpm) == 1 and "@lang3s/backend" in pnpm[0], pnpm


def test_root_db_update_exits_non_zero_when_auth_migrate_fails(tmp_path: Path):
    code, calls = _run(_script(ROOT_PACKAGE_JSON, "db:update"), tmp_path, cwd=tmp_path, fail_match="auth:migrate")
    assert code != 0
    assert len(calls["pnpm"]) == 2, calls["pnpm"]


def test_backend_db_update_runs_alembic_upgrade_head_with_the_root_env_file(tmp_path: Path):
    code, calls = _run(_script(BACKEND_PACKAGE_JSON, "db:update"), tmp_path, cwd=BACKEND_DIR)
    assert code == 0
    assert calls["uv"] == [("../.env", ["run", "alembic", "-c", "packages/services/alembic.ini", "upgrade", "head"])]


def test_backend_db_update_exits_non_zero_when_alembic_fails(tmp_path: Path):
    code, _ = _run(_script(BACKEND_PACKAGE_JSON, "db:update"), tmp_path, cwd=BACKEND_DIR, fail_match="upgrade")
    assert code != 0


def test_root_db_revision_forwards_the_message(tmp_path: Path):
    code, calls = _run(
        _script(ROOT_PACKAGE_JSON, "db:revision"), tmp_path, cwd=tmp_path, extra_args=("-m", "add widgets")
    )
    assert code == 0
    assert len(calls["pnpm"]) == 1, calls["pnpm"]
    argv = calls["pnpm"][0][1]
    assert argv[-2:] == ["-m", "add widgets"], argv
    assert "@lang3s/backend" in argv and "db:revision" in argv


def test_backend_db_revision_passes_the_message_to_alembic_autogenerate(tmp_path: Path):
    code, calls = _run(
        _script(BACKEND_PACKAGE_JSON, "db:revision"), tmp_path, cwd=BACKEND_DIR, extra_args=("-m", "add widgets")
    )
    assert code == 0
    assert calls["uv"] == [
        (
            "../.env",
            [
                "run",
                "alembic",
                "-c",
                "packages/services/alembic.ini",
                "revision",
                "--autogenerate",
                "-m",
                "add widgets",
            ],
        )
    ]


def test_root_db_revision_exits_non_zero_when_the_backend_fails(tmp_path: Path):
    code, _ = _run(_script(ROOT_PACKAGE_JSON, "db:revision"), tmp_path, cwd=tmp_path, fail_match="db:revision")
    assert code != 0
