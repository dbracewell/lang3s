"""Story 110 (AC2, AC3, AC6): the Union-Find ``CorefState`` and its ``MentionCluster`` attribute store.

Mentions are built directly as ``SieveMention`` records so each attribute and clash is controlled precisely. An empty
attribute set means "unknown" and acts as a wildcard when clusters merge. No spaCy model and no ``coref.pt``.
"""

from __future__ import annotations

from typing import Any

import pytest

from lang3s.nlp.pipeline.coref.sieve_mentions import SieveMention
from lang3s.nlp.pipeline.coref.sieve_state import CorefState, MentionCluster
from lang3s.nlp.schema import AnnotationTypes, Document, Metadata, TextAnnotation


def _m(index: int, text: str, *, start: int | None = None, sentence_index: int = 0, **attrs: Any) -> SieveMention:
    """A mention at ``index``; spans default to disjoint token ranges ``[10 * index, 10 * index + len(words))``."""
    begin = 10 * index if start is None else start
    end = begin + len(text.split())
    for key in ("genders", "numbers", "animacies", "ner_types", "persons", "speakers"):
        if key in attrs:
            attrs[key] = frozenset(attrs[key])
    return SieveMention(index=index, start=begin, end=end, sentence_index=sentence_index, text=text, **attrs)


def _person(index: int, text: str, **attrs: Any) -> SieveMention:
    """A proper-noun PERSON entity mention."""
    attrs.setdefault("animacies", {"animate"})
    attrs.setdefault("numbers", {"Sing"})
    attrs.setdefault("persons", {"3"})
    return _m(index, text, is_proper=True, is_entity=True, ner_types={"PERSON"}, **attrs)


def _pronoun(index: int, text: str, **attrs: Any) -> SieveMention:
    return _m(index, text, is_pronoun=True, **attrs)


HE = {"genders": {"Masc"}, "numbers": {"Sing"}, "animacies": {"animate"}, "persons": {"3"}}
SHE = {"genders": {"Fem"}, "numbers": {"Sing"}, "animacies": {"animate"}, "persons": {"3"}}
THEY = {"numbers": {"Plur"}, "persons": {"3"}}


# --------------------------------------------------------------------------------------------------------------------
# AC2: Union-Find structure
# --------------------------------------------------------------------------------------------------------------------


def test_every_mention_starts_in_its_own_cluster():
    mentions = [_m(0, "the box"), _m(1, "the lid"), _m(2, "the key")]

    state = CorefState(mentions)

    assert state.mentions == mentions
    assert len(state.clusters()) == 3
    assert [state.find(i) for i in range(3)] == [0, 1, 2]
    assert all(isinstance(c, MentionCluster) for c in state.clusters())
    assert [c.mentions for c in state.clusters()] == [[mentions[0]], [mentions[1]], [mentions[2]]]


def test_merge_unions_clusters():
    mentions = [_m(0, "the box"), _m(1, "the lid"), _m(2, "the box")]
    state = CorefState(mentions)

    assert state.merge(0, 2) is True

    assert state.find(0) == state.find(2)
    assert state.find(1) != state.find(0)
    assert state.cluster_of(0) is state.cluster_of(2)
    assert len(state.clusters()) == 2


def test_merge_is_transitive():
    mentions = [_m(0, "Acme"), _m(1, "the firm"), _m(2, "the company"), _m(3, "the table")]
    state = CorefState(mentions)

    state.merge(0, 1)
    state.merge(2, 1)

    assert state.find(0) == state.find(1) == state.find(2)
    assert state.find(3) != state.find(0)
    assert [m.index for m in state.cluster_of(2).mentions] == [0, 1, 2]


def test_cluster_mentions_are_in_mention_order():
    mentions = [_m(0, "the box"), _m(1, "the lid"), _m(2, "the box")]
    state = CorefState(mentions)

    state.merge(2, 0)

    assert [m.index for m in state.cluster_of(0).mentions] == [0, 2]


def test_clusters_are_ordered_by_earliest_mention():
    mentions = [_m(0, "the box"), _m(1, "the lid"), _m(2, "the key"), _m(3, "the lid")]
    state = CorefState(mentions)

    state.merge(3, 1)

    assert [[m.index for m in c.mentions] for c in state.clusters()] == [[0], [1, 3], [2]]


# --------------------------------------------------------------------------------------------------------------------
# AC2: cluster attributes
# --------------------------------------------------------------------------------------------------------------------


