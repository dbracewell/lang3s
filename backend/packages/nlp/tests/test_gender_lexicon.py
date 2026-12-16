# pyright: reportPrivateUsage=false
"""Tests for story 109: a runtime ``GenderLexicon`` that loads trained gender data (bundled ``gender_data.json.gz``
plus an optional override in ``config.models_dir``) and answers gender, number, and animacy lookups.

No models are loaded; ``config.root_dir`` points at a tmp dir so the real models directory is never read.
"""

import dataclasses
import gzip
import json
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest

from lang3s.core import config
from lang3s.nlp.pipeline.coref import GenderInfo, GenderLexicon, get_gender_lexicon
from lang3s.nlp.pipeline.coref import _gender_lexicon as lexicon_module

MASC = frozenset({"Masc"})
FEM = frozenset({"Fem"})
NEUT = frozenset({"Neut"})
AMBIGUOUS = frozenset({"Masc", "Fem"})


# --- fixtures and helpers ---------------------------------------------------------------------------------------------


@pytest.fixture
def models_dir(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    monkeypatch.setattr(config, "root_dir", tmp_path)
    path = config.models_dir
    path.mkdir(parents=True, exist_ok=True)
    return path


@pytest.fixture
def logger(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    mock = MagicMock()
    monkeypatch.setattr(lexicon_module, "logger", mock)
    return mock


def _payload(
    given_names: dict[str, list[int]] | None = None,
    heads: dict[str, list[int]] | None = None,
    phrases: dict[str, list[int]] | None = None,
) -> dict[str, Any]:
    return {
        "schema_version": 1,
        "count_order": ["male", "female", "neutral", "plural"],
        "min_count": 5,
        "given_names": given_names or {},
        "heads": heads or {},
        "phrases": phrases or {},
    }


def _write_gz(path: Path, payload: Any) -> Path:
    with gzip.open(path, "wt", encoding="utf-8") as fh:
        json.dump(payload, fh)
    return path


def _write_json(path: Path, payload: Any) -> Path:
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def _info(gender: frozenset[str], number: str = "Sing", animate: bool = True) -> GenderInfo:
    return GenderInfo(gender=gender, number=number, animate=animate)


# --- GenderInfo shape -------------------------------------------------------------------------------------------------


def test_gender_info_is_frozen_dataclass_with_expected_fields():
    """AC2: lookups report gender, number, and animacy."""
    info = GenderInfo(gender=FEM, number="Sing", animate=True)
    assert dataclasses.is_dataclass(info)
    # Story 124 AC2 adds ``collective``.
    assert {f.name for f in dataclasses.fields(info)} == {"gender", "number", "animate", "collective"}
    with pytest.raises(dataclasses.FrozenInstanceError):
        info.gender = MASC  # pyright: ignore[reportAttributeAccessIssue]


def test_public_names_are_exported_from_coref_package():
    """AC1: the lexicon lives in ``lang3s.nlp.pipeline.coref``."""
    import lang3s.nlp.pipeline.coref as coref

    for name in ("GenderInfo", "GenderLexicon", "get_gender_lexicon"):
        assert name in coref.__all__


# --- AC1: bundled data, override overlay, lazy loading ---------------------------------------------------------------


def test_bundled_gzip_data_and_person_nouns_ship_next_to_module():
    """AC1/AC5: a gzip ``gender_data.json.gz`` and a ``person_nouns.txt`` are packaged with the module."""
    here = Path(lexicon_module.__file__).parent
    data_file = here / "gender_data.json.gz"
    assert data_file.is_file()
    with gzip.open(data_file, "rt", encoding="utf-8") as fh:
        payload = json.load(fh)
    assert isinstance(payload, dict)
    for section in ("given_names", "heads", "phrases"):
        assert isinstance(payload[section], dict) and payload[section]
    nouns_file = here / "person_nouns.txt"
    assert nouns_file.is_file()
    words = [
        line.strip()
        for line in nouns_file.read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.strip().startswith("#")
    ]
    assert words, "person_nouns.txt holds no words"
    assert all(w == w.lower() for w in words)


def test_gz_override_overlays_bundled_data(models_dir: Path, logger: MagicMock):
    """AC1: ``models_dir/gender_data.json.gz`` replaces bundled entries and adds new ones; other keys remain."""
    _write_gz(
        models_dir / "gender_data.json.gz",
        _payload(given_names={"priya": [50, 0, 0, 0], "zzqx": [0, 50, 0, 0]}),
    )
    lexicon = GenderLexicon()
    assert lexicon.lookup_name("Priya") == _info(MASC)
    assert lexicon.lookup_name("Zzqx") == _info(FEM)
    # Bundled key not present in the override is kept.
    assert lexicon.lookup_name("Boris") == _info(MASC)
    logger.warning.assert_not_called()


def test_json_override_used_when_no_gz_override(models_dir: Path, logger: MagicMock):
    """AC1: plain ``gender_data.json`` is the override when no ``.gz`` exists."""
    _write_json(models_dir / "gender_data.json", _payload(given_names={"zzqx": [0, 50, 0, 0]}))
    lexicon = GenderLexicon()
    assert lexicon.lookup_name("zzqx") == _info(FEM)
    assert lexicon.lookup_name("Priya") == _info(FEM)
    logger.warning.assert_not_called()


def test_gz_override_preferred_over_json_override(models_dir: Path, logger: MagicMock):
    """AC1: when both overrides exist the ``.gz`` one wins and the ``.json`` one is ignored."""
    _write_gz(models_dir / "gender_data.json.gz", _payload(given_names={"zzqx": [0, 50, 0, 0]}))
    _write_json(models_dir / "gender_data.json", _payload(given_names={"zzqx": [50, 0, 0, 0], "yyqw": [50, 0, 0, 0]}))
    lexicon = GenderLexicon()
    assert lexicon.lookup_name("zzqx") == _info(FEM)
    assert lexicon.lookup_name("yyqw") is None


def test_override_sections_overlay_per_key(models_dir: Path):
    """AC1: overlay is per section and per key, for heads and phrases as well as given names."""
    _write_gz(
        models_dir / "gender_data.json.gz",
        _payload(heads={"zzqxer": [0, 40, 0, 0]}, phrases={"zzqxer queen": [0, 40, 0, 0]}),
    )
    lexicon = GenderLexicon(person_nouns={"zzqxer"})
    assert lexicon.lookup_noun("zzqxer") == _info(FEM)
    assert lexicon.lookup_noun("zzqxer", "zzqxer queen") == _info(FEM)
    # The given_names section is untouched by an override with an empty given_names section.
    assert lexicon.lookup_name("Priya") == _info(FEM)


def test_loading_is_lazy_override_written_after_construction_is_applied(models_dir: Path):
    """AC1: nothing is loaded at construction; the override present at first lookup is used."""
    lexicon = GenderLexicon()
    _write_gz(models_dir / "gender_data.json.gz", _payload(given_names={"zzqx": [0, 50, 0, 0]}))
    assert lexicon.lookup_name("zzqx") == _info(FEM)


def test_loading_is_lazy_corrupt_override_warns_only_on_first_lookup(models_dir: Path, logger: MagicMock):
    """AC1: constructing reads no file; the override is read (and its failure reported) on the first lookup."""
    (models_dir / "gender_data.json.gz").write_bytes(b"not gzip at all")
    lexicon = GenderLexicon()
    logger.warning.assert_not_called()
    lexicon.lookup_name("Priya")
    assert logger.warning.called


def test_data_loaded_only_once(models_dir: Path):
    """AC1: data is loaded on the first lookup and then reused (a later override is not picked up)."""
    lexicon = GenderLexicon()
    assert lexicon.lookup_name("zzqx") is None
    _write_gz(models_dir / "gender_data.json.gz", _payload(given_names={"zzqx": [0, 50, 0, 0]}))
    assert lexicon.lookup_name("zzqx") is None


def test_explicit_data_reads_nothing_from_disk(models_dir: Path, logger: MagicMock):
    """AC1: an explicit payload is used as-is; neither bundled data nor an override is read."""
    (models_dir / "gender_data.json.gz").write_bytes(b"not gzip at all")
    lexicon = GenderLexicon(_payload(given_names={"zzqx": [0, 50, 0, 0]}))
    assert lexicon.lookup_name("zzqx") == _info(FEM)
    assert lexicon.lookup_name("Priya") is None  # bundled data not loaded
    logger.warning.assert_not_called()


def test_get_gender_lexicon_returns_cached_instance():
    """AC1: the module-level accessor returns one shared lexicon."""
    get_gender_lexicon.cache_clear()
    try:
        first = get_gender_lexicon()
        assert isinstance(first, GenderLexicon)
        assert get_gender_lexicon() is first
    finally:
        get_gender_lexicon.cache_clear()


# --- AC2: inference from counts with configurable thresholds ---------------------------------------------------------


@pytest.mark.parametrize(
    ("counts", "expected"),
    [
        pytest.param([401198, 135600, 0, 0], AMBIGUOUS, id="about-3-to-1-male-is-ambiguous"),
        pytest.param([286185, 9823, 0, 0], MASC, id="strongly-male"),
        pytest.param([113542, 330147, 0, 0], AMBIGUOUS, id="about-3-to-1-female-is-ambiguous"),
        pytest.param([0, 6562, 0, 0], FEM, id="only-female"),
        pytest.param([400, 100, 0, 0], AMBIGUOUS, id="ratio-boundary-inclusive"),
        pytest.param([401, 100, 0, 0], MASC, id="just-past-ratio"),
        pytest.param([0, 0, 0, 10], AMBIGUOUS, id="no-gendered-counts-is-ambiguous"),
    ],
)
def test_name_gender_inference(counts: list[int], expected: frozenset[str]):
    """AC2: dominant gender wins unless the minority count times the ratio reaches the majority."""
    lexicon = GenderLexicon(_payload(given_names={"zzqx": counts}), person_nouns=set())
    assert lexicon.lookup_name("zzqx") == _info(expected)


def test_names_are_always_singular_and_animate():
    """AC2: proper names are number Sing and animate, even with plural-dominant counts."""
    lexicon = GenderLexicon(_payload(given_names={"zzqx": [1, 1, 0, 50]}), person_nouns=set())
    info = lexicon.lookup_name("zzqx")
    assert info is not None
    assert info.number == "Sing"
    assert info.animate is True


def test_min_count_boundary_default():
    """AC2: default min_count is 5; totals below it are unknown, totals equal to it are used."""
    lexicon = GenderLexicon(
        _payload(given_names={"four": [3, 1, 0, 0], "five": [5, 0, 0, 0]}),
        person_nouns=set(),
    )
    assert lexicon.lookup_name("four") is None
    assert lexicon.lookup_name("five") == _info(MASC)


def test_min_count_is_configurable():
    """AC2: a higher min_count drops an entry with total 9."""
    data = _payload(given_names={"nine": [9, 0, 0, 0]})
    assert GenderLexicon(data, person_nouns=set()).lookup_name("nine") == _info(MASC)
    assert GenderLexicon(data, person_nouns=set(), min_count=10).lookup_name("nine") is None


def test_ratio_is_configurable():
    """AC2: a stricter ratio (2.0) resolves a 3:1 male name to Masc; default 4.0 keeps it ambiguous."""
    data = _payload(given_names={"jordan": [300, 100, 0, 0]})
    assert GenderLexicon(data, person_nouns=set()).lookup_name("jordan") == _info(AMBIGUOUS)
    assert GenderLexicon(data, person_nouns=set(), ratio=2.0).lookup_name("jordan") == _info(MASC)


def test_person_noun_plural_number_and_mixed_gender():
    """AC2: plural count above every other count gives Plur; Neut joins the gender set when within ratio."""
    lexicon = GenderLexicon(_payload(heads={"folk": [43, 8, 29, 46]}), person_nouns={"folk"})
    assert lexicon.lookup_noun("folk") == _info(frozenset({"Masc", "Neut"}), number="Plur", animate=True)


def test_plural_tie_is_singular():
    """AC2: number is Plur only when the plural count is strictly larger than each gender count."""
    lexicon = GenderLexicon(_payload(heads={"folk": [10, 0, 0, 10]}), person_nouns={"folk"})
    info = lexicon.lookup_noun("folk")
    assert info is not None
    assert info.number == "Sing"


def test_person_noun_only_neutral_is_inanimate():
    """AC2: a person noun whose gender resolves to only Neut is not animate."""
    lexicon = GenderLexicon(_payload(heads={"folk": [0, 0, 30, 0]}), person_nouns={"folk"})
    assert lexicon.lookup_noun("folk") == _info(NEUT, animate=False)


def test_person_noun_without_gendered_counts_is_ambiguous_plural():
    """AC2: m+f+n == 0 gives {"Masc","Fem"} for person nouns; plural counts give Plur."""
    lexicon = GenderLexicon(_payload(heads={"folk": [0, 0, 0, 20]}), person_nouns={"folk"})
    assert lexicon.lookup_noun("folk") == _info(AMBIGUOUS, number="Plur", animate=True)


# --- AC3: real bundled data under default thresholds ------------------------------------------------------------------


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("Priya", FEM),
        ("Kamala", FEM),
        ("Mateo", MASC),
        ("Boris", MASC),
        ("Jordan", AMBIGUOUS),
        ("Taylor", AMBIGUOUS),
    ],
)
def test_bundled_names_resolve_under_default_thresholds(models_dir: Path, name: str, expected: frozenset[str]):
    """AC3: skewed names get their dominant gender; Jordan and Taylor stay ambiguous, animate, singular."""
    lexicon = GenderLexicon()
    assert lexicon.lookup_name(name) == _info(expected)


