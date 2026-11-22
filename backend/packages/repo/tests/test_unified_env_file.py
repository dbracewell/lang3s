"""Story 006-unified-env-file, criteria 1, 5, and 6: one repo-root ``.env`` for development.

Criterion 1 (files): the root ``.env.example`` replaces ``frontend/.env.example`` and ``backend/.env.example``.

Criterion 5: ``pnpm dev`` (mprocs) and ``pnpm --filter @lang3s/backend dev`` start the backend with ``LANG3S_ENV_FILE``
pointing at the root ``.env``, and both READMEs say to run ``cp .env.example .env`` at the repo root.

Criterion 6: a root ``.dockerignore`` excludes ``.env`` and ``**/.env`` (plus ``.env.*`` and ``**/.env.*``, since Vite
also loads ``.env.local``, ``.env.<mode>``, and ``.env.<mode>.local``), and ``.gitignore`` no longer special-cases
``frontend/.env.example``. (``pnpm test`` passing in CI is enforced by the test gate, not here.)
"""

import json
import re
import shlex
from pathlib import Path
from typing import Any

import pytest
import yaml

# tests -> repo -> packages -> backend -> repo root
REPO_ROOT = Path(__file__).resolve().parents[4]
BACKEND_DIR = REPO_ROOT / "backend"
FRONTEND_DIR = REPO_ROOT / "frontend"
BACKEND_PACKAGE_JSON = BACKEND_DIR / "package.json"
MPROCS_PATH = REPO_ROOT / "mprocs.yaml"
BACKEND_README = BACKEND_DIR / "README.md"
FRONTEND_README = FRONTEND_DIR / "README.md"
DOCKERIGNORE = REPO_ROOT / ".dockerignore"
GITIGNORE = REPO_ROOT / ".gitignore"

ROOT_DOTENV = REPO_ROOT / ".env"


# --------------------------------------------------------------------------------------------------------------------
# Criterion 1: the per-app examples are gone, replaced by the root one
# --------------------------------------------------------------------------------------------------------------------


def test_c1_root_env_example_exists():
    """criterion 1: the repo root has a .env.example."""
    assert (REPO_ROOT / ".env.example").is_file()


@pytest.mark.parametrize("app", ["frontend", "backend"])
def test_c1_per_app_env_example_is_deleted(app: str):
    """criterion 1: frontend/.env.example and backend/.env.example are deleted."""
    assert not (REPO_ROOT / app / ".env.example").exists(), f"{app}/.env.example should be deleted"


# --------------------------------------------------------------------------------------------------------------------
# Criterion 5: the backend dev script points LANG3S_ENV_FILE at the root .env
# --------------------------------------------------------------------------------------------------------------------


def _backend_dev_script() -> str:
    scripts = json.loads(BACKEND_PACKAGE_JSON.read_text(encoding="utf-8"))["scripts"]
    assert "dev" in scripts, f"backend package.json scripts: {sorted(scripts)}"
    return scripts["dev"]


def _env_assignments(script: str) -> dict[str, str]:
    """Leading ``NAME=value`` words of the script (the POSIX-shell way to set a variable for one command)."""
    assignments: dict[str, str] = {}
    for word in shlex.split(script):
        match = re.fullmatch(r"([A-Za-z_][A-Za-z0-9_]*)=(.*)", word)
        if not match:
            break
        assignments[match[1]] = match[2]
    return assignments


def test_c5_backend_dev_script_sets_lang3s_env_file():
    """criterion 5: `pnpm --filter @lang3s/backend dev` sets LANG3S_ENV_FILE for the backend process."""
    script = _backend_dev_script()
    assert "LANG3S_ENV_FILE" in _env_assignments(script), f"dev script does not set LANG3S_ENV_FILE: {script!r}"


