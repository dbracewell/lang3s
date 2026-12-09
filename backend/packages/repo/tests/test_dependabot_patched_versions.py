"""Story 093: vulnerable transitive dependencies flagged by Dependabot resolve to patched versions.

These tests parse ``backend/uv.lock`` and ``frontend/pnpm-lock.yaml`` and assert each acceptance criterion of
``backlog/093-dependabot-vulnerable-deps.md``:

- AC1: ``backend/uv.lock`` resolves ``filelock`` to ``4.3.0`` or later.
- AC2: ``frontend/pnpm-lock.yaml`` resolves every ``qs`` to ``6.16.1`` or later.
- AC3: ``frontend/pnpm-lock.yaml`` resolves every ``minimatch`` to ``11.0.8`` or later and every
  ``postcss-selector-parser`` to ``6.1.5`` or later, and the pnpm overrides that force these versions are declared in
  ``frontend/pnpm-workspace.yaml`` with a comment naming the GHSA advisory.
- AC4: this module is the lockfile test; it fails when any of the four packages resolves below its minimum, and it
  requires every package to be found at least once so a parser bug cannot pass vacuously.
"""

import re
import tomllib
from pathlib import Path
from typing import Any

import pytest
import yaml

# tests -> repo -> packages -> backend -> repo root
REPO_ROOT = Path(__file__).resolve().parents[4]
UV_LOCK = REPO_ROOT / "backend" / "uv.lock"
PNPM_LOCK = REPO_ROOT / "frontend" / "pnpm-lock.yaml"
PNPM_WORKSPACE = REPO_ROOT / "frontend" / "pnpm-workspace.yaml"

# (lockfile, package, minimum patched version)
PATCHED_MINIMUMS: list[tuple[Path, str, str]] = [
    (UV_LOCK, "filelock", "4.3.0"),
    (PNPM_LOCK, "qs", "6.16.1"),
    (PNPM_LOCK, "minimatch", "11.0.8"),
    (PNPM_LOCK, "postcss-selector-parser", "6.1.5"),
]

# Frontend packages that need a pnpm override declared with an advisory comment.
OVERRIDDEN_PACKAGES = ("qs", "minimatch", "postcss-selector-parser")

# A full GitHub Security Advisory id, for example ``GHSA-xxxx-xxxx-xxxx``.
GHSA_ID = re.compile(r"\bGHSA-[0-9a-z]{4}-[0-9a-z]{4}-[0-9a-z]{4}\b", re.IGNORECASE)


# --------------------------------------------------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------------------------------------------------
def _version_tuple(version: str) -> tuple[int, ...]:
    """Parse a plain ``X.Y.Z`` version (ignoring any pre-release or build suffix) into a comparable integer tuple."""
    match = re.match(r"^\d+(?:\.\d+)*", version.strip())
    assert match, f"unparseable version {version!r}"
    return tuple(int(part) for part in match.group(0).split("."))


def _split_name_version(spec: str) -> tuple[str, str]:
    """Split ``name@version`` (``name`` may be scoped, ``@scope/name``) into its name and version parts.

    Returns an empty version when the spec has no ``@version`` part.
    """
    at = spec.find("@", 1) if spec.startswith("@") else spec.find("@")
    if at == -1:
        return spec, ""
    return spec[:at], spec[at + 1 :]


def _uv_lock_versions(package: str) -> list[str]:
    """Return every version of ``package`` resolved in ``backend/uv.lock``."""
    assert UV_LOCK.is_file(), f"{UV_LOCK} is missing"
    data = tomllib.loads(UV_LOCK.read_text(encoding="utf-8"))
    entries: list[dict[str, Any]] = data.get("package", [])
    return [str(entry["version"]) for entry in entries if entry.get("name") == package and "version" in entry]


def _pnpm_lock_versions_from(data: dict[str, Any], package: str) -> list[str]:
    """Return every version of ``package`` resolved under ``packages:`` and ``snapshots:`` of parsed pnpm-lock data.

    Keys look like ``qs@6.15.1``, ``@scope/name@1.2.3`` or ``name@1.2.3(peer@4.5.6)``; the peer suffix is dropped.
    """
    versions: list[str] = []
    for section in ("packages", "snapshots"):
        entries = data.get(section) or {}
        assert isinstance(entries, dict), f"pnpm-lock.yaml {section!r} is not a mapping"
        for key in entries:
            spec = str(key).split("(", 1)[0]
            name, version = _split_name_version(spec)
            if name == package and version:
                versions.append(version)
    return versions


def _pnpm_lock_versions(package: str) -> list[str]:
    """Return every version of ``package`` resolved in ``frontend/pnpm-lock.yaml``."""
    assert PNPM_LOCK.is_file(), f"{PNPM_LOCK} is missing"
    data = yaml.safe_load(PNPM_LOCK.read_text(encoding="utf-8"))
    assert isinstance(data, dict), "pnpm-lock.yaml did not parse to a mapping"
    return _pnpm_lock_versions_from(data, package)


