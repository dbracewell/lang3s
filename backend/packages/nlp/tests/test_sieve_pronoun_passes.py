"""Story 113: the Speaker and Discourse pass and the Cluster-Aware Hobbs pass.

``speaker_discourse_pass(state, document)`` and ``hobbs_pronoun_pass(state, document)`` mutate a ``CorefState``
in place. The speaker pass uses ``find_speech_contexts`` to merge singular first-person pronouns into the speaker's
cluster and quoted singular second-person pronouns into the addressee's cluster. The Hobbs pass proposes antecedents in
Hobbs order (Steps 1-9, binding, relative pronouns, role salience) and accepts the first one whose cluster can absorb
the pronoun.

Documents are hand-built with spaCy-style dependencies (no spaCy model, no ``coref.pt``) and the gender lexicon is a
tiny in-memory one.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass, field
from typing import Any

import pytest

from lang3s.nlp.language import get_language
from lang3s.nlp.pipeline.coref import mention_gender as _mention_gender
from lang3s.nlp.pipeline.coref.direct_speech import find_speech_contexts
from lang3s.nlp.pipeline.coref.gender_lexicon import GenderLexicon
from lang3s.nlp.pipeline.coref.sieve_mentions import SieveMention, extract_sieve_mentions
from lang3s.nlp.pipeline.coref.sieve_passes import exact_string_match
from lang3s.nlp.pipeline.coref.sieve_precise import appositive_match
from lang3s.nlp.pipeline.coref.sieve_pronouns import hobbs_pronoun_pass, speaker_discourse_pass
from lang3s.nlp.pipeline.coref.sieve_state import CorefState, MentionCluster
from lang3s.nlp.schema import AnnotationTypes, Document, Metadata

# --------------------------------------------------------------------------------------------------------------------
# Hand-built documents
# --------------------------------------------------------------------------------------------------------------------


@dataclass
class Tok:
    """A token spec; ``head`` is a sentence-local index (``None`` means the token is its own head)."""

    text: str
    pos: str
    tag: str = ""
    dep: str = ""
    head: int | None = None
    meta: dict[str, Any] = field(default_factory=dict)


def _build(sentences: list[list[Tok]], entities: Sequence[tuple[int, int, str]] = ()) -> Document:
    """Build a Document; ``entities`` are ``(start, end, value)`` document token offsets."""
    flat = [t for sent in sentences for t in sent]
    text = " ".join(t.text for t in flat)
    doc = Document.create_text_document(
        document_id="doc-sieve-pronouns",
        document_title="Sieve pronoun passes",
        text_content=text,
        document_metadata={"language": "en"},
    )
    char = 0
    char_spans: list[tuple[int, int]] = []
    for t in flat:
        char_spans.append((char, char + len(t.text)))
        char += len(t.text) + 1
    sentence_of: dict[int, int] = {}
    offset = 0
    for s_idx, sent in enumerate(sentences):
        doc.text.add_annotation(
            start=offset,
            end=offset + len(sent),
            type_=AnnotationTypes.SENTENCE,
            value="sentence",
            content=" ".join(t.text for t in sent),
            source="core",
            sentence_index=s_idx,
        )
        for local, t in enumerate(sent):
            idx = offset + local
            sentence_of[idx] = s_idx
            metadata: dict[str, Any] = {
                Metadata.TAG: t.tag,
                Metadata.RELATION: t.dep or ("ROOT" if t.head is None else "dep"),
                Metadata.HEAD: offset + (local if t.head is None else t.head),
                Metadata.LEMMA: t.text.lower().rstrip("."),
                Metadata.START_CHAR: char_spans[idx][0],
                Metadata.END_CHAR: char_spans[idx][1],
            }
            metadata.update(t.meta)
            doc.text.add_annotation(
                start=idx,
                end=idx + 1,
                type_=AnnotationTypes.TOKEN,
                value=t.pos,
                content=t.text,
                source="core",
                sentence_index=s_idx,
                metadata_json=metadata,
            )
        offset += len(sent)
    for start, end, value in entities:
        doc.text.add_annotation(
            start=start,
            end=end,
            type_=AnnotationTypes.ENTITY,
            value=value,
            content=" ".join(t.text for t in flat[start:end]),
            source="ner",
            sentence_index=sentence_of[start],
        )
    return doc


PERSON = {Metadata.ENT_TYPE: "PERSON"}
SAY = {Metadata.LEMMA: "say"}
TELL = {Metadata.LEMMA: "tell"}
BE = {Metadata.LEMMA: "be"}

# Tokens only hold a weak reference to their Document, so keep every built document alive for the whole test.
_LIVE_DOCUMENTS: list[Document] = []


@pytest.fixture(autouse=True)
def lexicon(monkeypatch: pytest.MonkeyPatch) -> Iterator[GenderLexicon]:
    """A tiny in-memory lexicon so the bundled data is never read."""
    lex = GenderLexicon(
        data={
            "given_names": {
                "john": [10, 0, 0, 0],
                "bill": [10, 0, 0, 0],
                "boris": [10, 0, 0, 0],
                "mary": [0, 10, 0, 0],
            },
            "heads": {"minister": [10, 10, 0, 0], "nurse": [0, 10, 0, 0], "man": [10, 0, 0, 0]},
            "phrases": {},
        },
        person_nouns=("minister", "nurse", "man"),
        group_nouns=(),
    )
    monkeypatch.setattr(_mention_gender, "get_gender_lexicon", lambda: lex)
    yield lex
    _LIVE_DOCUMENTS.clear()


def _state(doc: Document) -> CorefState:
    _LIVE_DOCUMENTS.append(doc)
    return CorefState(extract_sieve_mentions(doc))


def _run(doc: Document, *passes: Callable[[CorefState, Document], None]) -> CorefState:
    """A fresh state over ``doc``'s mentions after running ``passes`` in order."""
    state = _state(doc)
    for sieve in passes:
        sieve(state, doc)
    return state