def test_c5_backend_dev_script_points_lang3s_env_file_at_the_root_dotenv():
    """criterion 5: LANG3S_ENV_FILE is `../.env`, the root .env relative to backend/, where pnpm runs the script."""
    value = _env_assignments(_backend_dev_script()).get("LANG3S_ENV_FILE")
    assert value == "../.env", f"LANG3S_ENV_FILE={value!r}"
    assert (BACKEND_DIR / value).resolve() == ROOT_DOTENV.resolve()


def test_c5_backend_dev_script_still_starts_the_api():
    """criterion 5 (guard): the dev script still runs the FastAPI service."""
    script = _backend_dev_script()
    assert re.search(r"\buv run python -m lang3s\.services\.main\b", script), script


@pytest.fixture(scope="module")
def mprocs() -> dict[str, Any]:
    data = yaml.safe_load(MPROCS_PATH.read_text(encoding="utf-8"))
    assert isinstance(data, dict)
    return data


def test_c5_root_pnpm_dev_runs_the_backend_dev_script(mprocs: dict[str, Any]):
    """criterion 5: root `pnpm dev` (mprocs) starts the backend through `pnpm --filter @lang3s/backend dev`."""
    backend = mprocs["procs"]["backend"]
    assert backend["cmd"] == ["pnpm", "--filter", "@lang3s/backend", "dev"]
    assert backend.get("cwd") == "<CONFIG_DIR>"


def test_c5_mprocs_does_not_unset_lang3s_env_file_for_the_backend(mprocs: dict[str, Any]):
    """criterion 5: mprocs must not clear or override LANG3S_ENV_FILE, so the dev script's value reaches the backend."""
    env = mprocs["procs"]["backend"].get("env") or {}
    assert "LANG3S_ENV_FILE" not in env, f"mprocs backend env sets LANG3S_ENV_FILE={env['LANG3S_ENV_FILE']!r}"


# --------------------------------------------------------------------------------------------------------------------
# Criterion 5: READMEs say to run `cp .env.example .env` at the repo root
# --------------------------------------------------------------------------------------------------------------------

CP_LINE = re.compile(r"^\s*(?:\$\s*)?cp\s+\.env\.example\s+\.env(?:\s|$)")
REPO_ROOT_WORDING = re.compile(r"\brepo(?:sitory)?[- ]root\b", re.IGNORECASE)
STALE_EXAMPLE = re.compile(r"\b(?:backend|frontend)/\.env\.example\b")


def _cp_line_and_context(readme: Path) -> tuple[str, str]:
    """The `cp .env.example .env` line, and the closest prose line above the code block holding it."""
    lines = readme.read_text(encoding="utf-8").splitlines()
    hits = [i for i, line in enumerate(lines) if CP_LINE.match(line)]
    assert len(hits) == 1, f"{readme.name}: expected one `cp .env.example .env` line, found {len(hits)}"
    index = hits[0]
    fence = index
    while fence >= 0 and not lines[fence].lstrip().startswith("```"):
        fence -= 1
    assert fence >= 0, f"{readme.name}: `cp .env.example .env` is not inside a code block"
    prose = ""
    for line in reversed(lines[:fence]):
        if line.strip():
            prose = line
            break
    return lines[index], prose


@pytest.mark.parametrize("readme", [BACKEND_README, FRONTEND_README], ids=["backend", "frontend"])
def test_c5_readme_says_cp_env_example_at_the_repo_root(readme: Path):
    """criterion 5: the README's `cp .env.example .env` is stated to run at the repo root."""
    line, prose = _cp_line_and_context(readme)
    assert REPO_ROOT_WORDING.search(line) or REPO_ROOT_WORDING.search(prose), (
        f"{readme.relative_to(REPO_ROOT)}: neither the cp line {line!r} nor the text above its code block "
        f"{prose!r} says it runs at the repo root"
    )


@pytest.mark.parametrize("readme", [BACKEND_README, FRONTEND_README], ids=["backend", "frontend"])
def test_c5_readme_cp_line_does_not_say_to_copy_inside_an_app_folder(readme: Path):
    """criterion 5: the cp line does not say to run it inside frontend/ or backend/ ("this folder")."""
    line, _ = _cp_line_and_context(readme)
    assert not re.search(r"this folder|\bfrontend/|\bbackend/", line, re.IGNORECASE), line