# --- AC4: proper-name lookups use only given_names, keyed on the first name ------------------------------------------


@pytest.fixture
def name_lexicon() -> GenderLexicon:
    return GenderLexicon(
        _payload(
            given_names={"jordan": [300, 100, 0, 0], "priya": [0, 60, 0, 0]},
            heads={"smith": [500, 10, 0, 0], "priya": [90, 0, 0, 0]},
            phrases={"smith": [500, 10, 0, 0], "mr smith": [500, 0, 0, 0]},
        ),
        person_nouns=set(),
    )


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Mrs. Jordan Smith", AMBIGUOUS),
        ("Dr Priya", FEM),
        ("Prof. Dr. Priya Patel", FEM),
        ("  PRIYA  ", FEM),
        ("Ms Priya", FEM),
        ("Sir Jordan", AMBIGUOUS),
    ],
)
def test_lookup_name_strips_honorifics_and_uses_first_name(name_lexicon: GenderLexicon, text: str, expected):
    """AC4: honorifics are removed, the first remaining token is the key, case is ignored."""
    assert name_lexicon.lookup_name(text) == _info(expected)


def test_lookup_name_ignores_heads_and_phrases(name_lexicon: GenderLexicon):
    """AC4: a surname present only in heads/phrases assigns no gender."""
    assert name_lexicon.lookup_name("Smith") is None
    assert name_lexicon.lookup_name("Mr. Smith") is None


