"""Story 134: resolve pronouns to the possessor, not to a possessive phrase.

Behaviour under test (approved design):

- ``extract_mention_features`` (``hobbs.py``) gives a possessive phrase "X's Y" the gender, number and animacy of its
  head "Y": the possessor's entity type (PERSON, ORG) no longer leaks into the phrase, so "Mr Kennedy's tour" is
  singular, inanimate, not collective and neither masculine nor feminine (AC3). The possessor "Mr Kennedy" keeps its
  title and is masculine, so "he" resolves to it (AC1).
- ``CorefState`` (``sieve_state.py``) never lets a cluster holding "he", "she", "him", "her", "his" or "hers" merge
  with a cluster whose non-pronoun mentions are all inanimate nominals (AC4). Every pass merges through
  ``CorefState.merge`` / ``can_merge``.

End-to-end tests (AC1-AC3) parse with the installed ``en_core_web_sm`` through ``core_nlp`` (no download, no GPU)
like ``test_coref_benchmark.py`` and run ``HybridCorefPipeline`` with the deterministic ``sieve+hobbs`` and ``hobbs``
stages. ``CorefState`` tests (AC4) build ``SieveMention`` records directly like ``test_sieve_coref_state.py``. The
benchmark guards (AC4, AC5) rerun the story 116 gates over the fixture with the bundled gender lexicon; no
``coref.pt`` is read.
"""

from __future__ import annotations

from collections.abc import Collection, Sequence
from pathlib import Path
from typing import Any

import pytest

from lang3s.nlp.pipeline.coref.eval.benchmark import (
    PROFILES,
    BenchmarkDocument,
    ProfileRun,
    load_benchmark,
    run_profiles,
    trap_violations,
)
from lang3s.nlp.pipeline.coref.eval.coref_eval import extract_predicted_clusters
from lang3s.nlp.pipeline.coref.hybrid import HybridCorefPipeline
from lang3s.nlp.pipeline.coref.sieve_mentions import SieveMention, extract_sieve_mentions
from lang3s.nlp.pipeline.coref.sieve_state import CorefState
from lang3s.nlp.pipeline.spacy import core_nlp
from lang3s.nlp.schema import Document, Metadata

FIXTURE = Path(__file__).parent / "fixtures" / "coref_benchmark.json"
DETERMINISTIC_PROFILES = {"hobbs": PROFILES["hobbs"], "sieve+hobbs": PROFILES["sieve+hobbs"]}
STAGES = pytest.mark.parametrize(
    "stages", [frozenset({"sieve", "hobbs"}), frozenset({"hobbs"})], ids=["sieve+hobbs", "hobbs"]
)

# The gendered (animate-only) pronouns of AC4
GENDERED_PRONOUNS = ("he", "she", "him", "her", "his", "hers")

KENNEDY = "Mr Kennedy's tour comes as he steps up campaigning."
KENNEDY_TOURS = "Mr Kennedy's tours come as he steps up campaigning."
LABOUR = "He pledged childcare would be a centrepiece of Labour's manifesto. They want more."
SMITH = "Mrs Smith's car broke down as she drove home."
CHAIRMAN = "The company's chairman said he would resign."
NESTED = "John's sister's car broke down."
HIS_TOUR = "His tour starts next week."

Span = tuple[int, int]


# --------------------------------------------------------------------------------------------------------------------
# Helpers: parsed documents
# --------------------------------------------------------------------------------------------------------------------


def _parse(text: str, document_id: str = "doc") -> Document:
    doc = Document.create_text_document(
        document_id=document_id,
        document_title=document_id,
        text_content=text,
        document_metadata={"language": "en"},
    )
    core_nlp("en", [doc])
    return doc


def _surface(document: Document, span: Span) -> str:
    assert document.text is not None
    tokens = document.text.tokens[span[0] : span[1]]
    return document.text.content[tokens[0].get(Metadata.START_CHAR) : tokens[-1].get(Metadata.END_CHAR)]


def _resolved_clusters(text: str, stages: Collection[str]) -> list[set[str]]:
    """The predicted clusters of ``text`` as sets of mention surface texts."""
    doc = _parse(text)
    HybridCorefPipeline(stages=set(stages)).run(doc)
    clusters: list[set[str]] = []
    for cluster in extract_predicted_clusters(doc):
        spans: list[Span] = [key for key in cluster if isinstance(key, tuple)]  # pyright: ignore[reportUnknownVariableType]
        clusters.append({_surface(doc, span) for span in spans})
    return clusters