@pytest.mark.parametrize("readme", [BACKEND_README, FRONTEND_README], ids=["backend", "frontend"])
def test_c5_readme_does_not_reference_deleted_per_app_env_examples(readme: Path):
    """criterion 5: no `cp backend/.env.example` (or any reference to the deleted per-app examples) remains."""
    text = readme.read_text(encoding="utf-8")
    assert "cp backend/.env.example" not in text
    assert "cp frontend/.env.example" not in text
    stale = STALE_EXAMPLE.findall(text)
    assert stale == [], f"{readme.relative_to(REPO_ROOT)} still references {stale}"


@pytest.mark.parametrize("readme", [BACKEND_README, FRONTEND_README], ids=["backend", "frontend"])
def test_c5_readme_cp_is_not_preceded_by_cd_into_an_app_folder(readme: Path):
    """criterion 5: the code block does not `cd` into frontend/ or backend/ before the cp line."""
    lines = readme.read_text(encoding="utf-8").splitlines()
    hits = [i for i, line in enumerate(lines) if CP_LINE.match(line)]
    assert len(hits) == 1, f"{readme.name}: expected one `cp .env.example .env` line, found {len(hits)}"
    index = hits[0]
    fence = index
    while fence >= 0 and not lines[fence].lstrip().startswith("```"):
        fence -= 1
    block = lines[fence + 1 : index]
    cds = [line for line in block if re.match(r"^\s*cd\s+(?:\./)?(?:frontend|backend)\b", line)]
    assert cds == [], f"{readme.relative_to(REPO_ROOT)} cds into an app folder before cp: {cds}"


# --------------------------------------------------------------------------------------------------------------------
# Criterion 6: .dockerignore and .gitignore
# --------------------------------------------------------------------------------------------------------------------


def _ignore_lines(path: Path) -> list[str]:
    return [line.strip() for line in path.read_text(encoding="utf-8").splitlines()]


def test_c6_root_dockerignore_exists():
    """criterion 6: there is a .dockerignore at the repo root."""
    assert DOCKERIGNORE.is_file(), "no root .dockerignore"


DOTENV_PATTERNS = [".env", "**/.env", ".env.*", "**/.env.*"]


@pytest.mark.parametrize("pattern", DOTENV_PATTERNS)
def test_c6_dockerignore_excludes_dotenv_files(pattern: str):
    """criterion 6: the root .dockerignore excludes `.env`, `**/.env`, and the Vite variants `.env.*`, `**/.env.*`."""
    assert DOCKERIGNORE.is_file(), "no root .dockerignore"
    lines = _ignore_lines(DOCKERIGNORE)
    assert pattern in lines, f".dockerignore lines: {lines}"


@pytest.mark.parametrize("pattern", DOTENV_PATTERNS)
def test_c6_dockerignore_does_not_re_include_dotenv_files(pattern: str):
    """criterion 6: no later `!` rule re-includes the .env files."""
    assert DOCKERIGNORE.is_file(), "no root .dockerignore"
    lines = _ignore_lines(DOCKERIGNORE)
    assert f"!{pattern}" not in lines, f".dockerignore re-includes {pattern}"


def test_c6_gitignore_no_longer_special_cases_frontend_env_example():
    """criterion 6: .gitignore has no `!frontend/.env.example` line."""
    lines = _ignore_lines(GITIGNORE)
    assert not any("frontend/.env.example" in line for line in lines), "found a frontend/.env.example rule"


def test_c6_gitignore_still_ignores_dotenv_files_and_keeps_the_example():
    """criterion 6 (guard): .gitignore still ignores `.env*` and still re-includes `.env.example`."""
    lines = _ignore_lines(GITIGNORE)
    assert ".env*" in lines
    assert "!.env.example" in lines
    assert lines.index(".env*") < lines.index("!.env.example"), "`!.env.example` must come after `.env*`"
