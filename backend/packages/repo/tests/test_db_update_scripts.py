"""Story 010-alembic-db-update, criteria 4, 5 and 6: the `pnpm db:update` and `pnpm db:revision` scripts and the
backend README.

Criterion 4: root `pnpm db:update` runs the backend's `db:update` script, then `pnpm --filter @lang3s/frontend
auth:migrate`, and exits non-zero as soon as either fails. The backend script is
`LANG3S_ENV_FILE=../.env uv run alembic -c packages/services/alembic.ini upgrade head`.

Criterion 5: root `pnpm db:revision -m "message"` runs the backend's `db:revision` script, which is
`LANG3S_ENV_FILE=../.env uv run alembic -c packages/services/alembic.ini revision --autogenerate`, with `-m "message"`
forwarded to Alembic.

Criterion 6: `backend/README.md` documents `db:push` versus `db:update`, and how to write and review a migration with
`db:revision`.

The scripts run in `/bin/sh` with stub `pnpm` and `uv` binaries that log their arguments, emulating how pnpm appends
extra command-line arguments to a script. No database or real Alembic run is needed.
"""

import json
import os
import re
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
BACKEND_README = BACKEND_DIR / "README.md"

ALEMBIC = "LANG3S_ENV_FILE=../.env uv run alembic -c packages/services/alembic.ini"
BACKEND_DB_UPDATE = f"{ALEMBIC} upgrade head"
BACKEND_DB_REVISION = f"{ALEMBIC} revision --autogenerate"

BACKEND_UPDATE_STEP = re.compile(r"^pnpm (?:--filter|-F) @lang3s/backend (?:run )?db:update$")
BACKEND_REVISION_STEP = re.compile(r"^pnpm (?:--filter|-F) @lang3s/backend (?:run )?db:revision$")
FRONTEND_STEP = re.compile(r"^pnpm (?:--filter|-F) @lang3s/frontend (?:run )?auth:migrate$")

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


def _alembic_ini_from(script: str) -> Path:
    match = re.search(r"(?:^|\s)-c\s+(\S+)", script)
    assert match, f"no `-c <alembic.ini>` in {script!r}"
    return BACKEND_DIR / match[1]


# --------------------------------------------------------------------------------------------------------------------
# Criterion 4: `pnpm db:update`
# --------------------------------------------------------------------------------------------------------------------


def test_c4_backend_db_update_script_is_exact():
    """criterion 4: backend/package.json `db:update` runs `alembic upgrade head` with LANG3S_ENV_FILE=../.env."""
    assert _scripts(BACKEND_PACKAGE_JSON).get("db:update") == BACKEND_DB_UPDATE


def test_c4_backend_db_update_points_at_the_real_alembic_ini():
    """criterion 4: the `-c` path in the backend `db:update` script is a real file relative to backend/."""
    path = _alembic_ini_from(_script(BACKEND_PACKAGE_JSON, "db:update"))
    assert path.resolve() == (BACKEND_DIR / "packages" / "services" / "alembic.ini").resolve()
    assert path.is_file(), f"missing {path}"


def test_c4_frontend_auth_migrate_script_exists():
    """criterion 4 (guard): the frontend has the `auth:migrate` script the root script calls."""
    assert "auth:migrate" in _scripts(FRONTEND_PACKAGE_JSON)


def test_c4_root_db_update_runs_backend_then_frontend_chained_with_and():
    """criterion 4: root `db:update` is `<backend db:update> && <frontend auth:migrate>`, in that order."""
    script = _script(ROOT_PACKAGE_JSON, "db:update")
    steps = [step.strip() for step in script.split("&&")]
    assert len(steps) == 2, f"expected two steps joined by &&: {script!r}"
    assert BACKEND_UPDATE_STEP.match(steps[0]), f"first step should run the backend db:update script: {steps[0]!r}"
    assert FRONTEND_STEP.match(steps[1]), f"second step should run frontend auth:migrate: {steps[1]!r}"


def test_c4_root_db_update_does_not_ignore_failures():
    """criterion 4: no `;`, `||`, pipe or background `&` that would hide a failing step."""
    script = _script(ROOT_PACKAGE_JSON, "db:update")
    assert not re.search(r"[;|&]", script.replace("&&", " ")), f"root db:update chains steps unsafely: {script!r}"


