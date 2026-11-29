"""Story 044-rate-limit-client-keying, criterion 5: ``.env.example`` documents the proxy settings.

SvelteKit's adapter-node reads ``ADDRESS_HEADER`` and ``XFF_DEPTH`` to work out ``getClientAddress()``, which the
rate limits key on, and better-auth's client IP detection uses the same ``ADDRESS_HEADER``. The repo-root
``.env.example`` must list both as entries (an active or commented-out assignment line) in its frontend section, with
a comment above them.
"""

import re
from pathlib import Path

import pytest

# tests -> repo -> packages -> backend -> repo root
REPO_ROOT = Path(__file__).resolve().parents[4]
ROOT_ENV_EXAMPLE = REPO_ROOT / ".env.example"

SECTION_RULE = re.compile(r"^#{10,}\s*$")
SECTION_TITLE = re.compile(r"^#\s*(\S.*?)\s*$")
COMMENT = re.compile(r"^\s*#")

PROXY_SETTINGS = ["ADDRESS_HEADER", "XFF_DEPTH"]


def _assignment(name: str) -> re.Pattern[str]:
    """An active (``NAME=``) or commented-out (``# NAME=``) assignment line for ``name``."""
    return re.compile(rf"^\s*(?:#\s*)?(?:export\s+)?{re.escape(name)}\s*=")


def _lines() -> list[str]:
    return ROOT_ENV_EXAMPLE.read_text(encoding="utf-8").splitlines()


def _sections(lines: list[str]) -> dict[str, list[str]]:
    """Map each ``####`` banner's title (for example ``Frontend (frontend/src/env.ts)``) to the lines under it."""
    sections: dict[str, list[str]] = {}
    current: list[str] | None = None
    i = 0
    while i < len(lines):
        if (
            SECTION_RULE.match(lines[i])
            and i + 2 < len(lines)
            and SECTION_RULE.match(lines[i + 2])
            and (title := SECTION_TITLE.match(lines[i + 1]))
        ):
            current = sections.setdefault(title.group(1), [])
            i += 3
            continue
        if current is not None:
            current.append(lines[i])
        i += 1
    return sections


def _frontend_section() -> list[str]:
    sections = _sections(_lines())
    frontend = [lines for title, lines in sections.items() if title.lower().startswith("frontend")]
    assert len(frontend) == 1, f"expected one Frontend section in .env.example, found sections {sorted(sections)}"
    return frontend[0]


def _comment_block_above(lines: list[str], index: int) -> str:
    """The contiguous ``#`` lines directly above ``lines[index]``."""
    start = index
    while start > 0 and COMMENT.match(lines[start - 1]):
        start -= 1
    return "\n".join(lines[start:index])


@pytest.mark.parametrize("name", PROXY_SETTINGS)
def test_s044_c5_env_example_has_an_entry_for_the_proxy_setting(name: str):
    """criterion 5: ``.env.example`` has an (active or commented-out) assignment line for the setting."""
    matches = [line for line in _lines() if _assignment(name).match(line)]
    assert matches, f"no `{name}=` or `# {name}=` line in .env.example"


@pytest.mark.parametrize("name", PROXY_SETTINGS)
def test_s044_c5_proxy_setting_is_in_the_frontend_section(name: str):
    """criterion 5: the entry lives in the frontend section, since adapter-node in the frontend reads it."""
    matches = [line for line in _frontend_section() if _assignment(name).match(line)]
    assert len(matches) == 1, f"expected one `{name}` entry in the Frontend section, found {matches}"


@pytest.mark.parametrize("name", PROXY_SETTINGS)
def test_s044_c5_proxy_setting_is_documented_by_a_comment(name: str):
    """criterion 5: the entry is documented: there is explanatory comment text above it, not just the line."""
    section = _frontend_section()
    indices = [i for i, line in enumerate(section) if _assignment(name).match(line)]
    assert indices, f"no `{name}` entry in the Frontend section"
    # The comment above may be shared by both proxy settings, so drop the other setting's assignment lines.
    block = _comment_block_above(section, indices[0])
    prose = [line for line in block.splitlines() if not any(_assignment(other).match(line) for other in PROXY_SETTINGS)]
    assert any(re.search(r"[A-Za-z]{3,}", line) for line in prose), f"no comment documents `{name}`: {block!r}"


def test_s044_c5_address_header_is_not_set_by_default():
    """criterion 5 (guard): an active, filled-in ``ADDRESS_HEADER`` would make a copied ``.env`` trust a
    client-supplied header without a proxy in front, so any active assignment must be empty."""
    active = re.compile(r"^\s*(?:export\s+)?ADDRESS_HEADER\s*=(.*)$")
    for line in _lines():
        m = active.match(line)
        if m:
            assert m.group(1).strip() in ("", '""', "''"), f"`ADDRESS_HEADER` is set by default: {line!r}"
