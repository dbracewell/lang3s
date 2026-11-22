"""Story 009-ontology-seed, criteria 1 and 6: the `pnpm db:seed` scripts and the backend README.

Criterion 6: root `pnpm db:seed` runs the backend's `db:seed` script, which is exactly
`LANG3S_ENV_FILE=../.env uv run python -m lang3s.services.db seed-ontology`. `backend/README.md` documents
`pnpm db:seed` and its add-missing-only behaviour (existing rows are left as they are; only missing nodes and
mappings are added).

Criterion 1: the README also says `pnpm db:push` loads the ontology.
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
ROOT_PACKAGE_JSON = REPO_ROOT / "package.json"
BACKEND_PACKAGE_JSON = BACKEND_DIR / "package.json"
BACKEND_README = BACKEND_DIR / "README.md"

BACKEND_SEED_STEP = re.compile(r"^pnpm (?:--filter|-F) @lang3s/backend (?:run )?db:seed$")
HEADING = re.compile(r"^\s{0,3}#{1,6}\s")


def _scripts(path: Path) -> dict[str, str]:
    return json.loads(path.read_text(encoding="utf-8"))["scripts"]


def _root_db_seed() -> str:
    scripts = _scripts(ROOT_PACKAGE_JSON)
    assert "db:seed" in scripts, f"root package.json scripts: {sorted(scripts)}"
    return scripts["db:seed"]


# --------------------------------------------------------------------------------------------------------------------
# Criterion 6: the scripts
# --------------------------------------------------------------------------------------------------------------------


def test_c6_backend_db_seed_script_is_exact():
    """criterion 6: backend/package.json `db:seed` is exactly the story's command."""
    scripts = _scripts(BACKEND_PACKAGE_JSON)
    assert scripts.get("db:seed") == "LANG3S_ENV_FILE=../.env uv run python -m lang3s.services.db seed-ontology"


def test_c6_backend_db_push_script_is_unchanged():
    """criterion 6 (guard): adding db:seed leaves the backend db:push script as story 008 set it."""
    scripts = _scripts(BACKEND_PACKAGE_JSON)
    assert scripts.get("db:push") == "LANG3S_ENV_FILE=../.env uv run python -m lang3s.services.db push"


def test_c6_root_db_seed_runs_the_backend_db_seed_script():
    """criterion 6: root `db:seed` is a single step that runs the backend's `db:seed` script."""
    script = _root_db_seed().strip()
    assert BACKEND_SEED_STEP.match(script), f"root db:seed should run the backend db:seed script: {script!r}"


def test_c6_root_db_seed_does_not_chain_or_hide_failures():
    """criterion 6: no `;`, `&&`, `||`, pipe or background `&` in the root script."""
    script = _root_db_seed()
    assert not re.search(r"[;|&]", script), f"root db:seed should be one command: {script!r}"


@pytest.mark.skipif(sys.platform == "win32", reason="needs a POSIX shell")
@pytest.mark.parametrize(("fail", "expect_zero"), [("", True), ("db:seed", False)], ids=["succeeds", "fails"])
def test_c6_root_db_seed_runs_the_backend_and_passes_its_exit_code(tmp_path: Path, fail: str, expect_zero: bool):
    """criterion 6: running root `db:seed` calls pnpm once for the backend db:seed and exits with its status."""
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


# --------------------------------------------------------------------------------------------------------------------
# Criteria 1 and 6: the backend README
# --------------------------------------------------------------------------------------------------------------------


def _readme() -> str:
    return BACKEND_README.read_text(encoding="utf-8")


def _section_mentioning(needle: str) -> str:
    """The README section (heading to next heading of any level) that first mentions ``needle``."""
    lines = _readme().splitlines()
    hits = [i for i, line in enumerate(lines) if needle in line]
    assert hits, f"backend/README.md never mentions `{needle}`"
    start = next((i for i in range(hits[0], -1, -1) if HEADING.match(lines[i])), 0)
    end = next((i for i in range(hits[0] + 1, len(lines)) if HEADING.match(lines[i])), len(lines))
    return "\n".join(lines[start:end])


def test_c6_readme_documents_pnpm_db_seed():
    """criterion 6: the backend README mentions `pnpm db:seed`."""
    _section_mentioning("pnpm db:seed")


def test_c6_readme_db_seed_section_mentions_the_ontology():
    """criterion 6: the section documenting db:seed says it loads the ontology."""
    section = _section_mentioning("pnpm db:seed")
    assert re.search(r"ontolog", section, re.I), section


def _seed_paragraphs() -> list[str]:
    """Paragraphs of the db:seed section that talk about the seed or the ontology (not story 008's schema notes)."""
    paragraphs = re.split(r"\n\s*\n", _section_mentioning("pnpm db:seed"))
    hits = [p for p in paragraphs if re.search(r"ontolog|db:seed|\bseed", p, re.I)]
    assert hits, "no paragraph in the db:seed section talks about the seed or the ontology"
    return hits


def test_c6_readme_says_missing_nodes_and_mappings_are_added():
    """criterion 6: a seed paragraph says only missing nodes or mappings are added."""
    paragraphs = _seed_paragraphs()
    assert any(
        re.search(r"\bmissing\b", p, re.I) and re.search(r"\b(add|adds|added|insert|inserts|inserted)\b", p, re.I)
        for p in paragraphs
    ), paragraphs


def test_c6_readme_says_existing_rows_are_not_changed():
    """criterion 6: a seed paragraph says existing rows are not updated, overwritten or changed."""
    pattern = (
        r"(never|not|n't|without)\s+(\w+\s+){0,3}(updat|overwrit|chang|modif|touch)"
        r"|\b(unchanged|untouched|left as|stay|stays|kept|keeps|preserved?)\b"
    )
    paragraphs = _seed_paragraphs()
    assert any(re.search(r"\bexist", p, re.I) and re.search(pattern, p, re.I) for p in paragraphs), paragraphs


def test_c1_readme_says_db_push_loads_the_ontology():
    """criterion 1: the README says `pnpm db:push` loads the ontology too."""
    section = _section_mentioning("pnpm db:push")
    assert re.search(r"ontolog", section, re.I), section