def _together(clusters: Sequence[set[str]], a: str, b: str) -> bool:
    return any(a in cluster and b in cluster for cluster in clusters)


def _mention(text: str, mention_text: str) -> SieveMention:
    """The one extracted mention of ``text`` whose surface text is ``mention_text``."""
    found = [m for m in extract_sieve_mentions(_parse(text)) if m.text == mention_text]
    assert len(found) == 1, f"expected one mention {mention_text!r} in {text!r}, got {found}"
    return found[0]


# ====================================================================================================================
# AC1: "he" joins "Mr Kennedy", not "Mr Kennedy's tour"
# ====================================================================================================================


@STAGES
def test_ac1_he_is_clustered_with_mr_kennedy(stages: frozenset[str]):
    clusters = _resolved_clusters(KENNEDY, stages)

    assert _together(clusters, "Mr Kennedy", "he"), clusters


@STAGES
def test_ac1_he_is_not_clustered_with_mr_kennedys_tour(stages: frozenset[str]):
    clusters = _resolved_clusters(KENNEDY, stages)

    assert not _together(clusters, "Mr Kennedy's tour", "he"), clusters


@STAGES
def test_ac1_plural_head_he_still_resolves_to_the_possessor(stages: frozenset[str]):
    """With a plural head ("tours") the phrase is already excluded by number; "he" must still find "Mr Kennedy"."""
    clusters = _resolved_clusters(KENNEDY_TOURS, stages)

    assert _together(clusters, "Mr Kennedy", "he"), clusters
    assert not _together(clusters, "Mr Kennedy's tours", "he"), clusters


@STAGES
def test_ac1_animate_head_he_may_resolve_to_the_whole_phrase(stages: frozenset[str]):
    """Control: "the company's chairman" is a person (head "chairman"), so "he" resolving to it is still allowed."""
    clusters = _resolved_clusters(CHAIRMAN, stages)

    assert _together(clusters, "The company's chairman", "he"), clusters


# ====================================================================================================================
# AC2: "They" does not join "Labour's manifesto"
# ====================================================================================================================


@STAGES
def test_ac2_they_is_not_clustered_with_labours_manifesto(stages: frozenset[str]):
    clusters = _resolved_clusters(LABOUR, stages)

    assert not _together(clusters, "Labour's manifesto", "They"), clusters


@STAGES
def test_ac2_he_is_not_clustered_with_labours_manifesto(stages: frozenset[str]):
    """Control: the singular masculine "He" never joined the manifesto and must not start to."""
    clusters = _resolved_clusters(LABOUR, stages)

    assert not _together(clusters, "Labour's manifesto", "He"), clusters


# ====================================================================================================================
# AC3: a possessive phrase "X's Y" takes gender, number and animacy from its head "Y"
# ====================================================================================================================


def test_ac3_mr_kennedys_tour_is_singular():
    assert _mention(KENNEDY, "Mr Kennedy's tour").numbers == {"Sing"}


def test_ac3_mr_kennedys_tour_is_inanimate():
    assert _mention(KENNEDY, "Mr Kennedy's tour").animacies == {"inanimate"}


def test_ac3_mr_kennedys_tour_is_neither_masculine_nor_feminine():
    genders = _mention(KENNEDY, "Mr Kennedy's tour").genders

    assert not genders & {"Masc", "Fem"}, genders


def test_ac3_mr_kennedys_tour_is_not_collective():
    assert _mention(KENNEDY, "Mr Kennedy's tour").is_collective is False


def test_ac3_the_possessor_mr_kennedy_keeps_its_title_and_is_masculine():
    mention = _mention(KENNEDY, "Mr Kennedy")

    assert "Masc" in mention.genders, mention.genders
    assert "Fem" not in mention.genders, mention.genders
    assert mention.animacies == {"animate"}


def test_ac3_plural_head_makes_the_phrase_plural_and_inanimate():
    mention = _mention(KENNEDY_TOURS, "Mr Kennedy's tours")

    assert mention.numbers == {"Plur"}
    assert mention.animacies == {"inanimate"}
    assert not mention.genders & {"Masc", "Fem"}, mention.genders


