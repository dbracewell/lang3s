"""Story 051-analytics-annotation-counts-api, AC8: AGENTS.md says which query API each database uses.

``CLAUDE.md`` is a symlink to ``AGENTS.md``. The "## Backend conventions" section must say that Postgres queries use the
SQLAlchemy expression API and that DuckDB analytics queries use the Ibis expression API. Terms are matched
case-insensitively within a single bullet, so harmless rewording does not break the tests.
"""

import re
from pathlib import Path

import pytest

# tests -> repo -> packages -> backend -> repo root
REPO_ROOT = Path(__file__).resolve().parents[4]
AGENTS_MD = REPO_ROOT / "AGENTS.md"
CLAUDE_MD = REPO_ROOT / "CLAUDE.md"

BACKEND_HEADING = "## Backend conventions"


def _section(heading: str) -> str:
    """Return the text of an AGENTS.md ``## `` section, from its heading up to the next ``## `` heading."""
    assert AGENTS_MD.is_file(), f"{AGENTS_MD} is missing"
    lines = AGENTS_MD.read_text(encoding="utf-8").splitlines()
    try:
        start = next(i for i, line in enumerate(lines) if line.strip() == heading)
    except StopIteration:
        pytest.fail(f"AGENTS.md has no {heading!r} section")
    body: list[str] = []
    for line in lines[start + 1 :]:
        if line.startswith("## "):
            break
        body.append(line)
    return "\n".join(body)


def _bullets(section: str) -> list[str]:
    """Split a section into top-level bullets, each joined with its indented continuation lines."""
    bullets: list[str] = []
    current: list[str] | None = None
    for line in section.splitlines():
        if line.startswith(("- ", "* ")):
            if current is not None:
                bullets.append(" ".join(current))
            current = [line]
        elif current is not None and line.startswith((" ", "\t")) and line.strip():
            current.append(line.strip())
        elif current is not None and not line.strip():
            bullets.append(" ".join(current))
            current = None
    if current is not None:
        bullets.append(" ".join(current))
    return bullets


def _bullet_with(*patterns: str) -> str | None:
    for bullet in _bullets(_section(BACKEND_HEADING)):
        if all(re.search(p, bullet, re.IGNORECASE) for p in patterns):
            return bullet
    return None


def test_ac8_claude_md_is_agents_md() -> None:
    assert CLAUDE_MD.resolve() == AGENTS_MD.resolve()


def test_ac8_backend_conventions_say_postgres_queries_use_sqlalchemy_expression_api() -> None:
    bullet = _bullet_with(r"postgres", r"sqlalchemy", r"expression api")
    assert bullet, "No Backend conventions bullet says Postgres queries use the SQLAlchemy expression API"


def test_ac8_backend_conventions_say_duckdb_analytics_queries_use_ibis_expression_api() -> None:
    bullet = _bullet_with(r"duckdb", r"ibis", r"expression api", r"analytic")
    assert bullet, "No Backend conventions bullet says DuckDB analytics queries use the Ibis expression API"