@posix_only
def test_c4_root_db_update_runs_both_steps_in_order_when_they_succeed(tmp_path: Path):
    """criterion 4: when both steps succeed, both run, backend first, and the script exits 0."""
    code, calls = _run(_script(ROOT_PACKAGE_JSON, "db:update"), tmp_path, cwd=tmp_path)
    assert code == 0
    pnpm = [" ".join(argv) for _, argv in calls["pnpm"]]
    assert len(pnpm) == 2, pnpm
    assert "@lang3s/backend" in pnpm[0] and "db:update" in pnpm[0]
    assert "@lang3s/frontend" in pnpm[1] and "auth:migrate" in pnpm[1]


@posix_only
def test_c4_root_db_update_stops_when_the_backend_step_fails(tmp_path: Path):
    """criterion 4: a failing backend db:update exits non-zero and auth:migrate never runs."""
    code, calls = _run(_script(ROOT_PACKAGE_JSON, "db:update"), tmp_path, cwd=tmp_path, fail_match="db:update")
    assert code != 0
    pnpm = [" ".join(argv) for _, argv in calls["pnpm"]]
    assert len(pnpm) == 1 and "@lang3s/backend" in pnpm[0], pnpm


@posix_only
def test_c4_root_db_update_exits_non_zero_when_auth_migrate_fails(tmp_path: Path):
    """criterion 4: a failing auth:migrate makes the whole script exit non-zero."""
    code, calls = _run(_script(ROOT_PACKAGE_JSON, "db:update"), tmp_path, cwd=tmp_path, fail_match="auth:migrate")
    assert code != 0
    assert len(calls["pnpm"]) == 2, calls["pnpm"]


@posix_only
def test_c4_backend_db_update_runs_alembic_upgrade_head_with_the_root_env_file(tmp_path: Path):
    """criterion 4: the backend script runs `uv run alembic -c packages/services/alembic.ini upgrade head` with
    LANG3S_ENV_FILE=../.env."""
    code, calls = _run(_script(BACKEND_PACKAGE_JSON, "db:update"), tmp_path, cwd=BACKEND_DIR)
    assert code == 0
    assert calls["uv"] == [("../.env", ["run", "alembic", "-c", "packages/services/alembic.ini", "upgrade", "head"])]


@posix_only
def test_c4_backend_db_update_exits_non_zero_when_alembic_fails(tmp_path: Path):
    """criterion 4: a failing `alembic upgrade head` makes the backend script exit non-zero."""
    code, _ = _run(_script(BACKEND_PACKAGE_JSON, "db:update"), tmp_path, cwd=BACKEND_DIR, fail_match="upgrade")
    assert code != 0


# --------------------------------------------------------------------------------------------------------------------
# Criterion 5: `pnpm db:revision -m "message"`
# --------------------------------------------------------------------------------------------------------------------


def test_c5_backend_db_revision_script_is_exact():
    """criterion 5: backend/package.json `db:revision` runs `alembic revision --autogenerate`."""
    assert _scripts(BACKEND_PACKAGE_JSON).get("db:revision") == BACKEND_DB_REVISION


def test_c5_backend_db_revision_points_at_the_real_alembic_ini():
    """criterion 5: the `-c` path in the backend `db:revision` script is a real file relative to backend/."""
    path = _alembic_ini_from(_script(BACKEND_PACKAGE_JSON, "db:revision"))
    assert path.resolve() == (BACKEND_DIR / "packages" / "services" / "alembic.ini").resolve()
    assert path.is_file(), f"missing {path}"


def test_c5_root_db_revision_runs_the_backend_db_revision_script():
    """criterion 5: root `db:revision` is exactly one step that runs the backend `db:revision` script, so extra
    arguments such as `-m "message"` land on it."""
    script = _script(ROOT_PACKAGE_JSON, "db:revision")
    assert BACKEND_REVISION_STEP.match(script.strip()), script


@posix_only
def test_c5_root_db_revision_forwards_the_message(tmp_path: Path):
    """criterion 5: `pnpm db:revision -m "add widgets"` passes `-m` and the message to the backend script."""
    code, calls = _run(
        _script(ROOT_PACKAGE_JSON, "db:revision"), tmp_path, cwd=tmp_path, extra_args=("-m", "add widgets")
    )
    assert code == 0
    assert len(calls["pnpm"]) == 1, calls["pnpm"]
    argv = calls["pnpm"][0][1]
    assert argv[-2:] == ["-m", "add widgets"], argv
    assert "@lang3s/backend" in argv and "db:revision" in argv