def _both(state: CorefState, doc: Document) -> None:
    speaker_discourse_pass(state, doc)
    hobbs_pronoun_pass(state, doc)


def _mention(state: CorefState, start: int, end: int | None = None) -> SieveMention:
    end = start + 1 if end is None else end
    matches = [m for m in state.mentions if (m.start, m.end) == (start, end)]
    assert len(matches) == 1, (
        f"expected one mention at {(start, end)}, got {[(m.text, m.start) for m in state.mentions]}"
    )
    return matches[0]


def _cluster(state: CorefState, start: int, end: int | None = None) -> MentionCluster:
    return state.cluster_of(_mention(state, start, end).index)


def _same(state: CorefState, a: int | tuple[int, int], b: int | tuple[int, int]) -> bool:
    ma = _mention(state, *a) if isinstance(a, tuple) else _mention(state, a)
    mb = _mention(state, *b) if isinstance(b, tuple) else _mention(state, b)
    return state.find(ma.index) == state.find(mb.index)


def _speech(doc: Document) -> list[tuple[int, int, str, str | None]]:
    """``(start, end, speaker, addressee)`` of every speech context ``find_speech_contexts`` finds in ``doc``."""
    language = get_language("en")
    quotes, _ = find_speech_contexts(
        doc.text.tokens, language.speech_verbs, language.attribution_phrases, language.common_person_titles
    )
    return sorted(
        (q.start, q.end, q.speaker.content, None if q.addressee is None else q.addressee.content) for q in quotes
    )


# --------------------------------------------------------------------------------------------------------------------
# Sentence builders
# --------------------------------------------------------------------------------------------------------------------

Q = Tok('"', "PUNCT", "``", "punct")
COMMA = Tok(",", "PUNCT", ",", "punct")
PERIOD = Tok(".", "PUNCT", ".", "punct")


def _p(tok: Tok, head: int | None) -> Tok:
    """A copy of ``tok`` attached to sentence-local ``head``."""
    return Tok(tok.text, tok.pos, tok.tag, tok.dep, head, dict(tok.meta))


def _name(text: str, dep: str, head: int | None) -> Tok:
    return Tok(text, "PROPN", "NNP", dep, head, dict(PERSON))


def _pron(text: str, dep: str, head: int | None, tag: str = "PRP") -> Tok:
    return Tok(text, "PRON", tag, dep, head)


def _quoted(inner: list[Tok], root: int, speaker: str, verb: str = "said", addressee: str | None = None) -> list[Tok]:
    """``" <inner> , " <speaker> <verb> [<addressee>] .``.

    ``inner`` holds sentence-local heads relative to its own first token; ``inner[root]`` is the reported clause's head,
    which attaches to the speech verb as ``ccomp``.
    """
    n = len(inner)
    verb_at = n + 4
    toks: list[Tok] = [_p(Q, verb_at)]
    for i, t in enumerate(inner):
        if i == root:
            toks.append(Tok(t.text, t.pos, t.tag, "ccomp", verb_at, dict(t.meta)))
        else:
            toks.append(_p(t, None if t.head is None else t.head + 1))
    toks.append(_p(COMMA, root + 1))
    toks.append(_p(Q, verb_at))
    toks.append(_name(speaker, "nsubj", verb_at))
    toks.append(Tok(verb, "VERB", "VBD", "ROOT", None, dict(TELL if verb == "told" else SAY)))
    if addressee is not None:
        toks.append(_name(addressee, "dobj", verb_at))
    toks.append(_p(PERIOD, verb_at))
    return toks


def _entities_for(sentences: list[list[Tok]]) -> list[tuple[int, int, str]]:
    """A ``PERSON`` entity for every maximal run of ``PERSON`` tokens in one sentence."""
    runs: list[tuple[int, int, str]] = []
    offset = 0
    for sent in sentences:
        i = 0
        while i < len(sent):
            if sent[i].meta.get(Metadata.ENT_TYPE) == "PERSON":
                j = i
                while j < len(sent) and sent[j].meta.get(Metadata.ENT_TYPE) == "PERSON":
                    j += 1
                runs.append((offset + i, offset + j, "PERSON"))
                i = j
            else:
                i += 1
        offset += len(sent)
    return runs


def _doc(*sentences: list[Tok]) -> Document:
    sents = list(sentences)
    return _build(sents, entities=_entities_for(sents))


def _intrans(subject: str, verb: str) -> list[Tok]:
    """``<Name> <verb> .``"""
    return [_name(subject, "nsubj", 1), Tok(verb, "VERB", "VBD", "ROOT"), _p(PERIOD, 1)]


def _pron_intrans(pronoun: str, verb: str) -> list[Tok]:
    """``<Pronoun> <verb> .``"""
    return [_pron(pronoun, "nsubj", 1), Tok(verb, "VERB", "VBD", "ROOT"), _p(PERIOD, 1)]


# Reported clauses, with heads relative to the clause's first token; the int is the clause head's position.
FIRST_PERSON_CLAUSES: dict[str, tuple[list[Tok], int, int]] = {
    # I resigned  (pronoun at clause position 0)
    "I": ([_pron("I", "nsubj", 1), Tok("resigned", "VERB", "VBD")], 1, 0),
    # Help me
    "me": ([Tok("Help", "VERB", "VB"), _pron("me", "dobj", 0)], 0, 1),
    # my car broke
    "my": (
        [_pron("my", "poss", 1, "PRP$"), Tok("car", "NOUN", "NN", "nsubj", 2), Tok("broke", "VERB", "VBD")],
        2,
        0,
    ),
    # The car is mine
    "mine": (
        [
            Tok("The", "DET", "DT", "det", 1),
            Tok("car", "NOUN", "NN", "nsubj", 2),
            Tok("is", "AUX", "VBZ", meta=dict(BE)),
            _pron("mine", "attr", 2),
        ],
        2,
        3,
    ),
    # Help myself
    "myself": ([Tok("Help", "VERB", "VB"), _pron("myself", "dobj", 0)], 0, 1),
}

