"""Story 015-db-nuke, criteria 4, 5 and 6: the `pnpm db:nuke` scripts.

Criterion 4 (script half): frontend `auth:nuke` is `node --env-file-if-exists=../.env src/lib/server/auth-nuke.ts`,
and that file exists. The deletion behaviour itself is covered by `frontend/src/lib/server/auth-nuke.test.ts`.

Criterion 5: the backend `db:nuke` script is `LANG3S_ENV_FILE=../.env uv run python -m lang3s.services.db nuke`, and the
root `db:nuke` runs the backend `db:nuke` and then the frontend `auth:nuke`, passing `--yes` through to both. pnpm only
appends extra arguments at the end of a script, so the root script wraps both steps in `sh -c '...' --` and forwards
`"$@"` to each step:

    sh -c 'pnpm --filter @lang3s/backend db:nuke "$@" && pnpm --filter @lang3s/frontend auth:nuke "$@"' --

Criterion 6: `db:push`, `db:seed` and `db:update` are unchanged.

The scripts run in `/bin/sh` with stub `pnpm` and `uv` binaries that log their arguments, emulating how pnpm appends
extra command-line arguments to a script. No database is touched.
"""

import json
import os
import shlex
import stat
import subprocess
import sys
from pathlib import Path

import pytest

# tests -> repo -> packages -> backend -> repo root
REPO_ROOT = Path(__file__).resolve().parents[4]
BACKEND_DIR = REPO_ROOT / "backend"
FRONTEND_DIR = REPO_ROOT / "frontend"
ROOT_PACKAGE_JSON = REPO_ROOT / "package.json"
BACKEND_PACKAGE_JSON = BACKEND_DIR / "package.json"
FRONTEND_PACKAGE_JSON = FRONTEND_DIR / "package.json"

BACKEND_DB_NUKE = "LANG3S_ENV_FILE=../.env uv run python -m lang3s.services.db nuke"
FRONTEND_AUTH_NUKE = "node --env-file-if-exists=../.env src/lib/server/auth-nuke.ts"
ROOT_DB_NUKE = (
    'sh -c \'pnpm --filter @lang3s/backend db:nuke "$@" && pnpm --filter @lang3s/frontend auth:nuke "$@"\' --'
)

UNCHANGED_ROOT_SCRIPTS = {
    "db:push": "pnpm --filter @lang3s/backend db:push && pnpm --filter @lang3s/frontend auth:migrate",
    "db:seed": "pnpm --filter @lang3s/backend db:seed",
    "db:update": "pnpm --filter @lang3s/backend db:update && pnpm --filter @lang3s/frontend auth:migrate",
}
UNCHANGED_BACKEND_SCRIPTS = {
    "db:push": "LANG3S_ENV_FILE=../.env uv run python -m lang3s.services.db push",
    "db:seed": "LANG3S_ENV_FILE=../.env uv run python -m lang3s.services.db seed-ontology",
    "db:update": "LANG3S_ENV_FILE=../.env uv run alembic -c packages/services/alembic.ini upgrade head",
}

posix_only = pytest.mark.skipif(sys.platform == "win32", reason="needs a POSIX shell")


def _scripts(path: Path) -> dict[str, str]:
    return json.loads(path.read_text(encoding="utf-8"))["scripts"]


def _script(path: Path, name: str) -> str:
    scripts = _scripts(path)
    assert name in scripts, f"{path.relative_to(REPO_ROOT)} scripts: {sorted(scripts)}"
    return scripts[name]


def _stub(bin_dir: Path, name: str) -> None:
    """A stub binary that logs `$LANG3S_ENV_FILE` and each argument on one tab-separated line, and fails with exit 3
    when its arguments contain ``$STUB_FAIL_MATCH``."""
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


Calls = dict[str, list[tuple[str, list[str]]]]


def _run(
    script: str, tmp_path: Path, cwd: Path, extra_args: tuple[str, ...] = (), fail_match: str = ""
) -> tuple[int, Calls]:
    """Run a package.json script in /bin/sh with stub pnpm and uv, appending ``extra_args`` the way pnpm does.

    Returns the exit code and, per stub, a list of (LANG3S_ENV_FILE, argv) calls."""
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


# --------------------------------------------------------------------------------------------------------------------
# Criterion 4: the frontend `auth:nuke` script
# --------------------------------------------------------------------------------------------------------------------


def test_c4_frontend_auth_nuke_script_is_exact():
    """criterion 4: frontend/package.json `auth:nuke` runs the auth-nuke module with node and the root .env."""
    assert _scripts(FRONTEND_PACKAGE_JSON).get("auth:nuke") == FRONTEND_AUTH_NUKE


def test_c4_frontend_auth_nuke_points_at_a_real_file():
    """criterion 4: the module the `auth:nuke` script runs exists relative to frontend/."""
    script = _script(FRONTEND_PACKAGE_JSON, "auth:nuke")
    path = FRONTEND_DIR / script.split()[-1]
    assert path.is_file(), f"missing {path}"


