"""Story 130 (AC2, AC6): the bundled ``nominal_classes.txt`` and its lookup.

Interface under test (approved design, public module ``lang3s.nlp.pipeline.coref.nominal_classes``; the package root
re-exports nothing):

- ``NOMINAL_CLASSES = ("person", "organization", "geo_political_entity", "location", "facility", "product")``.
- ``parse_nominal_classes(lines: Iterable[str]) -> dict[str, str]`` reads ``lemma<TAB>class`` lines, skipping blank
  lines and ``#`` header lines, and lowercases the lemma. A line without exactly one tab-separated lemma and class, or
  with a class outside ``NOMINAL_CLASSES``, raises ``ValueError``.
- ``load_nominal_classes(path: Path | None = None) -> dict[str, str]`` parses ``path``, or the bundled
  ``nominal_classes.txt`` next to ``group_nouns.txt`` when ``path`` is ``None`` (read once and cached).
- ``nominal_class(lemma: str) -> str | None`` looks the lowercased lemma up in ``load_nominal_classes()`` (called
  through its module-level name, so tests patch it with an in-memory list).
- The bundled file maps single-word WordNet 3.0 noun lemmas by the first noun sense's hypernym closure. Its header
  records the source, license, anchor synsets and the regeneration command; ``NOTICE`` mentions the file. WordNet
  (NLTK) is never imported at runtime.

No model download, no GPU and no WordNet. The names under test are imported inside each test, so their absence fails
each test rather than collection.
"""

from __future__ import annotations

import importlib
import re
import subprocess
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

import lang3s.nlp.pipeline.coref as coref_package

COREF_DIR = Path(coref_package.__file__).resolve().parent
BUNDLED = COREF_DIR / "nominal_classes.txt"
GROUP_NOUNS = COREF_DIR / "group_nouns.txt"
NOTICE = COREF_DIR / "NOTICE"
MODULE = "lang3s.nlp.pipeline.coref.nominal_classes"
CLASSES = ("person", "organization", "geo_political_entity", "location", "facility", "product")
SYNSET = re.compile(r"\b[a-z][a-z0-9_'-]*\.n\.\d{2}\b")


def _module() -> ModuleType:
    return importlib.import_module(MODULE)


def _header() -> list[str]:
    return [line for line in BUNDLED.read_text(encoding="utf-8").splitlines() if line.startswith("#")]


def _entries() -> list[tuple[str, str]]:
    rows: list[tuple[str, str]] = []
    for line in BUNDLED.read_text(encoding="utf-8").splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        lemma, cls = line.split("\t")
        rows.append((lemma, cls))
    return rows


# ====================================================================================================================
# Public names
# ====================================================================================================================


def test_nominal_classes_constant_is_exported_in_ner_order():
    from lang3s.nlp.pipeline.coref.nominal_classes import NOMINAL_CLASSES

    assert NOMINAL_CLASSES == CLASSES
    assert "NOMINAL_CLASSES" in _module().__all__


@pytest.mark.parametrize("name", ["NOMINAL_CLASSES", "load_nominal_classes", "nominal_class", "parse_nominal_classes"])
def test_lookup_names_are_exported_from_the_package(name: str):
    # Story 138: public from the ``nominal_classes`` module, not re-exported by the coref package.
    assert name in _module().__all__
    assert hasattr(_module(), name)


def test_nominal_classes_match_the_ner_map_labels():
    from lang3s.nlp.pipeline.coref.nominal_classes import NOMINAL_CLASSES
    from lang3s.nlp.pipeline.coref.ranker import NER_MAP

    assert set(NOMINAL_CLASSES) == set(NER_MAP)


# ====================================================================================================================
# parse_nominal_classes and nominal_class with an in-memory list
# ====================================================================================================================

IN_MEMORY = [
    "# Nominal classes for a test",
    "# Source: nowhere",
    "",
    "company\torganization",
    "city\tgeo_political_entity",
    "Teacher\tperson",
    "   ",
    "airport\tfacility",
]