def test_singleton_cluster_carries_its_mention_attributes():
    he = _pronoun(0, "he", **HE, speakers={"spk-1"})

    cluster = CorefState([he]).cluster_of(0)

    assert cluster.genders == {"Masc"}
    assert cluster.numbers == {"Sing"}
    assert cluster.animacies == {"animate"}
    assert cluster.ner_types == set()
    assert cluster.persons == {"3"}
    assert cluster.speakers == {"spk-1"}


def test_unknown_attributes_are_filled_from_the_merged_cluster():
    john = _person(0, "John Smith")
    he = _pronoun(1, "he", **HE, speakers={"spk-1"})
    state = CorefState([john, he])

    assert state.merge(0, 1) is True

    cluster = state.cluster_of(0)
    assert cluster.genders == {"Masc"}
    assert cluster.numbers == {"Sing"}
    assert cluster.animacies == {"animate"}
    assert cluster.ner_types == {"PERSON"}
    assert cluster.persons == {"3"}
    assert cluster.speakers == {"spk-1"}


def test_ambiguous_gender_narrows_by_intersection():
    pat = _person(0, "Pat Smith", genders={"Masc", "Fem"})
    she = _pronoun(1, "she", **SHE)
    state = CorefState([pat, she])

    assert state.merge(0, 1) is True

    assert state.cluster_of(1).genders == {"Fem"}


def test_number_narrows_from_unknown():
    noun = _m(0, "the sheep")
    they = _pronoun(1, "they", **THEY)
    state = CorefState([noun, they])

    assert state.merge(0, 1) is True

    assert state.cluster_of(0).numbers == {"Plur"}


def test_narrowed_attribute_blocks_a_later_clash():
    pat = _person(0, "Pat Smith")
    she = _pronoun(1, "she", **SHE)
    he = _pronoun(2, "he", **HE)
    state = CorefState([pat, she, he])

    assert state.merge(0, 1) is True

    # ``Pat Smith`` alone is compatible with ``he``; the cluster that now includes ``she`` is not.
    assert state.can_merge(0, 2) is False
    assert state.merge(2, 0) is False
    assert state.find(2) != state.find(0)


# --------------------------------------------------------------------------------------------------------------------
# AC2: canonical mention selection
# --------------------------------------------------------------------------------------------------------------------


def test_canonical_is_the_longest_proper_noun():
    mentions = [
        _m(0, "the senior senator from Ohio"),
        _person(1, "Smith"),
        _person(2, "John Q. Smith"),
        _pronoun(3, "he", **HE),
    ]
    state = CorefState(mentions)
    for i in (1, 2, 3):
        state.merge(0, i)

    assert state.cluster_of(0).canonical is mentions[2]


def test_canonical_proper_noun_beats_a_longer_entity():
    acme = _m(0, "Acme", is_proper=True, is_entity=True, ner_types={"ORG"})
    company = _m(1, "the big parent company", is_entity=True, ner_types={"ORG"})
    state = CorefState([acme, company])

    state.merge(1, 0)

    assert state.cluster_of(0).canonical is acme


def test_canonical_falls_back_to_the_longest_entity():
    firm = _m(0, "the firm")
    company = _m(1, "the parent company", is_entity=True, ner_types={"ORG"})
    longer = _m(2, "the big old dusty firm")
    state = CorefState([firm, company, longer])
    state.merge(0, 1)
    state.merge(0, 2)

    assert state.cluster_of(0).canonical is company


def test_canonical_falls_back_to_the_earliest_mention():
    box = _m(0, "the box")
    big_box = _m(1, "the big wooden box")
    it = _pronoun(2, "it", genders={"Neut"}, numbers={"Sing"})
    state = CorefState([box, big_box, it])
    state.merge(2, 1)
    state.merge(1, 0)

    assert state.cluster_of(2).canonical is box


def test_canonical_tie_between_proper_nouns_goes_to_the_earliest():
    first = _person(0, "John Smith")
    second = _person(1, "John Smith")
    state = CorefState([first, second])
    state.merge(1, 0)

    assert state.cluster_of(1).canonical is first


def test_singleton_canonical_is_its_mention():
    it = _pronoun(0, "it", genders={"Neut"})

    assert CorefState([it]).cluster_of(0).canonical is it


# --------------------------------------------------------------------------------------------------------------------
# AC3: hard clashes
# --------------------------------------------------------------------------------------------------------------------