@posix_only
def test_c5_backend_db_revision_passes_the_message_to_alembic_autogenerate(tmp_path: Path):
    """criterion 5: the backend script runs `alembic revision --autogenerate -m "add widgets"` with
    LANG3S_ENV_FILE=../.env."""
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


@posix_only
def test_c5_root_db_revision_exits_non_zero_when_the_backend_fails(tmp_path: Path):
    """criterion 5 (failure): a failing backend db:revision makes the root script exit non-zero."""
    code, _ = _run(_script(ROOT_PACKAGE_JSON, "db:revision"), tmp_path, cwd=tmp_path, fail_match="db:revision")
    assert code != 0


# --------------------------------------------------------------------------------------------------------------------
# Criterion 6: the backend README
# --------------------------------------------------------------------------------------------------------------------

HEADING = re.compile(r"^\s{0,3}#{1,6}\s")


def _readme() -> str:
    return BACKEND_README.read_text(encoding="utf-8")


def _section(marker: str) -> str:
    """The README section (heading to next heading of any level) that first mentions ``marker``."""
    lines = _readme().splitlines()
    hits = [i for i, line in enumerate(lines) if marker in line]
    assert hits, f"backend/README.md never mentions `{marker}`"
    start = next((i for i in range(hits[0], -1, -1) if HEADING.match(lines[i])), 0)
    end = next((i for i in range(hits[0] + 1, len(lines)) if HEADING.match(lines[i])), len(lines))
    return "\n".join(lines[start:end])


def _paragraphs(text: str) -> list[str]:
    return re.split(r"\n\s*\n", text)


def test_c6_readme_documents_pnpm_db_update():
    """criterion 6: the backend README mentions `pnpm db:update`."""
    _section("pnpm db:update")


def test_c6_readme_documents_pnpm_db_revision():
    """criterion 6: the backend README mentions `pnpm db:revision`."""
    _section("pnpm db:revision")


def test_c6_readme_contrasts_db_update_with_db_push():
    """criterion 6: the db:update section names db:push and says db:update is for existing databases."""
    section = _section("pnpm db:update")
    assert "db:push" in section, section
    assert re.search(r"\bexisting\b", section, re.I), section


def test_c6_readme_says_db_push_stamps_the_database_at_head():
    """criterion 6: the README says db:push stamps the database at the Alembic head (so db:update then applies
    nothing)."""
    paragraphs = [p for p in _paragraphs(_readme()) if "db:push" in p]
    assert any(re.search(r"\bstamp", p, re.I) and re.search(r"\bhead\b", p, re.I) for p in paragraphs), paragraphs


def test_c6_readme_explains_db_revision_with_a_message_and_autogenerate():
    """criterion 6: the db:revision section shows `-m` and says the migration is autogenerated from model changes."""
    section = _section("pnpm db:revision")
    assert re.search(r"pnpm db:revision\s+-m\b", section), section
    assert re.search(r"autogenerat", section, re.I), section
    assert re.search(r"\bmodels?\b", section, re.I), section


def test_c6_readme_says_to_review_the_generated_migration_before_committing():
    """criterion 6: the db:revision section says to review the generated file in migrations/versions/ before
    committing it."""
    section = _section("pnpm db:revision")
    assert "migrations/versions" in section, section
    paragraphs = [p for p in _paragraphs(section) if re.search(r"\breview", p, re.I)]
    assert paragraphs, f"no paragraph says to review the migration: {section}"
    assert any(re.search(r"\bcommit", p, re.I) for p in paragraphs), paragraphs


def test_c6_readme_says_to_run_db_update_once_on_a_database_built_before_migrations():
    """criterion 6 (review follow-up): a database built by an older `db:push`, before the migrations existed, has
    no Alembic stamp. The README tells the reader to run `pnpm db:update` once to stamp it (bring it under Alembic)."""
    paragraphs = [p for p in _paragraphs(_readme()) if "db:update" in p and re.search(r"\bstamp", p, re.I)]
    assert any(
        re.search(r"\b(before|older|earlier|predates?|existing|unstamped|not stamped)\b", p, re.I) for p in paragraphs
    ), paragraphs