SECOND_PERSON_CLAUSES: dict[str, tuple[list[Tok], int, int]] = {
    # You won
    "you": ([_pron("You", "nsubj", 1), Tok("won", "VERB", "VBD")], 1, 0),
    # your car broke
    "your": (
        [_pron("your", "poss", 1, "PRP$"), Tok("car", "NOUN", "NN", "nsubj", 2), Tok("broke", "VERB", "VBD")],
        2,
        0,
    ),
    # The car is yours
    "yours": (
        [
            Tok("The", "DET", "DT", "det", 1),
            Tok("car", "NOUN", "NN", "nsubj", 2),
            Tok("is", "AUX", "VBZ", meta=dict(BE)),
            _pron("yours", "attr", 2),
        ],
        2,
        3,
    ),
    # Help yourself
    "yourself": ([Tok("Help", "VERB", "VB"), _pron("yourself", "dobj", 0)], 0, 1),
}


# --------------------------------------------------------------------------------------------------------------------
# AC1: Speaker and Discourse pass
# --------------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("form", sorted(FIRST_PERSON_CLAUSES))
def test_quoted_first_person_pronoun_joins_the_speakers_cluster(form: str):
    """``" <clause with form> , " John said .``"""
    inner, root, at = FIRST_PERSON_CLAUSES[form]
    sentence = _quoted(inner, root, "John")
    doc = _doc(sentence)
    pronoun, john = 1 + at, len(inner) + 3
    assert _speech(doc) == [(1, len(inner) + 2, "John", None)]

    state = _run(doc, speaker_discourse_pass)

    assert _same(state, pronoun, john)
    assert _cluster(state, john).canonical.text == "John"


@pytest.mark.parametrize("form", ["I", "my", "myself"])
def test_quoted_first_person_pronoun_joins_the_speaker_after_a_preceding_sentence(form: str):
    """``Bill arrived . " <clause with form> , " John said .``: the speaker, not the nearer narration subject."""
    inner, root, at = FIRST_PERSON_CLAUSES[form]
    doc = _doc(_intrans("Bill", "arrived"), _quoted(inner, root, "John"))
    pronoun, john = 3 + 1 + at, 3 + len(inner) + 3

    state = _run(doc, _both)

    assert _same(state, pronoun, john)
    assert not _same(state, pronoun, 0)


def test_unquoted_fronted_direct_speech_first_person_joins_the_speaker():
    """``I resigned , John said .``: a reported clause fronted before its speech verb."""
    doc = _doc(
        [
            _pron("I", "nsubj", 1),
            Tok("resigned", "VERB", "VBD", "ccomp", 4),
            _p(COMMA, 4),
            _name("John", "nsubj", 4),
            Tok("said", "VERB", "VBD", "ROOT", None, dict(SAY)),
            _p(PERIOD, 4),
        ]
    )
    assert _speech(doc) == [(0, 2, "John", None)]

    state = _run(doc, speaker_discourse_pass)

    assert _same(state, 0, 3)


def test_unquoted_transcript_label_first_person_joins_the_speaker():
    """``JOHN : I resigned .``: the rest of a line after a transcript speaker label."""
    doc = _doc(
        [
            _name("JOHN", "npadvmod", 3),
            Tok(":", "PUNCT", ":", "punct", 3),
            _pron("I", "nsubj", 3),
            Tok("resigned", "VERB", "VBD", "ROOT"),
            _p(PERIOD, 3),
        ]
    )
    assert _speech(doc) == [(2, 5, "JOHN", None)]

    state = _run(doc, speaker_discourse_pass)

    assert _same(state, 2, 0)


@pytest.mark.parametrize("form", sorted(SECOND_PERSON_CLAUSES))
def test_quoted_second_person_pronoun_joins_the_addressees_cluster(form: str):
    """``" <clause with form> , " John told Mary .``"""
    inner, root, at = SECOND_PERSON_CLAUSES[form]
    doc = _doc(_quoted(inner, root, "John", verb="told", addressee="Mary"))
    pronoun, john, mary = 1 + at, len(inner) + 3, len(inner) + 5
    assert _speech(doc) == [(1, len(inner) + 2, "John", "Mary")]

    state = _run(doc, speaker_discourse_pass)

    assert _same(state, pronoun, mary)
    assert not _same(state, pronoun, john)


@pytest.mark.parametrize("form", sorted(SECOND_PERSON_CLAUSES))
def test_quoted_second_person_pronoun_stays_with_the_addressee_after_hobbs(form: str):
    inner, root, at = SECOND_PERSON_CLAUSES[form]
    doc = _doc(_quoted(inner, root, "John", verb="told", addressee="Mary"))
    pronoun, john, mary = 1 + at, len(inner) + 3, len(inner) + 5

    state = _run(doc, _both)

    assert _same(state, pronoun, mary)
    assert not _same(state, pronoun, john)


def test_unaddressed_quoted_you_stays_unlinked_after_both_passes():
    """``" You won , " John said .``: no addressee, so ``You`` never falls back to the speaker."""
    inner, root, _ = SECOND_PERSON_CLAUSES["you"]
    doc = _doc(_quoted(inner, root, "John"))
    assert _speech(doc) == [(1, 4, "John", None)]

    state = _run(doc, _both)

    assert _cluster(state, 1).mentions == [_mention(state, 1)]