def test_lookup_name_uses_given_names_even_when_heads_disagree(name_lexicon: GenderLexicon):
    """AC4: given_names wins; heads["priya"] (male-skewed) is never consulted."""
    assert name_lexicon.lookup_name("Priya") == _info(FEM)


def test_lookup_name_keys_on_first_name_not_surname(name_lexicon: GenderLexicon):
    """AC4: only the first non-honorific token is looked up."""
    assert name_lexicon.lookup_name("Smith Priya") is None


@pytest.mark.parametrize("text", ["Mr.", "Dr", "Mrs. Dr.", "", "   "])
def test_lookup_name_with_no_name_token_is_none(name_lexicon: GenderLexicon, text: str):
    """AC4: when only honorifics (or nothing) remain there is no name to look up."""
    assert name_lexicon.lookup_name(text) is None


# --- AC5: common nouns use heads/phrases only for person nouns -------------------------------------------------------


@pytest.fixture
def noun_lexicon() -> GenderLexicon:
    return GenderLexicon(
        _payload(
            heads={
                "doctor": [50, 50, 0, 0],
                "injury": [118, 9, 0, 1],
                "items": [1, 1, 1, 20],
                "rarething": [2, 0, 0, 0],
                "rareperson": [2, 0, 0, 0],
            },
            phrases={"lady doctor": [0, 30, 0, 0], "thin doctor": [2, 0, 0, 0], "sports injury": [0, 40, 0, 0]},
        ),
        person_nouns={"doctor", "rareperson"},
    )