def test_parse_reads_lemma_class_lines_and_skips_headers_and_blanks():
    from lang3s.nlp.pipeline.coref.nominal_classes import parse_nominal_classes

    assert parse_nominal_classes(IN_MEMORY) == {
        "company": "organization",
        "city": "geo_political_entity",
        "teacher": "person",
        "airport": "facility",
    }


def test_parse_accepts_trailing_newlines_from_a_file_handle():
    from lang3s.nlp.pipeline.coref.nominal_classes import parse_nominal_classes

    assert parse_nominal_classes(["company\torganization\n", "city\tgeo_political_entity\n"]) == {
        "company": "organization",
        "city": "geo_political_entity",
    }


def test_parse_of_nothing_is_empty():
    from lang3s.nlp.pipeline.coref.nominal_classes import parse_nominal_classes

    assert parse_nominal_classes([]) == {}
    assert parse_nominal_classes(["# only a header", ""]) == {}


@pytest.mark.parametrize(
    "line",
    [
        "company organization",
        "company",
        "company\torganization\textra",
        "\torganization",
        "company\t",
    ],
    ids=["space-separated", "no-class", "three-fields", "no-lemma", "empty-class"],
)
def test_parse_rejects_a_malformed_line(line: str):
    from lang3s.nlp.pipeline.coref.nominal_classes import parse_nominal_classes

    with pytest.raises(ValueError):
        parse_nominal_classes(["company\torganization", line])


@pytest.mark.parametrize("cls", ["animal", "ORGANIZATION", "gpe", ""])
def test_parse_rejects_an_unknown_class(cls: str):
    from lang3s.nlp.pipeline.coref.nominal_classes import parse_nominal_classes

    with pytest.raises(ValueError):
        parse_nominal_classes([f"dog\t{cls}"])


def test_load_reads_a_given_path(tmp_path: Path):
    from lang3s.nlp.pipeline.coref.nominal_classes import load_nominal_classes

    path = tmp_path / "classes.txt"
    path.write_text("\n".join(IN_MEMORY) + "\n", encoding="utf-8")

    assert load_nominal_classes(path) == {
        "company": "organization",
        "city": "geo_political_entity",
        "teacher": "person",
        "airport": "facility",
    }


def test_load_of_a_bad_path_file_raises_value_error(tmp_path: Path):
    from lang3s.nlp.pipeline.coref.nominal_classes import load_nominal_classes

    path = tmp_path / "classes.txt"
    path.write_text("dog\tanimal\n", encoding="utf-8")

    with pytest.raises(ValueError):
        load_nominal_classes(path)


def _in_memory(monkeypatch: pytest.MonkeyPatch) -> list[Any]:
    """Patch the module-level loader with the parsed ``IN_MEMORY`` list; record each call."""
    from lang3s.nlp.pipeline.coref.nominal_classes import parse_nominal_classes

    calls: list[Any] = []
    classes = parse_nominal_classes(IN_MEMORY)

    def fake(path: Path | None = None) -> dict[str, str]:
        calls.append(path)
        return classes

    monkeypatch.setattr(_module(), "load_nominal_classes", fake)
    return calls


def test_nominal_class_looks_lemmas_up_in_the_loaded_list(monkeypatch: pytest.MonkeyPatch):
    in_memory = _in_memory(monkeypatch)
    from lang3s.nlp.pipeline.coref.nominal_classes import nominal_class

    assert nominal_class("company") == "organization"
    assert nominal_class("city") == "geo_political_entity"
    assert nominal_class("teacher") == "person"
    assert in_memory, "nominal_class must read the list through the module-level load_nominal_classes"


def test_nominal_class_lowercases_the_lemma(monkeypatch: pytest.MonkeyPatch):
    _in_memory(monkeypatch)
    from lang3s.nlp.pipeline.coref.nominal_classes import nominal_class

    assert nominal_class("Company") == "organization"
    assert nominal_class("CITY") == "geo_political_entity"


@pytest.mark.parametrize("lemma", ["banana", "", "compan", "company organization"])
def test_nominal_class_of_an_unlisted_lemma_is_none(lemma: str, monkeypatch: pytest.MonkeyPatch):
    _in_memory(monkeypatch)
    from lang3s.nlp.pipeline.coref.nominal_classes import nominal_class

    assert nominal_class(lemma) is None