def test_unaddressed_quoted_you_does_not_join_an_earlier_quoted_you():
    """``" You won , " John told Mary . " You lost , " Bill said .``: the second ``You`` has no addressee.

    Hobbs would otherwise propose the first ``You`` (person 2, already in Mary's cluster) as its antecedent.
    """
    first_inner, first_root, _ = SECOND_PERSON_CLAUSES["you"]
    second_inner = [_pron("You", "nsubj", 1), Tok("lost", "VERB", "VBD")]
    doc = _doc(
        _quoted(first_inner, first_root, "John", verb="told", addressee="Mary"),
        _quoted(second_inner, 1, "Bill"),
    )
    first_you, mary, second_you = 1, 7, 10
    assert _speech(doc) == [(1, 4, "John", "Mary"), (10, 13, "Bill", None)]

    state = _run(doc, _both)

    assert _same(state, first_you, mary)
    assert _cluster(state, second_you).mentions == [_mention(state, second_you)]


def test_first_person_pronouns_of_distinct_speakers_stay_apart_after_both_passes():
    """``" I won , " John said . " I lost , " Bill said .``"""
    first_inner = [_pron("I", "nsubj", 1), Tok("won", "VERB", "VBD")]
    second_inner = [_pron("I", "nsubj", 1), Tok("lost", "VERB", "VBD")]
    doc = _doc(_quoted(first_inner, 1, "John"), _quoted(second_inner, 1, "Bill"))
    first_i, john, second_i, bill = 1, 5, 9, 13
    assert _speech(doc) == [(1, 4, "John", None), (9, 12, "Bill", None)]

    state = _run(doc, _both)

    assert _same(state, first_i, john)
    assert _same(state, second_i, bill)
    assert not _same(state, first_i, second_i)
    assert not _same(state, john, bill)


def test_first_person_pronouns_of_distinct_unnamed_speakers_stay_apart():
    """``" I won , " the man said . " I lost , " the man said .``: no name or gender keeps the speakers apart."""

    def quote(verb: str, noun: str) -> list[Tok]:
        return [
            _p(Q, 7),
            _pron("I", "nsubj", 2),
            Tok(verb, "VERB", "VBD", "ccomp", 7),
            _p(COMMA, 2),
            _p(Q, 7),
            Tok("the", "DET", "DT", "det", 6),
            Tok(noun, "NOUN", "NN", "nsubj", 7),
            Tok("said", "VERB", "VBD", "ROOT", None, dict(SAY)),
            _p(PERIOD, 7),
        ]

    doc = _doc(quote("won", "man"), quote("lost", "man"))
    first_i, first_man, second_i, second_man = 1, (5, 7), 10, (14, 16)
    assert _speech(doc) == [(1, 4, "man", None), (10, 13, "man", None)]

    state = _run(doc, _both)

    assert _same(state, first_i, first_man)
    assert _same(state, second_i, second_man)
    assert not _same(state, first_i, second_i)


def test_speaker_pass_leaves_narration_pronouns_alone():
    """``Bill arrived . He said nothing .``: no speech context, so the speaker pass merges nothing."""
    doc = _doc(
        _intrans("Bill", "arrived"),
        [
            _pron("He", "nsubj", 1),
            Tok("said", "VERB", "VBD", "ROOT", None, dict(SAY)),
            Tok("nothing", "PRON", "NN", "dobj", 1),
            _p(PERIOD, 1),
        ],
    )

    state = _run(doc, speaker_discourse_pass)

    assert all(len(c.mentions) == 1 for c in state.clusters())


# --------------------------------------------------------------------------------------------------------------------
# AC2: Cluster-Aware Hobbs pass
# --------------------------------------------------------------------------------------------------------------------

DR_PATEL_ENTERED = [
    Tok("Dr.", "PROPN", "NNP", "compound", 1, dict(PERSON)),
    _name("Patel", "nsubj", 2),
    Tok("entered", "VERB", "VBD", "ROOT"),
    _p(PERIOD, 2),
]


def test_hobbs_skips_a_nearer_mention_whose_cluster_clashes():
    """``John waited . Dr. Patel entered . He smiled . She left .`` with ``Dr. Patel`` already merged with ``She``.

    ``Dr. Patel`` alone is gender-unknown and nearer, but its cluster is ``Fem``, so ``He`` must skip it for ``John``.
    """
    doc = _doc(
        _intrans("John", "waited"), DR_PATEL_ENTERED, _pron_intrans("He", "smiled"), _pron_intrans("She", "left")
    )
    john, patel, he, she = 0, (3, 5), 7, 10
    state = _state(doc)
    assert state.merge(_mention(state, *patel).index, _mention(state, she).index)
    assert _cluster(state, *patel).genders == frozenset({"Fem"})

    hobbs_pronoun_pass(state, doc)

    assert _same(state, he, john)
    assert not _same(state, he, patel)
    assert _same(state, she, patel)


def test_hobbs_propagates_gender_through_the_pass_itself():
    """``John waited . Dr. Patel entered . She sat . He smiled .``: ``She`` narrows Patel's cluster before ``He``."""
    doc = _doc(_intrans("John", "waited"), DR_PATEL_ENTERED, _pron_intrans("She", "sat"), _pron_intrans("He", "smiled"))
    john, patel, she, he = 0, (3, 5), 7, 10

    state = _run(doc, _both)

    assert _same(state, she, patel)
    assert _same(state, he, john)
    assert not _same(state, he, patel)


def test_condition_a_reflexive_binds_to_the_local_subject():
    """``John said Bill hurt himself .``: ``himself`` binds ``Bill``, never the matrix subject ``John``."""
    doc = _doc(
        [
            _name("John", "nsubj", 1),
            Tok("said", "VERB", "VBD", "ROOT", None, dict(SAY)),
            _name("Bill", "nsubj", 3),
            Tok("hurt", "VERB", "VBD", "ccomp", 1),
            _pron("himself", "dobj", 3),
            _p(PERIOD, 1),
        ]
    )

    state = _run(doc, _both)

    assert _same(state, 4, 2)
    assert not _same(state, 4, 0)