def _assert_blocked(state: CorefState, a: int, b: int) -> None:
    assert state.can_merge(a, b) is False
    assert state.can_merge(b, a) is False
    assert state.merge(a, b) is False
    assert state.find(a) != state.find(b)


def test_masculine_and_feminine_clash():
    state = CorefState([_pronoun(0, "he", **HE), _pronoun(1, "she", **SHE)])

    _assert_blocked(state, 0, 1)


def test_masculine_and_feminine_names_clash():
    state = CorefState([_person(0, "John", genders={"Masc"}), _m(1, "the actress", genders={"Fem"})])

    _assert_blocked(state, 0, 1)


def test_singular_and_plural_clash():
    state = CorefState([_m(0, "the dog", numbers={"Sing"}), _m(1, "the dogs", numbers={"Plur"})])

    _assert_blocked(state, 0, 1)


def test_singular_noun_and_they_clash():
    state = CorefState([_m(0, "the dog", numbers={"Sing"}, animacies={"inanimate"}), _pronoun(1, "they", **THEY)])

    _assert_blocked(state, 0, 1)


def test_collective_organization_is_compatible_with_they():
    acme = _m(
        0,
        "Acme",
        is_proper=True,
        is_entity=True,
        is_collective=True,
        ner_types={"ORG"},
        numbers={"Sing"},
        animacies={"inanimate"},
        genders={"Neut"},
    )
    state = CorefState([acme, _pronoun(1, "they", **THEY)])

    assert state.can_merge(0, 1) is True
    assert state.merge(0, 1) is True
    assert state.find(0) == state.find(1)


def test_collective_exception_needs_they_not_a_plural_noun():
    acme = _m(0, "Acme", is_proper=True, is_entity=True, is_collective=True, ner_types={"ORG"}, numbers={"Sing"})
    state = CorefState([acme, _m(1, "the companies", numbers={"Plur"})])

    _assert_blocked(state, 0, 1)


def test_animate_and_inanimate_clash():
    state = CorefState([_m(0, "the man", animacies={"animate"}), _m(1, "the table", animacies={"inanimate"})])

    _assert_blocked(state, 0, 1)


def test_distinct_person_names_clash():
    state = CorefState([_person(0, "John Smith"), _person(1, "Mary Jones")])

    _assert_blocked(state, 0, 1)


def test_person_names_sharing_a_word_are_compatible():
    state = CorefState([_person(0, "John Smith"), _person(1, "Smith")])

    assert state.merge(0, 1) is True


def test_person_names_differing_only_by_title_are_compatible():
    state = CorefState([_person(0, "Mr. Smith"), _person(1, "John Smith")])

    assert state.merge(0, 1) is True


def test_distinct_person_names_clash_at_cluster_level():
    john = _person(0, "John Smith")
    he = _pronoun(1, "he", **HE)
    bob = _person(2, "Bob Jones")
    state = CorefState([john, he, bob])

    assert state.merge(0, 1) is True

    # ``he`` alone is compatible with ``Bob Jones``, but its cluster already names ``John Smith``.
    _assert_blocked(state, 1, 2)


def test_nested_mentions_clash_i_within_i():
    his_sister = _m(0, "his sister", start=3)
    his = _pronoun(1, "his", start=3, **HE)
    state = CorefState([his_sister, his])

    _assert_blocked(state, 0, 1)


def test_nested_mentions_clash_at_cluster_level():
    john = _person(0, "John", start=0)
    his = _pronoun(1, "his", start=2, **HE)
    friend = _m(2, "his friend", start=2, sentence_index=0)
    state = CorefState([john, his, friend])

    assert state.merge(0, 1) is True

    # ``John`` and ``his friend`` do not nest, but ``his`` (now in John's cluster) sits inside ``his friend``.
    _assert_blocked(state, 0, 2)


def test_same_span_in_different_sentences_is_not_nested():
    first = _m(0, "the box", start=0, sentence_index=0)
    second = _m(1, "the box", start=0, sentence_index=1)
    state = CorefState([first, second])

    assert state.merge(0, 1) is True


def test_blocked_merge_leaves_attributes_untouched():
    he = _pronoun(0, "he", **HE)
    she = _pronoun(1, "she", **SHE)
    state = CorefState([he, she])

    state.merge(0, 1)

    assert state.cluster_of(0).genders == {"Masc"}
    assert state.cluster_of(1).genders == {"Fem"}


