"""Story 137 (AC3, AC4): the document-level Hobbs engine is gone and the rest of ``_hobbs.py`` is a public module.

- AC3: ``perform_coref``, ``resolve_document_pronouns``, ``_link_quoted_pronouns``, ``get_hobbs_coref_model``,
  ``_quote_link``, ``_mention_np`` and ``_follow_antecedent_chain`` are not defined or referenced anywhere under
  ``backend/packages``. Neither are the old class name and the old private module name. Names are matched as whole
  identifiers, so a different identifier that only contains one of them (``should_perform_coref``) is not a hit.
- AC4: ``pipeline/coref/_hobbs.py`` no longer exists; ``lang3s.nlp.pipeline.coref.hobbs`` sits directly in the coref
  package folder, defines ``HobbsResolver`` (the renamed class, without the document-level engine methods) and keeps
  the names the live sieve, ranker and mention code import.

AC1/AC2 are the ported quoted-speech tests; AC5 (benchmark gates) is covered by the story 116 benchmark tests. This
file spells the retired names, so the repository scan skips it.
"""

from __future__ import annotations

import importlib
import inspect
import re
from pathlib import Path
from types import ModuleType

import pytest

import lang3s.nlp.pipeline.coref as coref

THIS_FILE = Path(__file__).resolve()
PACKAGES_DIR = THIS_FILE.parents[2]
COREF_DIR = Path(coref.__file__).resolve().parent
OLD_MODULE = "lang3s.nlp.pipeline.coref._hobbs"
NEW_MODULE = "lang3s.nlp.pipeline.coref.hobbs"
OLD_CLASS = "HobbsCoref"
NEW_CLASS = "HobbsResolver"

ENGINE_NAMES = (
    "perform_coref",
    "resolve_document_pronouns",
    "_link_quoted_pronouns",
    "get_hobbs_coref_model",
    "_quote_link",
    "_mention_np",
    "_follow_antecedent_chain",
)
RETIRED_NAMES = (*ENGINE_NAMES, OLD_CLASS, "_hobbs")

# Names live code and tests import from the Hobbs module today
KEPT_NAMES = (
    "PRONOUN_FEATURES",
    "MentionFeatures",
    "extract_mention_features",
    "check_agreement",
    "is_singular_pronoun",
    "FIRST_PERSON_SINGULAR",
    "SECOND_PERSON_SINGULAR",
    "AgreementCheck",
    "FEMININE_WORDS",
    "MASCULINE_WORDS",
)

SKIPPED_DIRS = {"__pycache__", ".venv", "node_modules", ".git"}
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


def _skipped_dir(part: str) -> bool:
    return part in SKIPPED_DIRS or (part.startswith(".") and part.endswith("_cache"))


def _text_files() -> list[Path]:
    files: list[Path] = []
    for path in PACKAGES_DIR.rglob("*"):
        if not path.is_file() or path.resolve() == THIS_FILE:
            continue
        if any(_skipped_dir(part) for part in path.relative_to(PACKAGES_DIR).parts[:-1]):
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


def _identifier_lines(text: str, name: str) -> list[int]:
    """Line numbers (1-based) where ``name`` occurs as a whole identifier, not as part of a longer one."""
    pattern = re.compile(rf"(?<![A-Za-z0-9_]){re.escape(name)}(?![A-Za-z0-9_])")
    return [lineno for lineno, line in enumerate(text.splitlines(), start=1) if pattern.search(line)]


def _hobbs_module() -> ModuleType:
    return importlib.import_module(NEW_MODULE)


# ====================================================================================================================
# AC3: the whole-identifier matcher
# ====================================================================================================================


@pytest.mark.parametrize(
    ("text", "name"),
    [
        ("    HobbsCoref().perform_coref(doc)", "perform_coref"),
        ("def perform_coref(self, document):", "perform_coref"),
        ("from lang3s.nlp.pipeline.coref._hobbs import X", "_hobbs"),
        ('"lang3s.nlp.pipeline.coref._hobbs"', "_hobbs"),
        ("from ._hobbs import (", "_hobbs"),
        ("Kept apart so ``_gender_lexicon`` need not import ``_hobbs``.", "_hobbs"),
        ("- **Hobbs (`HobbsCoref`)**", "HobbsCoref"),
        ("node = _mention_np(nps, person)", "_mention_np"),
    ],
)
def test_ac3_matcher_flags_a_whole_identifier(text: str, name: str):
    assert _identifier_lines(text, name) == [1]


@pytest.mark.parametrize(
    ("text", "name"),
    [
        ("from ._helper import NO_COREF_ONTOLOGY_TYPES, should_perform_coref", "perform_coref"),
        ("        if not should_perform_coref(ann):", "perform_coref"),
        ("_hobbs_coref: HobbsCoref | None = None", "_hobbs"),
        ("feats = _hobbs_features(doc, 0, 1, 0)", "_hobbs"),
        ("from lang3s.nlp.pipeline.coref.hobbs import HobbsResolver", "_hobbs"),
        ("test_hobbs_coref.py", "_hobbs"),
        ("class HobbsCorefAdapter:", "HobbsCoref"),
        ("def _quote_link_count():", "_quote_link"),
    ],
)
def test_ac3_matcher_ignores_a_longer_identifier(text: str, name: str):
    assert _identifier_lines(text, name) == []