def test_condition_b_pronoun_is_free_in_its_clause():
    """``Bill arrived . John saw him .``: ``him`` cannot take its co-argument ``John``, so it goes to ``Bill``."""
    doc = _doc(
        _intrans("Bill", "arrived"),
        [_name("John", "nsubj", 1), Tok("saw", "VERB", "VBD", "ROOT"), _pron("him", "dobj", 1), _p(PERIOD, 1)],
    )
    bill, john, him = 0, 3, 5

    state = _run(doc, _both)

    assert _same(state, him, bill)
    assert not _same(state, him, john)


def _he_said_john_left(first: str) -> Document:
    """``<first> arrived . He said John left .``"""
    return _doc(
        _intrans(first, "arrived"),
        [
            _pron("He", "nsubj", 1),
            Tok("said", "VERB", "VBD", "ROOT", None, dict(SAY)),
            _name("John", "nsubj", 3),
            Tok("left", "VERB", "VBD", "ccomp", 1),
            _p(PERIOD, 1),
        ],
    )


def test_condition_c_pronoun_does_not_take_an_r_expression_it_c_commands():
    """``Bill arrived . He said John left .``: ``He`` c-commands ``John``, so it resolves to ``Bill``."""
    doc = _he_said_john_left("Bill")
    bill, he, john = 0, 3, 5

    state = _run(doc, _both)

    assert _same(state, he, bill)
    assert not _same(state, he, john)


def test_condition_c_blocks_a_cluster_holding_a_c_commanded_r_expression():
    """``John arrived . He said John left .`` after exact string match: both ``John``s share a cluster.

    ``He`` c-commands the second ``John``, so joining that cluster would make ``He`` corefer with it.
    """
    doc = _he_said_john_left("John")
    first_john, he, second_john = 0, 3, 5
    state = _state(doc)
    exact_string_match(state)
    assert _same(state, first_john, second_john)

    _both(state, doc)

    assert not _same(state, he, first_john)


def test_relative_pronoun_binds_to_its_head_noun_phrase():
    """``Mary met the man who won .``: ``who`` binds ``the man``, not the nearer-in-text subject ``Mary``."""
    doc = _doc(
        [
            _name("Mary", "nsubj", 1),
            Tok("met", "VERB", "VBD", "ROOT"),
            Tok("the", "DET", "DT", "det", 3),
            Tok("man", "NOUN", "NN", "dobj", 1),
            _pron("who", "nsubj", 5, "WP"),
            Tok("won", "VERB", "VBD", "relcl", 3),
            _p(PERIOD, 1),
        ]
    )
    state = _run(doc, _both)

    who = _mention(state, 4)
    man_mentions = [m for m in _cluster(state, 4).mentions if m.head is not None and m.head.content == "man"]
    assert man_mentions, (
        f"'who' did not join a mention headed by 'man': {[m.text for m in _cluster(state, 4).mentions]}"
    )
    assert who in _cluster(state, 4).mentions
    assert not _same(state, 4, 0)


def test_subject_salience_prefers_the_previous_subject():
    """``John saw Bill . He waved .``: both are compatible; the subject wins."""
    doc = _doc(
        [_name("John", "nsubj", 1), Tok("saw", "VERB", "VBD", "ROOT"), _name("Bill", "dobj", 1), _p(PERIOD, 1)],
        _pron_intrans("He", "waved"),
    )
    john, bill, he = 0, 2, 4

    state = _run(doc, _both)

    assert _same(state, he, john)
    assert not _same(state, he, bill)


def test_recency_prefers_the_most_recent_sentence():
    """``John walked . Bill sat . He smiled .``: the nearer sentence's subject wins."""
    doc = _doc(_intrans("John", "walked"), _intrans("Bill", "sat"), _pron_intrans("He", "smiled"))
    john, bill, he = 0, 3, 6

    state = _run(doc, _both)

    assert _same(state, he, bill)
    assert not _same(state, he, john)


THE_NURSE_ARRIVED = [
    Tok("The", "DET", "DT", "det", 1),
    Tok("nurse", "NOUN", "NN", "nsubj", 2),
    Tok("arrived", "VERB", "VBD", "ROOT"),
    _p(PERIOD, 2),
]


def test_lexicon_gender_attracts_a_matching_pronoun():
    """``The nurse arrived . She smiled .``: ``nurse`` is ``Fem`` only through the in-memory lexicon."""
    doc = _doc(THE_NURSE_ARRIVED, _pron_intrans("She", "smiled"))
    state = _state(doc)
    assert _mention(state, 0, 2).genders == frozenset({"Fem"})

    _both(state, doc)

    assert _same(state, 4, (0, 2))


def test_lexicon_gender_rejects_a_mismatched_pronoun():
    """``The nurse arrived . He smiled .``: the lexicon's ``Fem`` blocks ``He``."""
    doc = _doc(THE_NURSE_ARRIVED, _pron_intrans("He", "smiled"))

    state = _run(doc, _both)

    assert not _same(state, 4, (0, 2))
    assert _cluster(state, 4).mentions == [_mention(state, 4)]


def test_hobbs_rejects_an_inanimate_antecedent_for_a_personal_pronoun():
    """``The car stopped . He smiled .``"""
    doc = _doc(
        [
            Tok("The", "DET", "DT", "det", 1),
            Tok("car", "NOUN", "NN", "nsubj", 2),
            Tok("stopped", "VERB", "VBD", "ROOT"),
            _p(PERIOD, 2),
        ],
        _pron_intrans("He", "smiled"),
    )

    state = _run(doc, _both)

    assert not _same(state, 4, (0, 2))


