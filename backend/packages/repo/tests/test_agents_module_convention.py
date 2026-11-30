"""Story 047: AGENTS.md documents when backend packages hide modules behind an underscore prefix.

These tests read the "## Backend conventions" section of ``AGENTS.md`` (``CLAUDE.md`` is a symlink to it) and assert
each acceptance criterion of ``backlog/047-private-module-convention.md``. Every assertion runs against the bullet(s)
of that section that state the leading-underscore module convention, so the rule must live in Backend conventions.
Key terms are matched case-insensitively with normalized whitespace, so harmless rewording does not break the tests.
"""

import re
from pathlib import Path

import pytest

# tests -> repo -> packages -> backend -> repo root
REPO_ROOT = Path(__file__).resolve().parents[4]
AGENTS_MD = REPO_ROOT / "AGENTS.md"

BACKEND_HEADING = "## Backend conventions"
FRONTEND_HEADING = "## Frontend conventions"

# Markers that identify a bullet as part of the leading-underscore module convention.
CONVENTION_MARKERS = ("__init__.py", "_job.py", "underscore", "`_` module")

HEAVY_DEPENDENCIES = ("torch", "numpy", "scikit-learn", "umap", "spacy", "gliner", "transformers", "pydantic-ai")


# --------------------------------------------------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------------------------------------------------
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
    """Split a section into top-level bullets, each joined with its indented continuation lines and sub-bullets."""
    bullets: list[str] = []
    current: list[str] | None = None
    for line in section.splitlines():
        if line.startswith("- ") or line.startswith("* "):
            if current is not None:
                bullets.append("\n".join(current))
            current = [line]
        elif current is not None and (line.startswith((" ", "\t")) and line.strip()):
            current.append(line)
        elif current is not None and not line.strip():
            bullets.append("\n".join(current))
            current = None
    if current is not None:
        bullets.append("\n".join(current))
    return bullets


def _is_convention_bullet(bullet: str) -> bool:
    lowered = bullet.lower()
    return any(marker in lowered for marker in CONVENTION_MARKERS)


def _normalize(text: str) -> str:
    """Lowercase, drop backticks, and collapse whitespace."""
    return re.sub(r"\s+", " ", text.replace("`", "")).strip().lower()


def _raw_convention_text() -> str:
    bullets = [b for b in _bullets(_section(BACKEND_HEADING)) if _is_convention_bullet(b)]
    combined = "\n".join(bullets)
    lowered = combined.lower()
    assert bullets and "__init__.py" in lowered and ("_job.py" in lowered or "underscore" in lowered), (
        "The 'Backend conventions' section of AGENTS.md has no bullet stating the leading-underscore module "
        "convention (a bullet mentioning `__init__.py` together with `_job.py` or 'underscore')"
    )
    return combined


def _convention() -> str:
    """The normalized text of the convention bullet(s) in Backend conventions."""
    return _normalize(_raw_convention_text())


def _raw_convention() -> str:
    """The convention bullet(s) with backticks and spacing preserved (for exact code snippets)."""
    return re.sub(r"[ \t]+", " ", _raw_convention_text())


def _assert_mentions(convention: str, *patterns: str) -> None:
    for pattern in patterns:
        assert re.search(pattern, convention), f"Convention text does not match {pattern!r}:\n{convention}"


# --------------------------------------------------------------------------------------------------------------------
# Location: the rule lives in Backend conventions, not Frontend conventions
# --------------------------------------------------------------------------------------------------------------------
def test_convention_lives_in_backend_conventions_not_frontend() -> None:
    convention = _convention()
    assert convention
    frontend = _section(FRONTEND_HEADING)
    frontend_convention = [b for b in _bullets(frontend) if "__init__.py" in b or "_job.py" in b]
    assert not frontend_convention, f"The module convention appears in Frontend conventions: {frontend_convention}"


