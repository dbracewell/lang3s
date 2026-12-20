"""Story 132: name each coreference cluster by its clearest name, not by a pronoun or a padded span.

Interface under test (approved design):

- ``MentionCluster.canonical`` (``sieve_state.py``) is unchanged; the clustering passes keep using it.
- ``hybrid._finalize(state, text)`` picks each multi-mention cluster's name span with a new naming step:
  1. The name span of a proper mention is the contiguous run of ``PROPN`` tokens holding the mention's head, with
     leading adverbs, quotes, quoted words and common-noun roles dropped ("even", "'lies'", "Charity boss"), then
     leading person role titles from the language's ``common_person_titles`` ("prime minister") stripped. Honorifics
     (Mr, Mrs, ...) and a determiner "the" directly before the run are kept ("the Tories").
  2. Among proper names a full name (2+ name words besides honorifics) beats honorific + surname or a single word;
     ties go to the most frequent name text, then the earliest.
  3. Without a proper mention: the earliest nominal (non-pronoun) mention, entity nominals first.
  4. All pronouns: the earliest mention (as before).
  5. A trimmed name span is used only when an existing entity annotation or a cluster mention already covers exactly
     that span; otherwise the proper mention's own (padded) span names the cluster. The coref step never creates an
     entity over a trimmed name, so no mention is counted twice (revised AC3).
  6. The canonical entity sits on the chosen span; every other member gets ``Metadata.COREF`` /
     ``Metadata.COREF_TEXT`` of it. NER spans never change.

Documents are hand-built (no spaCy model, no ``coref.pt``) like ``test_hybrid_coref_pipeline.py``; clusters are either
resolved by ``HybridCorefPipeline(stages={"sieve", "hobbs"})`` or unioned directly on a ``CorefState`` and written by
``_finalize``. The benchmark checks (AC2, AC5) parse the story 116 fixture with the installed ``en_core_web_sm``
(no download, no GPU) like ``test_coref_benchmark.py`` and keep the bundled gender lexicon.
"""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from lang3s.core import config
from lang3s.nlp.pipeline.coref import mention_gender as _mention_gender
from lang3s.nlp.pipeline.coref.cluster_naming import (  # pyright: ignore[reportPrivateUsage]
    ClusterName,
    cluster_name,
    proper_name_span,
)
from lang3s.nlp.pipeline.coref.gender_lexicon import GenderLexicon
from lang3s.nlp.pipeline.coref.hybrid import (
    HybridCorefPipeline,
    _finalize,  # pyright: ignore[reportPrivateUsage]
)
from lang3s.nlp.pipeline.coref.sieve_mentions import SieveMention, extract_sieve_mentions
from lang3s.nlp.pipeline.coref.sieve_state import CorefState, MentionCluster
from lang3s.nlp.schema import AnnotationTypes, Document, Metadata, TextAnnotation
from lang3s.training.coref.eval.benchmark import (
    PROFILES,
    BenchmarkDocument,
    ProfileRun,
    load_benchmark,
    run_profiles,
)

Span = tuple[int, int]
DIM = config.semantic_embedding_dimension
FIXTURE = Path(__file__).parent / "fixtures" / "coref_benchmark.json"

# --------------------------------------------------------------------------------------------------------------------
# Hand-built documents (copied from test_hybrid_coref_pipeline.py)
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
        document_id="doc-cluster-naming",
        document_title="Cluster naming",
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


@dataclass(frozen=True)
class W:
    """A word of a noun phrase: its text and coarse POS."""

    text: str
    pos: str = "NOUN"


TAGS = {"DET": "DT", "PROPN": "NNP", "NOUN": "NN", "ADJ": "JJ", "PRON": "PRP", "ADV": "RB", "PUNCT": "``"}
MODIFIER_DEPS = {"DET": "det", "ADJ": "amod", "ADV": "advmod", "PUNCT": "punct"}
NOMINAL_DEPS = frozenset({"nsubj", "dobj", "pobj"})


def _np(words: Sequence[W], *, at: int, head: int, dep: str) -> list[Tok]:
    """``words`` placed at sentence-local index ``at``; modifiers attach to the last word, which goes to ``head``."""
    last = at + len(words) - 1
    toks: list[Tok] = []
    for i, w in enumerate(words):
        if at + i == last:
            toks.append(Tok(w.text, w.pos, TAGS[w.pos], dep, head))
        else:
            toks.append(Tok(w.text, w.pos, TAGS[w.pos], MODIFIER_DEPS.get(w.pos, "compound"), last))
    return toks


def _intrans(subject: Sequence[W], verb: str = "spoke") -> list[Tok]:
    """``<subject> <verb> .``"""
    n = len(subject)
    return [
        *_np(subject, at=0, head=n, dep="nsubj"),
        Tok(verb, "VERB", "VBD", "ROOT"),
        Tok(".", "PUNCT", ".", "punct", n),
    ]


def _pronoun(text: str, verb: str = "left") -> list[Tok]:
    """``<Pronoun> <verb> .``"""
    return [Tok(text, "PRON", "PRP", "nsubj", 1), Tok(verb, "VERB", "VBD", "ROOT"), Tok(".", "PUNCT", ".", "punct", 1)]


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
    """A tiny in-memory lexicon so the bundled data is never read (the benchmark tests keep the real lexicon)."""
    if "sieve_hobbs_run" in request.fixturenames:
        yield None
        return
    lex = GenderLexicon(
        data={
            "given_names": {
                "tony": [10, 0, 0, 0],
                "gordon": [10, 0, 0, 0],
            },
            "heads": {},
            "phrases": {},
        },
        person_nouns=(),
        group_nouns=(),
    )
    monkeypatch.setattr(_mention_gender, "get_gender_lexicon", lambda: lex)
    yield lex
    _LIVE_DOCUMENTS.clear()