def test_ac3_matcher_reports_line_numbers():
    text = "a = 1\nx.perform_coref(doc)\nshould_perform_coref(y)\nperform_coref = None\n"

    assert _identifier_lines(text, "perform_coref") == [2, 4]


# ====================================================================================================================
# AC3: no file under backend/packages defines or references a retired name
# ====================================================================================================================


def test_ac3_the_scan_sees_the_packages_tree():
    # Guards the scan below against silently scanning nothing.
    scanned = {path.resolve() for path in _text_files()}

    assert (COREF_DIR / "__init__.py").resolve() in scanned
    assert (COREF_DIR / "_sieve_pronouns.py").resolve() in scanned
    assert (COREF_DIR / "_helper.py").resolve() in scanned
    assert (PACKAGES_DIR / "nlp" / "README.md").resolve() in scanned
    assert THIS_FILE not in scanned


@pytest.mark.parametrize("name", RETIRED_NAMES)
def test_ac3_no_file_under_backend_packages_references_the_retired_name(name: str):
    offenders: list[str] = []
    for path in _text_files():
        text = _read_text(path)
        if text is None or name not in text:
            continue
        lines = text.splitlines()
        for lineno in _identifier_lines(text, name):
            offenders.append(f"{path.relative_to(PACKAGES_DIR)}:{lineno}: {lines[lineno - 1].strip()}")

    assert offenders == [], f"{name!r} is still referenced:\n" + "\n".join(offenders)


# ====================================================================================================================
# AC4: ``_hobbs.py`` is gone and ``hobbs.py`` is the public module
# ====================================================================================================================


def test_ac4_the_private_module_file_no_longer_exists():
    assert not (COREF_DIR / "_hobbs.py").exists()


def test_ac4_the_private_module_can_no_longer_be_imported():
    with pytest.raises(ModuleNotFoundError):
        importlib.import_module(OLD_MODULE)


def test_ac4_the_public_module_sits_directly_in_the_coref_package_folder():
    assert (COREF_DIR / "hobbs.py").is_file()
    assert not (COREF_DIR / "hobbs").exists()
    module_file = _hobbs_module().__file__

    assert module_file is not None
    assert Path(module_file).resolve() == (COREF_DIR / "hobbs.py").resolve()


def test_ac4_the_public_module_defines_hobbs_resolver():
    module = _hobbs_module()
    resolver = getattr(module, NEW_CLASS, None)

    assert inspect.isclass(resolver)
    assert resolver.__module__ == NEW_MODULE
    assert callable(getattr(resolver, "generate_candidates", None))


def test_ac4_the_old_class_name_is_gone():
    assert not hasattr(_hobbs_module(), OLD_CLASS)


@pytest.mark.parametrize("name", ("perform_coref", "resolve_document_pronouns", "_link_quoted_pronouns"))
def test_ac4_hobbs_resolver_has_no_document_engine_method(name: str):
    resolver = getattr(_hobbs_module(), NEW_CLASS)

    assert not hasattr(resolver, name)


@pytest.mark.parametrize("name", ("get_hobbs_coref_model", "_quote_link", "_mention_np", "_follow_antecedent_chain"))
def test_ac4_the_public_module_has_no_document_engine_function(name: str):
    assert not hasattr(_hobbs_module(), name)


@pytest.mark.parametrize("name", KEPT_NAMES)
def test_ac4_the_public_module_keeps_the_names_live_code_uses(name: str):
    assert hasattr(_hobbs_module(), name), name


def test_ac4_hobbs_resolver_still_proposes_the_subject_for_a_later_pronoun():
    from lang3s.nlp.pipeline.spacy import core_nlp
    from lang3s.nlp.schema import Document
    from lang3s.nlp.utils.constituent_tree import build_constituent_tree

    doc = Document.create_text_document(
        document_id="doc1",
        document_title="Test Document",
        text_content="John saw Bill. He waved.",
        document_metadata={"language": "en"},
    )
    core_nlp("en", [doc])
    trees = [build_constituent_tree(sentence) for sentence in doc.text.sentences]
    assert all(tree is not None for tree in trees)
    sentence_trees = [tree for tree in trees if tree is not None]
    he = next(n for n in sentence_trees[1].iter_bfs() if n.label == "NP" and n.start == n.end - 1 and n.start == 4)
    resolver = getattr(_hobbs_module(), NEW_CLASS)()

    candidates = resolver.generate_candidates(he, sentence_trees, 1, "en")

    assert [doc.text.tokens[c.node.start].content for c in candidates][:1] == ["John"]