# --------------------------------------------------------------------------------------------------------------------
# AC1: lightweight packages use leading-underscore modules and re-export from __init__.py with __all__
# --------------------------------------------------------------------------------------------------------------------
def test_ac1_applies_to_packages_using_only_stdlib_pydantic_and_lightweight_lang3s_modules() -> None:
    convention = _convention()
    _assert_mentions(convention, r"standard library", r"pydantic(?!-ai)", r"lightweight", r"lang3s")
    assert re.search(r"imports? only[^.]{0,40}?standard library|only (the )?standard library", convention), (
        "Convention text does not restrict the rule to packages whose modules import *only* the standard library, "
        "pydantic, and lightweight lang3s modules"
    )


def test_ac1_modules_get_a_leading_underscore_with_job_example() -> None:
    convention = _convention()
    _assert_mentions(convention, r"leading underscore|underscore prefix|prefix(ed)? .*with (an? )?(_|underscore)")
    assert "_job.py" in convention, "Convention text does not give `_job.py` as an example"


def test_ac1_public_names_are_reexported_from_init_with_all() -> None:
    convention = _convention()
    _assert_mentions(convention, r"re-?export", r"__init__\.py", r"__all__")


# --------------------------------------------------------------------------------------------------------------------
# AC2: __init__.py must not re-export modules that load heavy dependencies
# --------------------------------------------------------------------------------------------------------------------
def test_ac2_init_must_not_reexport_modules_loading_heavy_dependencies() -> None:
    convention = _convention()
    _assert_mentions(
        convention,
        r"(must not|never|do not|don't|should not) re-?export",
        r"heavy",
        r"(do not|don't|does not|doesn't) need|not need",
    )


@pytest.mark.parametrize("dependency", HEAVY_DEPENDENCIES)
def test_ac2_lists_heavy_dependency(dependency: str) -> None:
    convention = _convention()
    assert re.search(rf"(?<![\w-]){re.escape(dependency)}(?![\w-])", convention), (
        f"Convention text does not list heavy dependency {dependency!r}"
    )


def test_ac2_heavy_packages_keep_public_module_names_and_callers_import_from_module() -> None:
    convention = _convention()
    _assert_mentions(convention, r"public module names?", r"callers? import (directly )?from (the|that) module")


def test_ac2_importing_one_name_never_loads_a_library_it_does_not_use() -> None:
    convention = _convention()
    assert re.search(r"importing one name never loads a library[^.]*?(not|does not|doesn't) use", convention), (
        "Convention text does not say importing one name never loads a library that name does not use"
    )


# --------------------------------------------------------------------------------------------------------------------
# AC3: import direction
# --------------------------------------------------------------------------------------------------------------------
def test_ac3_gives_package_import_example() -> None:
    raw_convention = _raw_convention()
    assert "from lang3s.core.schema import Job" in raw_convention, (
        "Convention text does not contain the example `from lang3s.core.schema import Job`"
    )


def test_ac3_code_outside_package_never_imports_from_underscore_modules() -> None:
    convention = _convention()
    _assert_mentions(convention, r"outside (a|the) package", r"never")
    assert re.search(r"outside (a|the) package.{0,200}?never.{0,80}?(_ modules?|underscore|private)", convention), (
        "Convention text does not say code outside a package never imports from its `_` modules"
    )


def test_ac3_only_tests_in_same_backend_package_may_import_underscore_module() -> None:
    convention = _convention()
    assert re.search(
        r"only tests[^.]*same backend package[^.]*directly|directly[^.]*only tests[^.]*same backend package",
        convention,
    ), (
        "Convention text does not say, in one sentence, that only tests in the same backend package may import a "
        "`_` module directly"
    )
    _assert_mentions(convention, r"directly")


# --------------------------------------------------------------------------------------------------------------------
# AC4: scope
# --------------------------------------------------------------------------------------------------------------------
def test_ac4_applies_to_new_packages() -> None:
    convention = _convention()
    _assert_mentions(convention, r"new packages?")


def test_ac4_applies_to_existing_packages_when_next_refactored() -> None:
    convention = _convention()
    _assert_mentions(convention, r"existing packages?", r"next refactor")


def test_ac4_no_mass_rename_required() -> None:
    convention = _convention()
    _assert_mentions(convention, r"(no|not|without)( a)? mass renam")