def test_ac3_labours_manifesto_is_inanimate_not_collective():
    mention = _mention(LABOUR, "Labour's manifesto")

    assert mention.animacies == {"inanimate"}
    assert mention.is_collective is False
    assert mention.numbers == {"Sing"}


def test_ac3_the_possessor_labour_stays_a_collective_organization():
    """Control: only the phrase changes; the ORG possessor "Labour" keeps its own features."""
    assert _mention(LABOUR, "Labour").is_collective is True


def test_ac3_mrs_smiths_car_takes_its_features_from_car():
    mention = _mention(SMITH, "Mrs Smith's car")

    assert mention.numbers == {"Sing"}
    assert mention.animacies == {"inanimate"}
    assert not mention.genders & {"Masc", "Fem"}, mention.genders


def test_ac3_the_possessor_mrs_smith_keeps_its_title_and_is_feminine():
    mention = _mention(SMITH, "Mrs Smith")

    assert "Fem" in mention.genders, mention.genders
    assert "Masc" not in mention.genders, mention.genders


def test_ac3_an_animate_head_makes_the_phrase_animate():
    """Control: "the company's chairman" is animate from "chairman", not collective from the possessor "company"."""
    mention = _mention(CHAIRMAN, "The company's chairman")

    assert mention.animacies == {"animate"}
    assert mention.is_collective is False
    assert mention.numbers == {"Sing"}


def test_ac3_nested_possessive_takes_its_features_from_the_final_head():
    """ "John's sister's car" is inanimate from "car"; the inner possessor phrase "John's sister" stays feminine."""
    phrase = _mention(NESTED, "John's sister's car")
    possessor = _mention(NESTED, "John's sister")

    assert phrase.numbers == {"Sing"}
    assert phrase.animacies == {"inanimate"}
    assert not phrase.genders & {"Masc", "Fem"}, phrase.genders
    assert possessor.animacies == {"animate"}
    assert "Fem" in possessor.genders, possessor.genders
    assert "Masc" not in possessor.genders, possessor.genders


def test_ac3_possessive_pronoun_phrase_takes_its_features_from_the_head():
    """ "His tour" has no "'s" marker; it is still inanimate from "tour", while "His" stays a masculine pronoun."""
    phrase = _mention(HIS_TOUR, "His tour")
    pronoun = _mention(HIS_TOUR, "His")

    assert phrase.animacies == {"inanimate"}
    assert not phrase.genders & {"Masc", "Fem"}, phrase.genders
    assert pronoun.is_pronoun is True
    assert pronoun.genders == {"Masc"}


@STAGES
def test_ac3_she_never_resolves_to_mrs_smiths_car(stages: frozenset[str]):
    clusters = _resolved_clusters(SMITH, stages)

    assert not _together(clusters, "Mrs Smith's car", "she"), clusters


@STAGES
def test_ac3_she_resolves_to_the_possessor_mrs_smith(stages: frozenset[str]):
    clusters = _resolved_clusters(SMITH, stages)

    assert _together(clusters, "Mrs Smith", "she"), clusters


# ====================================================================================================================
# AC4: he/she/him/her/his/hers never join a cluster whose non-pronoun mentions are all inanimate nominals
# ====================================================================================================================


def _m(index: int, text: str, **attrs: Any) -> SieveMention:
    """A mention at ``index`` over the disjoint token range ``[10 * index, 10 * index + len(words))``."""
    begin = 10 * index
    for key in ("genders", "numbers", "animacies", "ner_types", "persons", "speakers"):
        if key in attrs:
            attrs[key] = frozenset(attrs[key])
    return SieveMention(index=index, start=begin, end=begin + len(text.split()), sentence_index=0, text=text, **attrs)


def _inanimate_nominal(index: int, text: str, **attrs: Any) -> SieveMention:
    """A common-noun mention known to be inanimate; gender left unknown so only the new rule can block it."""
    attrs.setdefault("numbers", {"Sing"})
    attrs.setdefault("animacies", {"inanimate"})
    attrs.setdefault("persons", {"3"})
    return _m(index, text, **attrs)


def _bare_pronoun(index: int, text: str, **attrs: Any) -> SieveMention:
    """A pronoun whose agreement features are unknown, so no existing clash blocks it; the rule keys on the word."""
    attrs.setdefault("persons", {"3"})
    return _m(index, text, is_pronoun=True, **attrs)