@pytest.mark.parametrize(
    ("a", "b"),
    [
        ({"genders": {"Masc", "Fem"}}, {"genders": {"Fem"}}),
        ({"numbers": set()}, {"numbers": {"Plur"}}),
        ({"animacies": set()}, {"animacies": {"inanimate"}}),
    ],
)
def test_unknown_or_overlapping_attributes_do_not_clash(a: dict[str, Any], b: dict[str, Any]):
    state = CorefState([_m(0, "the thing", **a), _m(1, "the other thing", **b)])

    assert state.can_merge(0, 1) is True


# --------------------------------------------------------------------------------------------------------------------
# AC3: the collective/``they`` exception must not leak into later plural merges
# --------------------------------------------------------------------------------------------------------------------


def _acme(index: int = 0) -> SieveMention:
    """A grammatically singular collective organization (no animacy/gender, so only number can clash)."""
    return _m(index, "Acme", is_proper=True, is_entity=True, is_collective=True, ner_types={"ORG"}, numbers={"Sing"})


def _plural_noun(index: int) -> SieveMention:
    return _m(index, "the companies", numbers={"Plur"})


def _we(index: int) -> SieveMention:
    """A plural pronoun outside the ``they`` family; its only clash with a collective organization is number."""
    return _pronoun(index, "we", numbers={"Plur"}, persons={"1"})


def _snapshot(state: CorefState) -> list[tuple[Any, ...]]:
    return [
        (
            state.find(i),
            [m.index for m in state.cluster_of(i).mentions],
            state.cluster_of(i).numbers,
            state.cluster_of(i).genders,
            state.cluster_of(i).animacies,
        )
        for i in range(len(state.mentions))
    ]


@pytest.mark.parametrize("make_plural", [_plural_noun, _we], ids=["plural-noun", "plural-we"])
def test_collective_they_cluster_still_blocks_other_plurals(make_plural: Any):
    state = CorefState([_acme(0), _pronoun(1, "they", **THEY), make_plural(2)])
    # Direct check: the collective organization alone never accepts a non-``they`` plural.
    assert state.can_merge(0, 2) is False
    assert state.merge(0, 1) is True
    before = _snapshot(state)

    # Through either member of the Acme + they cluster, and from either side.
    for member in (0, 1):
        assert state.can_merge(member, 2) is False
        assert state.can_merge(2, member) is False
        assert state.merge(member, 2) is False
        assert state.merge(2, member) is False

    assert _snapshot(state) == before
    assert state.find(2) == 2
    assert [m.index for m in state.cluster_of(0).mentions] == [0, 1]


def test_collective_they_merged_in_reverse_order_still_blocks_a_plural_noun():
    state = CorefState([_acme(0), _pronoun(1, "they", **THEY), _plural_noun(2)])

    assert state.merge(1, 0) is True
    before = _snapshot(state)

    _assert_blocked(state, 2, 1)
    _assert_blocked(state, 0, 2)
    assert _snapshot(state) == before


@pytest.mark.parametrize(
    "attempts",
    [
        [(0, 1), (0, 2)],
        [(0, 2), (0, 1)],
        [(1, 0), (2, 0)],
        [(2, 0), (1, 0)],
        [(0, 1), (2, 1)],
        [(1, 0), (1, 2)],
        [(0, 2), (1, 0), (2, 0), (2, 1)],
    ],
    ids=str,
)
def test_collective_they_clustering_is_order_independent(attempts: list[tuple[int, int]]):
    state = CorefState([_acme(0), _pronoun(1, "they", **THEY), _plural_noun(2)])

    for a, b in attempts:
        state.merge(a, b)

    assert [[m.index for m in c.mentions] for c in state.clusters()] == [[0, 1], [2]]


def test_collective_they_cluster_absorbs_more_they_pronouns_and_org_mentions():
    mentions = [
        _acme(0),
        _pronoun(1, "they", **THEY),
        _pronoun(2, "them", **THEY),
        _pronoun(3, "their", **THEY),
        _acme(4),
    ]
    state = CorefState(mentions)

    assert state.merge(0, 1) is True
    assert state.merge(2, 0) is True
    assert state.merge(1, 3) is True
    assert state.can_merge(4, 3) is True
    assert state.merge(4, 3) is True

    assert [m.index for m in state.cluster_of(4).mentions] == [0, 1, 2, 3, 4]
    assert len(state.clusters()) == 1


# --------------------------------------------------------------------------------------------------------------------
# AC2: pass-through attributes are unioned, not narrowed
# --------------------------------------------------------------------------------------------------------------------