# Reusable noun phrases
PRIME_MINISTER_TONY_BLAIR = [W("Prime", "PROPN"), W("Minister", "PROPN"), W("Tony", "PROPN"), W("Blair", "PROPN")]
TONY_BLAIR = [W("Tony", "PROPN"), W("Blair", "PROPN")]
MR_BLAIR = [W("Mr", "PROPN"), W("Blair", "PROPN")]
EVEN_MR_BLAIR = [W("even", "ADV"), W("Mr", "PROPN"), W("Blair", "PROPN")]
LIES_TONY_BLAIR = [W("'", "PUNCT"), W("lies"), W("'", "PUNCT"), W("Tony", "PROPN"), W("Blair", "PROPN")]
CHARITY_BOSS_GORDON_LISHMAN = [W("Charity"), W("boss"), W("Gordon", "PROPN"), W("Lishman", "PROPN")]
GORDON_LISHMAN = [W("Gordon", "PROPN"), W("Lishman", "PROPN")]
MR_LISHMAN = [W("Mr", "PROPN"), W("Lishman", "PROPN")]
THE_PRIME_MINISTER = [W("The", "DET"), W("prime"), W("minister")]
THE_MAN = [W("The", "DET"), W("man")]
THE_TORIES = [W("the", "DET"), W("Tories", "PROPN")]


def _blair_doc(*, padded_entity: bool = True) -> Document:
    """``Prime Minister Tony Blair spoke . Tony Blair smiled . Mr Blair waved . He left .``

    Prime Minister Tony Blair (0, 4), Tony Blair (6, 8), Mr Blair (10, 12), He (14, 15). With ``padded_entity`` the
    NER entity covers the whole padded span (0, 4); otherwise it covers only ``Tony Blair`` (2, 4) and the padded span
    is just a noun chunk.
    """
    first = (0, 4, "PERSON") if padded_entity else (2, 4, "PERSON")
    return _doc(
        _intrans(PRIME_MINISTER_TONY_BLAIR, "spoke"),
        _intrans(TONY_BLAIR, "smiled"),
        _intrans(MR_BLAIR, "waved"),
        _pronoun("He"),
        entities=[first, (6, 8, "PERSON"), (10, 12, "PERSON")],
    )


BLAIR_MEMBERS: list[Span] = [(0, 4), (6, 8), (10, 12), (14, 15)]


def _lishman_doc() -> Document:
    """``Charity boss Gordon Lishman spoke . Gordon Lishman smiled . Mr Lishman waved .``

    Charity boss Gordon Lishman (0, 4), Gordon Lishman (6, 8), Mr Lishman (10, 12).
    """
    return _doc(
        _intrans(CHARITY_BOSS_GORDON_LISHMAN, "spoke"),
        _intrans(GORDON_LISHMAN, "smiled"),
        _intrans(MR_LISHMAN, "waved"),
        entities=[(0, 4, "PERSON"), (6, 8, "PERSON"), (10, 12, "PERSON")],
    )


LISHMAN_MEMBERS: list[Span] = [(0, 4), (6, 8), (10, 12)]


def _even_mr_blair_doc() -> Document:
    """``even Mr Blair spoke . Mr Blair smiled . He left .``: even Mr Blair (0, 3), Mr Blair (5, 7), He (9, 10)."""
    return _doc(
        _intrans(EVEN_MR_BLAIR, "spoke"),
        _intrans(MR_BLAIR, "smiled"),
        _pronoun("He"),
        entities=[(0, 3, "PERSON"), (5, 7, "PERSON")],
    )


EVEN_MR_BLAIR_MEMBERS: list[Span] = [(0, 3), (5, 7), (9, 10)]


def _lies_tony_blair_doc() -> Document:
    """``' lies ' Tony Blair spoke . He left .``: 'lies' Tony Blair (0, 5), He (7, 8); Tony Blair is (3, 5)."""
    return _doc(
        _intrans(LIES_TONY_BLAIR, "spoke"),
        _pronoun("He"),
        entities=[(0, 5, "PERSON")],
    )


LIES_MEMBERS: list[Span] = [(0, 5), (7, 8)]


def _he_prime_minister_doc() -> Document:
    """``He spoke . The prime minister said .``: He (0, 1), The prime minister (3, 6)."""
    return _doc(_pronoun("He", "spoke"), _intrans(THE_PRIME_MINISTER, "said"))


# --------------------------------------------------------------------------------------------------------------------
# State and assertion helpers
# --------------------------------------------------------------------------------------------------------------------


def _mention(state: CorefState, span: Span) -> SieveMention:
    matches = [m for m in state.mentions if (m.start, m.end) == span]
    assert len(matches) == 1, (
        f"expected one mention at {span}, got {[(m.start, m.end, m.text) for m in state.mentions]}"
    )
    return matches[0]