def _person(index: int, text: str) -> SieveMention:
    return _m(
        index,
        text,
        is_proper=True,
        is_entity=True,
        ner_types={"PERSON"},
        genders={"Masc"},
        numbers={"Sing"},
        animacies={"animate"},
        persons={"3"},
    )


HE = {"genders": {"Masc"}, "numbers": {"Sing"}, "animacies": {"animate"}, "persons": {"3"}}
IT = {"genders": {"Neut"}, "numbers": {"Sing"}, "animacies": {"inanimate"}, "persons": {"3"}}
THEY = {"numbers": {"Plur"}, "persons": {"3"}}


def _assert_blocked(state: CorefState, i: int, j: int) -> None:
    before = [[m.index for m in c.mentions] for c in state.clusters()]

    assert state.can_merge(i, j) is False
    assert state.can_merge(j, i) is False
    assert state.merge(i, j) is False
    assert state.merge(j, i) is False
    assert [[m.index for m in c.mentions] for c in state.clusters()] == before


@pytest.mark.parametrize("pronoun", GENDERED_PRONOUNS)
def test_ac4_gendered_pronoun_cannot_merge_with_an_inanimate_nominal(pronoun: str):
    state = CorefState([_inanimate_nominal(0, "the tour"), _bare_pronoun(1, pronoun)])

    _assert_blocked(state, 0, 1)


@pytest.mark.parametrize("pronoun", GENDERED_PRONOUNS)
def test_ac4_gendered_pronoun_with_known_gender_but_no_animacy_cannot_merge_with_an_inanimate_nominal(pronoun: str):
    gender = "Masc" if pronoun in ("he", "him", "his") else "Fem"
    state = CorefState(
        [_inanimate_nominal(0, "the tour"), _bare_pronoun(1, pronoun, genders={gender}, numbers={"Sing"})]
    )

    _assert_blocked(state, 0, 1)


@pytest.mark.parametrize("pronoun", ["He", "HIS", "Her"])
def test_ac4_the_rule_ignores_the_pronouns_case(pronoun: str):
    state = CorefState([_inanimate_nominal(0, "the manifesto"), _bare_pronoun(1, pronoun)])

    _assert_blocked(state, 0, 1)


@pytest.mark.parametrize("pronoun", GENDERED_PRONOUNS)
def test_ac4_gendered_pronoun_cannot_join_a_cluster_of_several_inanimate_nominals_and_it(pronoun: str):
    """The nominal side holds two inanimate nominals and a non-gendered pronoun ("it"); its non-pronoun mentions are
    still all inanimate nominals."""
    mentions = [
        _inanimate_nominal(0, "the tour"),
        _inanimate_nominal(1, "the trip"),
        _bare_pronoun(2, "it"),
        _bare_pronoun(3, pronoun),
    ]
    state = CorefState(mentions)
    assert state.merge(0, 1) is True
    assert state.merge(1, 2) is True

    _assert_blocked(state, 3, 0)


@pytest.mark.parametrize("pronoun", GENDERED_PRONOUNS)
def test_ac4_a_cluster_holding_a_gendered_pronoun_cannot_merge_with_inanimate_nominals(pronoun: str):
    """The pronoun side may also hold a nominal of unknown animacy; it still contains the gendered pronoun."""
    mentions = [
        _m(0, "the newcomer", numbers={"Sing"}, persons={"3"}),
        _bare_pronoun(1, pronoun),
        _inanimate_nominal(2, "the tour"),
    ]
    state = CorefState(mentions)
    assert state.merge(0, 1) is True

    _assert_blocked(state, 1, 2)
    _assert_blocked(state, 0, 2)


def test_ac4_a_merged_gendered_pronoun_cluster_blocks_an_inanimate_nominal_whatever_the_merge_order():
    mentions = [_bare_pronoun(0, "his"), _bare_pronoun(1, "he"), _inanimate_nominal(2, "the tour")]
    state = CorefState(mentions)
    assert state.merge(1, 0) is True

    _assert_blocked(state, 2, 0)