def test_merge_unions_ner_types_persons_and_speakers():
    i = _pronoun(0, "I", numbers={"Sing"}, animacies={"animate"}, persons={"1"}, speakers={"spk"})
    john = _person(1, "John Smith", speakers={"narrator"})
    org = _m(2, "the agency", ner_types={"ORG"})
    state = CorefState([i, john, org])

    assert state.merge(0, 1) is True
    cluster = state.cluster_of(0)
    assert cluster.persons == {"1", "3"}
    assert cluster.speakers == {"spk", "narrator"}
    assert cluster.ner_types == {"PERSON"}

    assert state.merge(2, 0) is True
    assert state.cluster_of(2).ner_types == {"PERSON", "ORG"}
    assert state.cluster_of(2).persons == {"1", "3"}
    assert state.cluster_of(2).speakers == {"spk", "narrator"}


# --------------------------------------------------------------------------------------------------------------------
# Story 111 (AC3, AC6): i-within-i only blocks nested mentions whose heads differ
# --------------------------------------------------------------------------------------------------------------------

# Tokens only hold a weak reference to their Document, so keep every built document alive for the whole test.
_LIVE_DOCUMENTS: list[Document] = []


@pytest.fixture(autouse=True)
def _release_documents():
    yield
    _LIVE_DOCUMENTS.clear()


def _tokens(*words: str) -> list[TextAnnotation]:
    """Token annotations for ``words`` (one sentence) from a tiny hand-built document."""
    doc = Document.create_text_document(
        document_id="doc-sieve-state-heads",
        document_title="Sieve state heads",
        text_content=" ".join(words),
        document_metadata={"language": "en"},
    )
    doc.text.add_annotation(
        start=0,
        end=len(words),
        type_=AnnotationTypes.SENTENCE,
        value="sentence",
        content=" ".join(words),
        source="core",
        sentence_index=0,
    )
    char = 0
    for idx, word in enumerate(words):
        doc.text.add_annotation(
            start=idx,
            end=idx + 1,
            type_=AnnotationTypes.TOKEN,
            value="PROPN",
            content=word,
            source="core",
            sentence_index=0,
            metadata_json={Metadata.START_CHAR: char, Metadata.END_CHAR: char + len(word)},
        )
        char += len(word) + 1
    _LIVE_DOCUMENTS.append(doc)
    return list(doc.text.tokens)


def test_nested_mentions_sharing_a_head_may_merge():
    tokens = _tokens("Prime", "Minister", "Boris", "Johnson", "resigned")
    outer = _m(0, "Prime Minister Boris Johnson", start=0, head=tokens[3], is_proper=True)
    inner = _person(1, "Boris Johnson", start=2, head=tokens[3])
    state = CorefState([outer, inner])

    assert state.can_merge(0, 1) is True
    assert state.can_merge(1, 0) is True
    assert state.merge(0, 1) is True
    assert state.find(0) == state.find(1)


def test_nested_mentions_with_different_heads_still_clash():
    tokens = _tokens("his", "sister", "left")
    his_sister = _m(0, "his sister", start=0, head=tokens[1])
    his = _pronoun(1, "his", start=0, head=tokens[0], **HE)
    state = CorefState([his_sister, his])

    _assert_blocked(state, 0, 1)


@pytest.mark.parametrize("unknown", ["outer", "inner"])
def test_nested_mentions_with_an_unknown_head_still_clash(unknown: str):
    tokens = _tokens("Prime", "Minister", "Boris", "Johnson", "resigned")
    outer = _m(0, "Prime Minister Boris Johnson", start=0, head=None if unknown == "outer" else tokens[3])
    inner = _person(1, "Boris Johnson", start=2, head=None if unknown == "inner" else tokens[3])
    state = CorefState([outer, inner])

    _assert_blocked(state, 0, 1)


def test_same_head_nesting_does_not_excuse_a_different_head_nested_cluster_member():
    tokens = _tokens("his", "sister", "Anna", "left")
    his_sister = _m(0, "his sister", start=0, head=tokens[1])
    his = _pronoun(1, "his", start=0, head=tokens[0], **HE)
    sister = _m(2, "sister", start=1, head=tokens[1])
    state = CorefState([his_sister, his, sister])

    assert state.merge(0, 2) is True

    # ``sister`` shares ``his sister``'s head, but ``his`` (a different head) still sits inside ``his sister``.
    _assert_blocked(state, 2, 1)