def _resolve(doc: Document, spans: Sequence[Span], *, extra_spans: Sequence[Span] = ()) -> CorefState:
    """Union the mentions at ``spans`` into one cluster and write it with ``_finalize``.

    Story 148 filters padded NPs out of ``extract_sieve_mentions`` when a coreferent entity covers their head, so
    tests exercising ``cluster_name``/``_finalize`` with a padded member alongside its trimmed entity pass it in
    ``extra_spans``.
    """
    extracted = extract_sieve_mentions(doc)
    tokens = doc.text.tokens
    synthetic: list[SieveMention] = []
    for start, end in extra_spans:
        assert all((m.start, m.end) != (start, end) for m in extracted), (
            f"expected {(start, end)} to be filtered out by extract_sieve_mentions"
        )
        synthetic.append(
            SieveMention(
                index=0,
                start=start,
                end=end,
                sentence_index=tokens[start].sentence_index,
                text=" ".join(t.content for t in tokens[start:end]),
                head=tokens[end - 1],
                is_proper=True,
            )
        )
    mentions = [replace(m, index=i) for i, m in enumerate((*synthetic, *extracted))]
    state = CorefState(mentions, language_code="en")
    first = _mention(state, spans[0]).index
    for span in spans[1:]:
        assert state.merge(first, _mention(state, span).index), f"test setup: {span} cannot join {spans[0]}"
    _finalize(state, doc.text)
    return state


def _run_pipeline(doc: Document) -> None:
    HybridCorefPipeline(stages={"sieve", "hobbs"}).run(doc)


def _entities_at(doc: Document, span: Span) -> list[TextAnnotation]:
    return [e for e in doc.text.entities if (e.start, e.end) == span]


def _the_entity_at(doc: Document, span: Span) -> TextAnnotation:
    found = _entities_at(doc, span)
    assert len(found) == 1, f"expected one entity at {span}, got {[(e.start, e.end, e.content) for e in found]}"
    return found[0]


def _entity_by_id(doc: Document, entity_id: str) -> TextAnnotation:
    found = [e for e in doc.text.entities if e.id == entity_id]
    assert len(found) == 1, f"expected one entity with id {entity_id}"
    return found[0]


def _cluster_name(doc: Document, members: Sequence[Span]) -> TextAnnotation:
    """The entity every member of the cluster points to (members with no ``COREF`` are the name entity itself).

    Asserts that the members resolve to exactly one name entity.
    """
    targets: set[str] = set()
    for span in members:
        entity = _the_entity_at(doc, span)
        coref = entity.get(Metadata.COREF)
        targets.add(coref if coref else entity.id)
    assert len(targets) == 1, (
        f"members {list(members)} point to several names: "
        f"{[(e.start, e.end, e.content) for e in doc.text.entities if e.id in targets]}"
    )
    return _entity_by_id(doc, targets.pop())


def _describe(entity: TextAnnotation) -> str:
    return f"{entity.content!r} at ({entity.start}, {entity.end})"


def _assert_members_stamped(doc: Document, members: Sequence[Span], name: TextAnnotation) -> None:
    """Every member other than the name span carries the name's ``COREF`` id and ``COREF_TEXT``."""
    for span in members:
        if span == (name.start, name.end):
            continue
        entity = _the_entity_at(doc, span)
        assert entity.get(Metadata.COREF) == name.id, f"{_describe(entity)} does not point to {_describe(name)}"
        assert entity.get(Metadata.COREF_TEXT) == name.content.upper()


def _ner_spans(doc: Document) -> list[tuple[int, int, str]]:
    return sorted((e.start, e.end, e.content) for e in doc.text.entities if e.source == "ner")


# ====================================================================================================================
# AC1: a cluster with a nominal but no proper name is named by the nominal even when a pronoun comes first
# ====================================================================================================================


def test_ac1_pronoun_first_cluster_is_named_by_the_nominal():
    """``He spoke . The prime minister said .`` with He and The prime minister coreferent."""
    doc = _he_prime_minister_doc()

    _resolve(doc, [(0, 1), (3, 6)])

    name = _cluster_name(doc, [(0, 1), (3, 6)])
    assert (name.start, name.end) == (3, 6), f"cluster named by {_describe(name)}, not 'The prime minister'"
    assert name.content == "The prime minister"
    assert name.get(Metadata.COREF) is None


def test_ac1_the_pronoun_entity_and_tokens_point_to_the_nominal():
    doc = _he_prime_minister_doc()

    _resolve(doc, [(0, 1), (3, 6)])

    nominal = _the_entity_at(doc, (3, 6))
    he = _the_entity_at(doc, (0, 1))
    assert he[Metadata.COREF] == nominal.id
    assert he[Metadata.COREF_TEXT] == "THE PRIME MINISTER"
    token = doc.text.tokens[0]
    assert token[Metadata.COREF] == nominal.id
    assert token[Metadata.COREF_TEXT] == "THE PRIME MINISTER"


def test_ac1_the_earliest_nominal_names_the_cluster_when_there_are_several():
    """``He spoke . The prime minister said . The man left .``: the earliest nominal wins, not the pronoun."""
    doc = _doc(_pronoun("He", "spoke"), _intrans(THE_PRIME_MINISTER, "said"), _intrans(THE_MAN, "left"))
    members: list[Span] = [(0, 1), (3, 6), (8, 10)]

    _resolve(doc, members)

    name = _cluster_name(doc, members)
    assert (name.start, name.end) == (3, 6), f"cluster named by {_describe(name)}"
    _assert_members_stamped(doc, members, name)


# ====================================================================================================================
# AC2: several proper-name mentions -> a full name without leading title, role, adverb or quoted words
# ====================================================================================================================


