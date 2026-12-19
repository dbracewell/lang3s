# pyright: reportPrivateUsage=false
"""Tests for story 109: a runtime ``GenderLexicon`` that loads trained gender data and answers gender, number, and
animacy lookups.

Story 131: the lexicon loads only the bundled ``gender_data.json.gz`` that ships next to the module, or an explicit
``data`` payload when one is given. No models are loaded.
"""

import dataclasses
import gzip
import json
from pathlib import Path
from typing import Any

import pytest

from lang3s.core import config
from lang3s.nlp.pipeline.coref import gender_lexicon as lexicon_module
from lang3s.nlp.pipeline.coref.gender_lexicon import GenderInfo, GenderLexicon, get_gender_lexicon

MASC = frozenset({"Masc"})
FEM = frozenset({"Fem"})
NEUT = frozenset({"Neut"})
AMBIGUOUS = frozenset({"Masc", "Fem"})


# --- fixtures and helpers ---------------------------------------------------------------------------------------------


@pytest.fixture
def models_dir_reads(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Make every read of ``config.models_dir`` record itself and raise, and return the record."""
    reads: list[str] = []

    def _forbidden(_self: Any) -> Path:
        reads.append("models_dir")
        raise AssertionError("the gender lexicon read config.models_dir")

    monkeypatch.setattr(type(config), "models_dir", property(_forbidden))
    return reads


@pytest.fixture
def gzip_opens(monkeypatch: pytest.MonkeyPatch) -> list[Path]:
    """Record the path of every ``gzip.open`` call (the real file is still opened) and return the record."""
    opened: list[Path] = []
    real_open = gzip.open

    def _spy(filename: Any, *args: Any, **kwargs: Any) -> Any:
        opened.append(Path(filename))
        return real_open(filename, *args, **kwargs)

    monkeypatch.setattr(gzip, "open", _spy)
    return opened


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


def _info(gender: frozenset[str], number: str = "Sing", animate: bool = True) -> GenderInfo:
    return GenderInfo(gender=gender, number=number, animate=animate)


def _assert_bundled_works(lexicon: GenderLexicon) -> None:
    assert lexicon.lookup_name("Priya") == _info(FEM)
    assert lexicon.lookup_name("Boris") == _info(MASC)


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
    """AC1: the lexicon lives in ``lang3s.nlp.pipeline.coref`` (story 138: in its public ``gender_lexicon`` module)."""
    import lang3s.nlp.pipeline.coref.gender_lexicon as coref

    for name in ("GenderInfo", "GenderLexicon", "get_gender_lexicon"):
        assert hasattr(coref, name)


# --- AC1: bundled data only, lazy loading ----------------------------------------------------------------------------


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


def test_story131_default_lexicon_never_reads_models_dir(models_dir_reads: list[str]):
    """Story 131 AC1: the default lexicon answers from the bundled data without ever reading ``config.models_dir``."""
    lexicon = GenderLexicon()
    _assert_bundled_works(lexicon)
    priest = lexicon.lookup_noun("priest")
    assert priest is not None and priest.gender == MASC
    assert models_dir_reads == []


def test_story131_shared_lexicon_never_reads_models_dir(models_dir_reads: list[str]):
    """Story 131 AC1: ``get_gender_lexicon()`` loads the bundled data without reading ``config.models_dir``."""
    get_gender_lexicon.cache_clear()
    try:
        _assert_bundled_works(get_gender_lexicon())
    finally:
        get_gender_lexicon.cache_clear()
    assert models_dir_reads == []


def test_story131_explicit_payload_never_reads_models_dir(models_dir_reads: list[str]):
    """Story 131 AC1: an explicit ``data`` payload is used without reading ``config.models_dir``."""
    lexicon = GenderLexicon(_payload(given_names={"zzqx": [0, 50, 0, 0]}))
    assert lexicon.lookup_name("zzqx") == _info(FEM)
    assert lexicon.lookup_noun("priest") is None  # bundled data not loaded
    assert models_dir_reads == []


def test_bundled_data_is_read_lazily_and_only_once(gzip_opens: list[Path]):
    """AC1: constructing reads nothing; the first lookup reads only the bundled file, and later lookups reuse it."""
    lexicon = GenderLexicon()
    assert gzip_opens == []
    _assert_bundled_works(lexicon)
    assert lexicon.lookup_name("zzqx") is None
    bundled = Path(lexicon_module.__file__).resolve().parent / "gender_data.json.gz"
    assert [path.resolve() for path in gzip_opens] == [bundled]


def test_explicit_data_reads_nothing_from_disk(gzip_opens: list[Path]):
    """AC1: an explicit payload is used as-is; the bundled data is not read."""
    lexicon = GenderLexicon(_payload(given_names={"zzqx": [0, 50, 0, 0]}))
    assert lexicon.lookup_name("zzqx") == _info(FEM)
    assert lexicon.lookup_name("Priya") is None  # bundled data not loaded
    assert gzip_opens == []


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
def test_bundled_names_resolve_under_default_thresholds(name: str, expected: frozenset[str]):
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
    from lang3s.nlp.pipeline.coref.hobbs import FEMININE_WORDS, MASCULINE_WORDS

    masc_word = sorted(MASCULINE_WORDS)[0]
    fem_word = sorted(FEMININE_WORDS)[0]
    lexicon = GenderLexicon(
        _payload(heads={masc_word: [100, 0, 0, 0], fem_word: [0, 100, 0, 0], "injury": [118, 9, 0, 1]})
    )
    assert lexicon.lookup_noun(masc_word) == _info(MASC)
    assert lexicon.lookup_noun(fem_word) == _info(FEM)
    assert lexicon.lookup_noun("injury") == _info(NEUT, animate=False)


@pytest.mark.parametrize("head", ["injury", "source", "career", "smith"])
def test_bundled_inanimate_and_surname_heads_never_gendered(head: str):
    """AC5: with real data and default person nouns, these heads are Neut or unknown, never Masc/Fem."""
    info = GenderLexicon().lookup_noun(head)
    assert info is None or (info.gender == NEUT and info.animate is False)


@pytest.mark.parametrize(("head", "expected"), [("actress", FEM), ("priest", MASC)])
def test_bundled_person_nouns_resolve(head: str, expected: frozenset[str]):
    """AC5: with real data, gendered person nouns resolve to their gender and are animate."""
    info = GenderLexicon().lookup_noun(head)
    assert info is not None
    assert info.gender == expected
    assert info.animate is True


# --- Story 123 review: removing given names from the Hobbs word lists keeps real person nouns animate -------------


def test_story123_bundled_mason_is_an_animate_person_noun():
    """``mason`` left the Hobbs lists as a given name, but it is still a person noun (WordNet mason.n.04)."""
    info = GenderLexicon().lookup_noun("mason")

    assert info is not None
    assert info.animate is True
    assert info.gender != NEUT
    assert "Neut" not in info.gender


@pytest.mark.parametrize(("head", "expected"), [("king", MASC), ("queen", FEM), ("widow", FEM)])
def test_story123_retained_gendered_words_stay_animate_person_nouns(head: str, expected: frozenset[str]):
    """Gendered nouns and titles kept in the Hobbs lists are still person nouns in the default lexicon."""
    from lang3s.nlp.pipeline.coref.hobbs import FEMININE_WORDS, MASCULINE_WORDS

    assert head in (MASCULINE_WORDS if expected == MASC else FEMININE_WORDS)

    info = GenderLexicon().lookup_noun(head)

    assert info is not None
    assert info.animate is True
    assert info.gender == expected


# --- Malformed count values are treated as unknown and never raise (story 131 AC2) -----------------------------------

# Parsed with ``json.loads``, which accepts ``NaN`` and ``Infinity``, so the payload holds real float NaN and inf.
_MALFORMED_JSON = """{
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
        "negthing": [0, 0, 50, -10],
        "okhead": [0, 50, 0, 0],
        "okthing": [0, 0, 0, 50]
    },
    "phrases": {
        "nan okhead": [NaN, 0, 0, 0],
        "ok okhead": [50, 0, 0, 0]
    }
}"""

_MALFORMED_NAMES = ["nanname", "infname", "neginfname", "negname", "boolname"]
_MALFORMED_PERSON_HEADS = ["nanhead", "infhead", "neghead"]
_MALFORMED_OTHER_HEADS = ["nanthing", "negthing"]


def _malformed_lexicon() -> GenderLexicon:
    return GenderLexicon(json.loads(_MALFORMED_JSON), person_nouns={*_MALFORMED_PERSON_HEADS, "okhead"})


@pytest.mark.parametrize("name", _MALFORMED_NAMES)
def test_malformed_name_counts_are_unknown(name: str):
    """Story 131 AC2: NaN, infinite, negative, or boolean name counts in a payload never raise; the entry is unknown."""
    assert _malformed_lexicon().lookup_name(name) is None


@pytest.mark.parametrize("head", _MALFORMED_PERSON_HEADS + _MALFORMED_OTHER_HEADS)
def test_malformed_head_counts_are_unknown(head: str):
    """Story 131 AC2: malformed head counts never raise and give no answer, for person and non-person heads."""
    assert _malformed_lexicon().lookup_noun(head) is None


def test_malformed_counts_keep_valid_entries_in_the_same_payload():
    """Story 131 AC2: malformed entries do not spoil valid names, heads, or phrases in the same payload."""
    lexicon = _malformed_lexicon()
    for name in _MALFORMED_NAMES:
        assert lexicon.lookup_name(name) is None
    for head in _MALFORMED_PERSON_HEADS + _MALFORMED_OTHER_HEADS:
        assert lexicon.lookup_noun(head) is None
    assert lexicon.lookup_name("okname") == _info(FEM)
    assert lexicon.lookup_noun("okhead") == _info(FEM)
    assert lexicon.lookup_noun("okhead", "ok okhead") == _info(MASC)
    assert lexicon.lookup_noun("okhead", "nan okhead") == _info(FEM)  # malformed phrase falls back to the head
    assert lexicon.lookup_noun("okthing") == _info(NEUT, number="Plur", animate=False)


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
    """AC1: ``group_nouns.txt`` is bundled next to ``gender_lexicon.py``."""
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


def test_story124_explicit_group_nouns_replace_bundled_list():
    """AC2/AC4: an in-memory group-noun list is used as-is; the bundled list is not consulted."""
    lexicon = GenderLexicon(_payload(heads={"team": [0, 0, 40, 0]}), person_nouns=set(), group_nouns={"band"})
    assert lexicon.lookup_noun("band") == _collective()
    assert lexicon.lookup_noun("team") == _info(NEUT, animate=False)


@pytest.mark.parametrize("head", _GROUP_WORDS)
def test_story124_default_lexicon_marks_bundled_group_nouns_collective(head: str):
    """AC1/AC2: the default lexicon loads the bundled ``group_nouns.txt``."""
    assert GenderLexicon().lookup_noun(head) == _collective()


def test_story124_default_lexicon_keeps_inanimate_and_person_nouns():
    """AC2: with bundled data, inanimate and person nouns are not collective."""
    lexicon = GenderLexicon()
    injury = lexicon.lookup_noun("injury")
    assert injury is None or (injury.gender == NEUT and injury.animate is False and injury.collective is False)
    priest = lexicon.lookup_noun("priest")
    assert priest is not None
    assert priest.gender == MASC
    assert priest.collective is False