def test_ac4_inanimate_nominal_cannot_merge_with_he_carrying_full_features():
    """Control: with full features ``animate``/``inanimate`` already clash; that must stay so."""
    state = CorefState([_inanimate_nominal(0, "the tour"), _m(1, "he", is_pronoun=True, **HE)])

    _assert_blocked(state, 0, 1)


def test_ac4_control_he_still_merges_with_a_person():
    state = CorefState([_person(0, "Mr Kennedy"), _m(1, "he", is_pronoun=True, **HE)])

    assert state.can_merge(0, 1) is True
    assert state.merge(0, 1) is True
    assert state.find(0) == state.find(1)


@pytest.mark.parametrize("pronoun", GENDERED_PRONOUNS)
def test_ac4_control_gendered_pronoun_still_merges_with_a_nominal_of_unknown_animacy(pronoun: str):
    """Only clusters whose non-pronoun mentions are all known inanimate nominals are blocked."""
    state = CorefState([_m(0, "the newcomer", numbers={"Sing"}, persons={"3"}), _bare_pronoun(1, pronoun)])

    assert state.can_merge(0, 1) is True
    assert state.merge(0, 1) is True


@pytest.mark.parametrize("pronoun", GENDERED_PRONOUNS)
def test_ac4_control_a_pronoun_only_cluster_is_not_an_inanimate_nominal_cluster(pronoun: str):
    """A cluster with no non-pronoun mention at all must not count as "all inanimate nominals"."""
    state = CorefState([_bare_pronoun(0, "he"), _bare_pronoun(1, pronoun)])

    assert state.can_merge(0, 1) is True
    assert state.merge(0, 1) is True


def test_ac4_control_it_still_merges_with_an_inanimate_nominal():
    state = CorefState([_inanimate_nominal(0, "the tour"), _m(1, "it", is_pronoun=True, **IT)])

    assert state.can_merge(0, 1) is True
    assert state.merge(0, 1) is True


def test_ac4_control_they_still_merges_with_inanimate_plural_nominals():
    state = CorefState([_inanimate_nominal(0, "the tours", numbers={"Plur"}), _m(1, "they", is_pronoun=True, **THEY)])

    assert state.can_merge(0, 1) is True
    assert state.merge(0, 1) is True


# ====================================================================================================================
# AC4 + AC5: story 116 benchmark guards
# ====================================================================================================================


@pytest.fixture(scope="module")
def benchmark() -> list[BenchmarkDocument]:
    return load_benchmark(FIXTURE)


@pytest.fixture(scope="module")
def deterministic_runs(benchmark: list[BenchmarkDocument]) -> dict[str, ProfileRun]:
    return run_profiles(benchmark, DETERMINISTIC_PROFILES)


def _violations(gold_docs: Sequence[BenchmarkDocument], run: ProfileRun) -> list[Any]:
    return [
        v for gold, predicted in zip(gold_docs, run.documents, strict=True) for v in trap_violations(gold, predicted)
    ]


@pytest.mark.parametrize("profile", list(DETERMINISTIC_PROFILES))
def test_ac4_benchmark_never_puts_a_gendered_pronoun_with_only_inanimate_nominals(
    benchmark: list[BenchmarkDocument], deterministic_runs: dict[str, ProfileRun], profile: str
):
    """Across the benchmark no predicted cluster with he/she/him/her/his/hers has only inanimate non-pronoun mentions
    (features read from the unresolved parse)."""
    offenders: list[str] = []
    for gold, predicted in zip(benchmark, deterministic_runs[profile].documents, strict=True):
        by_span = {(m.start, m.end): m for m in extract_sieve_mentions(gold.document)}
        for cluster in extract_predicted_clusters(predicted):
            spans: list[Span] = sorted(key for key in cluster if isinstance(key, tuple))  # pyright: ignore[reportUnknownVariableType,reportUnknownArgumentType]
            texts = [_surface(predicted, span) for span in spans]
            if not any(text.lower() in GENDERED_PRONOUNS for text in texts):
                continue
            nominals = [by_span.get(span) for span in spans if not (span in by_span and by_span[span].is_pronoun)]
            if nominals and all(m is not None and m.animacies == {"inanimate"} for m in nominals):
                offenders.append(f"{gold.name}: {texts}")

    assert not offenders, "\n".join(offenders)