def test_ac2_blair_cluster_is_named_tony_blair():
    """{"Prime Minister Tony Blair", "Tony Blair", "Mr Blair", "he"} is named "Tony Blair"."""
    doc = _blair_doc()

    _resolve(doc, BLAIR_MEMBERS)

    name = _cluster_name(doc, BLAIR_MEMBERS)
    assert name.content == "Tony Blair", f"cluster named by {_describe(name)}"
    # Only the plain "Tony Blair" mention covers that name exactly; no entity is created over (2, 4).
    assert (name.start, name.end) == (6, 8), f"cluster named by {_describe(name)}"
    assert _entities_at(doc, (2, 4)) == []
    assert name.get(Metadata.COREF) is None
    _assert_members_stamped(doc, BLAIR_MEMBERS, name)


def test_ac2_blair_cluster_is_named_tony_blair_by_the_pipeline():
    doc = _blair_doc()

    _run_pipeline(doc)

    name = _cluster_name(doc, BLAIR_MEMBERS)
    assert name.content == "Tony Blair", f"cluster named by {_describe(name)}"
    _assert_members_stamped(doc, BLAIR_MEMBERS, name)
    assert doc.text.tokens[14][Metadata.COREF] == name.id
    assert doc.text.tokens[14][Metadata.COREF_TEXT] == "TONY BLAIR"


def test_ac2_padded_title_entity_points_to_the_full_name():
    """The NER entity over "Prime Minister Tony Blair" is a member that points to "Tony Blair", not the name."""
    doc = _blair_doc()

    _resolve(doc, BLAIR_MEMBERS)

    padded = _the_entity_at(doc, (0, 4))
    name = _cluster_name(doc, BLAIR_MEMBERS)
    assert padded.id != name.id
    assert padded.get(Metadata.COREF) == name.id
    assert padded.get(Metadata.COREF_TEXT) == "TONY BLAIR"


def test_ac2_existing_entity_over_the_name_span_is_reused():
    """With NER over "Tony Blair" (2, 4) inside the padded noun chunk, no second entity is made for the name."""
    doc = _blair_doc(padded_entity=False)
    members: list[Span] = [(0, 4), (2, 4), (6, 8), (10, 12), (14, 15)]

    _resolve(doc, members, extra_spans=[(0, 4)])

    name = _cluster_name(doc, members)
    assert name.content == "Tony Blair", f"cluster named by {_describe(name)}"
    assert (name.start, name.end) in {(2, 4), (6, 8)}
    assert len(_entities_at(doc, (2, 4))) == 1
    assert len(_entities_at(doc, (6, 8))) == 1
    assert _the_entity_at(doc, (0, 4)).get(Metadata.COREF) == name.id


def test_ac2_lishman_cluster_is_named_gordon_lishman():
    """{"Charity boss Gordon Lishman", "Gordon Lishman", "Mr Lishman"} is named "Gordon Lishman"."""
    doc = _lishman_doc()

    _resolve(doc, LISHMAN_MEMBERS)

    name = _cluster_name(doc, LISHMAN_MEMBERS)
    assert name.content == "Gordon Lishman", f"cluster named by {_describe(name)}"
    assert (name.start, name.end) == (6, 8), f"cluster named by {_describe(name)}"
    assert _entities_at(doc, (2, 4)) == []
    _assert_members_stamped(doc, LISHMAN_MEMBERS, name)


def test_ac2_lishman_cluster_is_named_gordon_lishman_by_the_pipeline():
    doc = _lishman_doc()

    _run_pipeline(doc)

    name = _cluster_name(doc, LISHMAN_MEMBERS)
    assert name.content == "Gordon Lishman", f"cluster named by {_describe(name)}"
    _assert_members_stamped(doc, LISHMAN_MEMBERS, name)


def test_ac2_full_name_beats_a_more_frequent_honorific_surname():
    """``Mr Blair spoke . Mr Blair smiled . Tony Blair waved .``: the full name wins over the repeated "Mr Blair"."""
    doc = _doc(
        _intrans(MR_BLAIR, "spoke"),
        _intrans(MR_BLAIR, "smiled"),
        _intrans(TONY_BLAIR, "waved"),
        entities=[(0, 2, "PERSON"), (4, 6, "PERSON"), (8, 10, "PERSON")],
    )
    members: list[Span] = [(0, 2), (4, 6), (8, 10)]

    _resolve(doc, members)

    name = _cluster_name(doc, members)
    assert (name.start, name.end) == (8, 10), f"cluster named by {_describe(name)}"
    _assert_members_stamped(doc, members, name)


def test_ac2_the_canonical_mention_used_by_clustering_is_unchanged():
    """``MentionCluster.canonical`` still picks the longest proper mention; only the written name changes."""
    doc = _blair_doc()

    state = _resolve(doc, BLAIR_MEMBERS)

    canonical = state.cluster_of(_mention(state, (0, 4)).index).canonical
    assert (canonical.start, canonical.end) == (0, 4)


# ====================================================================================================================
# AC3: a trimmed name is used only when an entity or cluster mention already covers exactly that span; the coref step
# never creates an entity over a trimmed name
# ====================================================================================================================


def test_ac3_even_mr_blair_cluster_is_named_mr_blair():
    """{"even Mr Blair", "Mr Blair", "he"} is named "Mr Blair": the member mention (5, 7) covers that name exactly."""
    doc = _even_mr_blair_doc()

    _resolve(doc, EVEN_MR_BLAIR_MEMBERS)

    name = _cluster_name(doc, EVEN_MR_BLAIR_MEMBERS)
    assert name.content == "Mr Blair", f"cluster named by {_describe(name)}"
    assert (name.start, name.end) == (5, 7), f"cluster named by {_describe(name)}"
    assert _entities_at(doc, (1, 3)) == [], "an entity was created over the trimmed name (1, 3)"
    _assert_members_stamped(doc, EVEN_MR_BLAIR_MEMBERS, name)


