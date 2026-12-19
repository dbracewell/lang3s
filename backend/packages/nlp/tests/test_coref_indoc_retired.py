"""Story 136 (AC1, AC2): the unused legacy in-document coref engine is gone.

- AC1: ``pipeline/coref/_indoc_coref.py`` no longer exists, and none of its names (the engine class, its nominal sieve,
  its cluster extraction and person-compatibility helpers, and its two model loaders) is defined or referenced
  anywhere under ``backend/packages``. ``REVERSE_POS_MAP`` in ``ranker``, which only the deleted engine used, is
  removed too.
- AC2: ``lang3s.nlp.pipeline.coref`` no longer exports the engine class.

AC3 is the trimming of the tests that only covered the deleted code; AC4 (unchanged benchmark scores) is covered by the
story 116 benchmark tests. This file spells the retired names, so the repository scan skips it.
"""

from __future__ import annotations

import importlib
from pathlib import Path

import pytest

import lang3s.nlp.pipeline.coref as coref

THIS_FILE = Path(__file__).resolve()
PACKAGES_DIR = THIS_FILE.parents[2]
COREF_DIR = Path(coref.__file__).resolve().parent
ENGINE_MODULE = "lang3s.nlp.pipeline.coref._indoc_coref"
ENGINE_CLASS = "InDocumentCoref"

RETIRED_NAMES = (
    ENGINE_CLASS,
    "_apply_nominal_sieve",
    "_extract_entity_clusters",
    "_clusters_have_incompatible_persons",
    "get_in_document_coref_model",
    "load_coref_model",
    "_indoc_coref",
)

SKIPPED_DIRS = {"__pycache__", ".venv", "node_modules", ".pytest_cache", ".ruff_cache", ".mypy_cache", ".git"}
BINARY_SUFFIXES = {
    ".pt",
    ".pth",
    ".bin",
    ".gz",
    ".zip",
    ".tar",
    ".pkl",
    ".pickle",
    ".npy",
    ".npz",
    ".onnx",
    ".safetensors",
    ".parquet",
    ".duckdb",
    ".db",
    ".sqlite",
    ".so",
    ".pyc",
    ".png",
    ".jpg",
    ".jpeg",
    ".gif",
}


def _text_files() -> list[Path]:
    files: list[Path] = []
    for path in PACKAGES_DIR.rglob("*"):
        if not path.is_file() or path.resolve() == THIS_FILE:
            continue
        if SKIPPED_DIRS.intersection(path.relative_to(PACKAGES_DIR).parts):
            continue
        if path.suffix.lower() in BINARY_SUFFIXES:
            continue
        files.append(path)
    return files


def _read_text(path: Path) -> str | None:
    try:
        data = path.read_bytes()
    except OSError:
        return None
    if b"\x00" in data:
        return None
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return None


# ====================================================================================================================
# AC1: the engine module and its names are gone
# ====================================================================================================================


def test_ac1_the_engine_module_file_no_longer_exists():
    assert not (COREF_DIR / "_indoc_coref.py").exists()


def test_ac1_the_engine_module_can_no_longer_be_imported():
    with pytest.raises(ModuleNotFoundError):
        importlib.import_module(ENGINE_MODULE)


def test_ac1_the_scan_sees_the_packages_tree():
    # Guards the scan below against silently scanning nothing.
    scanned = {path.resolve() for path in _text_files()}

    assert (COREF_DIR / "__init__.py").resolve() in scanned
    assert (COREF_DIR / "ranker.py").resolve() in scanned


@pytest.mark.parametrize("name", RETIRED_NAMES)
def test_ac1_no_file_under_backend_packages_references_the_retired_name(name: str):
    offenders: list[str] = []
    for path in _text_files():
        text = _read_text(path)
        if text is None or name not in text:
            continue
        for lineno, line in enumerate(text.splitlines(), start=1):
            if name in line:
                offenders.append(f"{path.relative_to(PACKAGES_DIR)}:{lineno}: {line.strip()}")

    assert offenders == [], f"{name!r} is still referenced:\n" + "\n".join(offenders)


def test_ac1_ranker_no_longer_defines_the_reverse_pos_map():
    ranker = importlib.import_module("lang3s.nlp.pipeline.coref.ranker")

    assert not hasattr(ranker, "REVERSE_POS_MAP")


def test_ac1_ranker_keeps_the_pos_map_the_live_code_uses():
    ranker = importlib.import_module("lang3s.nlp.pipeline.coref.ranker")

    assert isinstance(ranker.POS_MAP, dict)
    assert "PROPN" in ranker.POS_MAP


# ====================================================================================================================
# AC2: the coref package no longer exports the engine
# ====================================================================================================================


def test_ac2_the_engine_is_not_in_the_coref_package_all():
    assert ENGINE_CLASS not in getattr(coref, "__all__", ())


def test_ac2_the_engine_is_not_an_attribute_of_the_coref_package():
    assert not hasattr(coref, ENGINE_CLASS)


def test_ac2_the_live_coref_exports_remain():
    for name in ("HybridCorefPipeline", "FastCorefRanker", "create_coref_mention", "build_candidate_pairs"):
        # Story 138: the live names are public from their modules, not re-exported by the coref package.
        module = importlib.import_module(
            "lang3s.nlp.pipeline.coref.hybrid" if name == "HybridCorefPipeline" else "lang3s.nlp.pipeline.coref.ranker"
        )
        assert hasattr(module, name), name