def test_person_noun_uses_heads(noun_lexicon: GenderLexicon):
    """AC5: a person-noun head takes gender from heads."""
    assert noun_lexicon.lookup_noun("doctor") == _info(AMBIGUOUS)
    assert noun_lexicon.lookup_noun("Doctor") == _info(AMBIGUOUS)


def test_person_noun_prefers_phrase_when_present(noun_lexicon: GenderLexicon):
    """AC5: a known phrase with enough counts overrides the head counts."""
    assert noun_lexicon.lookup_noun("doctor", "lady doctor") == _info(FEM)
    assert noun_lexicon.lookup_noun("Doctor", "Lady Doctor") == _info(FEM)


def test_person_noun_falls_back_to_head_for_missing_or_rare_phrase(noun_lexicon: GenderLexicon):
    """AC5: an unknown phrase, or one below min_count, falls back to the head."""
    assert noun_lexicon.lookup_noun("doctor", "tall doctor") == _info(AMBIGUOUS)
    assert noun_lexicon.lookup_noun("doctor", "thin doctor") == _info(AMBIGUOUS)


def test_person_noun_missing_or_rare_is_none(noun_lexicon: GenderLexicon):
    """AC5: unknown or below-min_count person nouns give no answer."""
    assert noun_lexicon.lookup_noun("rareperson") is None
    assert GenderLexicon(_payload(), person_nouns={"nurse"}).lookup_noun("nurse") is None


def test_non_person_head_is_neuter_inanimate_even_when_male_skewed(noun_lexicon: GenderLexicon):
    """AC5: inanimate heads skewed male by the possessive pattern stay Neut and inanimate."""
    assert noun_lexicon.lookup_noun("injury") == _info(NEUT, animate=False)


def test_non_person_head_ignores_gendered_phrase(noun_lexicon: GenderLexicon):
    """AC5: phrases never give a non-person head a Masc or Fem gender."""
    info = noun_lexicon.lookup_noun("injury", "sports injury")
    assert info is None or (info.gender == NEUT and info.animate is False)


def test_non_person_head_number_from_counts(noun_lexicon: GenderLexicon):
    """AC5: non-person heads still report number from counts."""
    assert noun_lexicon.lookup_noun("items") == _info(NEUT, number="Plur", animate=False)


def test_non_person_head_missing_or_rare_is_none(noun_lexicon: GenderLexicon):
    """AC5: unknown or below-min_count non-person heads give no answer."""
    assert noun_lexicon.lookup_noun("zzqxthing") is None
    assert noun_lexicon.lookup_noun("rarething") is None


def test_default_person_nouns_include_hobbs_gendered_words():
    """AC5: with no explicit set, the bundled list plus Hobbs MASCULINE/FEMININE words are person nouns."""
    from lang3s.nlp.pipeline.coref._hobbs import FEMININE_WORDS, MASCULINE_WORDS

    masc_word = sorted(MASCULINE_WORDS)[0]
    fem_word = sorted(FEMININE_WORDS)[0]
    lexicon = GenderLexicon(
        _payload(heads={masc_word: [100, 0, 0, 0], fem_word: [0, 100, 0, 0], "injury": [118, 9, 0, 1]})
    )
    assert lexicon.lookup_noun(masc_word) == _info(MASC)
    assert lexicon.lookup_noun(fem_word) == _info(FEM)
    assert lexicon.lookup_noun("injury") == _info(NEUT, animate=False)


@pytest.mark.parametrize("head", ["injury", "source", "career", "smith"])
def test_bundled_inanimate_and_surname_heads_never_gendered(models_dir: Path, head: str):
    """AC5: with real data and default person nouns, these heads are Neut or unknown, never Masc/Fem."""
    info = GenderLexicon().lookup_noun(head)
    assert info is None or (info.gender == NEUT and info.animate is False)


