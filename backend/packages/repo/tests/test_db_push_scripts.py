"""Story 008-db-push, criteria 1 and 6: the `pnpm db:push` scripts and the backend README.

Criterion 1: root `pnpm db:push` runs the backend's `db:push` script, then `pnpm --filter @lang3s/frontend
auth:migrate`, and exits non-zero as soon as either fails. The backend script is
`LANG3S_ENV_FILE=../.env uv run python -m lang3s.services.db push`.

Criterion 6: `backend/README.md` documents `pnpm db:push`, the `vector`, `pgroonga` and `ltree` extensions (with a note
that `pgroonga` must be installed on the server and usually needs a superuser), and that it is meant for new or
development databases.
"""

import json
import os
import re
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
BACKEND_README = BACKEND_DIR / "README.md"

BACKEND_STEP = re.compile(r"^pnpm (?:--filter|-F) @lang3s/backend (?:run )?db:push$")
FRONTEND_STEP = re.compile(r"^pnpm (?:--filter|-F) @lang3s/frontend (?:run )?auth:migrate$")


def _scripts(path: Path) -> dict[str, str]:
    return json.loads(path.read_text(encoding="utf-8"))["scripts"]


def _root_db_push() -> str:
    scripts = _scripts(ROOT_PACKAGE_JSON)
    assert "db:push" in scripts, f"root package.json scripts: {sorted(scripts)}"
    return scripts["db:push"]


# --------------------------------------------------------------------------------------------------------------------
# Criterion 1: the scripts
# --------------------------------------------------------------------------------------------------------------------


def test_c1_backend_db_push_script_is_exact():
    """criterion 1: backend/package.json `db:push` is exactly the story's command."""
    scripts = _scripts(BACKEND_PACKAGE_JSON)
    assert scripts.get("db:push") == "LANG3S_ENV_FILE=../.env uv run python -m lang3s.services.db push"


def test_c1_frontend_auth_migrate_script_exists():
    """criterion 1 (guard): the frontend has the `auth:migrate` script the root script calls."""
    assert "auth:migrate" in _scripts(FRONTEND_PACKAGE_JSON)


def test_c1_root_db_push_runs_backend_then_frontend_chained_with_and():
    """criterion 1: root `db:push` is `<backend db:push> && <frontend auth:migrate>`, in that order."""
    script = _root_db_push()
    steps = [step.strip() for step in script.split("&&")]
    assert len(steps) == 2, f"expected two steps joined by &&: {script!r}"
    assert BACKEND_STEP.match(steps[0]), f"first step should run the backend db:push script: {steps[0]!r}"
    assert FRONTEND_STEP.match(steps[1]), f"second step should run frontend auth:migrate: {steps[1]!r}"


def test_c1_root_db_push_does_not_ignore_failures():
    """criterion 1: no `;`, `||`, pipe or background `&` that would hide a failing step."""
    script = _root_db_push()
    without_and = script.replace("&&", " ")
    assert not re.search(r"[;|&]", without_and), f"root db:push chains steps unsafely: {script!r}"


def _run_root_script(tmp_path: Path, fail_match: str) -> tuple[int, list[str]]:
    """Run the root `db:push` command in a shell whose `pnpm` is a stub that logs its args and fails on a match."""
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


pytestmark_posix = pytest.mark.skipif(sys.platform == "win32", reason="needs a POSIX shell")


@pytestmark_posix
def test_c1_root_db_push_runs_both_steps_in_order_when_they_succeed(tmp_path: Path):
    """criterion 1: when both steps succeed, both run, backend first, and the script exits 0."""
    code, calls = _run_root_script(tmp_path, fail_match="")
    assert code == 0
    assert len(calls) == 2, calls
    assert "@lang3s/backend" in calls[0] and "db:push" in calls[0]
    assert "@lang3s/frontend" in calls[1] and "auth:migrate" in calls[1]


@pytestmark_posix
def test_c1_root_db_push_stops_when_the_backend_step_fails(tmp_path: Path):
    """criterion 1: a failing backend db:push exits non-zero and auth:migrate never runs."""
    code, calls = _run_root_script(tmp_path, fail_match="db:push")
    assert code != 0
    assert len(calls) == 1 and "@lang3s/backend" in calls[0], calls


@pytestmark_posix
def test_c1_root_db_push_exits_non_zero_when_auth_migrate_fails(tmp_path: Path):
    """criterion 1: a failing auth:migrate makes the whole script exit non-zero."""
    code, calls = _run_root_script(tmp_path, fail_match="auth:migrate")
    assert code != 0
    assert len(calls) == 2, calls


# --------------------------------------------------------------------------------------------------------------------
# Criterion 6: the backend README
# --------------------------------------------------------------------------------------------------------------------

HEADING = re.compile(r"^\s{0,3}#{1,6}\s")


def _db_push_section() -> str:
    """The README section (heading to next heading of any level) that first mentions `pnpm db:push`."""
    lines = BACKEND_README.read_text(encoding="utf-8").splitlines()
    hits = [i for i, line in enumerate(lines) if "pnpm db:push" in line]
    assert hits, "backend/README.md never mentions `pnpm db:push`"
    start = next((i for i in range(hits[0], -1, -1) if HEADING.match(lines[i])), 0)
    end = next((i for i in range(hits[0] + 1, len(lines)) if HEADING.match(lines[i])), len(lines))
    return "\n".join(lines[start:end])


def test_c6_readme_documents_pnpm_db_push():
    """criterion 6: the backend README mentions `pnpm db:push`."""
    _db_push_section()


@pytest.mark.parametrize("extension", ["vector", "pgroonga", "ltree"])
def test_c6_readme_db_push_section_names_each_extension(extension: str):
    """criterion 6: the db:push section names the vector, pgroonga and ltree extensions."""
    section = _db_push_section()
    assert re.search(rf"(?<![A-Za-z0-9_]){extension}(?![A-Za-z0-9_])", section, re.IGNORECASE), section


def test_c6_readme_notes_pgroonga_install_and_superuser():
    """criterion 6: pgroonga must be installed on the server and usually needs a superuser."""
    section = _db_push_section()
    paragraphs = re.split(r"\n\s*\n", section)
    note = [p for p in paragraphs if re.search(r"pgroonga", p, re.I) and re.search(r"superuser", p, re.I)]
    assert note, "no paragraph mentions both pgroonga and a superuser"
    assert any(re.search(r"\binstall", p, re.I) and re.search(r"\bserver\b", p, re.I) for p in note), note


def test_c6_readme_says_db_push_is_for_new_or_development_databases():
    """criterion 6: the section says db:push is meant for new or development databases."""
    section = _db_push_section()
    assert re.search(r"\bnew\b", section, re.I), section
    assert re.search(r"\bdevelopment\b", section, re.I), section
    assert re.search(r"\bdatabases?\b", section, re.I), section