# ====================================================================================================================
# The bundled nominal_classes.txt
# ====================================================================================================================


def test_bundled_file_sits_next_to_group_nouns():
    assert GROUP_NOUNS.is_file()
    assert BUNDLED.is_file()
    assert BUNDLED.parent == GROUP_NOUNS.parent


def test_bundled_file_header_records_the_source_and_license():
    header = "\n".join(_header())

    assert "WordNet 3.0" in header
    assert "license" in header.lower()


def test_bundled_file_header_records_the_first_sense_hypernym_rule():
    header = "\n".join(_header()).lower()

    assert "first" in header
    assert "hypernym" in header


def test_bundled_file_header_records_the_anchor_synsets_of_every_class():
    header = "\n".join(_header())

    for cls in CLASSES:
        assert cls in header, cls
    anchors = set(SYNSET.findall(header))
    assert "person.n.01" in anchors
    assert len(anchors) >= len(CLASSES), anchors


def test_bundled_file_header_records_the_regeneration_command():
    header = "\n".join(_header())

    assert "regenerate" in header.lower()
    assert "pnpm uv run" in header
    assert "nltk" in header.lower()


def test_bundled_entries_are_single_word_lowercase_lemmas_with_a_known_class():
    entries = _entries()

    assert len(entries) >= 1000
    for lemma, cls in entries:
        assert lemma == lemma.lower(), lemma
        assert lemma and not re.search(r"[\s_]", lemma), lemma
        assert cls in CLASSES, (lemma, cls)


def test_bundled_entries_are_sorted_and_unique():
    lemmas = [lemma for lemma, _ in _entries()]

    assert lemmas == sorted(lemmas)
    assert len(lemmas) == len(set(lemmas))


def test_bundled_file_uses_every_class():
    assert {cls for _, cls in _entries()} == set(CLASSES)


def test_bundled_file_maps_company_and_city():
    entries = dict(_entries())

    assert entries["company"] == "organization"
    assert entries["city"] == "geo_political_entity"


def test_default_load_reads_the_bundled_file():
    from lang3s.nlp.pipeline.coref.nominal_classes import load_nominal_classes, parse_nominal_classes

    loaded = load_nominal_classes()

    assert loaded == parse_nominal_classes(BUNDLED.read_text(encoding="utf-8").splitlines())
    assert loaded["company"] == "organization"


def test_default_load_is_cached():
    from lang3s.nlp.pipeline.coref.nominal_classes import load_nominal_classes

    assert load_nominal_classes() is load_nominal_classes()


def test_nominal_class_reads_the_bundled_file_by_default():
    from lang3s.nlp.pipeline.coref.nominal_classes import nominal_class

    assert nominal_class("company") == "organization"
    assert nominal_class("city") == "geo_political_entity"
    assert nominal_class("xyzzyplugh") is None


def test_notice_mentions_the_bundled_file():
    notice = NOTICE.read_text(encoding="utf-8")

    assert "nominal_classes.txt" in notice
    section = notice[notice.index("nominal_classes.txt") :]
    assert "WordNet" in section


# ====================================================================================================================
# WordNet is not used at runtime
# ====================================================================================================================


def test_runtime_modules_do_not_import_nltk_or_wordnet():
    for name in ("nominal_classes.py", "ranker.py"):
        source = (COREF_DIR / name).read_text(encoding="utf-8")
        assert not re.search(r"^\s*(import|from)\s+(nltk|wordnet)\b", source, re.MULTILINE), name


def test_looking_up_a_nominal_class_never_loads_nltk():
    code = (
        "import sys\n"
        "from lang3s.nlp.pipeline.coref.nominal_classes import nominal_class\n"
        "assert nominal_class('company') == 'organization'\n"
        "print('nltk' in sys.modules)\n"
    )

    result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=300)

    assert result.returncode == 0, result.stderr
    assert result.stdout.strip().splitlines()[-1] == "False"