@pytest.mark.parametrize(("head", "expected"), [("actress", FEM), ("priest", MASC)])
def test_bundled_person_nouns_resolve(models_dir: Path, head: str, expected: frozenset[str]):
    """AC5: with real data, gendered person nouns resolve to their gender and are animate."""
    info = GenderLexicon().lookup_noun(head)
    assert info is not None
    assert info.gender == expected
    assert info.animate is True


# --- Story 123 review: removing given names from the Hobbs word lists keeps real person nouns animate -------------


def test_story123_bundled_mason_is_an_animate_person_noun(models_dir: Path):
    """``mason`` left the Hobbs lists as a given name, but it is still a person noun (WordNet mason.n.04)."""
    info = GenderLexicon().lookup_noun("mason")

    assert info is not None
    assert info.animate is True
    assert info.gender != NEUT
    assert "Neut" not in info.gender


@pytest.mark.parametrize(("head", "expected"), [("king", MASC), ("queen", FEM), ("widow", FEM)])
def test_story123_retained_gendered_words_stay_animate_person_nouns(
    models_dir: Path, head: str, expected: frozenset[str]
):
    """Gendered nouns and titles kept in the Hobbs lists are still person nouns in the default lexicon."""
    from lang3s.nlp.pipeline.coref._hobbs import FEMININE_WORDS, MASCULINE_WORDS

    assert head in (MASCULINE_WORDS if expected == MASC else FEMININE_WORDS)

    info = GenderLexicon().lookup_noun(head)

    assert info is not None
    assert info.animate is True
    assert info.gender == expected


# --- AC6: missing, unreadable, or corrupt overrides fall back to bundled defaults ------------------------------------


def _assert_bundled_works(lexicon: GenderLexicon) -> None:
    assert lexicon.lookup_name("Priya") == _info(FEM)
    assert lexicon.lookup_name("Boris") == _info(MASC)


def test_missing_override_does_not_warn(models_dir: Path, logger: MagicMock):
    """AC6: no override file is the normal case and logs nothing."""
    lexicon = GenderLexicon()
    _assert_bundled_works(lexicon)
    logger.warning.assert_not_called()


def _make_unreadable(models_dir: Path) -> None:
    (models_dir / "gender_data.json.gz").mkdir()


def _make_bad_gzip(models_dir: Path) -> None:
    (models_dir / "gender_data.json.gz").write_bytes(b"\x00\x01 definitely not gzip")


def _make_gzip_bad_json(models_dir: Path) -> None:
    with gzip.open(models_dir / "gender_data.json.gz", "wb") as fh:
        fh.write(b"{not valid json")


def _make_bad_json(models_dir: Path) -> None:
    (models_dir / "gender_data.json").write_text("{not valid json", encoding="utf-8")


def _make_json_list(models_dir: Path) -> None:
    _write_json(models_dir / "gender_data.json", [1, 2, 3])


def _make_gz_list(models_dir: Path) -> None:
    _write_gz(models_dir / "gender_data.json.gz", ["given_names"])


def _make_non_dict_section(models_dir: Path) -> None:
    payload = _payload()
    payload["given_names"] = [["priya", [50, 0, 0, 0]]]
    _write_gz(models_dir / "gender_data.json.gz", payload)


@pytest.mark.parametrize(
    "make_override",
    [
        pytest.param(_make_unreadable, id="unreadable-directory"),
        pytest.param(_make_bad_gzip, id="bad-gzip"),
        pytest.param(_make_gzip_bad_json, id="gzip-of-bad-json"),
        pytest.param(_make_bad_json, id="bad-json"),
        pytest.param(_make_json_list, id="json-list-payload"),
        pytest.param(_make_gz_list, id="gz-list-payload"),
        pytest.param(_make_non_dict_section, id="non-dict-section"),
    ],
)
def test_bad_override_warns_and_falls_back_to_bundled(models_dir: Path, logger: MagicMock, make_override):
    """AC6: a broken override logs a warning, never raises, and bundled lookups still work."""
    make_override(models_dir)
    lexicon = GenderLexicon()
    _assert_bundled_works(lexicon)
    assert lexicon.lookup_noun("injury") is None or lexicon.lookup_noun("injury") == _info(NEUT, animate=False)
    assert logger.warning.called


# --- AC6: malformed count values are treated as unknown and never raise ----------------------------------------------

_MALFORMED_OVERRIDE_JSON = """{
    "schema_version": 1,
    "given_names": {
        "nanname": [NaN, 0, 0, 0],
        "infname": [Infinity, 0, 0, 0],
        "neginfname": [-Infinity, 50, 0, 0],
        "negname": [-10, 50, 0, 0],
        "boolname": [true, 10, 0, 0],
        "okname": [0, 50, 0, 0]
    },
    "heads": {
        "nanhead": [0, NaN, 0, 0],
        "infhead": [0, Infinity, 0, 0],
        "neghead": [0, 50, -10, 0],
        "nanthing": [NaN, 0, 0, 0],
        "negthing": [0, 0, 50, -10]
    },
    "phrases": {}
}"""