# --------------------------------------------------------------------------------------------------------------------
# AC3: a pronoun speaker carries the quote's "I" to its own antecedent
# --------------------------------------------------------------------------------------------------------------------


def _boris_sorry_doc() -> Document:
    """``Boris Johnson arrived late . " I am sorry , " he said .``"""
    return _doc(
        [
            Tok("Boris", "PROPN", "NNP", "compound", 1, dict(PERSON)),
            _name("Johnson", "nsubj", 2),
            Tok("arrived", "VERB", "VBD", "ROOT"),
            Tok("late", "ADV", "RB", "advmod", 2),
            _p(PERIOD, 2),
        ],
        [
            _p(Q, 7),
            _pron("I", "nsubj", 2),
            Tok("am", "AUX", "VBP", "ccomp", 7, dict(BE)),
            Tok("sorry", "ADJ", "JJ", "acomp", 2),
            _p(COMMA, 2),
            _p(Q, 7),
            _pron("he", "nsubj", 7),
            Tok("said", "VERB", "VBD", "ROOT", None, dict(SAY)),
            _p(PERIOD, 7),
        ],
    )


def test_pronoun_speaker_and_quoted_i_join_boris_johnson():
    doc = _boris_sorry_doc()
    boris, i, he = (0, 2), 6, 11
    assert _speech(doc) == [(6, 10, "he", None)]

    state = _run(doc, _both)

    assert _same(state, he, boris)
    assert _same(state, i, boris)
    assert _cluster(state, *boris).canonical.text == "Boris Johnson"


# --------------------------------------------------------------------------------------------------------------------
# AC4: a gendered pronoun narrows a gender-unknown cluster
# --------------------------------------------------------------------------------------------------------------------


def _patel_doc() -> Document:
    """``Dr. Patel entered the room . She reviewed the chart . He left .``"""
    return _doc(
        [
            Tok("Dr.", "PROPN", "NNP", "compound", 1, dict(PERSON)),
            _name("Patel", "nsubj", 2),
            Tok("entered", "VERB", "VBD", "ROOT"),
            Tok("the", "DET", "DT", "det", 4),
            Tok("room", "NOUN", "NN", "dobj", 2),
            _p(PERIOD, 2),
        ],
        [
            _pron("She", "nsubj", 1),
            Tok("reviewed", "VERB", "VBD", "ROOT"),
            Tok("the", "DET", "DT", "det", 3),
            Tok("chart", "NOUN", "NN", "dobj", 1),
            _p(PERIOD, 1),
        ],
        _pron_intrans("He", "left"),
    )


def test_she_joins_dr_patel_and_narrows_the_cluster_gender():
    doc = _patel_doc()
    patel, she = (0, 2), 6
    state = _state(doc)
    assert "Fem" in _cluster(state, *patel).genders or not _cluster(state, *patel).genders
    assert _cluster(state, *patel).genders != frozenset({"Fem"})

    _both(state, doc)

    assert _same(state, she, patel)
    assert _cluster(state, *patel).genders == frozenset({"Fem"})


def test_narrowed_cluster_blocks_a_later_mismatched_pronoun():
    doc = _patel_doc()
    patel, he = (0, 2), 11

    state = _run(doc, _both)

    assert not _same(state, he, patel)
    assert _cluster(state, *patel).genders == frozenset({"Fem"})


# --------------------------------------------------------------------------------------------------------------------
# AC5: a pronoun whose syntactic antecedent is an alias joins the aliased entity's cluster
# --------------------------------------------------------------------------------------------------------------------


def _prime_minister_doc() -> Document:
    """``Boris Johnson , the prime minister , spoke . The prime minister said he was ready .``"""
    return _doc(
        [
            Tok("Boris", "PROPN", "NNP", "compound", 1, dict(PERSON)),
            _name("Johnson", "nsubj", 7),
            _p(COMMA, 1),
            Tok("the", "DET", "DT", "det", 5),
            Tok("prime", "ADJ", "JJ", "amod", 5),
            Tok("minister", "NOUN", "NN", "appos", 1),
            _p(COMMA, 1),
            Tok("spoke", "VERB", "VBD", "ROOT"),
            _p(PERIOD, 7),
        ],
        [
            Tok("The", "DET", "DT", "det", 2),
            Tok("prime", "ADJ", "JJ", "amod", 2),
            Tok("minister", "NOUN", "NN", "nsubj", 3),
            Tok("said", "VERB", "VBD", "ROOT", None, dict(SAY)),
            _pron("he", "nsubj", 5),
            Tok("was", "AUX", "VBD", "ccomp", 3, dict(BE)),
            Tok("ready", "ADJ", "JJ", "acomp", 5),
            _p(PERIOD, 3),
        ],
    )


def test_pronoun_with_an_alias_antecedent_joins_boris_johnsons_cluster():
    doc = _prime_minister_doc()
    boris, first_pm, second_pm, he = (0, 2), (3, 6), (9, 12), 13
    state = _state(doc)
    appositive_match(state)
    exact_string_match(state)
    assert _same(state, boris, first_pm)
    assert _same(state, first_pm, second_pm)

    _both(state, doc)

    assert _same(state, he, second_pm)
    assert _same(state, he, boris)
    assert _cluster(state, he).canonical.text == "Boris Johnson"


# --------------------------------------------------------------------------------------------------------------------
# Review triage (AC1): an addressee that is the speaker leaves quoted ``you`` unlinked
# --------------------------------------------------------------------------------------------------------------------