def test_ac3_even_mr_blair_cluster_is_named_mr_blair_by_the_pipeline():
    doc = _even_mr_blair_doc()

    _run_pipeline(doc)

    name = _cluster_name(doc, EVEN_MR_BLAIR_MEMBERS)
    assert name.content == "Mr Blair", f"cluster named by {_describe(name)}"
    assert _the_entity_at(doc, (0, 3)).get(Metadata.COREF) == name.id
    assert _entities_at(doc, (1, 3)) == [], "an entity was created over the trimmed name (1, 3)"


def _assert_lies_cluster_keeps_the_padded_name(doc: Document) -> None:
    """{"'lies' Tony Blair", "he"} is named by the padded NER span and nothing covers "Tony Blair" (3, 5) alone."""
    name = _cluster_name(doc, LIES_MEMBERS)
    assert (name.start, name.end) == (0, 5), f"cluster named by {_describe(name)}, not the padded span"
    assert name.content == "' lies ' Tony Blair"
    assert name.source == "ner"
    assert name.get(Metadata.COREF) is None
    trimmed = _entities_at(doc, (3, 5))
    assert trimmed == [], f"an entity covers the trimmed name alone: {[_describe(e) for e in trimmed]}"
    entities = doc.text.entities
    assert len(entities) <= len(LIES_MEMBERS), (
        f"more entities than cluster members (a mention is counted twice): {[_describe(e) for e in entities]}"
    )
    _assert_members_stamped(doc, LIES_MEMBERS, name)
    assert doc.text.tokens[7][Metadata.COREF] == name.id
    assert doc.text.tokens[7][Metadata.COREF_TEXT] == "' LIES ' TONY BLAIR"


def test_ac3_quoted_word_name_is_kept_when_no_entity_covers_the_trimmed_name():
    """{"'lies' Tony Blair", "he"} keeps "'lies' Tony Blair", and no entity annotation covers "Tony Blair" alone."""
    doc = _lies_tony_blair_doc()

    _resolve(doc, LIES_MEMBERS)

    _assert_lies_cluster_keeps_the_padded_name(doc)


def test_ac3_quoted_word_name_is_kept_by_the_pipeline():
    doc = _lies_tony_blair_doc()

    _run_pipeline(doc)

    _assert_lies_cluster_keeps_the_padded_name(doc)


def _charity_boss_doc(*, trimmed_entity: bool) -> Document:
    """``Charity boss Gordon Lishman spoke . He left .``: the NER entity covers (0, 4), or (2, 4) when trimmed."""
    return _doc(
        _intrans(CHARITY_BOSS_GORDON_LISHMAN, "spoke"),
        _pronoun("He"),
        entities=[(2, 4, "PERSON") if trimmed_entity else (0, 4, "PERSON")],
    )


def _prime_minister_tony_blair_doc(*, trimmed_entity: bool) -> Document:
    """``Prime Minister Tony Blair spoke . He left .``: the NER entity covers (0, 4), or (2, 4) when trimmed."""
    return _doc(
        _intrans(PRIME_MINISTER_TONY_BLAIR, "spoke"),
        _pronoun("He"),
        entities=[(2, 4, "PERSON") if trimmed_entity else (0, 4, "PERSON")],
    )


@pytest.mark.parametrize(
    "build",
    [_charity_boss_doc, _prime_minister_tony_blair_doc],
    ids=["common-noun-role", "leading-title"],
)
def test_ac3_padded_name_is_kept_when_nothing_covers_the_trimmed_span(build: Any):
    """{"Charity boss Gordon Lishman", "he"} / {"Prime Minister Tony Blair", "he"} with NER over the padded span only:
    the padded span names the cluster and no entity is created over the trimmed name (2, 4)."""
    doc = build(trimmed_entity=False)
    members: list[Span] = [(0, 4), (6, 7)]

    _resolve(doc, members)

    name = _cluster_name(doc, members)
    assert (name.start, name.end) == (0, 4), f"cluster named by {_describe(name)}, not the padded span"
    assert _entities_at(doc, (2, 4)) == [], "an entity was created over the trimmed name (2, 4)"
    _assert_members_stamped(doc, members, name)


@pytest.mark.parametrize(
    ("build", "expected"),
    [(_charity_boss_doc, "Gordon Lishman"), (_prime_minister_tony_blair_doc, "Tony Blair")],
    ids=["common-noun-role", "leading-title"],
)
def test_ac3_trimmed_name_is_used_when_an_existing_entity_covers_it_exactly(build: Any, expected: str):
    """With NER over the bare name (2, 4) inside the padded noun chunk (0, 4), that entity names the cluster."""
    doc = build(trimmed_entity=True)
    members: list[Span] = [(0, 4), (2, 4), (6, 7)]

    _resolve(doc, members, extra_spans=[(0, 4)])

    name = _cluster_name(doc, members)
    assert (name.start, name.end) == (2, 4), f"cluster named by {_describe(name)}"
    assert name.content == expected
    assert name.source == "ner"
    assert len(_entities_at(doc, (2, 4))) == 1
    _assert_members_stamped(doc, members, name)


