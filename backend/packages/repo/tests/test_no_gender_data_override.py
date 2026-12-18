"""Story 131 AC4: no code, test, or documentation in ``nlp`` or ``training`` references a models-dir gender data path.

The gender lexicon loads only the bundled ``gender_data.json.gz`` next to ``_gender_lexicon.py``. This scan reads the
``nlp`` and ``training`` source and test files and their READMEs line by line and flags any line that:

- mentions both ``models_dir`` and ``gender_data`` (``models_dir / "gender_data.json.gz"``,
  ``<models_dir>/gender_data.json``), or
- names a removed override identifier (``_GENDER_OVERRIDES``, ``_OVERRIDE_GZ``, ``_OVERRIDE_JSON``,
  ``_load_override``), or
- uses the phrase "gender data override" (or ``gender_data override``, ``gender override``), case-insensitively.

Bundled references (``gender_data.json.gz`` next to the module, ``build_gender_data --output gender_data.json.gz``)
and other ``models_dir`` assets (``coref.pt``, embeddings) are not flagged.
"""

import re
from pathlib import Path

# tests -> repo -> packages -> backend -> repo root
REPO_ROOT = Path(__file__).resolve().parents[4]
PACKAGES = REPO_ROOT / "backend" / "packages"

SCANNED_DIRS = (
    PACKAGES / "nlp" / "src",
    PACKAGES / "nlp" / "tests",
    PACKAGES / "training" / "src",
    PACKAGES / "training" / "tests",
)
SCANNED_DOCS = (
    PACKAGES / "training" / "README.md",
    PACKAGES / "nlp" / "README.md",
)

OVERRIDE_IDENTIFIERS = re.compile(r"\b(?:_GENDER_OVERRIDES|_OVERRIDE_GZ|_OVERRIDE_JSON|_load_override)\b")
# Optional quotes or backticks may close the name before " override" (``gender_data`` override).
OVERRIDE_PHRASE = re.compile(r"gender(?:[ _-]?data)?[`'\"]*[ _-]override", re.IGNORECASE)


def _is_override_reference(line: str) -> bool:
    if "models_dir" in line and "gender_data" in line:
        return True
    return bool(OVERRIDE_IDENTIFIERS.search(line) or OVERRIDE_PHRASE.search(line))


def _scanned_files() -> list[Path]:
    this_file = Path(__file__).resolve()
    files = [path for directory in SCANNED_DIRS for path in sorted(directory.rglob("*.py"))]
    files += [doc for doc in SCANNED_DOCS if doc.is_file()]
    return [path for path in files if path.resolve() != this_file]


def _hits(path: Path) -> list[str]:
    lines = path.read_text(encoding="utf-8").splitlines()
    rel = path.relative_to(REPO_ROOT).as_posix()
    return [f"{rel}:{number}: {line.strip()}" for number, line in enumerate(lines, 1) if _is_override_reference(line)]


# --------------------------------------------------------------------------------------------------------------------
# The detector itself
# --------------------------------------------------------------------------------------------------------------------


def test_detector_flags_models_dir_gender_data_paths_and_override_names():
    flagged = [
        'path = config.models_dir / "gender_data.json.gz"',
        "- the override, `<models_dir>/gender_data.json.gz` or `<models_dir>/gender_data.json`",
        "path = models_dir / _OVERRIDE_GZ",
        "path = models_dir / _OVERRIDE_JSON",
        "for name in _GENDER_OVERRIDES:",
        "override = _load_override()",
        "the gender data override in ``config.models_dir``",
        "no ``gender_data`` override is read",
        "def _change_gender_override_added(monkeypatch):",
        "Ignoring unreadable Gender Data Override %s",
    ]
    assert [line for line in flagged if not _is_override_reference(line)] == []


def test_detector_ignores_bundled_gender_data_and_other_models_dir_uses():
    ignored = [
        '_BUNDLED_DATA = _HERE / "gender_data.json.gz"',
        "pnpm uv run python -m lang3s.training.coref.build_gender_data --output gender_data.json.gz",
        'output = config.models_dir / "coref.pt"',
        'embedding_dir = models_dir / "embedding"',
        "A known phrase with enough counts overrides the head counts.",
    ]
    assert [line for line in ignored if _is_override_reference(line)] == []


# --------------------------------------------------------------------------------------------------------------------
# AC4: the scan
# --------------------------------------------------------------------------------------------------------------------


def test_scan_covers_the_nlp_and_training_sources_tests_and_readme():
    files = _scanned_files()
    assert (PACKAGES / "training" / "README.md") in files
    assert (PACKAGES / "nlp" / "src" / "lang3s" / "nlp" / "pipeline" / "coref" / "_gender_lexicon.py") in files
    assert (PACKAGES / "training" / "src" / "lang3s" / "training" / "coref" / "feature_cache.py") in files
    assert any(path.parent == PACKAGES / "nlp" / "tests" for path in files)
    assert any(path.parent == PACKAGES / "training" / "tests" for path in files)
    assert Path(__file__).resolve() not in {path.resolve() for path in files}


def test_no_nlp_or_training_file_references_a_models_dir_gender_data_path():
    hits = [hit for path in _scanned_files() for hit in _hits(path)]
    assert hits == [], "models-dir gender data references remain:\n" + "\n".join(hits)