def _below_minimum(versions: list[str], minimum: str) -> list[str]:
    """Return the distinct versions that sort numerically below ``minimum``, in sorted order."""
    return sorted({v for v in versions if _version_tuple(v) < _version_tuple(minimum)}, key=_version_tuple)


def _resolved_versions(lockfile: Path, package: str) -> list[str]:
    if lockfile == UV_LOCK:
        return _uv_lock_versions(package)
    return _pnpm_lock_versions(package)


def _override_target(selector: str) -> str:
    """Return the package an override selector targets.

    Handles bare names (``qs``), version selectors (``qs@<6.16.1``), scoped names (``@scope/name@<1``) and parent
    selectors (``@tailwindcss/typography>postcss-selector-parser``).
    """
    last = selector.split(">")[-1].strip()
    name, _ = _split_name_version(last)
    return name


def _workspace_overrides() -> dict[str, Any]:
    assert PNPM_WORKSPACE.is_file(), f"{PNPM_WORKSPACE} is missing"
    data = yaml.safe_load(PNPM_WORKSPACE.read_text(encoding="utf-8"))
    assert isinstance(data, dict), "pnpm-workspace.yaml did not parse to a mapping"
    overrides = data.get("overrides") or {}
    assert isinstance(overrides, dict), "pnpm-workspace.yaml 'overrides' is not a mapping"
    return overrides


def _override_lines(package: str) -> list[tuple[int, str]]:
    """Return ``(index, line)`` for each raw line of the ``overrides:`` block whose key targets ``package``."""
    lines = PNPM_WORKSPACE.read_text(encoding="utf-8").splitlines()
    try:
        start = next(i for i, line in enumerate(lines) if line.rstrip() == "overrides:")
    except StopIteration:
        pytest.fail("pnpm-workspace.yaml has no top-level 'overrides:' block")
    found: list[tuple[int, str]] = []
    for index in range(start + 1, len(lines)):
        line = lines[index]
        if line.strip() and not line[0].isspace():
            break  # next top-level key
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        key = stripped.split("#", 1)[0]
        key = key.rsplit(":", 1)[0].strip().strip("'\"")
        if _override_target(key) == package:
            found.append((index, line))
    return found


def _has_advisory_comment(lines: list[str], index: int) -> bool:
    """True when the entry at ``index`` has an inline comment naming a full GHSA id, or one directly above it."""
    if "#" in lines[index] and GHSA_ID.search(lines[index].split("#", 1)[1]):
        return True
    cursor = index - 1
    while cursor >= 0 and lines[cursor].strip().startswith("#"):
        if GHSA_ID.search(lines[cursor]):
            return True
        cursor -= 1
    return False


# --------------------------------------------------------------------------------------------------------------------
# AC1, AC2, AC3, AC4: lockfiles resolve every vulnerable package to its patched minimum
# --------------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("lockfile", "package"),
    [(lock, pkg) for lock, pkg, _ in PATCHED_MINIMUMS],
    ids=[f"{lock.name}:{pkg}" for lock, pkg, _ in PATCHED_MINIMUMS],
)
def test_package_is_present_in_lockfile(lockfile: Path, package: str) -> None:
    """AC4: the parser finds each package at least once, so the minimum-version check cannot pass vacuously."""
    assert _resolved_versions(lockfile, package), f"{package} not found in {lockfile.relative_to(REPO_ROOT)}"


@pytest.mark.parametrize(
    ("lockfile", "package", "minimum"),
    PATCHED_MINIMUMS,
    ids=[f"{lock.name}:{pkg}" for lock, pkg, _ in PATCHED_MINIMUMS],
)
def test_package_resolves_to_patched_version(lockfile: Path, package: str, minimum: str) -> None:
    """AC1-AC4: every resolved version of the package is at or above its minimum patched version."""
    versions = _resolved_versions(lockfile, package)
    assert versions, f"{package} not found in {lockfile.relative_to(REPO_ROOT)}"
    too_old = _below_minimum(versions, minimum)
    assert not too_old, (
        f"{lockfile.relative_to(REPO_ROOT)} resolves {package} to {too_old}, below patched minimum {minimum}"
    )


# --------------------------------------------------------------------------------------------------------------------
# AC4: helper sanity checks, so the lockfile parser is not silently wrong
# --------------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("version", "minimum", "below"),
    [
        ("4.2.7", "4.3.0", True),
        ("4.3.0", "4.3.0", False),
        ("4.10.0", "4.3.0", False),
        ("10.2.6", "11.0.8", True),
        ("11.0.8", "11.0.8", False),
        ("6.0.10", "6.1.5", True),
        ("7.1.8", "6.1.5", False),
    ],
)
def test_version_comparison_is_numeric(version: str, minimum: str, below: bool) -> None:
    """AC4: versions compare numerically (``4.10.0`` > ``4.3.0``), not lexically."""
    assert (_version_tuple(version) < _version_tuple(minimum)) is below