def test_ac5_sieve_hobbs_still_beats_hobbs_alone_on_conll_f1(deterministic_runs: dict[str, ProfileRun]):
    hobbs = deterministic_runs["hobbs"].evaluation.metrics.conll_f1
    sieve_hobbs = deterministic_runs["sieve+hobbs"].evaluation.metrics.conll_f1

    assert sieve_hobbs > hobbs, f"sieve+hobbs {sieve_hobbs:.4f} <= hobbs {hobbs:.4f}"


def test_ac5_sieve_hobbs_still_reaches_conll_f1_of_at_least_0_70(deterministic_runs: dict[str, ProfileRun]):
    evaluation = deterministic_runs["sieve+hobbs"].evaluation
    per_document = {d.name: round(d.metrics.conll_f1, 4) for d in evaluation.documents}

    assert evaluation.metrics.conll_f1 >= 0.70, (
        f"sieve+hobbs CoNLL F1 {evaluation.metrics.conll_f1:.4f} < 0.70; per document: {per_document}"
    )


@pytest.mark.parametrize("profile", list(DETERMINISTIC_PROFILES))
def test_ac5_no_new_precision_trap_violations(
    benchmark: list[BenchmarkDocument], deterministic_runs: dict[str, ProfileRun], profile: str
):
    """Neither deterministic profile merges a precision trap (both have none before this story)."""
    violations = _violations(benchmark, deterministic_runs[profile])

    assert violations == [], "precision-trap violations: " + "; ".join(
        f"{v.document} {v.kind} {list(v.mentions)}" for v in violations
    )


# ====================================================================================================================
# Story 137 (AC2 fix): a standalone possessive ("mine", "yours", "hers", "ours", "theirs") that heads no tree mention
# gets its own one-token pronoun mention, numbered by the pronoun itself rather than by the possessed thing, and it
# stays unclustered in narration that has no speech context.
# ====================================================================================================================


def _standalone_mention(text: str, word: str) -> SieveMention:
    """The one-token pronoun mention of ``text`` for the standalone possessive ``word``."""
    doc = _parse(text)
    assert doc.text is not None
    found = [m for m in extract_sieve_mentions(doc) if m.text == word]
    assert len(found) == 1, f"expected one mention {word!r} in {text!r}, got {found}"
    mention = found[0]
    assert mention.end - mention.start == 1, mention
    assert doc.text.tokens[mention.start].content == word
    return mention


@pytest.mark.parametrize(
    ("text", "word", "number"),
    [
        ("The books are yours.", "yours", "Sing"),
        ("The house is theirs.", "theirs", "Plur"),
    ],
    ids=["yours-with-plural-possessed", "theirs-with-singular-possessed"],
)
def test_story137_standalone_possessive_takes_its_number_from_the_pronoun(text: str, word: str, number: str):
    mention = _standalone_mention(text, word)

    assert mention.is_pronoun is True
    assert mention.numbers == {number}, mention.numbers


def _default_pipeline_doc(text: str) -> Document:
    doc = _parse(text)
    HybridCorefPipeline().run(doc)
    return doc


def _clusters_with(doc: Document, word: str) -> list[set[str]]:
    """Predicted clusters (as surface-text sets) that hold a mention whose surface text is ``word``."""
    clusters: list[set[str]] = []
    for cluster in extract_predicted_clusters(doc):
        spans: list[Span] = [key for key in cluster if isinstance(key, tuple)]  # pyright: ignore[reportUnknownVariableType]
        surfaces = {_surface(doc, span) for span in spans}
        if word in surfaces:
            clusters.append(surfaces)
    return clusters


@pytest.mark.parametrize(
    ("text", "words"),
    [
        ("The decision is mine.", ("mine",)),
        ("The books are mine, and the pen is hers.", ("mine", "hers")),
    ],
    ids=["mine", "mine-and-hers"],
)
def test_story137_narrated_standalone_possessive_gets_a_mention_but_stays_unclustered(
    text: str, words: tuple[str, ...]
):
    for word in words:
        assert _standalone_mention(text, word).is_pronoun is True

    doc = _default_pipeline_doc(text)
    assert doc.text is not None
    for word in words:
        assert _clusters_with(doc, word) == [], (word, extract_predicted_clusters(doc))
        token = next(tok for tok in doc.text.tokens if tok.content == word)
        assert not token.get(Metadata.COREF), (word, token.get(Metadata.COREF))
