"""Story 114: ``HybridCorefPipeline`` unifies the Stanford sieve, the neural semantic ranker and Cluster-Aware Hobbs.

Interface under test (approved design):

- ``neural_semantic_pass(state, document, ranker, *, max_antecedents=50) -> None`` (``sieve_neural.py``; the
  ``lang3s.nlp.pipeline.coref`` package re-exports nothing). Anaphors are non-pronoun mentions whose cluster is still
  a singleton. Candidates are the clusters of earlier non-pronoun mentions. Each candidate cluster is scored with
  cluster-enriched features (its canonical mention's features with the mean embedding of its members) through
  ``ranker.batch_predict(m_dict, c_dict, distances)`` and compared with ``ranker.dummy_score`` (shape ``[1]``). The
  best candidate merges only when its score beats the dummy score and ``CorefState.can_merge`` allows it. Since story
  130 the pass reads the anaphor's own ``ranker.no_antecedent_scores(m_dict)``; the fake ranker returns its dummy
  score there, so these tests keep their meaning.
- ``HybridCorefPipeline(ranker=None, stages=("sieve", "neural", "hobbs"))`` (``hybrid.py``, not re-exported by
  the package) with ``.stages`` and ``.run(document)``. On one shared ``CorefState`` it runs, in this fixed order:
  ``speaker_discourse_pass``, ``exact_string_match``, ``relaxed_exact_string_match``, ``appositive_match``,
  ``predicate_nominative_match``, ``role_appositive_match``, ``acronym_match``, ``demonym_match``,
  ``strict_head_match``, ``proper_head_noun_match``, ``relaxed_head_match`` (stage ``sieve``),
  ``neural_semantic_pass`` (stage ``neural``, skipped without a ranker), ``hobbs_pronoun_pass`` (stage ``hobbs``),
  then one finalization. **The stage-ordering tests assume every pass is called through its module-level name**: since
  story 129 the sieve stage runs through ``run_sieve_stage`` in ``neural_examples`` (so
  ``monkeypatch.setattr(neural_examples, "exact_string_match", recorder)`` must intercept the call), while the neural
  and Hobbs passes are looked up in ``_hybrid``.
- ``HybridCorefPipeline.load(device="cpu", stages=...)`` reads ``config.models_dir / "coref.pt"``. Without it, it logs a
  warning and returns a ranker-less pipeline whose effective ``stages`` drop ``"neural"``.
- ``_hybrid.get_hybrid_coref_pipeline()`` is a thread-safe singleton built by ``HybridCorefPipeline.load()``, cached
  in the module global ``_hybrid._hybrid_pipeline`` (tests reset it to ``None``).
- Finalization stamps ``Metadata.COREF``/``Metadata.COREF_TEXT`` of each multi-mention cluster's canonical entity on the
  other members' entity annotations (created when missing, source ``coref@<package version>``) and on pronoun tokens,
  and clears the ``document.text`` caches.
- ``coref_pipeline_step(docs, tasks=None)`` calls ``get_hybrid_coref_pipeline().run(doc.document)`` per document;
  ``coref_pipeline_step.warmup`` preloads the hybrid pipeline.

Documents are hand-built (no spaCy model, no ``coref.pt``) with one-hot token embeddings, the gender lexicon is a tiny
in-memory one, and the neural ranker is a fake whose scores the test controls. The end-to-end checks reuse the
installed ``en_core_web_sm`` like ``test_hobbs_coref.py``. Nothing is downloaded and no GPU is used.
"""

from __future__ import annotations

import importlib
import importlib.metadata
import inspect
import logging
import threading
import time
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import numpy as np
import pytest
import torch

from lang3s.core import config
from lang3s.nlp.embedding import EmbeddingResult
from lang3s.nlp.pipeline.core import _assign_document_embeddings  # pyright: ignore[reportPrivateUsage]
from lang3s.nlp.pipeline.coref import hybrid as _hybrid
from lang3s.nlp.pipeline.coref import mention_gender as _mention_gender
from lang3s.nlp.pipeline.coref import pipeline_step as _pipeline_step
from lang3s.nlp.pipeline.coref.gender_lexicon import GenderLexicon
from lang3s.nlp.pipeline.coref.hybrid import HybridCorefPipeline
from lang3s.nlp.pipeline.coref.pipeline_step import coref_pipeline_step
from lang3s.nlp.pipeline.coref.ranker import FastCorefRanker
from lang3s.nlp.pipeline.coref.sieve_mentions import SieveMention, extract_sieve_mentions
from lang3s.nlp.pipeline.coref.sieve_neural import neural_semantic_pass
from lang3s.nlp.pipeline.coref.sieve_passes import exact_string_match
from lang3s.nlp.pipeline.coref.sieve_state import CorefState
from lang3s.nlp.pipeline.typedefs import PipelineDocument
from lang3s.nlp.schema import AnnotationTypes, Document, Metadata

