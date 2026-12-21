"""Security guards ensuring `.dockerignore` and `.gitignore` exclude `.env` files."""

from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[4]
DOCKERIGNORE = REPO_ROOT / ".dockerignore"
GITIGNORE = REPO_ROOT / ".gitignore"

DOTENV_PATTERNS = [".env", "**/.env", ".env.*", "**/.env.*"]


def _ignore_lines(path: Path) -> list[str]:
    return [line.strip() for line in path.read_text(encoding="utf-8").splitlines()]


@pytest.mark.parametrize("pattern", DOTENV_PATTERNS)
def test_dockerignore_excludes_dotenv_files_without_re_including(pattern: str):
    assert DOCKERIGNORE.is_file(), "no root .dockerignore"
    lines = _ignore_lines(DOCKERIGNORE)
    assert pattern in lines, f".dockerignore lines: {lines}"
    assert f"!{pattern}" not in lines, f".dockerignore re-includes {pattern}"


def test_gitignore_ignores_dotenv_files_and_keeps_the_example():
    lines = _ignore_lines(GITIGNORE)
    assert ".env*" in lines
    assert "!.env.example" in lines
    assert lines.index(".env*") < lines.index("!.env.example"), "`!.env.example` must come after `.env*`"