# --------------------------------------------------------------------------------------------------------------------
# Criterion 5: the backend `db:nuke` and root `db:nuke` scripts
# --------------------------------------------------------------------------------------------------------------------


def test_c5_backend_db_nuke_script_is_exact():
    """criterion 5: backend/package.json `db:nuke` runs `python -m lang3s.services.db nuke` with the root .env."""
    assert _scripts(BACKEND_PACKAGE_JSON).get("db:nuke") == BACKEND_DB_NUKE


def test_c5_root_db_nuke_script_is_exact():
    """criterion 5: root `db:nuke` runs backend `db:nuke` then frontend `auth:nuke`, forwarding its args to both."""
    assert _script(ROOT_PACKAGE_JSON, "db:nuke") == ROOT_DB_NUKE


@posix_only
def test_c5_backend_db_nuke_passes_yes_to_the_cli(tmp_path: Path):
    """criterion 5: `pnpm --filter @lang3s/backend db:nuke --yes` runs `uv run python -m lang3s.services.db nuke
    --yes` with LANG3S_ENV_FILE=../.env."""
    code, calls = _run(_script(BACKEND_PACKAGE_JSON, "db:nuke"), tmp_path, cwd=BACKEND_DIR, extra_args=("--yes",))
    assert code == 0
    assert calls["uv"] == [("../.env", ["run", "python", "-m", "lang3s.services.db", "nuke", "--yes"])]


@posix_only
def test_c5_root_db_nuke_passes_yes_to_both_steps_in_order(tmp_path: Path):
    """criterion 5: `pnpm db:nuke --yes` runs backend `db:nuke --yes`, then frontend `auth:nuke --yes`, exit 0."""
    code, calls = _run(_script(ROOT_PACKAGE_JSON, "db:nuke"), tmp_path, cwd=tmp_path, extra_args=("--yes",))
    assert code == 0
    assert [argv for _, argv in calls["pnpm"]] == [
        ["--filter", "@lang3s/backend", "db:nuke", "--yes"],
        ["--filter", "@lang3s/frontend", "auth:nuke", "--yes"],
    ]


@posix_only
def test_c5_root_db_nuke_without_yes_passes_no_yes(tmp_path: Path):
    """criterion 5: without `--yes`, neither step receives `--yes` (both then refuse to run)."""
    _, calls = _run(_script(ROOT_PACKAGE_JSON, "db:nuke"), tmp_path, cwd=tmp_path)
    pnpm = [argv for _, argv in calls["pnpm"]]
    assert pnpm, "the backend step never ran"
    assert pnpm[0] == ["--filter", "@lang3s/backend", "db:nuke"], pnpm
    assert all("--yes" not in argv for argv in pnpm), pnpm


@posix_only
def test_c5_root_db_nuke_stops_when_the_backend_step_fails(tmp_path: Path):
    """criterion 5: a failing backend `db:nuke` exits non-zero and `auth:nuke` never runs."""
    code, calls = _run(
        _script(ROOT_PACKAGE_JSON, "db:nuke"), tmp_path, cwd=tmp_path, extra_args=("--yes",), fail_match="db:nuke"
    )
    assert code != 0
    pnpm = [argv for _, argv in calls["pnpm"]]
    assert len(pnpm) == 1 and "@lang3s/backend" in pnpm[0], pnpm


@posix_only
def test_c5_root_db_nuke_exits_non_zero_when_auth_nuke_fails(tmp_path: Path):
    """criterion 5: a failing `auth:nuke` makes the whole script exit non-zero."""
    code, calls = _run(
        _script(ROOT_PACKAGE_JSON, "db:nuke"), tmp_path, cwd=tmp_path, extra_args=("--yes",), fail_match="auth:nuke"
    )
    assert code != 0
    assert len(calls["pnpm"]) == 2, calls["pnpm"]


# --------------------------------------------------------------------------------------------------------------------
# Criterion 6: the existing database scripts are unchanged
# --------------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("name", sorted(UNCHANGED_ROOT_SCRIPTS))
def test_c6_root_database_scripts_are_unchanged(name: str):
    """criterion 6: root `db:push`, `db:seed` and `db:update` are exactly as before."""
    assert _scripts(ROOT_PACKAGE_JSON).get(name) == UNCHANGED_ROOT_SCRIPTS[name]


@pytest.mark.parametrize("name", sorted(UNCHANGED_BACKEND_SCRIPTS))
def test_c6_backend_database_scripts_are_unchanged(name: str):
    """criterion 6: backend `db:push`, `db:seed` and `db:update` are exactly as before."""
    assert _scripts(BACKEND_PACKAGE_JSON).get(name) == UNCHANGED_BACKEND_SCRIPTS[name]