def _told_pronoun_doc(first: list[Tok], addressee: str) -> Document:
    """``<first> " You are wrong , " Boris Johnson told <addressee> .``"""
    return _doc(
        first,
        [
            _p(Q, 8),
            _pron("You", "nsubj", 2),
            Tok("are", "AUX", "VBP", "ccomp", 8, dict(BE)),
            Tok("wrong", "ADJ", "JJ", "acomp", 2),
            _p(COMMA, 2),
            _p(Q, 8),
            Tok("Boris", "PROPN", "NNP", "compound", 7, dict(PERSON)),
            _name("Johnson", "nsubj", 8),
            Tok("told", "VERB", "VBD", "ROOT", None, dict(TELL)),
            _pron(addressee, "dobj", 8),
            _p(PERIOD, 8),
        ],
    )


BORIS_JOHNSON_ARRIVED = [
    Tok("Boris", "PROPN", "NNP", "compound", 1, dict(PERSON)),
    _name("Johnson", "nsubj", 2),
    Tok("arrived", "VERB", "VBD", "ROOT"),
    _p(PERIOD, 2),
]


def test_quoted_you_addressed_to_the_speaker_stays_unlinked():
    """``Boris Johnson arrived . " You are wrong , " Boris Johnson told him .``

    ``him`` resolves to the speaker, so the quote has no real addressee and ``You`` must not end up in the speaker's
    cluster through ``him`` (legacy ``test_ac3_addressee_resolving_to_speaker_leaves_you_unresolved``).
    """
    doc = _told_pronoun_doc(BORIS_JOHNSON_ARRIVED, "him")
    first_boris, you, speaker, him = (0, 2), 5, (10, 12), 13
    assert _speech(doc) == [(5, 9, "Johnson", "him")]

    state = _run(doc, _both)

    assert not _same(state, you, first_boris)
    assert not _same(state, you, speaker)
    assert not _same(state, you, him)
    assert _cluster(state, you).mentions == [_mention(state, you)]


def test_quoted_you_addressed_to_a_pronoun_for_another_person_joins_that_person():
    """``Mary arrived . " You are wrong , " Boris Johnson told her .``: ``her`` is Mary, not the speaker."""
    doc = _told_pronoun_doc(_intrans("Mary", "arrived"), "her")
    mary, you, speaker, her = 0, 4, (9, 11), 12
    assert _speech(doc) == [(4, 8, "Johnson", "her")]

    state = _run(doc, _both)

    assert _same(state, her, mary)
    assert _same(state, you, mary)
    assert not _same(state, you, speaker)


# --------------------------------------------------------------------------------------------------------------------
# Review triage (AC1): a speech-context speaker that heads no extracted mention still anchors first person
# --------------------------------------------------------------------------------------------------------------------


def _unlabelled_transcript_doc() -> Document:
    """``JOHNSON : Keir Starmer told me , " You are wrong . "`` with ``JOHNSON`` a bare ``PROPN`` (no entity).

    ``JOHNSON`` hangs off ``Starmer`` as a ``compound``, so the constituent tree builds no NP for it.
    """
    return _doc(
        [
            Tok("JOHNSON", "PROPN", "NNP", "compound", 3),
            Tok(":", "PUNCT", ":", "punct", 4),
            Tok("Keir", "PROPN", "NNP", "compound", 3, dict(PERSON)),
            _name("Starmer", "nsubj", 4),
            Tok("told", "VERB", "VBD", "ROOT", None, dict(TELL)),
            _pron("me", "dobj", 4),
            _p(COMMA, 4),
            _p(Q, 4),
            _pron("You", "nsubj", 9),
            Tok("are", "AUX", "VBP", "ccomp", 4, dict(BE)),
            Tok("wrong", "ADJ", "JJ", "acomp", 9),
            _p(PERIOD, 4),
            _p(Q, 4),
        ]
    )


def test_transcript_speaker_without_a_mention_anchors_me_and_the_nested_quotes_you():
    """Legacy ``test_ac1_quote_nested_in_unquoted_speech_resolves_you_to_addressee_antecedent``: ``me`` and ``You``
    both resolve to ``JOHNSON``; ``You`` never joins the inner quote's speaker ``Keir Starmer``."""
    doc = _unlabelled_transcript_doc()
    keir, me, you = (2, 4), 5, 8
    assert _speech(doc) == [(2, 13, "JOHNSON", None), (8, 12, "Starmer", "me")]

    state = _run(doc, _both)

    me_cluster = [m.text for m in _cluster(state, me).mentions]
    assert "JOHNSON" in me_cluster, f"'me' did not join a JOHNSON mention: {me_cluster}"
    assert _same(state, you, me)
    assert not _same(state, you, keir)
    assert not _same(state, me, keir)


# --------------------------------------------------------------------------------------------------------------------
# Review triage (AC1): a quote nested in other speech keeps its own speaker
# --------------------------------------------------------------------------------------------------------------------


def _transcript_with_nested_quote(quote_first: bool) -> tuple[Document, dict[str, int]]:
    """One transcript line whose speech holds a quote attributed to ``Bill``.

    ``quote_first``: ``JOHNSON : Bill said , " I won . " I doubt it .``
    otherwise:       ``JOHNSON : I agree . " I won , " Bill said .``
    """
    label = [_name("JOHNSON", "npadvmod", 1), Tok(":", "PUNCT", ":", "punct", 1)]
    if quote_first:
        speech = [
            _name("Bill", "nsubj", 1),
            Tok("said", "VERB", "VBD", "ROOT", None, dict(SAY)),
            _p(COMMA, 1),
            _p(Q, 1),
            _pron("I", "nsubj", 5),
            Tok("won", "VERB", "VBD", "ccomp", 1),
            _p(PERIOD, 1),
            _p(Q, 1),
        ]
        outer = [
            _pron("I", "nsubj", 1),
            Tok("doubt", "VERB", "VBP", "ROOT"),
            Tok("it", "PRON", "PRP", "dobj", 1),
            _p(PERIOD, 1),
        ]
        label[1] = Tok(":", "PUNCT", ":", "punct", None)
        doc = _doc(label, speech, outer)
        return doc, {"johnson": 0, "bill": 2, "inner_i": 6, "outer_i": 10}
    first = [_pron("I", "nsubj", 1), Tok("agree", "VERB", "VBP", "ROOT"), _p(PERIOD, 1)]
    inner = [_pron("I", "nsubj", 1), Tok("won", "VERB", "VBD")]
    doc = _doc(label + first, _quoted(inner, 1, "Bill"))
    return doc, {"johnson": 0, "outer_i": 2, "inner_i": 6, "bill": 10}