def _pre_existing_spans(doc: Document) -> set[Span]:
    """Spans that already carry an entity annotation or are a coref mention before the coref step runs."""
    spans = {(e.start, e.end) for e in doc.text.entities}
    spans.update((m.start, m.end) for m in extract_sieve_mentions(doc))
    return spans


def _created_trimmed_entities(doc: Document, before: set[Span]) -> list[str]:
    """Entities whose span is new and lies strictly inside a pre-existing mention or entity span."""
    return [
        _describe(entity)
        for entity in doc.text.entities
        if (entity.start, entity.end) not in before
        and any(s <= entity.start and entity.end <= e and (s, e) != (entity.start, entity.end) for s, e in before)
    ]


@pytest.mark.parametrize(
    "build",
    [
        _blair_doc,
        _lishman_doc,
        _even_mr_blair_doc,
        _lies_tony_blair_doc,
        lambda: _charity_boss_doc(trimmed_entity=False),
        lambda: _prime_minister_tony_blair_doc(trimmed_entity=False),
    ],
    ids=["blair", "lishman", "even-mr-blair", "lies-tony-blair", "common-noun-role", "leading-title"],
)
def test_ac3_pipeline_never_creates_an_entity_over_a_trimmed_sub_span_of_a_mention(build: Any):
    doc = build()
    before = _pre_existing_spans(doc)

    _run_pipeline(doc)

    created = _created_trimmed_entities(doc, before)
    assert not created, f"coref created entities over trimmed names: {created}"


def test_ac3_a_determiner_before_the_name_is_kept():
    """{"the Tories", "they"}: "the" is not a padding word, so the name stays "the Tories"."""
    doc = _doc(_intrans(THE_TORIES, "won"), _pronoun("They"), entities=[(0, 2, "ORG")])
    members: list[Span] = [(0, 2), (4, 5)]

    _resolve(doc, members)

    name = _cluster_name(doc, members)
    assert (name.start, name.end) == (0, 2), f"cluster named by {_describe(name)}"
    assert name.content == "the Tories"


# ====================================================================================================================
# AC4: pronoun-only clusters keep the earliest mention; NER spans never change; every member is stamped
# ====================================================================================================================


def test_ac4_pronoun_only_cluster_is_named_by_its_earliest_mention():
    """``He spoke . He left .``: the first He names the cluster, as before."""
    doc = _doc(_pronoun("He", "spoke"), _pronoun("He"))
    members: list[Span] = [(0, 1), (3, 4)]

    _resolve(doc, members)

    name = _cluster_name(doc, members)
    assert (name.start, name.end) == (0, 1)
    assert name.get(Metadata.COREF) is None
    second = _the_entity_at(doc, (3, 4))
    assert second[Metadata.COREF] == name.id
    assert second[Metadata.COREF_TEXT] == "HE"
    assert doc.text.tokens[3][Metadata.COREF] == name.id


@pytest.mark.parametrize(
    ("build", "members"),
    [
        (_blair_doc, BLAIR_MEMBERS),
        (_lishman_doc, LISHMAN_MEMBERS),
        (_even_mr_blair_doc, EVEN_MR_BLAIR_MEMBERS),
        (_lies_tony_blair_doc, LIES_MEMBERS),
    ],
    ids=["blair", "lishman", "even-mr-blair", "lies-tony-blair"],
)
def test_ac4_ner_entity_spans_are_unchanged(build: Any, members: list[Span]):
    doc = build()
    before = _ner_spans(doc)

    _resolve(doc, members)

    assert _ner_spans(doc) == before


@pytest.mark.parametrize(
    ("build", "members", "expected"),
    [
        (_blair_doc, BLAIR_MEMBERS, "TONY BLAIR"),
        (_lishman_doc, LISHMAN_MEMBERS, "GORDON LISHMAN"),
        (_even_mr_blair_doc, EVEN_MR_BLAIR_MEMBERS, "MR BLAIR"),
        (_lies_tony_blair_doc, LIES_MEMBERS, "' LIES ' TONY BLAIR"),
        (_he_prime_minister_doc, [(0, 1), (3, 6)], "THE PRIME MINISTER"),
    ],
    ids=["blair", "lishman", "even-mr-blair", "lies-tony-blair", "prime-minister"],
)
def test_ac4_every_non_name_member_gets_coref_and_coref_text_of_the_chosen_name(
    build: Any, members: list[Span], expected: str
):
    doc = build()

    _resolve(doc, members)

    name = _cluster_name(doc, members)
    assert name.normalized == expected
    for span in members:
        if span == (name.start, name.end):
            continue
        entity = _the_entity_at(doc, span)
        assert entity[Metadata.COREF] == name.id
        assert entity[Metadata.COREF_TEXT] == expected


# ====================================================================================================================
# AC5: across the story 116 benchmark, no cluster with a proper or nominal mention is named by a pronoun
# ====================================================================================================================


def _is_pronoun_span(doc: Document, entity: TextAnnotation) -> bool:
    tokens = [t for t in doc.text.tokens[entity.start : entity.end] if t.value != "PUNCT"]
    return bool(tokens) and all(t.value == "PRON" or str(t.get(Metadata.TAG, "")).startswith("PRP") for t in tokens)


@pytest.fixture(scope="module")
def sieve_hobbs_run() -> tuple[list[BenchmarkDocument], ProfileRun]:
    """The story 116 benchmark resolved by the ``sieve+hobbs`` profile with the bundled gender lexicon."""
    benchmark = load_benchmark(FIXTURE)
    return benchmark, run_profiles(benchmark, {"sieve+hobbs": PROFILES["sieve+hobbs"]})["sieve+hobbs"]