_MALFORMED_NAMES = ["nanname", "infname", "neginfname", "negname", "boolname"]
_MALFORMED_PERSON_HEADS = ["nanhead", "infhead", "neghead"]
_MALFORMED_OTHER_HEADS = ["nanthing", "negthing"]


@pytest.fixture(params=["gz", "json"])
def malformed_override(request: pytest.FixtureRequest, models_dir: Path) -> None:
    if request.param == "gz":
        with gzip.open(models_dir / "gender_data.json.gz", "wt", encoding="utf-8") as fh:
            fh.write(_MALFORMED_OVERRIDE_JSON)
    else:
        (models_dir / "gender_data.json").write_text(_MALFORMED_OVERRIDE_JSON, encoding="utf-8")


@pytest.mark.parametrize("name", _MALFORMED_NAMES)
def test_override_malformed_name_counts_are_unknown(malformed_override: None, name: str):
    """AC6: NaN, infinite, negative, or boolean counts in an override never raise; the entry is unknown."""
    lexicon = GenderLexicon()
    assert lexicon.lookup_name(name) is None


def test_override_with_malformed_counts_keeps_valid_and_bundled_entries(malformed_override: None):
    """AC6: malformed entries do not spoil valid override entries or the bundled data."""
    lexicon = GenderLexicon()
    for name in _MALFORMED_NAMES:
        lexicon.lookup_name(name)
    assert lexicon.lookup_name("okname") == _info(FEM)
    _assert_bundled_works(lexicon)


@pytest.mark.parametrize("head", _MALFORMED_PERSON_HEADS + _MALFORMED_OTHER_HEADS)
def test_override_malformed_head_counts_are_unknown(malformed_override: None, head: str):
    """AC6: malformed head counts never raise and give no answer, for person and non-person heads."""
    lexicon = GenderLexicon(person_nouns=set(_MALFORMED_PERSON_HEADS))
    assert lexicon.lookup_noun(head) is None


_BAD_COUNTS = [
    pytest.param([float("nan"), 0, 0, 0], id="nan"),
    pytest.param([0, float("nan"), 50, 0], id="nan-not-first"),
    pytest.param([float("inf"), 0, 0, 0], id="inf"),
    pytest.param([float("-inf"), 50, 0, 0], id="neg-inf"),
    pytest.param([-10, 50, 0, 0], id="negative-gender"),
    pytest.param([0, 50, 0, -10], id="negative-plural"),
    pytest.param([True, 10, 0, 0], id="bool"),
]


@pytest.mark.parametrize("counts", _BAD_COUNTS)
def test_explicit_data_malformed_name_counts_are_unknown(counts: list[Any]):
    """AC6: an explicit payload with malformed name counts never raises; the entry is unknown."""
    lexicon = GenderLexicon(_payload(given_names={"zzqx": counts, "okname": [0, 50, 0, 0]}), person_nouns=set())
    assert lexicon.lookup_name("zzqx") is None
    assert lexicon.lookup_name("okname") == _info(FEM)


@pytest.mark.parametrize("counts", _BAD_COUNTS)
def test_explicit_data_malformed_head_counts_are_unknown(counts: list[Any]):
    """AC6: malformed head counts never raise, for a person-noun head and a non-person head."""
    lexicon = GenderLexicon(_payload(heads={"folk": counts, "thing": counts}), person_nouns={"folk"})
    assert lexicon.lookup_noun("folk") is None
    assert lexicon.lookup_noun("thing") is None


@pytest.mark.parametrize("counts", _BAD_COUNTS)
def test_explicit_data_malformed_phrase_falls_back_to_head(counts: list[Any]):
    """AC6: a malformed phrase entry is unknown, so the person-noun lookup falls back to the head."""
    lexicon = GenderLexicon(
        _payload(heads={"folk": [0, 50, 0, 0]}, phrases={"old folk": counts}),
        person_nouns={"folk"},
    )
    assert lexicon.lookup_noun("folk", "old folk") == _info(FEM)


# --- AC1/AC4/AC5: data keys are case-insensitive ---------------------------------------------------------------------


_MIXED_CASE_PAYLOAD = _payload(
    given_names={"PrIyA2": [0, 50, 0, 0]},
    heads={"Actress2": [0, 50, 0, 0], "InJuRy2": [50, 0, 0, 0]},
    phrases={"Head Phrase": [50, 0, 0, 0]},
)


def _assert_mixed_case_keys_found(lexicon: GenderLexicon) -> None:
    assert lexicon.lookup_name("priya2") == _info(FEM)
    assert lexicon.lookup_name("PRIYA2") == _info(FEM)
    assert lexicon.lookup_noun("actress2") == _info(FEM)
    assert lexicon.lookup_noun("actress2", phrase="head phrase") == _info(MASC)
    assert lexicon.lookup_noun("injury2") == _info(NEUT, animate=False)


def test_explicit_data_mixed_case_keys_are_found():
    """AC4/AC5: keys in an explicit payload are matched case-insensitively."""
    lexicon = GenderLexicon(_MIXED_CASE_PAYLOAD, person_nouns={"actress2"})
    _assert_mixed_case_keys_found(lexicon)