@pytest.mark.parametrize("quote_first", [False, True], ids=["outer-i-first", "quote-first"])
def test_nested_quote_keeps_its_own_speaker_and_outer_i_goes_to_the_outer_speaker(quote_first: bool):
    doc, at = _transcript_with_nested_quote(quote_first)
    speech = _speech(doc)
    assert (2, len(doc.text.tokens), "JOHNSON", None) in speech
    inner_quote = [s for s in speech if s[2] == "Bill"]
    assert len(inner_quote) == 1 and inner_quote[0][0] <= at["inner_i"] < inner_quote[0][1]

    for passes in ((speaker_discourse_pass,), (_both,)):
        state = _run(doc, *passes)

        assert _same(state, at["inner_i"], at["bill"])
        assert _same(state, at["outer_i"], at["johnson"])
        assert not _same(state, at["inner_i"], at["johnson"])
        assert not _same(state, at["outer_i"], at["bill"])


# --------------------------------------------------------------------------------------------------------------------
# Review triage (AC2): Condition C with possessives and reflexives
# --------------------------------------------------------------------------------------------------------------------


def test_condition_c_does_not_block_a_possessor_pronoun_that_does_not_c_command():
    """``John arrived . His mother loves John .`` after exact string match: both ``John``s share a cluster.

    ``His`` sits inside the subject ``His mother``, so it does not c-command the object ``John`` and may join the
    cluster (it is the only compatible antecedent).
    """
    doc = _doc(
        _intrans("John", "arrived"),
        [
            _pron("His", "poss", 1, "PRP$"),
            Tok("mother", "NOUN", "NN", "nsubj", 2),
            Tok("loves", "VERB", "VBZ", "ROOT"),
            _name("John", "dobj", 2),
            _p(PERIOD, 2),
        ],
    )
    first_john, his, second_john = 0, 3, 6
    state = _state(doc)
    exact_string_match(state)
    assert _same(state, first_john, second_john)

    _both(state, doc)

    assert _same(state, his, first_john)
    assert _same(state, his, second_john)


def test_condition_c_blocks_a_subject_pronoun_from_a_possessor_inside_its_object():
    """``John arrived . He likes John 's car .`` after exact string match.

    ``He`` c-commands the possessor ``John`` inside the object ``John 's car``, so it cannot join the Johns' cluster.
    """
    doc = _doc(
        _intrans("John", "arrived"),
        [
            _pron("He", "nsubj", 1),
            Tok("likes", "VERB", "VBZ", "ROOT"),
            _name("John", "poss", 4),
            Tok("'s", "PART", "POS", "case", 2),
            Tok("car", "NOUN", "NN", "dobj", 1),
            _p(PERIOD, 1),
        ],
    )
    first_john, he, second_john = 0, 3, 5
    state = _state(doc)
    exact_string_match(state)
    assert _same(state, first_john, second_john)

    _both(state, doc)

    assert not _same(state, he, first_john)
    assert not _same(state, he, second_john)


def test_condition_c_leaves_a_reflexive_bound_by_its_subject():
    """``John arrived . John hurt himself .`` after exact string match: ``himself`` binds the local ``John``."""
    doc = _doc(
        _intrans("John", "arrived"),
        [
            _name("John", "nsubj", 1),
            Tok("hurt", "VERB", "VBD", "ROOT"),
            _pron("himself", "dobj", 1),
            _p(PERIOD, 1),
        ],
    )
    first_john, second_john, himself = 0, 3, 5
    state = _state(doc)
    exact_string_match(state)
    assert _same(state, first_john, second_john)

    _both(state, doc)

    assert _same(state, himself, second_john)
    assert _same(state, himself, first_john)


def test_reflexive_binds_its_subject_in_a_single_sentence():
    """``John hurt himself .``"""
    doc = _doc(
        [_name("John", "nsubj", 1), Tok("hurt", "VERB", "VBD", "ROOT"), _pron("himself", "dobj", 1), _p(PERIOD, 1)]
    )

    state = _run(doc, _both)

    assert _same(state, 2, 0)


def test_condition_c_does_not_block_a_pronoun_inside_a_fronted_prepositional_phrase():
    """``John arrived . Near him , John saw a snake .`` after exact string match.

    ``him`` is the object of the preposition ``Near``; its first branching node is the PP, which does not contain the
    subject ``John``, so Condition C does not block the Johns' cluster (the classic ``Near him, John saw a snake``).
    """
    doc = _doc(
        _intrans("John", "arrived"),
        [
            Tok("Near", "ADP", "IN", "prep", 4),
            _pron("him", "pobj", 0),
            _p(COMMA, 4),
            _name("John", "nsubj", 4),
            Tok("saw", "VERB", "VBD", "ROOT"),
            Tok("a", "DET", "DT", "det", 6),
            Tok("snake", "NOUN", "NN", "dobj", 4),
            _p(PERIOD, 4),
        ],
    )
    first_john, him, second_john = 0, 4, 6
    state = _state(doc)
    exact_string_match(state)
    assert _same(state, first_john, second_john)

    _both(state, doc)

    assert _same(state, him, first_john)