def test_ac5_no_benchmark_cluster_with_a_name_or_nominal_is_named_by_a_pronoun(
    sieve_hobbs_run: tuple[list[BenchmarkDocument], ProfileRun],
):
    benchmark, run = sieve_hobbs_run

    offenders: list[str] = []
    for gold, doc in zip(benchmark, run.documents, strict=True):
        entities = doc.text.entities
        by_id = {e.id: e for e in entities}
        members: dict[str, list[TextAnnotation]] = {}
        for entity in entities:
            coref = entity.get(Metadata.COREF)
            if coref:
                members.setdefault(coref, []).append(entity)
        for target_id, cluster in members.items():
            target = by_id[target_id]
            if not _is_pronoun_span(doc, target):
                continue
            named = [m for m in cluster if not _is_pronoun_span(doc, m)]
            if named:
                offenders.append(
                    f"{gold.name}: named by pronoun {target.content!r} at ({target.start}, {target.end}) "
                    f"but holds {[m.content for m in named]}"
                )

    assert not offenders, "\n".join(offenders)


def test_ac3_benchmark_coref_step_creates_no_entity_over_a_trimmed_name(
    sieve_hobbs_run: tuple[list[BenchmarkDocument], ProfileRun],
):
    """Across the story 116 benchmark, every entity the coref step adds covers a span that was already a mention or an
    entity; none sits strictly inside one ("Dana Whitfield" inside "Senator Dana Whitfield"), so no mention is counted
    twice in the entity list."""
    benchmark, run = sieve_hobbs_run

    offenders: list[str] = []
    for gold, doc in zip(benchmark, run.documents, strict=True):
        created = _created_trimmed_entities(doc, _pre_existing_spans(gold.document))
        offenders.extend(f"{gold.name}: {entity}" for entity in created)

    assert not offenders, "coref created entities over trimmed names:\n" + "\n".join(offenders)


# ====================================================================================================================
# Direct unit tests of the naming step (``cluster_naming``): proper_name_span and cluster_name tie-breaks
# ====================================================================================================================

# Explicit titles so the tests do not depend on the bundled language data; "mr" is listed to prove honorifics are kept
# even when a title list contains them, and "prime" / "minister" to prove stripping never moves past the head.
TITLES = frozenset({"prime minister", "prime", "minister", "mr"})


def _tokens(doc: Document) -> list[TextAnnotation]:
    return list(doc.text.tokens)


def _proper(
    tokens: Sequence[TextAnnotation], index: int, span: Span, head: int | None, *, proper: bool = True
) -> SieveMention:
    """A hand-built mention over ``span`` whose head is the token at ``head`` (``None`` for no head)."""
    start, end = span
    return SieveMention(
        index=index,
        start=start,
        end=end,
        sentence_index=0,
        text=" ".join(t.content for t in tokens[start:end]),
        head=None if head is None else tokens[head],
        is_proper=proper,
    )


def test_ac3_proper_name_span_without_a_head_is_the_mention_span():
    """``even Mr Blair spoke .``: a mention with no head is returned as is, padding included."""
    tokens = _tokens(_doc(_intrans(EVEN_MR_BLAIR)))

    assert proper_name_span(_proper(tokens, 0, (0, 3), None), tokens, TITLES) == (0, 3)


def test_ac3_proper_name_span_with_a_head_outside_the_mention_is_the_mention_span():
    tokens = _tokens(_doc(_intrans(EVEN_MR_BLAIR)))

    assert proper_name_span(_proper(tokens, 0, (0, 3), 3), tokens, TITLES) == (0, 3)


def test_ac3_proper_name_span_with_a_common_noun_head_is_the_mention_span():
    """``Charity boss Gordon Lishman spoke .`` with the head on "boss" (NOUN): nothing is trimmed."""
    tokens = _tokens(_doc(_intrans(CHARITY_BOSS_GORDON_LISHMAN)))
    assert tokens[1].value == "NOUN"

    assert proper_name_span(_proper(tokens, 0, (0, 4), 1), tokens, TITLES) == (0, 4)
    assert proper_name_span(_proper(tokens, 0, (0, 2), 1), tokens, TITLES) == (0, 2)


@pytest.mark.parametrize(
    ("words", "head", "expected"),
    [
        # "Prime Minister" alone: "prime" may be stripped, but never the head "Minister"
        ([W("Prime", "PROPN"), W("Minister", "PROPN")], 1, (1, 2)),
        # A lone title that is the head stays
        ([W("Minister", "PROPN")], 0, (0, 1)),
        # The head is the first title word: nothing before it can be stripped and the span covers the run after it
        ([W("Prime", "PROPN"), W("Minister", "PROPN")], 0, (0, 2)),
    ],
    ids=["prime-minister-alone", "lone-title", "head-on-first-title-word"],
)
def test_ac3_title_only_mention_never_strips_past_the_head(words: list[W], head: int, expected: Span):
    tokens = _tokens(_doc(_intrans(words)))
    mention = _proper(tokens, 0, (0, len(words)), head)

    start, end = proper_name_span(mention, tokens, TITLES)

    assert start <= head < end, f"name span ({start}, {end}) does not hold the head {head}"
    assert (start, end) == expected