@pytest.mark.parametrize("suffix", ["gz", "json"])
def test_override_mixed_case_keys_are_found(models_dir: Path, suffix: str):
    """AC1: keys in a ``.gz`` or ``.json`` override are matched case-insensitively."""
    if suffix == "gz":
        _write_gz(models_dir / "gender_data.json.gz", _MIXED_CASE_PAYLOAD)
    else:
        _write_json(models_dir / "gender_data.json", _MIXED_CASE_PAYLOAD)
    lexicon = GenderLexicon(person_nouns={"actress2"})
    _assert_mixed_case_keys_found(lexicon)
    _assert_bundled_works(lexicon)


@pytest.mark.parametrize("suffix", ["gz", "json"])
def test_mixed_case_override_key_replaces_bundled_lowercase_key(models_dir: Path, suffix: str):
    """AC1: an override key differing only in case from a bundled key replaces it (per-key overlay)."""
    payload = _payload(given_names={"PRIYA": [50, 0, 0, 0]})
    if suffix == "gz":
        _write_gz(models_dir / "gender_data.json.gz", payload)
    else:
        _write_json(models_dir / "gender_data.json", payload)
    lexicon = GenderLexicon()
    assert lexicon.lookup_name("Priya") == _info(MASC)
    assert lexicon.lookup_name("priya") == _info(MASC)
    assert lexicon.lookup_name("Boris") == _info(MASC)


# --- Story 124: WordNet group-of-people nouns are collective and animate --------------------------------------------

_GROUP_WORDS = ("band", "team", "crew", "family", "audience", "public")


def _collective() -> GenderInfo:
    """The answer for a group noun; built lazily so the module still collects before ``collective`` exists."""
    return GenderInfo(gender=NEUT, number="Sing", animate=True, collective=True)


