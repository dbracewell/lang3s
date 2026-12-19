"""Story 133: keep existential "there", relative pronouns, demonstratives and "what" out of coref entity annotations.

Behaviour under test (approved design):

- ``extract_sieve_mentions`` (``sieve_mentions.py``) drops a one-token mention whose token is tagged ``EX`` or has the
  dependency ``expl`` (existential "there"), the way it already drops pleonastic "it" (AC1).
- One-token mentions that are relative pronouns ("which", "that", "who", "whom", "whose"), one-word demonstratives
  ("this", "that", "these", "those") or "what" stay in clustering, but ``hybrid._finalize`` creates no entity over
  them and does not stamp their tokens (AC2). An existing (NER) entity on them is never removed or retyped, but it
  does get the cluster name's ``COREF`` / ``COREF_TEXT`` stamp (AC5, human decision). The naming step
  never picks them, and a cluster with no member that can be named writes nothing (AC3). A demonstrative inside a
  longer noun phrase ("that plan") is unaffected.
- Personal pronouns keep their entity annotations and coref stamps (AC4).

Documents are hand-built (no spaCy model, no ``coref.pt``) like ``test_coref_cluster_naming.py``; clusters are either
resolved by ``HybridCorefPipeline(stages={"sieve", "hobbs"})`` or unioned directly on a ``CorefState`` and written by
``_finalize``. The benchmark guard (AC6) parses the story 116 fixture with the installed ``en_core_web_sm`` (no
download, no GPU) like ``test_coref_benchmark.py`` and keeps the bundled gender lexicon.
"""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from lang3s.core import config
from lang3s.nlp.pipeline.coref import mention_gender as _mention_gender
from lang3s.nlp.pipeline.coref.cluster_naming import cluster_name  # pyright: ignore[reportPrivateUsage]
from lang3s.nlp.pipeline.coref.eval.benchmark import (
    PROFILES,
    BenchmarkDocument,
    ProfileRun,
    load_benchmark,
    run_profiles,
)
from lang3s.nlp.pipeline.coref.gender_lexicon import GenderLexicon
from lang3s.nlp.pipeline.coref.hybrid import HybridCorefPipeline, _entity_type, _finalize  # pyright: ignore[reportPrivateUsage]
from lang3s.nlp.pipeline.coref.sieve_mentions import SieveMention, extract_sieve_mentions
from lang3s.nlp.pipeline.coref.sieve_state import CorefState, MentionCluster
from lang3s.nlp.schema import AnnotationTypes, Document, Metadata, TextAnnotation, source_component

Span = tuple[int, int]
DIM = config.semantic_embedding_dimension
FIXTURE = Path(__file__).parent / "fixtures" / "coref_benchmark.json"

# Words that never name anything on their own: relative pronouns, demonstratives, "what" and existential "there"
NON_REFERRING_WORDS = frozenset({"there", "which", "that", "who", "whom", "whose", "this", "these", "those", "what"})

# --------------------------------------------------------------------------------------------------------------------
# Hand-built documents (copied from test_coref_cluster_naming.py)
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


def _one_hot(i: int) -> np.ndarray:
    vec = np.zeros(DIM, dtype=np.float32)
    vec[i] = 1.0
    return vec


def _span_embedding(start: int, end: int) -> np.ndarray:
    return np.mean([_one_hot(i) for i in range(start, end)], axis=0).astype(np.float32)


def _build(
    sentences: list[list[Tok]],
    entities: Sequence[tuple[int, int, str]] = (),
    noun_chunks: Sequence[Span] = (),
) -> Document:
    """Build a Document; ``entities`` are ``(start, end, value)`` and ``noun_chunks`` ``(start, end)`` token offsets."""
    flat = [t for sent in sentences for t in sent]
    assert len(flat) < DIM
    text = " ".join(t.text for t in flat)
    doc = Document.create_text_document(
        document_id="doc-non-referring",
        document_title="Non-referring mentions",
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
            embedding=_span_embedding(offset, offset + len(sent)),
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
                embedding=_one_hot(idx),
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
            embedding=_span_embedding(start, end),
        )
    for start, end in noun_chunks:
        doc.text.add_annotation(
            start=start,
            end=end,
            type_=AnnotationTypes.NOUN_CHUNK,
            value="NP",
            content=" ".join(t.text for t in flat[start:end]),
            source="core",
            sentence_index=sentence_of[start],
            embedding=_span_embedding(start, end),
        )
    return doc


NOMINAL_DEPS = frozenset({"nsubj", "dobj", "pobj"})


def _chunks(sentences: list[list[Tok]]) -> list[Span]:
    """A noun chunk for every non-pronoun nominal argument, spanning the modifiers directly before it."""
    chunks: list[Span] = []
    offset = 0
    for sent in sentences:
        for local, tok in enumerate(sent):
            if tok.dep not in NOMINAL_DEPS or tok.pos == "PRON":
                continue
            start = local
            while start > 0 and sent[start - 1].head == local:
                start -= 1
            chunks.append((offset + start, offset + local + 1))
        offset += len(sent)
    return chunks