@pytest.mark.parametrize(
    ("words", "expected"),
    [
        (MR_BLAIR, (0, 2)),
        ([W("Mr.", "PROPN"), W("Blair", "PROPN")], (0, 2)),
        ([W("Prime", "PROPN"), W("Minister", "PROPN"), W("Mr", "PROPN"), W("Blair", "PROPN")], (2, 4)),
        (EVEN_MR_BLAIR, (1, 3)),
    ],
    ids=["mr-blair", "mr-dot-blair", "prime-minister-mr-blair", "even-mr-blair"],
)
def test_ac3_honorific_is_kept_even_when_listed_as_a_title(words: list[W], expected: Span):
    """The honorific in "Mr Blair" is kept; title stripping stops at the honorific."""
    tokens = _tokens(_doc(_intrans(words)))
    head = len(words) - 1

    span = proper_name_span(_proper(tokens, 0, (0, len(words)), head), tokens, TITLES)

    assert span == expected
    assert _word_at(tokens, span[0]) in {"mr", "mr."}


def _word_at(tokens: Sequence[TextAnnotation], i: int) -> str:
    return tokens[i].content.lower()


def _cluster(*mentions: SieveMention) -> MentionCluster:
    return MentionCluster(mentions=list(mentions))


def test_ac2_cluster_name_equal_frequency_full_names_go_to_the_earliest():
    """``Tony Blair spoke . Gordon Brown smiled .``: two full names seen once each -> the earlier one."""
    gordon_brown = [W("Gordon", "PROPN"), W("Brown", "PROPN")]
    tokens = _tokens(_doc(_intrans(TONY_BLAIR), _intrans(gordon_brown, "smiled")))
    first = _proper(tokens, 0, (0, 2), 1)
    second = _proper(tokens, 1, (4, 6), 5)

    for order in [(first, second), (second, first)]:
        name = cluster_name(_cluster(*order), tokens, TITLES)
        assert name == ClusterName(0, 2, first)


def test_ac2_cluster_name_a_more_frequent_full_name_beats_an_earlier_one():
    """``Tony Blair spoke . Gordon Brown smiled . Gordon Brown waved .``: "Gordon Brown" (twice) wins."""
    gordon_brown = [W("Gordon", "PROPN"), W("Brown", "PROPN")]
    tokens = _tokens(
        _doc(_intrans(TONY_BLAIR), _intrans(gordon_brown, "smiled"), _intrans(gordon_brown, "waved")),
    )
    tony = _proper(tokens, 0, (0, 2), 1)
    brown_1 = _proper(tokens, 1, (4, 6), 5)
    brown_2 = _proper(tokens, 2, (8, 10), 9)

    name = cluster_name(_cluster(tony, brown_1, brown_2), tokens, TITLES)

    assert name == ClusterName(4, 6, brown_1)


def _two_padded_tony_blairs() -> list[TextAnnotation]:
    """``Prime Minister Tony Blair spoke . even Tony Blair smiled .``

    Prime Minister Tony Blair (0, 4) -> name (2, 4); even Tony Blair (6, 9) -> name (7, 9).
    """
    even_tony_blair = [W("even", "ADV"), W("Tony", "PROPN"), W("Blair", "PROPN")]
    return _tokens(_doc(_intrans(PRIME_MINISTER_TONY_BLAIR), _intrans(even_tony_blair, "smiled")))


def test_ac3_cluster_name_prefers_an_existing_trimmed_span_over_a_padded_fallback():
    """Both mentions are named "Tony Blair" (same frequency); only (7, 9) carries an entity, so it beats the earlier
    mention, which would fall back to its padded span (0, 4)."""
    tokens = _two_padded_tony_blairs()
    padded = _proper(tokens, 0, (0, 4), 3)
    even = _proper(tokens, 1, (6, 9), 8)
    assert proper_name_span(padded, tokens, TITLES) == (2, 4)
    assert proper_name_span(even, tokens, TITLES) == (7, 9)

    name = cluster_name(_cluster(padded, even), tokens, TITLES, entity_spans=[(7, 9)])

    assert name == ClusterName(7, 9, even)


def test_ac3_cluster_name_without_an_existing_trimmed_span_falls_back_to_the_earliest_padded_span():
    tokens = _two_padded_tony_blairs()
    padded = _proper(tokens, 0, (0, 4), 3)
    even = _proper(tokens, 1, (6, 9), 8)

    name = cluster_name(_cluster(padded, even), tokens, TITLES)

    assert name == ClusterName(0, 4, padded)
    assert (name.start, name.end) != (2, 4), "a trimmed span with no entity or member was used"


def test_ac3_cluster_name_ignores_a_trimmed_entity_span_that_belongs_to_another_cluster():
    tokens = _two_padded_tony_blairs()
    padded = _proper(tokens, 0, (0, 4), 3)
    even = _proper(tokens, 1, (6, 9), 8)

    name = cluster_name(_cluster(padded, even), tokens, TITLES, entity_spans=[(7, 9)], clustered_spans=[(7, 9)])

    assert name == ClusterName(0, 4, padded)


def test_ac3_cluster_name_uses_a_trimmed_span_that_is_a_member_mention():
    """A member mention covering the trimmed name exactly makes it usable without any entity annotation."""
    tokens = _two_padded_tony_blairs()
    padded = _proper(tokens, 0, (0, 4), 3)
    bare = _proper(tokens, 1, (2, 4), 3)

    name = cluster_name(_cluster(padded, bare), tokens, TITLES)

    assert name.span == (2, 4)