def _bundled_group_nouns() -> tuple[list[str], list[str]]:
    """Return the ``#`` header lines and the word lines of the bundled ``group_nouns.txt``."""
    path = Path(lexicon_module.__file__).parent / "group_nouns.txt"
    lines = [line.strip() for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    return [line for line in lines if line.startswith("#")], [line for line in lines if not line.startswith("#")]


def test_story124_gender_info_collective_defaults_to_false():
    """AC2: ``GenderInfo`` gains ``collective`` and existing three-field construction still works."""
    info = GenderInfo(gender=FEM, number="Sing", animate=True)
    assert info.collective is False
    assert GenderInfo(gender=NEUT, number="Sing", animate=True, collective=True).collective is True


def test_story124_bundled_group_nouns_file_ships_next_to_module():
    """AC1: ``group_nouns.txt`` is bundled next to ``_gender_lexicon.py``."""
    assert (Path(lexicon_module.__file__).parent / "group_nouns.txt").is_file()


def test_story124_bundled_group_nouns_header_records_provenance():
    """AC1: the header records the source, license, selection rule, and regeneration command."""
    header, _ = _bundled_group_nouns()
    text = "\n".join(header)
    assert "WordNet 3.0" in text
    assert "license" in text.lower()
    assert "social_group.n.01" in text
    assert "people.n.01" in text
    commands = [line for line in header if "pnpm uv run" in line]
    assert commands, "header has no regeneration command"
    assert any("wordnet" in line.lower() for line in commands)


def test_story124_bundled_group_nouns_words_are_clean():
    """AC1: single words, lowercased, sorted, and unique."""
    _, words = _bundled_group_nouns()
    assert words
    assert all(w == w.lower() for w in words)
    assert all("_" not in w and " " not in w for w in words)
    assert words == sorted(words)
    assert len(words) == len(set(words))


def test_story124_bundled_group_nouns_size_is_about_870():
    """AC1: the first-sense closure of social_group.n.01 and people.n.01 is about 870 words."""
    _, words = _bundled_group_nouns()
    assert 800 <= len(words) <= 950


@pytest.mark.parametrize("word", _GROUP_WORDS)
def test_story124_bundled_group_nouns_include_expected_words(word: str):
    """AC1: band, team, crew, family, audience, and public are listed."""
    _, words = _bundled_group_nouns()
    assert word in words


@pytest.mark.parametrize("word", ["injury", "genus", "collection", "doctor"])
def test_story124_bundled_group_nouns_exclude_non_group_words(word: str):
    """AC1: taxa, abstract collections, inanimate nouns, and person nouns are not group nouns."""
    _, words = _bundled_group_nouns()
    assert word not in words


def test_story124_no_wordnet_at_runtime():
    """AC1: the runtime lexicon never imports WordNet or NLTK."""
    source = Path(lexicon_module.__file__).read_text(encoding="utf-8")
    assert "import nltk" not in source
    assert "from nltk" not in source


def test_story124_notice_mentions_group_nouns():
    """AC4: NOTICE lists the bundled ``group_nouns.txt``."""
    notice = (Path(lexicon_module.__file__).parent / "NOTICE").read_text(encoding="utf-8")
    assert "group_nouns.txt" in notice


def _group_lexicon() -> GenderLexicon:
    """Built inside each test so a missing ``group_nouns`` keyword fails the test rather than a fixture."""
    return GenderLexicon(
        _payload(
            given_names={"priya": [0, 100, 0, 0]},
            heads={
                "band": [120, 10, 0, 2],
                "team": [0, 0, 40, 0],
                "folk": [0, 0, 0, 60],
                "doctor": [50, 50, 0, 0],
                "injury": [118, 9, 0, 1],
                "items": [1, 1, 1, 20],
            },
            phrases={"girl band": [0, 80, 0, 0]},
        ),
        person_nouns={"doctor"},
        group_nouns={"band", "team", "Crew", "folk", "doctor"},
    )


def test_story124_group_noun_is_collective_even_when_heads_male_skewed():
    """AC2: a group noun is collective Neut animate whatever its heads counts."""
    group_lexicon = _group_lexicon()
    assert group_lexicon.lookup_noun("band") == _collective()


def test_story124_group_noun_with_neutral_counts_is_collective():
    """AC2: neutral-only counts do not make a group noun inanimate."""
    group_lexicon = _group_lexicon()
    assert group_lexicon.lookup_noun("team") == _collective()


def test_story124_group_noun_without_heads_entry_is_collective():
    """AC2: a group noun with no heads entry still answers (and mixed-case input is lowercased)."""
    group_lexicon = _group_lexicon()
    assert group_lexicon.lookup_noun("crew") == _collective()


def test_story124_group_noun_with_plural_counts_is_collective():
    """AC2: plural-heavy counts do not change the collective answer."""
    group_lexicon = _group_lexicon()
    assert group_lexicon.lookup_noun("folk") == _collective()


@pytest.mark.parametrize("head", ["Band", "  band ", "BAND"])
def test_story124_group_noun_lookup_is_case_insensitive_and_stripped(head: str):
    """AC2: group-noun lookup normalizes the head like other noun lookups."""
    group_lexicon = _group_lexicon()
    assert group_lexicon.lookup_noun(head) == _collective()


def test_story124_group_noun_ignores_gendered_phrase():
    """AC2: a gendered phrase never overrides the collective answer."""
    group_lexicon = _group_lexicon()
    assert group_lexicon.lookup_noun("band", "girl band") == _collective()


def test_story124_person_noun_takes_precedence_over_group_noun():
    """AC2: person-noun results are unchanged, even when the word is also listed as a group noun."""
    group_lexicon = _group_lexicon()
    info = group_lexicon.lookup_noun("doctor")
    assert info == _info(AMBIGUOUS)
    assert info is not None and info.collective is False


def test_story124_non_person_results_unchanged_and_not_collective():
    """AC2: other non-person results keep Neut, inanimate, their number, and ``collective=False``."""
    group_lexicon = _group_lexicon()
    injury = group_lexicon.lookup_noun("injury")
    items = group_lexicon.lookup_noun("items")
    assert injury == _info(NEUT, animate=False)
    assert items == _info(NEUT, number="Plur", animate=False)
    assert injury is not None and injury.collective is False
    assert items is not None and items.collective is False
    assert group_lexicon.lookup_noun("zzqxthing") is None


def test_story124_name_lookup_is_not_collective():
    """AC2: proper-name lookups are unaffected."""
    group_lexicon = _group_lexicon()
    info = group_lexicon.lookup_name("Priya")
    assert info == _info(FEM)
    assert info is not None and info.collective is False


def test_story124_empty_group_nouns_restores_non_person_behavior():
    """AC2: with no group nouns, ``band`` is an ordinary non-person head."""
    lexicon = GenderLexicon(_payload(heads={"band": [120, 10, 0, 2]}), person_nouns=set(), group_nouns=set())
    info = lexicon.lookup_noun("band")
    assert info == _info(NEUT, animate=False)
    assert info is not None and info.collective is False


def test_story124_explicit_group_nouns_replace_bundled_list(models_dir: Path):
    """AC2/AC4: an in-memory group-noun list is used as-is; the bundled list is not consulted."""
    lexicon = GenderLexicon(_payload(heads={"team": [0, 0, 40, 0]}), person_nouns=set(), group_nouns={"band"})
    assert lexicon.lookup_noun("band") == _collective()
    assert lexicon.lookup_noun("team") == _info(NEUT, animate=False)


@pytest.mark.parametrize("head", _GROUP_WORDS)
def test_story124_default_lexicon_marks_bundled_group_nouns_collective(models_dir: Path, head: str):
    """AC1/AC2: the default lexicon loads the bundled ``group_nouns.txt``."""
    assert GenderLexicon().lookup_noun(head) == _collective()


def test_story124_default_lexicon_keeps_inanimate_and_person_nouns(models_dir: Path):
    """AC2: with bundled data, inanimate and person nouns are not collective."""
    lexicon = GenderLexicon()
    injury = lexicon.lookup_noun("injury")
    assert injury is None or (injury.gender == NEUT and injury.animate is False and injury.collective is False)
    priest = lexicon.lookup_noun("priest")
    assert priest is not None
    assert priest.gender == MASC
    assert priest.collective is False