Span = tuple[int, int]
DIM = config.semantic_embedding_dimension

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
    """Build a Document; ``entities`` are ``(start, end, value)`` and ``noun_chunks`` ``(start, end)`` token offsets.

    Token ``i`` has the one-hot embedding ``e_i`` and every span annotation the mean of its tokens' embeddings, so the
    fake ranker can tell mentions apart by the dimensions their embeddings cover.
    """
    flat = [t for sent in sentences for t in sent]
    assert len(flat) < DIM
    text = " ".join(t.text for t in flat)
    doc = Document.create_text_document(
        document_id="doc-hybrid-coref",
        document_title="Hybrid coref",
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
    """A word of a noun phrase: its text, coarse POS and optional entity label."""

    text: str
    pos: str = "NOUN"
    ent: str | None = None


TAGS = {"DET": "DT", "PROPN": "NNP", "NOUN": "NN", "ADJ": "JJ", "PRON": "PRP"}
MODIFIER_DEPS = {"DET": "det", "ADJ": "amod"}
NOMINAL_DEPS = frozenset({"nsubj", "dobj", "pobj"})
SAY = {Metadata.LEMMA: "say"}


def _np(words: Sequence[W], *, at: int, head: int, dep: str) -> list[Tok]:
    """``words`` placed at sentence-local index ``at``; modifiers attach to the last word, which goes to ``head``."""
    last = at + len(words) - 1
    toks: list[Tok] = []
    for i, w in enumerate(words):
        meta: dict[str, Any] = {} if w.ent is None else {Metadata.ENT_TYPE: w.ent}
        if at + i == last:
            toks.append(Tok(w.text, w.pos, TAGS[w.pos], dep, head, meta))
        else:
            toks.append(Tok(w.text, w.pos, TAGS[w.pos], MODIFIER_DEPS.get(w.pos, "compound"), last, meta))
    return toks


def _intrans(subject: Sequence[W], verb: str = "spoke") -> list[Tok]:
    """``<subject> <verb> .``"""
    n = len(subject)
    return [
        *_np(subject, at=0, head=n, dep="nsubj"),
        Tok(verb, "VERB", "VBD", "ROOT"),
        Tok(".", "PUNCT", ".", "punct", n),
    ]


def _trans(subject: Sequence[W], obj: Sequence[W], verb: str = "sued") -> list[Tok]:
    """``<subject> <verb> <obj> .``"""
    n = len(subject)
    return [
        *_np(subject, at=0, head=n, dep="nsubj"),
        Tok(verb, "VERB", "VBD", "ROOT"),
        *_np(obj, at=n + 1, head=n, dep="dobj"),
        Tok(".", "PUNCT", ".", "punct", n),
    ]


def _pronoun(text: str, verb: str = "left") -> list[Tok]:
    """``<Pronoun> <verb> .``"""
    return [Tok(text, "PRON", "PRP", "nsubj", 1), Tok(verb, "VERB", "VBD", "ROOT"), Tok(".", "PUNCT", ".", "punct", 1)]


def _quoted_i(speaker: str) -> list[Tok]:
    """``" I resigned , " <speaker> said .``"""
    return [
        Tok('"', "PUNCT", "``", "punct", 6),
        Tok("I", "PRON", "PRP", "nsubj", 2),
        Tok("resigned", "VERB", "VBD", "ccomp", 6),
        Tok(",", "PUNCT", ",", "punct", 2),
        Tok('"', "PUNCT", "''", "punct", 6),
        Tok(speaker, "PROPN", "NNP", "nsubj", 6, {Metadata.ENT_TYPE: "PERSON"}),
        Tok("said", "VERB", "VBD", "ROOT", None, dict(SAY)),
        Tok(".", "PUNCT", ".", "punct", 6),
    ]


def _entity_runs(sentences: list[list[Tok]]) -> list[tuple[int, int, str]]:
    """Entities for every maximal run of tokens in one sentence carrying the same ``ENT_TYPE``."""
    runs: list[tuple[int, int, str]] = []
    offset = 0
    for sent in sentences:
        current: tuple[int, str] | None = None
        for local, tok in enumerate([*sent, None]):
            label = tok.meta.get(Metadata.ENT_TYPE) if tok is not None else None
            if current is not None and label != current[1]:
                runs.append((offset + current[0], offset + local, current[1]))
                current = None
            if label is not None and current is None:
                current = (local, label)
        offset += len(sent)
    return runs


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


def _doc(*sentences: list[Tok], entities: Sequence[tuple[int, int, str]] | None = None) -> Document:
    """A document with entities for every ``ENT_TYPE`` run (unless given) and noun chunks for nominal arguments."""
    sents = list(sentences)
    doc = _build(sents, entities=_entity_runs(sents) if entities is None else entities, noun_chunks=_chunks(sents))
    _LIVE_DOCUMENTS.append(doc)
    return doc


@pytest.fixture(autouse=True)
def lexicon(monkeypatch: pytest.MonkeyPatch) -> Iterator[GenderLexicon]:
    """A tiny in-memory lexicon so the bundled data is never read."""
    lex = GenderLexicon(
        data={
            "given_names": {
                "john": [10, 0, 0, 0],
                "bill": [10, 0, 0, 0],
                "mary": [0, 10, 0, 0],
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
JOHN_SMITH = [W("John", "PROPN", "PERSON"), W("Smith", "PROPN", "PERSON")]
SMITH = [W("Smith", "PROPN", "PERSON")]
BILL_JONES = [W("Bill", "PROPN", "PERSON"), W("Jones", "PROPN", "PERSON")]
JOHN = [W("John", "PROPN", "PERSON")]
MARY = [W("Mary", "PROPN", "PERSON")]
APPLE = [W("Apple", "PROPN", "ORG")]
SAMSUNG = [W("Samsung", "PROPN", "ORG")]
ACME = [W("Acme", "PROPN", "ORG")]
THE_TECH_GIANT = [W("The", "DET"), W("tech"), W("giant")]
THE_BANK = [W("The", "DET"), W("bank")]


def _john_smith_smith_he() -> Document:
    """``John Smith spoke . Smith smiled . He left .``: John Smith (0, 2), Smith (4, 5), He (7, 8)."""
    return _doc(_intrans(JOHN_SMITH, "spoke"), _intrans(SMITH, "smiled"), _pronoun("He"))


def _apple_tech_giant() -> Document:
    """``Apple sued Samsung . The tech giant won .``: Apple (0, 1), Samsung (2, 3), The tech giant (4, 7)."""
    return _doc(_trans(APPLE, SAMSUNG), _intrans(THE_TECH_GIANT, "won"))


# --------------------------------------------------------------------------------------------------------------------
# State helpers
# --------------------------------------------------------------------------------------------------------------------


def _state(doc: Document) -> CorefState:
    return CorefState(extract_sieve_mentions(doc))


def _mention(state: CorefState, span: Span) -> SieveMention:
    matches = [m for m in state.mentions if (m.start, m.end) == span]
    assert len(matches) == 1, (
        f"expected one mention at {span}, got {[(m.start, m.end, m.text) for m in state.mentions]}"
    )
    return matches[0]


def _same(state: CorefState, a: Span, b: Span) -> bool:
    return state.find(_mention(state, a).index) == state.find(_mention(state, b).index)


def _singleton(state: CorefState, span: Span) -> bool:
    return len(state.cluster_of(_mention(state, span).index).mentions) == 1


def _entity_at(doc: Document, span: Span) -> list[Any]:
    return [e for e in doc.text.entities if (e.start, e.end) == span]


def _the_entity_at(doc: Document, span: Span) -> Any:
    found = _entity_at(doc, span)
    assert len(found) == 1, f"expected one entity at {span}, got {[(e.start, e.end, e.content) for e in found]}"
    return found[0]


def _installed_version() -> str:
    return importlib.metadata.version("lang3s-nlp")


# --------------------------------------------------------------------------------------------------------------------
# Fake neural ranker
# --------------------------------------------------------------------------------------------------------------------

# A link is (anaphor dims, candidate dims): the pair scores ``link_score`` when the anaphor embedding is non-zero on
# every anaphor dim and the candidate embedding is non-zero on every candidate dim. Every other pair scores ``LOW``.
Link = tuple[tuple[int, ...], tuple[int, ...]]
LOW = -5.0


class FakeRanker:
    """Stands in for ``FastCorefRanker``: scores pairs by which one-hot token dimensions their embeddings cover."""

    def __init__(self, links: Sequence[Link] = (), *, dummy: float = 0.0, link_score: float = 5.0) -> None:
        self.links = list(links)
        self.dummy_score = torch.tensor([dummy])
        self.link_score = link_score
        self.max_distance_bins = 10
        self.device = "cpu"
        self.calls = 0

    def eval(self) -> FakeRanker:
        return self

    def batch_predict(
        self, m_dict: dict[str, torch.Tensor], c_dict: dict[str, torch.Tensor], distances: torch.Tensor
    ) -> torch.Tensor:
        self.calls += 1
        m, c = m_dict["emb"], c_dict["emb"]
        assert m.shape == c.shape
        assert m.shape[1] == DIM
        assert distances.shape == (m.shape[0],)
        assert int(distances.min()) >= 0 and int(distances.max()) < self.max_distance_bins
        scores = torch.full((m.shape[0],), LOW)
        for anaphor_dims, candidate_dims in self.links:
            hit = torch.ones(m.shape[0], dtype=torch.bool)
            for d in anaphor_dims:
                hit &= m[:, d] > 0
            for d in candidate_dims:
                hit &= c[:, d] > 0
            scores = torch.where(hit, torch.tensor(self.link_score), scores)
        return scores

    def no_antecedent_scores(self, m_dict: dict[str, torch.Tensor]) -> torch.Tensor:
        """Story 130: the pass compares against each anaphor's own no-antecedent score (here the dummy score)."""
        return self.dummy_score.expand(m_dict["emb"].shape[0])


def _ranker(*links: Link, **kwargs: Any) -> Any:
    """A ``FakeRanker`` typed as ``Any`` so it can stand in for ``FastCorefRanker``."""
    return FakeRanker(links, **kwargs)


# "The tech giant" is tokens 4-6 and "Apple" token 0 in ``_apple_tech_giant``.
GIANT_TO_APPLE: Link = ((6,), (0,))


# ====================================================================================================================
# AC1: precision-ranked passes over one shared CorefState
# ====================================================================================================================

SIEVE_ORDER = [
    "speaker_discourse_pass",
    "exact_string_match",
    "relaxed_exact_string_match",
    "appositive_match",
    "predicate_nominative_match",
    "role_appositive_match",
    "acronym_match",
    "demonym_match",
    "strict_head_match",
    "proper_head_noun_match",
    "relaxed_head_match",
]
ALL_ORDER = [*SIEVE_ORDER, "neural_semantic_pass", "hobbs_pronoun_pass"]


@dataclass
class Recorded:
    name: str
    args: tuple[Any, ...]
    kwargs: dict[str, Any]


@pytest.fixture
def recorder(monkeypatch: pytest.MonkeyPatch) -> list[Recorded]:
    """Replace every pass ``_hybrid`` calls (looked up by module-level name) with a recorder; returns the call log."""
    calls: list[Recorded] = []

    def make(name: str) -> Callable[..., None]:
        def record(*args: Any, **kwargs: Any) -> None:
            calls.append(Recorded(name, args, kwargs))

        return record

    # Story 129: the sieve stage runs through ``run_sieve_stage`` in ``neural_examples``, which looks every sieve pass
    # up by its module-level name there; the neural and Hobbs passes are still looked up in ``_hybrid``.
    neural_examples = importlib.import_module("lang3s.nlp.pipeline.coref.neural_examples")
    for name in SIEVE_ORDER:
        monkeypatch.setattr(neural_examples, name, make(name))
    for name in ("neural_semantic_pass", "hobbs_pronoun_pass"):
        monkeypatch.setattr(_hybrid, name, make(name))
    return calls


def _state_arg(call: Recorded) -> Any:
    return call.args[0] if call.args else call.kwargs["state"]


def _ranker_arg(call: Recorded) -> Any:
    return call.args[2] if len(call.args) > 2 else call.kwargs["ranker"]


def test_ac1_default_pipeline_runs_every_pass_in_precision_order(recorder: list[Recorded]):
    ranker = _ranker()
    HybridCorefPipeline(ranker=ranker).run(_john_smith_smith_he())

    assert [c.name for c in recorder] == ALL_ORDER


def test_ac1_every_pass_receives_the_same_coref_state(recorder: list[Recorded]):
    doc = _john_smith_smith_he()
    HybridCorefPipeline(ranker=_ranker()).run(doc)

    states = [_state_arg(c) for c in recorder]
    assert len(states) == len(ALL_ORDER)
    assert isinstance(states[0], CorefState)
    assert all(s is states[0] for s in states)
    assert [(m.start, m.end) for m in states[0].mentions] == [(m.start, m.end) for m in extract_sieve_mentions(doc)]


def test_ac1_document_passes_and_the_neural_pass_get_the_document_and_ranker(recorder: list[Recorded]):
    doc = _john_smith_smith_he()
    ranker = _ranker()
    HybridCorefPipeline(ranker=ranker).run(doc)

    by_name = {c.name: c for c in recorder}
    for name in ("speaker_discourse_pass", "hobbs_pronoun_pass", "neural_semantic_pass"):
        call = by_name[name]
        document = call.args[1] if len(call.args) > 1 else call.kwargs["document"]
        assert document is doc
    assert _ranker_arg(by_name["neural_semantic_pass"]) is ranker


def test_ac1_stage_order_is_fixed_whatever_order_the_stages_are_given_in(recorder: list[Recorded]):
    HybridCorefPipeline(ranker=_ranker(), stages=("hobbs", "neural", "sieve")).run(_john_smith_smith_he())

    assert [c.name for c in recorder] == ALL_ORDER


def test_ac1_sieve_and_hobbs_links_reinforce_each_other():
    """``John Smith spoke . Smith smiled . He left .``: a head sieve links Smith, then Hobbs links He."""
    doc = _john_smith_smith_he()
    pipeline = HybridCorefPipeline()
    pipeline.run(doc)

    john_smith = _the_entity_at(doc, (0, 2))
    smith = _the_entity_at(doc, (4, 5))
    he = _the_entity_at(doc, (7, 8))
    assert john_smith.get(Metadata.COREF) is None
    assert smith[Metadata.COREF] == john_smith.id
    assert he[Metadata.COREF] == john_smith.id


def test_ac1_the_speaker_pass_runs_as_part_of_the_sieve_stage():
    """``" I resigned , " John said .``: the quoted ``I`` joins its speaker with only the sieve stage enabled."""
    doc = _doc(_quoted_i("John"))
    HybridCorefPipeline(stages=("sieve",)).run(doc)

    john = _the_entity_at(doc, (5, 6))
    assert doc.text.tokens[1][Metadata.COREF] == john.id


# ====================================================================================================================
# AC2: the neural semantic pass
# ====================================================================================================================


def test_ac2_neural_links_a_lexically_dissimilar_alias():
    """``Apple sued Samsung . The tech giant won .``: no sieve links ``The tech giant``; the ranker does."""
    doc = _apple_tech_giant()
    state = _state(doc)
    ranker = _ranker(GIANT_TO_APPLE)

    neural_semantic_pass(state, doc, ranker)

    assert ranker.calls >= 1
    assert _same(state, (4, 7), (0, 1))
    assert not _same(state, (4, 7), (2, 3))
    assert not _same(state, (0, 1), (2, 3))


def test_ac2_no_deterministic_sieve_links_the_alias_without_the_ranker():
    doc = _apple_tech_giant()
    HybridCorefPipeline(ranker=None).run(doc)

    assert all(e.get(Metadata.COREF) is None for e in doc.text.entities)


def test_ac2_pipeline_with_a_mocked_ranker_links_and_stamps_the_alias():
    doc = _apple_tech_giant()
    HybridCorefPipeline(ranker=_ranker(GIANT_TO_APPLE)).run(doc)

    apple = _the_entity_at(doc, (0, 1))
    giant = _the_entity_at(doc, (4, 7))
    assert giant[Metadata.COREF] == apple.id
    assert giant[Metadata.COREF_TEXT] == "APPLE"
    assert giant.value == "ORG"
    assert _the_entity_at(doc, (2, 3)).get(Metadata.COREF) is None


def test_ac2_pipeline_links_the_alias_when_span_embeddings_are_backfilled_from_token_embeddings():
    """Production order: spaCy creates noun chunks and entities before embeddings exist (zero vectors); only then
    ``_assign_document_embeddings`` attaches token embeddings. The noun chunk ``The tech giant`` must end up with its
    tokens' mean embedding so the neural pass can link it to ``Apple``."""
    doc = _apple_tech_giant()
    for annotation in doc.text.annotations:
        if annotation.type_ not in (AnnotationTypes.TOKEN, AnnotationTypes.SENTENCE):
            annotation.embedding = np.zeros(DIM)
    one_hots = [token.embedding.copy() for token in doc.text.tokens]
    for token in doc.text.tokens:
        token.embedding = np.zeros(DIM)
    word_embeddings: list[np.ndarray] = []
    for sentence in doc.text.sentences:
        sentence[Metadata.WEIGHT] = 1
        word_embeddings.append(np.stack(one_hots[sentence.start : sentence.end]))
    result = EmbeddingResult(
        word_embeddings=word_embeddings,
        sentence_embeddings=[_span_embedding(s.start, s.end) for s in doc.text.sentences],
        token_embeddings=[],
        mapping=[],
    )

    _assign_document_embeddings(doc, result)
    giant_chunk = next(a for a in doc.text.noun_chunks if (a.start, a.end) == (4, 7))
    assert np.any(giant_chunk.embedding), "the noun chunk still has a zero embedding after the back-fill"

    HybridCorefPipeline(ranker=_ranker(GIANT_TO_APPLE)).run(doc)

    apple = _the_entity_at(doc, (0, 1))
    giant = _the_entity_at(doc, (4, 7))
    assert giant[Metadata.COREF] == apple.id


def test_ac2_neural_stage_can_be_ablated_even_with_a_ranker():
    doc = _apple_tech_giant()
    ranker = _ranker(GIANT_TO_APPLE)
    HybridCorefPipeline(ranker=ranker, stages=("sieve", "hobbs")).run(doc)

    assert ranker.calls == 0
    assert all(e.get(Metadata.COREF) is None for e in doc.text.entities)


@pytest.mark.parametrize("link_score", [0.0, -1.0], ids=["equal-to-dummy", "below-dummy"])
def test_ac2_neural_does_not_link_unless_the_score_beats_the_dummy_score(link_score: float):
    doc = _apple_tech_giant()
    state = _state(doc)

    neural_semantic_pass(state, doc, _ranker(GIANT_TO_APPLE, dummy=0.0, link_score=link_score))

    assert all(len(c.mentions) == 1 for c in state.clusters())


def test_ac2_neural_compares_against_the_rankers_dummy_score():
    doc = _apple_tech_giant()
    state = _state(doc)

    neural_semantic_pass(state, doc, _ranker(GIANT_TO_APPLE, dummy=7.0, link_score=5.0))

    assert all(len(c.mentions) == 1 for c in state.clusters())


def test_ac2_neural_picks_the_best_scoring_candidate():
    """Both ``Apple`` and ``Samsung`` beat the dummy score; the higher-scoring ``Samsung`` wins."""
    doc = _apple_tech_giant()
    state = _state(doc)

    class Ranked(FakeRanker):
        def batch_predict(self, m_dict, c_dict, distances):  # type: ignore[override]
            m, c = m_dict["emb"], c_dict["emb"]
            giant = m[:, 6] > 0
            scores = torch.full((m.shape[0],), LOW)
            scores = torch.where(giant & (c[:, 0] > 0), torch.tensor(2.0), scores)
            return torch.where(giant & (c[:, 2] > 0), torch.tensor(3.0), scores)

    neural_semantic_pass(state, doc, cast(Any, Ranked()))

    assert _same(state, (4, 7), (2, 3))
    assert not _same(state, (4, 7), (0, 1))


def test_ac2_neural_obeys_the_gender_guard():
    """``John spoke . Mary smiled .``: the ranker links them, but ``Masc`` and ``Fem`` clusters never merge."""
    doc = _doc(_intrans(JOHN, "spoke"), _intrans(MARY, "smiled"))
    state = _state(doc)

    neural_semantic_pass(state, doc, _ranker(((3,), (0,))))

    assert not _same(state, (3, 4), (0, 1))


def test_ac2_neural_obeys_the_distinct_person_name_guard():
    """``John Smith spoke . Bill Jones smiled .``: two male people with no shared name word never merge."""
    doc = _doc(_intrans(JOHN_SMITH, "spoke"), _intrans(BILL_JONES, "smiled"))
    state = _state(doc)

    neural_semantic_pass(state, doc, _ranker(((5,), (1,))))

    assert not _same(state, (4, 6), (0, 2))


def test_ac2_neural_never_relinks_a_mention_an_earlier_sieve_linked():
    """``Acme sued Samsung . Acme won .``: exact match links both ``Acme``; the second never moves to ``Samsung``."""
    doc = _doc(_trans(ACME, SAMSUNG), _intrans(ACME, "won"))
    state = _state(doc)
    exact_string_match(state)
    assert _same(state, (0, 1), (4, 5))

    neural_semantic_pass(state, doc, _ranker(((4,), (2,))))

    assert _same(state, (0, 1), (4, 5))
    assert not _same(state, (4, 5), (2, 3))


def test_ac2_neural_in_the_pipeline_keeps_sieve_links_intact():
    doc = _doc(_trans(ACME, SAMSUNG), _intrans(ACME, "won"))
    HybridCorefPipeline(ranker=_ranker(((4,), (2,)))).run(doc)

    first, second = _the_entity_at(doc, (0, 1)), _the_entity_at(doc, (4, 5))
    assert second[Metadata.COREF] == first.id
    assert _the_entity_at(doc, (2, 3)).get(Metadata.COREF) is None


def test_ac2_neural_scores_candidate_clusters_with_their_members_mean_embedding():
    """``Apple sued Samsung . Apple won . The tech giant grew .``: the candidate cluster {Apple, Apple} must carry
    both members' embedding dimensions, so the fake only links when cluster-enriched features are used."""
    doc = _doc(_trans(APPLE, SAMSUNG), _intrans(APPLE, "won"), _intrans(THE_TECH_GIANT, "grew"))
    state = _state(doc)
    exact_string_match(state)
    assert _same(state, (0, 1), (4, 5))

    neural_semantic_pass(state, doc, _ranker(((9,), (0, 4))))

    assert _same(state, (7, 10), (0, 1))


def test_ac2_pronouns_are_never_neural_anaphors():
    """``Apple sued Samsung . It grew .``: the ranker links ``It`` to ``Apple`` but pronouns are left to Hobbs."""
    doc = _doc(_trans(APPLE, SAMSUNG), _pronoun("It", "grew"))
    state = _state(doc)

    neural_semantic_pass(state, doc, _ranker(((4,), (0,))))

    assert _singleton(state, (4, 5))


def test_ac2_pronouns_are_never_neural_candidates():
    """``He waved . The tech giant won .``: the ranker links ``The tech giant`` to ``He`` but pronouns are no
    candidates."""
    doc = _doc(_pronoun("He", "waved"), _intrans(THE_TECH_GIANT, "won"))
    state = _state(doc)

    neural_semantic_pass(state, doc, _ranker(((5,), (0,))))

    assert _singleton(state, (3, 6))
    assert _singleton(state, (0, 1))


def test_ac2_neural_on_a_document_without_candidates_does_nothing():
    doc = _doc(_intrans(APPLE, "won"))
    state = _state(doc)

    neural_semantic_pass(state, doc, _ranker(((0,), (0,))))

    assert all(len(c.mentions) == 1 for c in state.clusters())


# ====================================================================================================================
# AC3: configurable stages
# ====================================================================================================================


def test_ac3_default_stages_are_all_three():
    assert HybridCorefPipeline(ranker=_ranker()).stages == ("sieve", "neural", "hobbs")


@pytest.mark.parametrize(
    ("stages", "expected"),
    [
        (("sieve",), SIEVE_ORDER),
        (("neural",), ["neural_semantic_pass"]),
        (("hobbs",), ["hobbs_pronoun_pass"]),
        (("sieve", "neural"), [*SIEVE_ORDER, "neural_semantic_pass"]),
        (("sieve", "hobbs"), [*SIEVE_ORDER, "hobbs_pronoun_pass"]),
        (("neural", "hobbs"), ["neural_semantic_pass", "hobbs_pronoun_pass"]),
        (("sieve", "neural", "hobbs"), ALL_ORDER),
    ],
)
def test_ac3_each_stage_subset_runs_only_its_passes(
    recorder: list[Recorded], stages: tuple[str, ...], expected: list[str]
):
    HybridCorefPipeline(ranker=_ranker(), stages=stages).run(_john_smith_smith_he())

    assert [c.name for c in recorder] == expected


def test_ac3_stages_accept_any_collection(recorder: list[Recorded]):
    pipeline = HybridCorefPipeline(ranker=_ranker(), stages=["hobbs"])
    pipeline.run(_john_smith_smith_he())

    assert [c.name for c in recorder] == ["hobbs_pronoun_pass"]
    assert pipeline.stages == ("hobbs",)


def test_ac3_neural_stage_is_skipped_without_a_ranker(recorder: list[Recorded]):
    HybridCorefPipeline(ranker=None).run(_john_smith_smith_he())

    assert [c.name for c in recorder] == [*SIEVE_ORDER, "hobbs_pronoun_pass"]


def test_ac3_sieve_only_leaves_pronouns_unlinked():
    doc = _john_smith_smith_he()
    HybridCorefPipeline(stages=("sieve",)).run(doc)

    john_smith = _the_entity_at(doc, (0, 2))
    assert _the_entity_at(doc, (4, 5))[Metadata.COREF] == john_smith.id
    assert not [e for e in _entity_at(doc, (7, 8)) if e.get(Metadata.COREF) is not None]
    assert doc.text.tokens[7].get(Metadata.COREF) is None


def test_ac3_hobbs_only_links_the_pronoun_but_not_the_shortened_name():
    doc = _john_smith_smith_he()
    HybridCorefPipeline(stages=("hobbs",)).run(doc)

    smith = _the_entity_at(doc, (4, 5))
    assert smith.get(Metadata.COREF) is None
    assert _the_entity_at(doc, (0, 2)).get(Metadata.COREF) is None
    assert _the_entity_at(doc, (7, 8))[Metadata.COREF] == smith.id
    assert doc.text.tokens[7][Metadata.COREF] == smith.id


@pytest.mark.parametrize("stages", [(), [], ("sieve", "coref"), ("unknown",), ("Sieve",)])
def test_ac3_empty_or_unknown_stages_raise_value_error(stages: Any):
    with pytest.raises(ValueError):
        HybridCorefPipeline(stages=stages)


# ====================================================================================================================
# AC4: missing checkpoint degrades to the deterministic stages
# ====================================================================================================================


@pytest.fixture
def empty_models_dir(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    """Point ``config.root_dir`` at an empty directory so ``config.models_dir / "coref.pt"`` is missing."""
    monkeypatch.setattr(config, "root_dir", tmp_path)
    assert not (config.models_dir / "coref.pt").exists()
    return config.models_dir


def _coref_warnings(caplog: pytest.LogCaptureFixture) -> list[logging.LogRecord]:
    return [r for r in caplog.records if r.levelno == logging.WARNING and "coref" in r.getMessage().lower()]


def test_ac4_missing_checkpoint_logs_a_warning_and_drops_the_neural_stage(
    empty_models_dir: Path, caplog: pytest.LogCaptureFixture
):
    caplog.set_level(logging.DEBUG)

    pipeline = HybridCorefPipeline.load(path=empty_models_dir / "coref.pt")

    assert _coref_warnings(caplog), "loading without coref.pt must log a warning"
    assert pipeline.stages == ("sieve", "hobbs")


def test_ac4_missing_checkpoint_pipeline_still_resolves_coreference(empty_models_dir: Path):
    doc = _john_smith_smith_he()
    HybridCorefPipeline.load(path=empty_models_dir / "coref.pt").run(doc)

    john_smith = _the_entity_at(doc, (0, 2))
    assert _the_entity_at(doc, (4, 5))[Metadata.COREF] == john_smith.id
    assert _the_entity_at(doc, (7, 8))[Metadata.COREF] == john_smith.id


def test_ac4_missing_checkpoint_with_explicit_stages_keeps_only_the_deterministic_ones(empty_models_dir: Path):
    assert HybridCorefPipeline.load(stages=("neural", "hobbs"), path=empty_models_dir / "coref.pt").stages == ("hobbs",)


def test_ac4_missing_checkpoint_with_only_the_neural_stage_runs_nothing_but_does_not_crash(
    empty_models_dir: Path, caplog: pytest.LogCaptureFixture
):
    caplog.set_level(logging.DEBUG)
    pipeline = HybridCorefPipeline.load(stages=("neural",), path=empty_models_dir / "coref.pt")
    doc = _john_smith_smith_he()

    pipeline.run(doc)

    assert _coref_warnings(caplog)
    assert pipeline.stages == ()
    assert all(e.get(Metadata.COREF) is None for e in doc.text.entities)


def test_ac4_present_checkpoint_loads_the_ranker_and_keeps_the_neural_stage(
    empty_models_dir: Path, caplog: pytest.LogCaptureFixture
):
    caplog.set_level(logging.DEBUG)
    # Story 130: a checkpoint without ``feature_version`` holds a legacy (version 1) ranker.
    model = FastCorefRanker(embedding_dim=8, hidden_dim=16, max_distance_bins=10, feature_version=1)
    empty_models_dir.mkdir(parents=True, exist_ok=True)
    checkpoint = empty_models_dir / "coref.pt"
    torch.save(
        {
            "embedding_dim": 8,
            "hidden_dim": 16,
            "max_distance_bins": 10,
            "model_state_dict": model.state_dict(),
            # Story 129: a checkpoint without ``example_format`` logs a legacy warning.
            "example_format": "hybrid-v1",
        },
        checkpoint,
    )

    pipeline = HybridCorefPipeline.load(path=checkpoint)

    assert pipeline.stages == ("sieve", "neural", "hobbs")
    assert not _coref_warnings(caplog)


@pytest.fixture
def fresh_singleton(monkeypatch: pytest.MonkeyPatch, empty_models_dir: Path) -> None:
    """Reset the cached hybrid pipeline (assumed module global ``_hybrid._hybrid_pipeline``)."""
    monkeypatch.setattr(_hybrid, "_hybrid_pipeline", None)
    monkeypatch.setattr(
        _hybrid.FastCorefBackend,
        "load",
        classmethod(lambda cls, model_name="biu-nlp/f-coref", device="cpu": None),
    )


def test_ac4_shared_pipeline_is_built_once_and_cached(fresh_singleton: None):
    first = _hybrid.get_hybrid_coref_pipeline()
    second = _hybrid.get_hybrid_coref_pipeline()

    assert isinstance(first, HybridCorefPipeline)
    assert first is second
    assert first.stages == ("sieve", "hobbs")


def test_ac4_shared_pipeline_is_built_once_under_concurrent_access(
    fresh_singleton: None, monkeypatch: pytest.MonkeyPatch
):
    built: list[HybridCorefPipeline] = []

    def slow_load(*args: Any, **kwargs: Any) -> HybridCorefPipeline:
        time.sleep(0.05)
        pipeline = HybridCorefPipeline()
        built.append(pipeline)
        return pipeline

    monkeypatch.setattr(HybridCorefPipeline, "load", staticmethod(slow_load))
    results: list[HybridCorefPipeline] = []
    threads = [threading.Thread(target=lambda: results.append(_hybrid.get_hybrid_coref_pipeline())) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=10)

    assert len(built) == 1
    assert len(results) == 8
    assert all(r is built[0] for r in results)


# ====================================================================================================================
# AC5: one finalization pass
# ====================================================================================================================


def test_ac5_existing_entities_get_the_canonical_stamps():
    doc = _john_smith_smith_he()
    HybridCorefPipeline().run(doc)

    john_smith = _the_entity_at(doc, (0, 2))
    smith = _the_entity_at(doc, (4, 5))
    assert smith[Metadata.COREF] == john_smith.id
    assert smith[Metadata.COREF_TEXT] == "JOHN SMITH"
    assert smith.value == "PERSON"
    assert smith.source == "ner"


def test_ac5_pronouns_get_a_new_entity_and_token_stamps():
    doc = _john_smith_smith_he()
    HybridCorefPipeline().run(doc)

    john_smith = _the_entity_at(doc, (0, 2))
    he = _the_entity_at(doc, (7, 8))
    assert he[Metadata.COREF] == john_smith.id
    assert he[Metadata.COREF_TEXT] == "JOHN SMITH"
    assert he.value == "PERSON"
    assert he.source == f"coref@{_installed_version()}"
    token = doc.text.tokens[7]
    assert token[Metadata.COREF] == john_smith.id
    assert token[Metadata.COREF_TEXT] == "JOHN SMITH"
    assert doc.text.sentences[2].text_with_coref() == "John Smith left ."


def test_ac5_canonical_without_an_entity_gets_a_new_misc_entity():
    """``The bank spoke . The bank smiled .``: no entities; exact match links both noun phrases."""
    doc = _doc(_intrans(THE_BANK, "spoke"), _intrans(THE_BANK, "smiled"))
    assert not doc.text.entities

    HybridCorefPipeline().run(doc)

    canonical = _the_entity_at(doc, (0, 2))
    other = _the_entity_at(doc, (4, 6))
    assert canonical.value == "MISC"
    assert canonical.source == f"coref@{_installed_version()}"
    assert canonical.get(Metadata.COREF) is None
    assert other.value == "MISC"
    assert other.source == f"coref@{_installed_version()}"
    assert other[Metadata.COREF] == canonical.id
    assert other[Metadata.COREF_TEXT] == "THE BANK"


def test_ac5_cluster_type_is_the_most_common_entity_value():
    """``Acme spoke . Acme smiled . Acme left .`` tagged ``ORG``, ``ORG``, ``GPE``: every member becomes ``ORG``."""
    sents = [_intrans(ACME, "spoke"), _intrans(ACME, "smiled"), _intrans(ACME, "left")]
    doc = _doc(*sents, entities=[(0, 1, "ORG"), (3, 4, "ORG"), (6, 7, "GPE")])

    HybridCorefPipeline().run(doc)

    first = _the_entity_at(doc, (0, 1))
    for span in ((3, 4), (6, 7)):
        member = _the_entity_at(doc, span)
        assert member[Metadata.COREF] == first.id
        assert member.value == "ORG"


def test_ac5_an_existing_canonical_entity_with_an_empty_value_gets_the_cluster_type():
    """``Acme spoke . Acme smiled . Acme left .`` tagged ``""``, ``ORG``, ``""``: the first ``Acme`` is the canonical
    mention (same-length proper nouns, earliest wins), and the whole cluster, canonical included, becomes ``ORG``."""
    sents = [_intrans(ACME, "spoke"), _intrans(ACME, "smiled"), _intrans(ACME, "left")]
    doc = _doc(*sents, entities=[(0, 1, ""), (3, 4, "ORG"), (6, 7, "")])

    HybridCorefPipeline().run(doc)

    canonical = _the_entity_at(doc, (0, 1))
    members = [_the_entity_at(doc, span) for span in ((3, 4), (6, 7))]
    assert all(m[Metadata.COREF] == canonical.id for m in members), "precondition: (0, 1) is the canonical entity"
    assert canonical.get(Metadata.COREF) is None
    assert canonical.value == "ORG"
    assert [m.value for m in members] == ["ORG", "ORG"]
    assert {e.value for e in (canonical, *members)} == {"ORG"}


def test_ac5_an_untyped_cluster_with_an_empty_canonical_entity_is_misc_throughout():
    """``Acme spoke . Acme smiled .`` with both entities untyped: no member has a type, so every entity is ``MISC``."""
    doc = _doc(_intrans(ACME, "spoke"), _intrans(ACME, "smiled"), entities=[(0, 1, ""), (3, 4, "")])

    HybridCorefPipeline().run(doc)

    canonical = _the_entity_at(doc, (0, 1))
    other = _the_entity_at(doc, (3, 4))
    assert other[Metadata.COREF] == canonical.id, "precondition: (0, 1) is the canonical entity"
    assert canonical.value == "MISC"
    assert other.value == "MISC"


def test_ac5_singleton_clusters_are_left_untouched():
    """``John Smith spoke . Mary smiled .``: two singletons, so nothing is created or stamped."""
    doc = _doc(_intrans(JOHN_SMITH, "spoke"), _intrans(MARY, "smiled"))
    before = {a.id: (a.type_, a.value, dict(a.metadata_json)) for a in doc.text.annotations}

    HybridCorefPipeline().run(doc)

    after = {a.id: (a.type_, a.value, dict(a.metadata_json)) for a in doc.text.annotations}
    assert after == before


def test_ac5_text_caches_are_cleared():
    doc = _john_smith_smith_he()
    sentence = doc.text.sentences[2]
    assert sentence.entities == []  # populate the sentence's annotation cache before the run

    HybridCorefPipeline().run(doc)

    assert [(e.start, e.end) for e in doc.text.sentences[2].entities] == [(7, 8)]
    assert [(e.start, e.end) for e in sentence.entities] == [(7, 8)]


def test_ac5_finalization_runs_even_with_no_passes(empty_models_dir: Path):
    pipeline = HybridCorefPipeline.load(stages=("neural",), path=empty_models_dir / "coref.pt")
    doc = _doc(_intrans(THE_BANK, "spoke"), _intrans(THE_BANK, "smiled"))

    pipeline.run(doc)

    assert not doc.text.entities


def test_ac5_a_document_without_text_is_a_no_op():
    document = cast(Document, SimpleNamespace(text=None, language="en", metadata_json={"language": "en"}))

    HybridCorefPipeline().run(document)
    HybridCorefPipeline(ranker=_ranker()).run(document)


# --------------------------------------------------------------------------------------------------------------------
# AC5: coref_pipeline_step delegates to the hybrid pipeline
# --------------------------------------------------------------------------------------------------------------------


def _pipeline_doc(doc: Document) -> PipelineDocument:
    return PipelineDocument(
        doc,
        embedding=EmbeddingResult(mapping=[], sentence_embeddings=[], word_embeddings=[], token_embeddings=[]),
    )


class RecordingPipeline:
    def __init__(self) -> None:
        self.documents: list[Document] = []

    def run(self, document: Document) -> None:
        self.documents.append(document)


def test_ac5_pipeline_step_keeps_its_signature():
    params = list(inspect.signature(coref_pipeline_step).parameters.values())

    assert [p.name for p in params] == ["docs", "tasks"]
    assert params[1].default is None


def test_ac5_pipeline_step_runs_the_hybrid_pipeline_on_every_document(monkeypatch: pytest.MonkeyPatch):
    recording = RecordingPipeline()
    calls: list[int] = []

    def get() -> RecordingPipeline:
        calls.append(1)
        return recording

    monkeypatch.setattr(_pipeline_step, "get_hybrid_coref_pipeline", get)
    first, second = _john_smith_smith_he(), _apple_tech_giant()

    coref_pipeline_step([_pipeline_doc(first), _pipeline_doc(second)], tasks=["coref"])

    assert calls
    assert recording.documents == [first, second]


def test_ac5_pipeline_step_with_no_documents_does_nothing(monkeypatch: pytest.MonkeyPatch):
    recording = RecordingPipeline()
    monkeypatch.setattr(_pipeline_step, "get_hybrid_coref_pipeline", lambda: recording)

    coref_pipeline_step([])

    assert recording.documents == []


def test_ac5_pipeline_step_warmup_preloads_the_hybrid_pipeline(monkeypatch: pytest.MonkeyPatch):
    calls: list[int] = []
    monkeypatch.setattr(_pipeline_step, "get_hybrid_coref_pipeline", lambda: calls.append(1) or RecordingPipeline())

    warmup = getattr(coref_pipeline_step, "warmup")
    warmup()

    assert calls == [1]


def test_ac5_pipeline_step_warmup_without_a_checkpoint_does_not_crash(fresh_singleton: None):
    getattr(coref_pipeline_step, "warmup")()

    assert isinstance(_hybrid.get_hybrid_coref_pipeline(), HybridCorefPipeline)


def test_ac5_pipeline_step_end_to_end_on_a_hand_built_document(fresh_singleton: None):
    doc = _john_smith_smith_he()

    coref_pipeline_step([_pipeline_doc(doc)])

    john_smith = _the_entity_at(doc, (0, 2))
    assert _the_entity_at(doc, (4, 5))[Metadata.COREF] == john_smith.id
    assert _the_entity_at(doc, (7, 8))[Metadata.COREF] == john_smith.id


def test_ac5_end_to_end_with_spacy(monkeypatch: pytest.MonkeyPatch):
    """``John entered the room. He opened his laptop.`` parsed by the installed ``en_core_web_sm``, no ranker."""
    from lang3s.nlp.pipeline.spacy import core_nlp

    monkeypatch.setattr(_pipeline_step, "get_hybrid_coref_pipeline", lambda: HybridCorefPipeline())
    doc = Document.create_text_document(
        document_id="doc-hybrid-e2e",
        document_title="Hybrid end to end",
        text_content="John entered the room. He opened his laptop.",
        document_metadata={"language": "en"},
    )
    core_nlp("en", [doc])

    coref_pipeline_step([_pipeline_doc(doc)])

    coref_entities = [e for e in doc.text.entities if e.get(Metadata.COREF) is not None]
    assert sorted(e.content for e in coref_entities) == ["He", "his"]
    for ent in coref_entities:
        assert ent.coref.content == "John"
        assert ent[Metadata.COREF_TEXT] == "JOHN"
        assert ent.source == f"coref@{_installed_version()}"
    assert doc.text.sentences[1].text_with_coref() == "John opened John laptop."