# Tokens only hold a weak reference to their Document, so keep every built document alive for the whole test.
_LIVE_DOCUMENTS: list[Document] = []


def _doc(*sentences: list[Tok], entities: Sequence[tuple[int, int, str]] = ()) -> Document:
    """A document with the given entities and noun chunks for every nominal argument."""
    sents = list(sentences)
    doc = _build(sents, entities=entities, noun_chunks=_chunks(sents))
    _LIVE_DOCUMENTS.append(doc)
    return doc


@pytest.fixture(autouse=True)
def lexicon(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> Iterator[GenderLexicon | None]:
    """A tiny in-memory lexicon so the bundled data is never read (the benchmark test keeps the real lexicon)."""
    if "sieve_hobbs_run" in request.fixturenames:
        yield None
        return
    lex = GenderLexicon(
        data={"given_names": {"tony": [10, 0, 0, 0]}, "heads": {}, "phrases": {}},
        person_nouns=(),
        group_nouns=(),
    )
    monkeypatch.setattr(_mention_gender, "get_gender_lexicon", lambda: lex)
    yield lex
    _LIVE_DOCUMENTS.clear()


# --------------------------------------------------------------------------------------------------------------------
# Sentences
# --------------------------------------------------------------------------------------------------------------------


def _existential(noun: str, *, verb: str = "is", det: str = "a", tag: str = "NN") -> list[Tok]:
    """``There <verb> <det> <noun> .``: There (0, 1) is the expletive subject (tag ``EX``, dependency ``expl``)."""
    return [
        Tok("There", "PRON", "EX", "expl", 1),
        Tok(verb, "AUX", "VBZ" if verb == "is" else "VBP", "ROOT"),
        Tok(det, "DET", "DT", "det", 3),
        Tok(noun, "NOUN", tag, "attr", 1),
        Tok(".", "PUNCT", ".", "punct", 1),
    ]


THERE_ARE_NO_PLANS = _existential("plans", verb="are", det="no", tag="NNS")
THERE_IS_A_RISK = _existential("risk")


def _subject(det: str, noun: str, verb: str, *, tag: str = "NN") -> list[Tok]:
    """``<Det> <noun> <verb> .``: the subject noun phrase is (0, 2)."""
    return [
        Tok(det, "DET", "DT", "det", 1),
        Tok(noun, "NOUN", tag, "nsubj", 2),
        Tok(verb, "VERB", "VBD", "ROOT"),
        Tok(".", "PUNCT", ".", "punct", 2),
    ]


def _pronoun_subject(
    word: str, tag: str, verb: str = "angered", obj: str = "ministers", *, number: str | None = None
) -> list[Tok]:
    """``<Word> <verb> <obj> .``: the one-word subject is (0, 1); ``number`` sets its morphological number."""
    meta: dict[str, Any] = {Metadata.NUMBER: number} if number else {}
    return [
        Tok(word, "PRON", tag, "nsubj", 1, meta),
        Tok(verb, "VERB", "VBD", "ROOT"),
        Tok(obj, "NOUN", "NNS", "dobj", 1),
        Tok(".", "PUNCT", ".", "punct", 1),
    ]


def _relative_clause(noun: str, word: str, tag: str, verb: str = "failed") -> list[Tok]:
    """``The <noun> , <word> ministers backed , <verb> .``: The <noun> (0, 2) and the relative pronoun (3, 4)."""
    return [
        Tok("The", "DET", "DT", "det", 1),
        Tok(noun, "NOUN", "NN", "nsubj", 7),
        Tok(",", "PUNCT", ",", "punct", 1),
        Tok(word, "PRON", tag, "dobj", 5),
        Tok("ministers", "NOUN", "NNS", "nsubj", 5),
        Tok("backed", "VERB", "VBD", "relcl", 1),
        Tok(",", "PUNCT", ",", "punct", 1),
        Tok(verb, "VERB", "VBD", "ROOT"),
        Tok(".", "PUNCT", ".", "punct", 7),
    ]


def _whose_clause() -> list[Tok]:
    """``The man , whose plan failed , left .``: The man (0, 2) and the possessive relative "whose" (3, 4)."""
    return [
        Tok("The", "DET", "DT", "det", 1),
        Tok("man", "NOUN", "NN", "nsubj", 7),
        Tok(",", "PUNCT", ",", "punct", 1),
        Tok("whose", "PRON", "WP$", "poss", 4),
        Tok("plan", "NOUN", "NN", "nsubj", 5),
        Tok("failed", "VERB", "VBD", "relcl", 1),
        Tok(",", "PUNCT", ",", "punct", 1),
        Tok("left", "VERB", "VBD", "ROOT"),
        Tok(".", "PUNCT", ".", "punct", 7),
    ]


def _plan_which_doc() -> Document:
    """``The plan , which ministers backed , failed .``: The plan (0, 2), which (3, 4)."""
    return _doc(_relative_clause("plan", "which", "WDT"))


# --------------------------------------------------------------------------------------------------------------------
# State and assertion helpers
# --------------------------------------------------------------------------------------------------------------------


def _spans(mentions: Sequence[SieveMention]) -> list[tuple[int, int, str]]:
    return [(m.start, m.end, m.text) for m in mentions]


def _mention(state: CorefState, span: Span) -> SieveMention:
    matches = [m for m in state.mentions if (m.start, m.end) == span]
    assert len(matches) == 1, f"expected one mention at {span}, got {_spans(state.mentions)}"
    return matches[0]


def _resolve(doc: Document, spans: Sequence[Span]) -> CorefState:
    """Union the mentions at ``spans`` into one cluster and write it with ``_finalize``."""
    state = CorefState(extract_sieve_mentions(doc), language_code="en")
    first = _mention(state, spans[0]).index
    for span in spans[1:]:
        assert state.merge(first, _mention(state, span).index), f"test setup: {span} cannot join {spans[0]}"
    _finalize(state, doc.text)
    return state


def _run_pipeline(doc: Document) -> None:
    HybridCorefPipeline(stages={"sieve", "hobbs"}).run(doc)


def _describe(entity: TextAnnotation) -> str:
    return f"{entity.content!r} ({entity.value}) at ({entity.start}, {entity.end})"


def _entities_at(doc: Document, span: Span) -> list[TextAnnotation]:
    return [e for e in doc.text.entities if (e.start, e.end) == span]


def _the_entity_at(doc: Document, span: Span) -> TextAnnotation:
    found = _entities_at(doc, span)
    assert len(found) == 1, f"expected one entity at {span}, got {[_describe(e) for e in found]}"
    return found[0]


def _entities_covering(doc: Document, index: int) -> list[TextAnnotation]:
    return [e for e in doc.text.entities if e.start <= index < e.end]


def _entity_by_id(doc: Document, entity_id: str) -> TextAnnotation:
    found = [e for e in doc.text.entities if e.id == entity_id]
    assert len(found) == 1, f"expected one entity with id {entity_id}"
    return found[0]


def _assert_untouched_token(doc: Document, index: int) -> None:
    """No entity annotation covers token ``index`` and the token carries no coref stamp."""
    token = doc.text.tokens[index]
    covering = _entities_covering(doc, index)
    assert not covering, f"{token.content!r} is covered by {[_describe(e) for e in covering]}"
    assert token.get(Metadata.COREF) is None, f"{token.content!r} carries COREF {token.get(Metadata.COREF)!r}"
    assert token.get(Metadata.COREF_TEXT) is None, f"{token.content!r} carries COREF_TEXT"


def _assert_points_to(doc: Document, span: Span, name: TextAnnotation, *, token_stamps: bool) -> None:
    """The entity at ``span`` (and, with ``token_stamps``, its tokens) carries ``name``'s coref stamps."""
    entity = _the_entity_at(doc, span)
    assert entity.get(Metadata.COREF) == name.id, f"{_describe(entity)} does not point to {_describe(name)}"
    assert entity.get(Metadata.COREF_TEXT) == name.normalized
    if token_stamps:
        for token in doc.text.tokens[span[0] : span[1]]:
            assert token.get(Metadata.COREF) == name.id, f"token {token.content!r} does not point to {_describe(name)}"
            assert token.get(Metadata.COREF_TEXT) == name.normalized


# ====================================================================================================================
# AC1: existential "there" is not a coref mention
# ====================================================================================================================


@pytest.mark.parametrize(
    "sentence",
    [THERE_ARE_NO_PLANS, THERE_IS_A_RISK],
    ids=["there-are-no-plans", "there-is-a-risk"],
)
def test_ac1_existential_there_is_not_an_extracted_mention(sentence: list[Tok]):
    doc = _doc(sentence)

    mentions = extract_sieve_mentions(doc)

    assert all((m.start, m.end) != (0, 1) for m in mentions), f"'There' is a mention: {_spans(mentions)}"


@pytest.mark.parametrize(
    ("tag", "dep"),
    [("EX", "nsubj"), ("", "expl")],
    ids=["tag-EX", "dep-expl"],
)
def test_ac1_either_the_ex_tag_or_the_expl_dependency_marks_existential_there(tag: str, dep: str):
    """``There is a risk .`` with only one of the two signals still drops "There"."""
    sentence = THERE_IS_A_RISK.copy()
    sentence[0] = Tok("There", "PRON", tag, dep, 1)
    doc = _doc(sentence)

    mentions = extract_sieve_mentions(doc)

    assert all((m.start, m.end) != (0, 1) for m in mentions), f"'There' is a mention: {_spans(mentions)}"


def test_ac1_the_noun_after_existential_there_is_still_a_mention():
    """``There is a risk .``: "a risk" (2, 4) stays a mention."""
    doc = _doc(THERE_IS_A_RISK)

    mentions = extract_sieve_mentions(doc)

    assert (2, 4) in {(m.start, m.end) for m in mentions}, _spans(mentions)


@pytest.mark.parametrize(
    "sentences",
    [
        [THERE_IS_A_RISK, _pronoun_subject("It", "PRP", "grew", "concerns")],
        [THERE_ARE_NO_PLANS, _pronoun_subject("They", "PRP", "worried", "ministers")],
        [_subject("The", "plan", "failed"), THERE_IS_A_RISK, _pronoun_subject("It", "PRP", "grew", "concerns")],
    ],
    ids=["there-is-a-risk-it", "there-are-no-plans-they", "plan-there-is-a-risk-it"],
)
def test_ac1_pipeline_gives_existential_there_no_entity_and_no_coref(sentences: list[list[Tok]]):
    doc = _doc(*sentences)
    there = next(t.start for t in doc.text.tokens if t.content == "There")

    _run_pipeline(doc)

    _assert_untouched_token(doc, there)


def test_ac1_locative_there_is_not_a_mention_today_and_stays_so():
    """``She went there .``: locative "there" (ADV, ``advmod``) is not a mention and gets no entity (pinned)."""
    doc = _doc(
        [
            Tok("She", "PRON", "PRP", "nsubj", 1),
            Tok("went", "VERB", "VBD", "ROOT"),
            Tok("there", "ADV", "RB", "advmod", 1),
            Tok(".", "PUNCT", ".", "punct", 1),
        ]
    )

    assert all((m.start, m.end) != (2, 3) for m in extract_sieve_mentions(doc))
    _run_pipeline(doc)
    _assert_untouched_token(doc, 2)


# ====================================================================================================================
# AC2: the coref step creates no entity over a relative pronoun, a demonstrative pronoun or "what"
# ====================================================================================================================


def test_ac2_the_plan_which_ministers_backed_gives_which_no_entity():
    """``The plan , which ministers backed , failed .`` with "which" merged into "The plan"."""
    doc = _plan_which_doc()

    _resolve(doc, [(0, 2), (3, 4)])

    _assert_untouched_token(doc, 3)


def test_ac2_pipeline_gives_which_no_entity():
    """``The plan , which ministers backed , failed .`` resolved by the pipeline: no entity covers "which"."""
    doc = _plan_which_doc()

    _run_pipeline(doc)

    _assert_untouched_token(doc, 3)


def test_ac2_which_stays_a_clustering_mention():
    """Clustering is unchanged: "which" is still extracted and can join "The plan"."""
    doc = _plan_which_doc()
    state = CorefState(extract_sieve_mentions(doc), language_code="en")

    assert state.merge(_mention(state, (0, 2)).index, _mention(state, (3, 4)).index)


# (description, sentences, antecedent span, non-referring span)
RELATIVE_CASES: list[tuple[str, list[list[Tok]], Span, Span]] = [
    ("which", [_relative_clause("plan", "which", "WDT")], (0, 2), (3, 4)),
    ("that", [_relative_clause("plan", "that", "WDT")], (0, 2), (3, 4)),
    ("who", [_relative_clause("man", "who", "WP", "left")], (0, 2), (3, 4)),
    ("whom", [_relative_clause("man", "whom", "WP", "left")], (0, 2), (3, 4)),
    ("whose", [_whose_clause()], (0, 2), (3, 4)),
]
DEMONSTRATIVE_CASES: list[tuple[str, list[list[Tok]], Span, Span]] = [
    ("this", [_subject("The", "plan", "failed"), _pronoun_subject("This", "DT")], (0, 2), (4, 5)),
    ("that", [_subject("The", "plan", "failed"), _pronoun_subject("That", "DT")], (0, 2), (4, 5)),
    (
        "these",
        [_subject("The", "plans", "failed", tag="NNS"), _pronoun_subject("These", "DT", number="Plur")],
        (0, 2),
        (4, 5),
    ),
    (
        "those",
        [_subject("The", "plans", "failed", tag="NNS"), _pronoun_subject("Those", "DT", number="Plur")],
        (0, 2),
        (4, 5),
    ),
    ("what", [_subject("The", "plan", "failed"), _pronoun_subject("What", "WP")], (0, 2), (4, 5)),
]
NON_REFERRING_CASES = RELATIVE_CASES + DEMONSTRATIVE_CASES
NON_REFERRING_IDS = [f"relative-{c[0]}" for c in RELATIVE_CASES] + [
    f"demonstrative-{c[0]}" for c in DEMONSTRATIVE_CASES
]


@pytest.mark.parametrize(("word", "sentences", "antecedent", "span"), NON_REFERRING_CASES, ids=NON_REFERRING_IDS)
def test_ac2_no_entity_and_no_stamp_over_a_clustered_non_referring_word(
    word: str, sentences: list[list[Tok]], antecedent: Span, span: Span
):
    doc = _doc(*sentences)
    assert doc.text.tokens[span[0]].content.lower() == word

    _resolve(doc, [antecedent, span])

    _assert_untouched_token(doc, span[0])


@pytest.mark.parametrize(("word", "sentences", "antecedent", "span"), NON_REFERRING_CASES, ids=NON_REFERRING_IDS)
def test_ac2_non_referring_word_is_still_a_mention_that_can_be_clustered(
    word: str, sentences: list[list[Tok]], antecedent: Span, span: Span
):
    """Clustering is unchanged: the word stays a mention and still merges with its antecedent."""
    doc = _doc(*sentences)
    state = CorefState(extract_sieve_mentions(doc), language_code="en")

    assert state.merge(_mention(state, antecedent).index, _mention(state, span).index), word


def test_ac2_demonstrative_inside_a_longer_noun_phrase_still_gets_an_entity():
    """``The plan failed . That plan angered ministers .``: "That plan" (4, 6) keeps its entity and stamps."""
    doc = _doc(
        _subject("The", "plan", "failed"),
        [
            Tok("That", "DET", "DT", "det", 1),
            Tok("plan", "NOUN", "NN", "nsubj", 2),
            Tok("angered", "VERB", "VBD", "ROOT"),
            Tok("ministers", "NOUN", "NNS", "dobj", 2),
            Tok(".", "PUNCT", ".", "punct", 2),
        ],
    )

    _resolve(doc, [(0, 2), (4, 6)])

    name = _the_entity_at(doc, (0, 2))
    assert name.get(Metadata.COREF) is None
    _assert_points_to(doc, (4, 6), name, token_stamps=False)


# ====================================================================================================================
# AC3: a cluster with a nominal or proper mention is never named by a non-referring word
# ====================================================================================================================


def _that_is_the_problem_doc() -> Document:
    """``That is the problem .``: That (0, 1) comes before the nominal "the problem" (2, 4)."""
    return _doc(
        [
            Tok("That", "PRON", "DT", "nsubj", 1),
            Tok("is", "AUX", "VBZ", "ROOT"),
            Tok("the", "DET", "DT", "det", 3),
            Tok("problem", "NOUN", "NN", "attr", 1),
            Tok(".", "PUNCT", ".", "punct", 1),
        ]
    )


def _the_problem_is_that_doc() -> Document:
    """``The problem is that .``: The problem (0, 2) and "that" (3, 4)."""
    return _doc(
        [
            Tok("The", "DET", "DT", "det", 1),
            Tok("problem", "NOUN", "NN", "nsubj", 2),
            Tok("is", "AUX", "VBZ", "ROOT"),
            Tok("that", "PRON", "DT", "attr", 2),
            Tok(".", "PUNCT", ".", "punct", 2),
        ]
    )


def test_ac3_the_problem_is_that_cluster_is_named_the_problem():
    doc = _the_problem_is_that_doc()

    _resolve(doc, [(0, 2), (3, 4)])

    name = _the_entity_at(doc, (0, 2))
    assert name.content == "The problem"
    assert name.get(Metadata.COREF) is None
    _assert_untouched_token(doc, 3)


def test_ac3_that_before_the_nominal_does_not_name_the_cluster():
    """``That is the problem .``: "That" comes first, but no entity is created over it and it names nothing."""
    doc = _that_is_the_problem_doc()

    _resolve(doc, [(0, 1), (2, 4)])

    _assert_untouched_token(doc, 0)
    assert all(e.get(Metadata.COREF) is None for e in doc.text.entities), [
        _describe(e) for e in doc.text.entities if e.get(Metadata.COREF)
    ]


def test_ac3_cluster_name_skips_a_leading_demonstrative():
    """``cluster_name`` on {That, the problem} picks "the problem" (2, 4), whichever comes first."""
    doc = _that_is_the_problem_doc()
    mentions = {(m.start, m.end): m for m in extract_sieve_mentions(doc)}
    that, problem = mentions[(0, 1)], mentions[(2, 4)]
    tokens = list(doc.text.tokens)

    for order in [(that, problem), (problem, that)]:
        name = cluster_name(MentionCluster(mentions=list(order)), tokens, frozenset())
        assert name.span == (2, 4), f"named by {name.mention.text!r}"


def test_ac3_cluster_name_skips_a_leading_relative_pronoun_before_a_proper_name():
    """``Tony , who ministers backed , left .``: {Tony, who} is named "Tony" even when "who" is listed first."""
    sentence = _relative_clause("Tony", "who", "WP", "left")
    sentence = [Tok("Tony", "PROPN", "NNP", "nsubj", 6), *sentence[2:]]
    for tok in sentence[1:]:
        if tok.head is not None:
            tok.head -= 1
    doc = _doc(sentence)
    mentions = {(m.start, m.end): m for m in extract_sieve_mentions(doc)}
    tony, who = mentions[(0, 1)], mentions[(2, 3)]

    name = cluster_name(MentionCluster(mentions=[who, tony]), list(doc.text.tokens), frozenset())

    assert name.span == (0, 1), f"named by {name.mention.text!r}"


def test_ac3_cluster_of_only_non_referring_words_writes_nothing():
    """``This failed . That angered ministers .`` with {This, That}: no entity and no stamp is written."""
    doc = _doc(
        [
            Tok("This", "PRON", "DT", "nsubj", 1),
            Tok("failed", "VERB", "VBD", "ROOT"),
            Tok(".", "PUNCT", ".", "punct", 1),
        ],
        _pronoun_subject("That", "DT"),
    )
    before = [_describe(e) for e in doc.text.entities]

    _resolve(doc, [(0, 1), (3, 4)])

    _assert_untouched_token(doc, 0)
    _assert_untouched_token(doc, 3)
    assert [_describe(e) for e in doc.text.entities] == before


def test_ac3_pipeline_never_names_a_cluster_by_a_non_referring_word():
    """``The plan , which ministers backed , failed .``: whatever the pipeline clusters, no entity points to "which"
    and no coref stamp carries its text."""
    doc = _plan_which_doc()

    _run_pipeline(doc)

    which_ids = {e.id for e in _entities_covering(doc, 3)}
    for annotation in [*doc.text.entities, *doc.text.tokens]:
        assert annotation.get(Metadata.COREF) not in which_ids or annotation.get(Metadata.COREF) is None
        assert str(annotation.get(Metadata.COREF_TEXT) or "").lower() != "which"


# ====================================================================================================================
# AC4: personal pronouns in a multi-mention cluster keep their entities and coref stamps
# ====================================================================================================================


def _their_sentence() -> list[Tok]:
    """``Their plan failed .``: "Their" (0, 1) is the possessor of "plan"."""
    return [
        Tok("Their", "PRON", "PRP$", "poss", 1),
        Tok("plan", "NOUN", "NN", "nsubj", 2),
        Tok("failed", "VERB", "VBD", "ROOT"),
        Tok(".", "PUNCT", ".", "punct", 2),
    ]


PERSONAL_CASES: list[tuple[str, list[list[Tok]], Span, Span]] = [
    ("he", [_subject("The", "man", "spoke"), _pronoun_subject("He", "PRP", "left", "early")], (0, 2), (4, 5)),
    ("she", [_subject("The", "woman", "spoke"), _pronoun_subject("She", "PRP", "left", "early")], (0, 2), (4, 5)),
    (
        "they",
        [_subject("The", "ministers", "spoke", tag="NNS"), _pronoun_subject("They", "PRP", "left", "early")],
        (0, 2),
        (4, 5),
    ),
    ("their", [_subject("The", "ministers", "spoke", tag="NNS"), _their_sentence()], (0, 2), (4, 5)),
    ("it", [_subject("The", "plan", "failed"), _pronoun_subject("It", "PRP")], (0, 2), (4, 5)),
]


@pytest.mark.parametrize(
    ("word", "sentences", "antecedent", "span"), PERSONAL_CASES, ids=[c[0] for c in PERSONAL_CASES]
)
def test_ac4_personal_pronoun_keeps_its_entity_and_stamps(
    word: str, sentences: list[list[Tok]], antecedent: Span, span: Span
):
    doc = _doc(*sentences)
    assert doc.text.tokens[span[0]].content.lower() == word

    _resolve(doc, [antecedent, span])

    name = _the_entity_at(doc, antecedent)
    _assert_points_to(doc, span, name, token_stamps=True)


def test_ac4_personal_pronoun_keeps_its_stamps_in_a_cluster_with_a_relative_pronoun():
    """``The man , who ministers backed , left . He smiled .`` with {The man, who, He}: He is stamped, who is not."""
    doc = _doc(_relative_clause("man", "who", "WP", "left"), _pronoun_subject("He", "PRP", "smiled", "often"))

    _resolve(doc, [(0, 2), (3, 4), (9, 10)])

    name = _the_entity_at(doc, (0, 2))
    _assert_points_to(doc, (9, 10), name, token_stamps=True)
    _assert_untouched_token(doc, 3)


def test_ac4_pipeline_still_stamps_a_personal_pronoun():
    """``Tony spoke . He left early .`` resolved by the pipeline: He points to Tony."""
    doc = _doc(
        [
            Tok("Tony", "PROPN", "NNP", "nsubj", 1),
            Tok("spoke", "VERB", "VBD", "ROOT"),
            Tok(".", "PUNCT", ".", "punct", 1),
        ],
        _pronoun_subject("He", "PRP", "left", "early"),
        entities=[(0, 1, "PERSON")],
    )

    _run_pipeline(doc)

    name = _the_entity_at(doc, (0, 1))
    _assert_points_to(doc, (3, 4), name, token_stamps=True)


# ====================================================================================================================
# AC5: NER entities over these words are never removed or retyped by the coref step
# ====================================================================================================================


@pytest.mark.parametrize(
    ("sentences", "entities", "span"),
    [
        ([_relative_clause("man", "who", "WP", "left")], [(0, 2, "PERSON"), (3, 4, "ORG")], (3, 4)),
        (
            [_subject("The", "plan", "failed"), _pronoun_subject("That", "DT")],
            [(0, 2, "PRODUCT"), (4, 5, "ORG")],
            (4, 5),
        ),
    ],
    ids=["ner-who", "ner-that"],
)
def test_ac5_ner_entity_over_a_non_referring_word_is_kept_and_not_retyped(
    sentences: list[list[Tok]], entities: list[tuple[int, int, str]], span: Span
):
    doc = _doc(*sentences, entities=entities)
    antecedent = (entities[0][0], entities[0][1])
    ner = _the_entity_at(doc, span)
    ner_id, ner_value, ner_content = ner.id, ner.value, ner.content

    _resolve(doc, [antecedent, span])

    kept = _entity_by_id(doc, ner_id)
    assert (kept.start, kept.end) == span
    assert kept.content == ner_content
    assert kept.value == ner_value, f"{_describe(kept)} was retyped from {ner_value}"
    assert kept.source == "ner"
    assert _entities_at(doc, span) == [kept]


@pytest.mark.parametrize(
    ("sentences", "entities", "span"),
    [
        ([_relative_clause("man", "who", "WP", "left")], [(0, 2, "PERSON"), (3, 4, "ORG")], (3, 4)),
        (
            [_subject("The", "plan", "failed"), _pronoun_subject("That", "DT")],
            [(0, 2, "PRODUCT"), (4, 5, "ORG")],
            (4, 5),
        ),
    ],
    ids=["ner-who", "ner-that"],
)
def test_ac5_ner_entity_over_a_non_referring_word_is_stamped_with_the_cluster_name_but_keeps_its_type(
    sentences: list[list[Tok]], entities: list[tuple[int, int, str]], span: Span
):
    """An existing NER entity over the word ("Michael Howard , who ...") is counted under the cluster's name: it gets
    the name entity's ``COREF`` id and ``COREF_TEXT`` but keeps its span and type. Its tokens are not asserted on."""
    doc = _doc(*sentences, entities=entities)
    antecedent = (entities[0][0], entities[0][1])
    ner = _the_entity_at(doc, span)
    ner_id, ner_value = ner.id, ner.value

    _resolve(doc, [antecedent, span])

    name = _the_entity_at(doc, antecedent)
    kept = _entity_by_id(doc, ner_id)
    assert kept.get(Metadata.COREF) == name.id, f"{_describe(kept)} does not point to {_describe(name)}"
    assert kept.get(Metadata.COREF_TEXT) == name.normalized
    assert (kept.start, kept.end) == span
    assert kept.value == ner_value, f"{_describe(kept)} was retyped from {ner_value}"
    assert kept.source == "ner"
    assert _entities_at(doc, span) == [kept]


def test_ac5_ner_entities_of_the_other_members_keep_their_spans():
    """``The man , who ministers backed , left .`` with NER on "The man": its span and type are unchanged."""
    doc = _doc(_relative_clause("man", "who", "WP", "left"), entities=[(0, 2, "PERSON")])

    _resolve(doc, [(0, 2), (3, 4)])

    ner = [(e.start, e.end, e.value) for e in doc.text.entities if e.source == "ner"]
    assert ner == [(0, 2, "PERSON")]


def _officer_spoke() -> list[Tok]:
    """``Officer spoke .``: the one-token common-noun subject is (0, 1)."""
    return [
        Tok("Officer", "NOUN", "NN", "nsubj", 1),
        Tok("spoke", "VERB", "VBD", "ROOT"),
        Tok(".", "PUNCT", ".", "punct", 1),
    ]


@pytest.mark.parametrize(
    ("sentences", "entities", "spans", "expected_type"),
    [
        # Only "who" has an entity: nothing else decides the type, so the created name entity is MISC, not ORG.
        ([_relative_clause("man", "who", "WP", "left")], [(3, 4, "ORG")], [(0, 2), (3, 4)], "MISC"),
        # "who" (ORG) and "Officer" (PERSON) are equally long entities and "who" is earlier, so "who" is canonical;
        # the type comes from the non-flagged member "Officer".
        (
            [_relative_clause("man", "who", "WP", "left"), _officer_spoke()],
            [(3, 4, "ORG"), (9, 10, "PERSON")],
            [(0, 2), (3, 4), (9, 10)],
            "PERSON",
        ),
    ],
    ids=["no-other-entity", "other-member-person"],
)
def test_ac5_a_non_referring_canonical_mention_never_decides_the_cluster_type(
    sentences: list[list[Tok]], entities: list[tuple[int, int, str]], spans: list[Span], expected_type: str
):
    """When ``MentionCluster.canonical`` is the flagged word, its NER type is not the cluster's type: the name entity
    and every coref-created or retyped member entity take the type from the other members, and the flagged word's
    own NER entity keeps its ORG value."""
    doc = _doc(*sentences, entities=entities)
    flagged_span = (3, 4)
    ner_id = _the_entity_at(doc, flagged_span).id
    state = CorefState(extract_sieve_mentions(doc), language_code="en")
    flagged = _mention(state, flagged_span)
    first = _mention(state, spans[0]).index
    for span in spans[1:]:
        assert state.merge(first, _mention(state, span).index), f"test setup: {span} cannot join {spans[0]}"
    cluster = state.cluster_of(first)

    # Precondition: the canonical mention really is the flagged non-referring word.
    assert flagged.is_non_referring
    assert flagged.is_entity
    assert cluster.canonical is flagged, f"canonical is {cluster.canonical.text!r}, not {flagged.text!r}"

    entity_by_span = {(e.start, e.end): e for e in doc.text.entities}
    name = cluster_name(cluster, doc.text.tokens, frozenset(), entity_by_span.keys(), set(spans) - {flagged_span})
    assert name.span != flagged_span
    assert _entity_type(cluster, name, entity_by_span) == expected_type

    _finalize(state, doc.text)

    name_entity = _the_entity_at(doc, name.span)
    assert name_entity.value == expected_type, f"{_describe(name_entity)} should be {expected_type}"
    for span in spans:
        if span in (flagged_span, name.span):
            continue
        member = _the_entity_at(doc, span)
        assert member.value == expected_type, f"{_describe(member)} should be {expected_type}"
        assert member.get(Metadata.COREF) == name_entity.id
    kept = _entity_by_id(doc, ner_id)
    assert kept.value == "ORG", f"{_describe(kept)} was retyped from ORG"
    assert kept.source == "ner"
    assert _entities_at(doc, flagged_span) == [kept]


# ====================================================================================================================
# AC6: across the story 116 benchmark, the coref step writes nothing over these words
# ====================================================================================================================


@pytest.fixture(scope="module")
def sieve_hobbs_run() -> tuple[list[BenchmarkDocument], ProfileRun]:
    """The story 116 benchmark resolved by the ``sieve+hobbs`` profile with the bundled gender lexicon."""
    benchmark = load_benchmark(FIXTURE)
    return benchmark, run_profiles(benchmark, {"sieve+hobbs": PROFILES["sieve+hobbs"]})["sieve+hobbs"]


def test_ac6_benchmark_coref_step_creates_no_entity_or_bare_token_stamp_over_a_non_referring_word(
    sieve_hobbs_run: tuple[list[BenchmarkDocument], ProfileRun],
):
    """Coref creates no one-word entity over "there", a relative or demonstrative pronoun, or "what". An existing
    (NER) entity over one of these words may carry the cluster name's stamp, except over "there", which is never a
    mention. A token of these words that no existing entity covers carries no coref stamp."""
    benchmark, run = sieve_hobbs_run

    offenders: list[str] = []
    for gold, doc in zip(benchmark, run.documents, strict=True):
        covered_by_existing: set[int] = set()
        for entity in doc.text.entities:
            words = [t for t in doc.text.tokens[entity.start : entity.end] if t.value != "PUNCT"]
            if len(words) != 1 or words[0].content.lower() not in NON_REFERRING_WORDS:
                continue
            if source_component(entity.source) == "coref":
                offenders.append(f"{gold.name}: entity {_describe(entity)} from {entity.source}")
                continue
            covered_by_existing.update(range(entity.start, entity.end))
            if words[0].content.lower() == "there" and entity.get(Metadata.COREF):
                offenders.append(f"{gold.name}: entity {_describe(entity)} from {entity.source} is stamped")
        for index, token in enumerate(doc.text.tokens):
            if index in covered_by_existing or token.content.lower() not in NON_REFERRING_WORDS:
                continue
            if token.get(Metadata.COREF):
                offenders.append(f"{gold.name}: token {token.content!r} at {token.start} is stamped")

    assert not offenders, "\n".join(offenders)