@pytest.mark.parametrize(
    ("key", "expected"),
    [
        ("qs@6.15.1", ("qs", "6.15.1")),
        ("minimatch@10.2.6", ("minimatch", "10.2.6")),
        ("@tailwindcss/typography@0.5.19", ("@tailwindcss/typography", "0.5.19")),
        ("postcss-selector-parser", ("postcss-selector-parser", "")),
    ],
)
def test_lockfile_key_parsing(key: str, expected: tuple[str, str]) -> None:
    """AC4: lockfile keys split into name and version, including scoped names."""
    assert _split_name_version(key) == expected


@pytest.mark.parametrize(
    ("package", "expected"),
    [
        ("qs", ["6.15.1", "6.15.1"]),
        ("@scope/pkg", ["1.2.3", "1.2.3"]),
    ],
)
def test_pnpm_lock_parser_strips_peer_suffix(package: str, expected: list[str]) -> None:
    """AC4: peer-dependency suffixes on pnpm-lock keys are dropped before the version is read."""
    data: dict[str, Any] = {
        "packages": {
            "qs@6.15.1": {},
            "@scope/pkg@1.2.3": {},
            "other@9.9.9": {},
        },
        "snapshots": {
            "qs@6.15.1(peer@1.0.0)": {},
            "@scope/pkg@1.2.3(react@18.0.0)": {},
            "other@9.9.9(qs@6.15.1)": {},
        },
    }
    assert _pnpm_lock_versions_from(data, package) == expected


def test_pnpm_lock_parser_handles_missing_sections() -> None:
    """AC4: a lockfile without ``packages`` or ``snapshots`` yields no versions instead of crashing."""
    assert _pnpm_lock_versions_from({"lockfileVersion": "9.0"}, "qs") == []


def test_below_minimum_flags_old_copy_alongside_patched_copy() -> None:
    """AC3/AC4: when a lockfile resolves a package twice, the copy below the minimum is still reported."""
    data: dict[str, Any] = {
        "packages": {
            "postcss-selector-parser@6.0.10": {},
            "postcss-selector-parser@7.1.8": {},
        },
        "snapshots": {
            "postcss-selector-parser@6.0.10": {},
            "postcss-selector-parser@7.1.8": {},
        },
    }
    versions = _pnpm_lock_versions_from(data, "postcss-selector-parser")
    assert sorted(set(versions)) == ["6.0.10", "7.1.8"]
    assert _below_minimum(versions, "6.1.5") == ["6.0.10"]


def test_below_minimum_is_empty_when_all_versions_are_patched() -> None:
    """AC4: versions at or above the minimum are not reported."""
    assert _below_minimum(["6.16.1", "6.16.1", "6.20.0"], "6.16.1") == []


# --------------------------------------------------------------------------------------------------------------------
# AC3: pnpm overrides are declared in pnpm-workspace.yaml with a comment naming the advisory
# --------------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("package", OVERRIDDEN_PACKAGES)
def test_override_declared_in_workspace(package: str) -> None:
    """AC3: frontend/pnpm-workspace.yaml ``overrides`` has an entry targeting the package."""
    targets = {_override_target(str(selector)) for selector in _workspace_overrides()}
    assert package in targets, f"pnpm-workspace.yaml overrides has no entry for {package}; found {sorted(targets)}"


@pytest.mark.parametrize("package", OVERRIDDEN_PACKAGES)
def test_override_has_advisory_comment(package: str) -> None:
    """AC3: every override entry for the package carries a comment naming a GHSA advisory (inline or directly above)."""
    entries = _override_lines(package)
    assert entries, f"pnpm-workspace.yaml overrides has no entry for {package}"
    lines = PNPM_WORKSPACE.read_text(encoding="utf-8").splitlines()
    missing = [line.strip() for index, line in entries if not _has_advisory_comment(lines, index)]
    assert not missing, f"override entries for {package} lack a GHSA advisory id comment: {missing}"


@pytest.mark.parametrize(
    ("lines", "expected"),
    [
        (["  qs@<6.16.1: '>=6.16.1'  # GHSA-"], False),
        (["  # see the GHSA advisories", "  qs@<6.16.1: '>=6.16.1'"], False),
        (["  qs@<6.16.1: '>=6.16.1'  # GHSA-abcd-12"], False),
        (["  qs@<6.16.1: '>=6.16.1'  # GHSA-6rw7-vpxm-498p"], True),
        (["  # GHSA-6RW7-VPXM-498P (qs)", "  qs@<6.16.1: '>=6.16.1'"], True),
        (["  # GHSA-6rw7-vpxm-498p", "", "  qs@<6.16.1: '>=6.16.1'"], False),
    ],
    ids=["bare-prefix", "word-only", "truncated-id", "inline-id", "id-above-uppercase", "id-not-adjacent"],
)
def test_advisory_comment_requires_full_ghsa_id(lines: list[str], expected: bool) -> None:
    """AC3: only a comment naming a full ``GHSA-xxxx-xxxx-xxxx`` id counts as naming the advisory."""
    assert _has_advisory_comment(lines, len(lines) - 1) is expected
