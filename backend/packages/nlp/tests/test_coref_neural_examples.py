"""Story 129: one shared example builder for the hybrid neural pass and the ``FastCorefRanker`` trainer.

Interface under test (approved design, public module ``lang3s.nlp.pipeline.coref.neural_examples``; the package root
re-exports nothing):

- ``iter_anaphor_examples(state, *, max_antecedents=50, max_distance_bins=10) -> Iterator[AnaphorExample]`` is a lazy
  generator evaluated against the live ``CorefState``. An anaphor is a non-pronoun mention whose cluster is a singleton
  when the generator reaches it. Its candidates are the clusters of earlier non-pronoun mentions in the window of
  ``max_antecedents`` preceding mention positions, excluding its own cluster and clusters ``state.can_merge`` rejects,
  one per root, ordered by root ascending. Candidates without a feature-bearing non-pronoun member are dropped, and an
  anaphor without candidates (or features) is not yielded.
- ``AnaphorExample`` fields: ``anaphor``, ``roots``, ``anaphor_features``, ``candidate_features`` (cluster-enriched:
  canonical-mention features, the members' mean embedding, cluster NER and gender filling unknowns) and ``distances``.
- Distance bucket: the number of non-pronoun mentions strictly between the anaphor and the candidate cluster's nearest
  preceding non-pronoun member (adjacent is 0), capped at ``max_distance_bins - 1``.
- ``batch_anaphor_examples(examples) -> CandidatePairs`` flattens examples to CPU tensors; ``routing`` maps the example
  position to its pair indices.
- ``neural_semantic_pass`` scores exactly the builder's tensors (one ``batch_predict`` call per example).
- ``run_sieve_stage(state, document)`` runs the speaker pass and the deterministic sieves in pipeline order; it looks
  every pass up through its module-level name in ``neural_examples``, and ``HybridCorefPipeline.run`` calls it.
- ``HybridCorefPipeline.load`` warns about a checkpoint without ``"example_format"`` (legacy entity-only examples).

Story 141 (AC4, AC5): ``FastCorefRanker.merge_threshold: float | None`` (default 0.0) is set by ``load_ranker`` from
``checkpoint.get("merge_threshold", 0.0)`` (``None`` preserved). ``neural_semantic_pass`` merges only when
``best_score - no_antecedent > ranker.merge_threshold`` and merges nothing when it is ``None``.
``HybridCorefPipeline.load`` logs a warning and drops the ``neural`` stage when the loaded ranker's
``merge_threshold`` is ``None``, keeping the other stages.

Documents are hand-built (no spaCy model, no ``coref.pt``) with one-hot token embeddings, the gender lexicon is a tiny
in-memory one, and rankers are fakes or a small in-memory ``FastCorefRanker``. Nothing is downloaded and no GPU is used.
The names under test are imported inside each test, so their absence fails each test rather than collection.
"""

from __future__ import annotations

import importlib
import inspect
import logging
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
import pytest
import torch

from lang3s.core import config
from lang3s.nlp.pipeline.coref import hybrid as _hybrid
from lang3s.nlp.pipeline.coref import mention_gender as _mention_gender
from lang3s.nlp.pipeline.coref.gender_lexicon import GenderLexicon
from lang3s.nlp.pipeline.coref.hybrid import HybridCorefPipeline
from lang3s.nlp.pipeline.coref.ranker import GENDER_ANIMACY_MAP, FastCorefRanker, create_coref_mention
from lang3s.nlp.pipeline.coref.sieve_mentions import SieveMention, extract_sieve_mentions
from lang3s.nlp.pipeline.coref.sieve_neural import neural_semantic_pass
from lang3s.nlp.pipeline.coref.sieve_passes import exact_string_match
from lang3s.nlp.pipeline.coref.sieve_state import CorefState
from lang3s.nlp.schema import AnnotationTypes, Document, Metadata

Span = tuple[int, int]
DIM = config.semantic_embedding_dimension
# Story 130: the batches also carry the determiner class, the number and the head token embedding.
RANKER_KEYS = {"emb", "pos_idx", "ner_idx", "gender_idx", "det_idx", "number_idx", "head_emb"}
NEURAL_EXAMPLES = "lang3s.nlp.pipeline.coref.neural_examples"


def _iter_examples() -> Callable[..., Iterator[Any]]:
    from lang3s.nlp.pipeline.coref.neural_examples import iter_anaphor_examples

    return iter_anaphor_examples


def _batch_examples() -> Callable[..., Any]:
    from lang3s.nlp.pipeline.coref.neural_examples import batch_anaphor_examples

    return batch_anaphor_examples


# --------------------------------------------------------------------------------------------------------------------
# Hand-built documents (same construction as test_hybrid_coref_pipeline)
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
    sentences: list[list[Tok]], entities: Sequence[tuple[int, int, str]] = (), noun_chunks: Sequence[Span] = ()
) -> Document:
    flat = [t for sent in sentences for t in sent]
    assert len(flat) < DIM
    doc = Document.create_text_document(
        document_id="doc-neural-examples",
        document_title="Neural examples",
        text_content=" ".join(t.text for t in flat),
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
    text: str
    pos: str = "NOUN"
    ent: str | None = None


TAGS = {"DET": "DT", "PROPN": "NNP", "NOUN": "NN", "ADJ": "JJ", "PRON": "PRP"}
MODIFIER_DEPS = {"DET": "det", "ADJ": "amod"}
NOMINAL_DEPS = frozenset({"nsubj", "dobj", "pobj"})


def _np(words: Sequence[W], *, at: int, head: int, dep: str) -> list[Tok]:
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
    n = len(subject)
    return [
        *_np(subject, at=0, head=n, dep="nsubj"),
        Tok(verb, "VERB", "VBD", "ROOT"),
        Tok(".", "PUNCT", ".", "punct", n),
    ]


def _trans(subject: Sequence[W], obj: Sequence[W], verb: str = "sued") -> list[Tok]:
    n = len(subject)
    return [
        *_np(subject, at=0, head=n, dep="nsubj"),
        Tok(verb, "VERB", "VBD", "ROOT"),
        *_np(obj, at=n + 1, head=n, dep="dobj"),
        Tok(".", "PUNCT", ".", "punct", n),
    ]


def _pronoun(text: str, verb: str = "left") -> list[Tok]:
    return [Tok(text, "PRON", "PRP", "nsubj", 1), Tok(verb, "VERB", "VBD", "ROOT"), Tok(".", "PUNCT", ".", "punct", 1)]


def _entity_runs(sentences: list[list[Tok]]) -> list[tuple[int, int, str]]:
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
    sents = list(sentences)
    doc = _build(sents, entities=_entity_runs(sents) if entities is None else entities, noun_chunks=_chunks(sents))
    _LIVE_DOCUMENTS.append(doc)
    return doc


@pytest.fixture(autouse=True)
def lexicon(monkeypatch: pytest.MonkeyPatch) -> Iterator[GenderLexicon]:
    """A tiny in-memory lexicon so the bundled data is never read."""
    lex = GenderLexicon(
        data={"given_names": {"john": [10, 0, 0, 0], "mary": [0, 10, 0, 0]}, "heads": {}, "phrases": {}},
        person_nouns=(),
        group_nouns=(),
    )
    monkeypatch.setattr(_mention_gender, "get_gender_lexicon", lambda: lex)
    yield lex
    _LIVE_DOCUMENTS.clear()


JOHN = [W("John", "PROPN", "PERSON")]
APPLE = [W("Apple", "PROPN", "ORG")]
SAMSUNG = [W("Samsung", "PROPN", "ORG")]
ACME = [W("Acme", "PROPN", "ORG")]
ACME_CORP_NO_ENTITY = [W("Acme", "PROPN"), W("Corp", "PROPN")]
THE_TECH_GIANT = [W("The", "DET"), W("tech"), W("giant")]
THE_FIRM = [W("The", "DET"), W("firm")]


def _apple_tech_giant() -> Document:
    """``Apple sued Samsung . The tech giant won .``: mentions Apple 0 (0, 1), Samsung 1 (2, 3), giant 2 (4, 7)."""
    return _doc(_trans(APPLE, SAMSUNG), _intrans(THE_TECH_GIANT, "won"))


def _state(doc: Document) -> CorefState:
    return CorefState(extract_sieve_mentions(doc))


def _spans(state: CorefState) -> list[Span]:
    return [(m.start, m.end) for m in state.mentions]


def _examples(state: CorefState, **kwargs: Any) -> list[Any]:
    return list(_iter_examples()(state, **kwargs))


def _by_span(examples: Sequence[Any]) -> dict[Span, Any]:
    return {(e.anaphor.start, e.anaphor.end): e for e in examples}


def _no_nominal_classes(monkeypatch: pytest.MonkeyPatch) -> None:
    """Story 130: keep the bundled nominal classes (``corp`` may be listed) from classing the untagged ``Acme Corp``."""
    try:
        module = importlib.import_module("lang3s.nlp.pipeline.coref.nominal_classes")
    except ModuleNotFoundError:
        return
    monkeypatch.setattr(module, "load_nominal_classes", lambda path=None: {})


def _ranker_features(features: dict[str, Any]) -> dict[str, Any]:
    return {key: features[key] for key in RANKER_KEYS}


def _assert_same_features(got: dict[str, Any], want: dict[str, Any]) -> None:
    assert torch.allclose(torch.as_tensor(got["emb"]).float(), torch.as_tensor(want["emb"]).float())
    for key in ("pos_idx", "ner_idx", "gender_idx"):
        assert int(got[key]) == int(want[key]), key


# ====================================================================================================================
# AC1 / AC6: anaphor selection
# ====================================================================================================================


def test_iter_anaphor_examples_is_a_lazy_generator():
    examples = _iter_examples()(_state(_apple_tech_giant()))

    assert inspect.isgenerator(examples)


def test_anaphors_are_singleton_non_pronoun_mentions_with_candidates():
    """``Apple`` has no earlier mention, so only ``Samsung`` and ``The tech giant`` are anaphors."""
    from lang3s.nlp.pipeline.coref.neural_examples import AnaphorExample

    state = _state(_apple_tech_giant())
    assert _spans(state) == [(0, 1), (2, 3), (4, 7)], "precondition: the expected mentions"

    examples = _examples(state)

    assert all(isinstance(e, AnaphorExample) for e in examples)
    assert [(e.anaphor.start, e.anaphor.end) for e in examples] == [(2, 3), (4, 7)]
    assert all(isinstance(e.anaphor, SieveMention) for e in examples)
    assert examples[0].anaphor is state.mentions[1]


def test_pronouns_are_neither_anaphors_nor_candidates():
    """``Apple sued Samsung . It grew . The tech giant won .``: ``It`` (4, 5) is skipped on both sides."""
    state = _state(_doc(_trans(APPLE, SAMSUNG), _pronoun("It", "grew"), _intrans(THE_TECH_GIANT, "won")))
    assert _spans(state) == [(0, 1), (2, 3), (4, 5), (7, 10)]
    pronoun = state.mentions[2]
    assert pronoun.is_pronoun

    examples = _examples(state)

    assert [(e.anaphor.start, e.anaphor.end) for e in examples] == [(2, 3), (7, 10)]
    assert all(pronoun.index not in e.roots for e in examples)


def test_a_mention_already_in_a_multi_mention_cluster_is_no_anaphor():
    """``Apple sued Samsung . Apple won . The tech giant grew .``: exact match links both ``Apple``."""
    state = _state(_doc(_trans(APPLE, SAMSUNG), _intrans(APPLE, "won"), _intrans(THE_TECH_GIANT, "grew")))
    exact_string_match(state)
    assert state.find(2) == state.find(0), "precondition: both Apple mentions share a cluster"

    examples = _examples(state)

    assert [(e.anaphor.start, e.anaphor.end) for e in examples] == [(2, 3), (7, 10)]


def test_a_document_without_candidates_yields_nothing():
    assert _examples(_state(_doc(_intrans(APPLE, "won")))) == []


def test_an_empty_state_yields_nothing():
    assert _examples(CorefState([])) == []


# ====================================================================================================================
# AC1 / AC6: candidate clusters
# ====================================================================================================================


def test_candidates_are_the_roots_of_earlier_compatible_clusters_in_root_order():
    examples = _by_span(_examples(_state(_apple_tech_giant())))

    assert examples[(2, 3)].roots == [0]
    assert examples[(4, 7)].roots == [0, 1]


def test_candidates_are_one_per_cluster_root():
    """The candidate cluster {Apple, Apple} appears once for ``The tech giant``, under its root 0."""
    state = _state(_doc(_trans(APPLE, SAMSUNG), _intrans(APPLE, "won"), _intrans(THE_TECH_GIANT, "grew")))
    exact_string_match(state)

    giant = _by_span(_examples(state))[(7, 10)]

    assert giant.roots == [0, 1]
    assert len(giant.candidate_features) == len(giant.distances) == 2


def test_clusters_that_cannot_merge_are_no_candidates():
    """``John spoke . Apple sued Samsung .``: ``John`` (Masc, animate) clashes with the organizations."""
    state = _state(_doc(_intrans(JOHN, "spoke"), _trans(APPLE, SAMSUNG)))
    assert _spans(state) == [(0, 1), (3, 4), (5, 6)]
    assert not state.can_merge(1, 0) and not state.can_merge(2, 0), "precondition: John clashes with both"

    examples = _examples(state)

    assert [(e.anaphor.start, e.anaphor.end) for e in examples] == [(5, 6)]
    assert examples[0].roots == [1]


def test_the_window_spans_max_antecedents_preceding_mentions():
    examples = _by_span(_examples(_state(_apple_tech_giant()), max_antecedents=1))

    assert examples[(2, 3)].roots == [0]
    assert examples[(4, 7)].roots == [1]


# ====================================================================================================================
# AC1 / AC6: features
# ====================================================================================================================


def test_anaphor_features_are_its_create_coref_mention_features():
    state = _state(_apple_tech_giant())
    giant = state.mentions[2]
    assert giant.annotation is not None

    example = _by_span(_examples(state))[(4, 7)]

    _assert_same_features(example.anaphor_features, create_coref_mention(giant.annotation))


def test_singleton_candidate_features_are_the_members_features():
    state = _state(_apple_tech_giant())

    example = _by_span(_examples(state))[(4, 7)]

    for root, features in zip(example.roots, example.candidate_features):
        member = state.mentions[root]
        assert member.annotation is not None
        _assert_same_features(features, create_coref_mention(member.annotation))


def test_candidate_cluster_embedding_is_the_mean_of_its_non_pronoun_members():
    state = _state(_doc(_trans(APPLE, SAMSUNG), _intrans(APPLE, "won"), _intrans(THE_TECH_GIANT, "grew")))
    exact_string_match(state)
    first, second = state.mentions[0], state.mentions[2]
    assert first.annotation is not None and second.annotation is not None

    giant = _by_span(_examples(state))[(7, 10)]

    expected = torch.stack(
        [create_coref_mention(first.annotation)["emb"], create_coref_mention(second.annotation)["emb"]]
    ).mean(dim=0)
    assert torch.allclose(torch.as_tensor(giant.candidate_features[0]["emb"]).float(), expected)


def test_candidate_cluster_ner_and_gender_fill_the_canonical_mentions_unknowns(monkeypatch: pytest.MonkeyPatch):
    """``Acme Corp spoke . Acme smiled . The tech giant grew .``: the untagged ``Acme Corp`` is the canonical mention
    (longest proper noun) of the merged cluster, so its unknown NER and gender come from the ``Acme`` entity."""
    _no_nominal_classes(monkeypatch)
    doc = _doc(_intrans(ACME_CORP_NO_ENTITY, "spoke"), _intrans(ACME, "smiled"), _intrans(THE_TECH_GIANT, "grew"))
    state = _state(doc)
    assert _spans(state) == [(0, 2), (4, 5), (7, 10)]
    canonical, entity = state.mentions[0], state.mentions[1]
    assert canonical.annotation is not None and entity.annotation is not None
    base = create_coref_mention(canonical.annotation)
    assert base["ner_idx"] == 0 and base["gender_idx"] == 0, "precondition: the canonical mention has unknowns"
    assert create_coref_mention(entity.annotation)["ner_idx"] != 0, "precondition: the entity has an NER index"
    assert state.merge(0, 1)
    cluster = state.cluster_of(0)
    assert cluster.canonical is canonical
    assert cluster.genders == frozenset({"Neut"})

    giant = _by_span(_examples(state))[(7, 10)]

    assert giant.roots == [0]
    features = giant.candidate_features[0]
    assert int(features["ner_idx"]) == create_coref_mention(entity.annotation)["ner_idx"]
    assert int(features["gender_idx"]) == GENDER_ANIMACY_MAP["Neut"]
    assert int(features["pos_idx"]) == base["pos_idx"]


# ====================================================================================================================
# AC1 / AC6: distance buckets
# ====================================================================================================================


def test_adjacent_candidate_is_bucket_zero_and_each_mention_between_adds_one():
    examples = _by_span(_examples(_state(_apple_tech_giant())))

    assert examples[(2, 3)].distances == [0]
    # The tech giant: Apple has Samsung in between (1), Samsung is adjacent (0).
    assert examples[(4, 7)].distances == [1, 0]


def test_pronouns_between_do_not_count_toward_the_distance():
    """``Apple sued Samsung . It grew . The tech giant won .``: ``It`` sits between but is not counted."""
    state = _state(_doc(_trans(APPLE, SAMSUNG), _pronoun("It", "grew"), _intrans(THE_TECH_GIANT, "won")))

    giant = _by_span(_examples(state))[(7, 10)]

    assert giant.roots == [0, 1]
    assert giant.distances == [1, 0]


def test_distance_is_measured_to_the_candidate_clusters_nearest_member():
    """{Apple, Apple}: the second ``Apple`` (mention 2) is adjacent to ``The tech giant`` (mention 3), so bucket 0;
    ``Samsung`` (mention 1) has that ``Apple`` in between, so bucket 1."""
    state = _state(_doc(_trans(APPLE, SAMSUNG), _intrans(APPLE, "won"), _intrans(THE_TECH_GIANT, "grew")))
    exact_string_match(state)

    giant = _by_span(_examples(state))[(7, 10)]

    assert giant.roots == [0, 1]
    assert giant.distances == [0, 1]


def test_distance_is_capped_at_the_last_bin():
    """``Apple sued Samsung . Acme won . The tech giant grew .``: Apple is two mentions away from the giant."""
    state = _state(_doc(_trans(APPLE, SAMSUNG), _intrans(ACME, "won"), _intrans(THE_TECH_GIANT, "grew")))
    assert _spans(state) == [(0, 1), (2, 3), (4, 5), (7, 10)]

    uncapped = _by_span(_examples(state))[(7, 10)]
    capped = _by_span(_examples(state, max_distance_bins=2))[(7, 10)]

    assert uncapped.roots == capped.roots == [0, 1, 2]
    assert uncapped.distances == [2, 1, 0]
    assert capped.distances == [1, 1, 0]


# ====================================================================================================================
# AC1: the generator is evaluated against the live state
# ====================================================================================================================


def test_merges_between_yields_change_later_examples():
    """``Apple sued Samsung . The tech giant won . The firm grew .``: after the first example (Samsung) the caller
    merges Samsung into Apple, so the giant sees one candidate cluster, and once the giant joins it too the firm is
    adjacent to that cluster's nearest member."""
    doc = _doc(_trans(APPLE, SAMSUNG), _intrans(THE_TECH_GIANT, "won"), _intrans(THE_FIRM, "grew"))
    state = _state(doc)
    assert _spans(state) == [(0, 1), (2, 3), (4, 7), (9, 11)]

    examples = _iter_examples()(state)
    first = next(examples)
    assert (first.anaphor.start, first.anaphor.end) == (2, 3)
    assert state.merge(0, 1)

    second = next(examples)
    assert (second.anaphor.start, second.anaphor.end) == (4, 7)
    assert second.roots == [0]
    assert second.distances == [0]
    assert state.merge(0, 2)

    third = next(examples)
    assert (third.anaphor.start, third.anaphor.end) == (9, 11)
    assert third.roots == [0]
    assert third.distances == [0]
    assert next(examples, None) is None


def test_an_anaphor_merged_before_the_generator_reaches_it_is_skipped():
    state = _state(_doc(_trans(APPLE, SAMSUNG), _intrans(THE_TECH_GIANT, "won"), _intrans(THE_FIRM, "grew")))

    examples = _iter_examples()(state)
    first = next(examples)
    assert (first.anaphor.start, first.anaphor.end) == (2, 3)
    assert state.merge(0, 2)  # the giant joins Apple before it is reached

    rest = list(examples)

    assert [(e.anaphor.start, e.anaphor.end) for e in rest] == [(9, 11)]


# ====================================================================================================================
# AC1: batch_anaphor_examples
# ====================================================================================================================


def test_batch_flattens_examples_into_cpu_candidate_pairs():
    from lang3s.nlp.pipeline.coref.ranker import CandidatePairs

    examples = _examples(_state(_apple_tech_giant()))

    pairs = _batch_examples()(examples)

    assert isinstance(pairs, CandidatePairs)
    assert pairs.routing == {0: [0], 1: [1, 2]}
    for batch in (pairs.mention_batch, pairs.candidate_batch):
        assert set(batch) == RANKER_KEYS
        assert batch["emb"].dtype == torch.float32
        assert batch["emb"].shape == (3, DIM)
        assert all(t.device.type == "cpu" for t in batch.values())
        for key in ("pos_idx", "ner_idx", "gender_idx", "det_idx", "number_idx"):
            assert batch[key].shape == (3,)
            assert not batch[key].dtype.is_floating_point
        assert batch["head_emb"].dtype == torch.float32
        assert batch["head_emb"].shape == (3, DIM)
    assert pairs.distances.dtype == torch.long
    assert pairs.distances.tolist() == [0, 1, 0]


def test_batch_rows_repeat_the_anaphor_and_list_the_candidates_in_order():
    examples = _examples(_state(_apple_tech_giant()))

    pairs = _batch_examples()(examples)

    rows = [(k, example, position) for k, example in enumerate(examples) for position in range(len(example.roots))]
    for row, (k, example, position) in enumerate(rows):
        assert pairs.routing[k][position] == row
        assert torch.allclose(pairs.mention_batch["emb"][row], torch.as_tensor(example.anaphor_features["emb"]).float())
        candidate = example.candidate_features[position]
        assert torch.allclose(pairs.candidate_batch["emb"][row], torch.as_tensor(candidate["emb"]).float())
        for key in ("pos_idx", "ner_idx", "gender_idx"):
            assert int(pairs.mention_batch[key][row]) == int(example.anaphor_features[key])
            assert int(pairs.candidate_batch[key][row]) == int(candidate[key])
        assert int(pairs.distances[row]) == example.distances[position]


# ====================================================================================================================
# AC1: the neural pass scores exactly what the builder returns
# ====================================================================================================================


class SpyRanker:
    """A ranker whose dummy score always wins, recording every ``batch_predict`` call."""

    def __init__(self, max_distance_bins: int = 10) -> None:
        self.dummy_score = torch.tensor([1e9])
        self.max_distance_bins = max_distance_bins
        self.device = "cpu"
        self.calls: list[tuple[dict[str, torch.Tensor], dict[str, torch.Tensor], torch.Tensor]] = []

    def eval(self) -> SpyRanker:
        return self

    def batch_predict(
        self, m_dict: dict[str, torch.Tensor], c_dict: dict[str, torch.Tensor], distances: torch.Tensor
    ) -> torch.Tensor:
        self.calls.append(
            ({k: v.clone() for k, v in m_dict.items()}, {k: v.clone() for k, v in c_dict.items()}, distances.clone())
        )
        return torch.zeros(distances.shape[0])

    def no_antecedent_scores(self, m_dict: dict[str, torch.Tensor]) -> torch.Tensor:
        """Story 130: the pass compares against each anaphor's own no-antecedent score (here the dummy score)."""
        return self.dummy_score.expand(m_dict["emb"].shape[0])


def _assert_same_tensors(a: torch.Tensor, b: torch.Tensor) -> None:
    assert a.dtype == b.dtype
    assert a.shape == b.shape
    assert torch.equal(a, b)


def test_neural_pass_scores_each_builder_example_with_identical_tensors():
    doc = _doc(_trans(APPLE, SAMSUNG), _intrans(APPLE, "won"), _pronoun("It", "grew"), _intrans(THE_TECH_GIANT, "won"))
    built_state = _state(doc)
    exact_string_match(built_state)
    examples = _examples(built_state)
    assert len(examples) == 2, "precondition: Samsung and the giant are anaphors"
    ranker: Any = SpyRanker()

    pass_state = _state(doc)
    exact_string_match(pass_state)
    neural_semantic_pass(pass_state, doc, ranker)

    assert len(ranker.calls) == len(examples)
    for (m_dict, c_dict, distances), example in zip(ranker.calls, examples):
        expected = _batch_examples()([example])
        for key in RANKER_KEYS:
            _assert_same_tensors(m_dict[key], expected.mention_batch[key])
            _assert_same_tensors(c_dict[key], expected.candidate_batch[key])
        _assert_same_tensors(distances, expected.distances)
    assert all(len(c.mentions) == 1 for c in pass_state.clusters() if c.mentions[0].index != 0)


def test_neural_pass_uses_the_rankers_distance_bins():
    """A ranker with two distance bins sees the giant's distances capped at 1."""
    doc = _doc(_trans(APPLE, SAMSUNG), _intrans(ACME, "won"), _intrans(THE_TECH_GIANT, "grew"))
    ranker: Any = SpyRanker(max_distance_bins=2)

    neural_semantic_pass(_state(doc), doc, ranker)

    assert ranker.calls[-1][2].tolist() == [1, 1, 0]


def test_neural_pass_uses_new_distance_semantics_and_still_merges_the_best_candidate():
    """With the dummy beaten, the giant joins the best-scoring candidate, scored on the builder's distances."""
    doc = _doc(_trans(APPLE, SAMSUNG), _pronoun("It", "grew"), _intrans(THE_TECH_GIANT, "won"))
    state = _state(doc)

    class Prefers(SpyRanker):
        def batch_predict(self, m_dict, c_dict, distances):  # type: ignore[override]
            super().batch_predict(m_dict, c_dict, distances)
            # Only the giant (token 9) scores, and only against Apple (token 0); everything else ties the dummy.
            giant = (m_dict["emb"][:, 9] > 0).float()
            return giant * c_dict["emb"][:, 0] * 10.0

    ranker: Any = Prefers()
    ranker.dummy_score = torch.tensor([0.0])

    neural_semantic_pass(state, doc, ranker)

    giant = next(m for m in state.mentions if (m.start, m.end) == (7, 10))
    assert state.find(giant.index) == 0
    assert ranker.calls[-1][2].tolist() == [1, 0]


# ====================================================================================================================
# AC2: run_sieve_stage runs the speaker pass and the deterministic sieves in pipeline order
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


def test_run_sieve_stage_runs_every_sieve_pass_in_order_on_the_state(monkeypatch: pytest.MonkeyPatch):
    from lang3s.nlp.pipeline.coref.neural_examples import run_sieve_stage

    module = importlib.import_module(NEURAL_EXAMPLES)
    calls: list[tuple[str, tuple[Any, ...]]] = []
    for name in SIEVE_ORDER:
        monkeypatch.setattr(module, name, lambda *args, _name=name, **kwargs: calls.append((_name, args)))
    doc = _apple_tech_giant()
    state = _state(doc)

    run_sieve_stage(state, doc)

    assert [name for name, _ in calls] == SIEVE_ORDER
    assert all(args[0] is state for _, args in calls)
    assert calls[0][1][1] is doc


def test_run_sieve_stage_links_exact_string_matches():
    from lang3s.nlp.pipeline.coref.neural_examples import run_sieve_stage

    doc = _doc(_trans(ACME, SAMSUNG), _intrans(ACME, "won"))
    state = _state(doc)

    run_sieve_stage(state, doc)

    assert state.find(2) == state.find(0)
    assert state.find(1) != state.find(0)


def test_hybrid_pipeline_runs_the_sieve_stage_through_run_sieve_stage(monkeypatch: pytest.MonkeyPatch):
    seen: list[tuple[Any, Any]] = []
    monkeypatch.setattr(_hybrid, "run_sieve_stage", lambda state, document: seen.append((state, document)))
    doc = _apple_tech_giant()

    HybridCorefPipeline(stages=("sieve",)).run(doc)

    assert len(seen) == 1
    assert isinstance(seen[0][0], CorefState)
    assert seen[0][1] is doc


def test_hybrid_pipeline_without_the_sieve_stage_does_not_run_it(monkeypatch: pytest.MonkeyPatch):
    seen: list[Any] = []
    monkeypatch.setattr(_hybrid, "run_sieve_stage", lambda *args: seen.append(args))

    HybridCorefPipeline(stages=("hobbs",)).run(_apple_tech_giant())

    assert seen == []


# ====================================================================================================================
# AC5: HybridCorefPipeline.load warns about legacy entity-only checkpoints
# ====================================================================================================================


@pytest.fixture
def models_dir(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    monkeypatch.setattr(config, "root_dir", tmp_path)
    config.models_dir.mkdir(parents=True, exist_ok=True)
    return config.models_dir


def _save_checkpoint(directory: Path, **extra: Any) -> dict[str, torch.Tensor]:
    torch.manual_seed(0)
    # Story 130: a checkpoint without ``feature_version`` holds a legacy (version 1) ranker.
    model = FastCorefRanker(embedding_dim=8, hidden_dim=16, max_distance_bins=10, feature_version=1)
    state = {k: v.detach().clone() for k, v in model.state_dict().items()}
    torch.save(
        {"embedding_dim": 8, "hidden_dim": 16, "max_distance_bins": 10, "model_state_dict": state, **extra},
        directory / "coref.pt",
    )
    return state


def _legacy_warnings(caplog: pytest.LogCaptureFixture) -> list[logging.LogRecord]:
    return [
        r
        for r in caplog.records
        if r.levelno == logging.WARNING
        and "legacy" in r.getMessage().lower()
        and "entity-only" in r.getMessage().lower()
    ]


def test_load_of_a_checkpoint_without_example_format_warns_but_still_loads(
    models_dir: Path, caplog: pytest.LogCaptureFixture
):
    caplog.set_level(logging.DEBUG)
    saved = _save_checkpoint(models_dir)

    pipeline = HybridCorefPipeline.load(path=models_dir / "coref.pt")

    assert _legacy_warnings(caplog), [r.getMessage() for r in caplog.records]
    assert pipeline.stages == ("sieve", "neural", "hobbs")
    assert pipeline.ranker is not None
    loaded = pipeline.ranker.state_dict()
    assert set(loaded) == set(saved)
    for key, tensor in saved.items():
        assert torch.equal(loaded[key], tensor), key


def test_load_of_a_hybrid_v1_checkpoint_does_not_warn(models_dir: Path, caplog: pytest.LogCaptureFixture):
    caplog.set_level(logging.DEBUG)
    _save_checkpoint(models_dir, example_format="hybrid-v1")

    pipeline = HybridCorefPipeline.load(path=models_dir / "coref.pt")

    assert _legacy_warnings(caplog) == []
    assert not [r for r in caplog.records if r.levelno >= logging.WARNING]
    assert pipeline.stages == ("sieve", "neural", "hobbs")
    assert pipeline.ranker is not None


# ====================================================================================================================
# Story 140: an ambiguous surname is never an anaphor of the neural pass
# ====================================================================================================================
# ``iter_anaphor_examples`` skips an anaphor for which ``ambiguous_surname(state, anaphor)`` (from
# ``sieve_head_match``, looked up through the module-level name ``neural_examples.ambiguous_surname``) is True, so the
# neural pass never scores or merges it and the trainer never trains on it.

JOHN_SMITH = [W("John", "PROPN", "PERSON"), W("Smith", "PROPN", "PERSON")]
MARY_SMITH = [W("Mary", "PROPN", "PERSON"), W("Smith", "PROPN", "PERSON")]
COACH_SMITH = [W("Coach", "PROPN", "PERSON"), W("Smith", "PROPN", "PERSON")]


def _john_mary_coach() -> Document:
    """``John Smith spoke . Mary Smith smiled . Coach Smith waved . Acme won . Acme grew .``

    Mentions: John Smith (0, 2), Mary Smith (4, 6), Coach Smith (8, 10), Acme (12, 13), Acme (15, 16).
    """
    return _doc(
        _intrans(JOHN_SMITH, "spoke"),
        _intrans(MARY_SMITH, "smiled"),
        _intrans(COACH_SMITH, "waved"),
        _intrans(ACME, "won"),
        _intrans(ACME, "grew"),
    )


def _john_coach() -> Document:
    """``John Smith spoke . Coach Smith waved .``: mentions John Smith (0, 2) and Coach Smith (4, 6)."""
    return _doc(_intrans(JOHN_SMITH, "spoke"), _intrans(COACH_SMITH, "waved"))


class PrefersEveryCandidate(SpyRanker):
    """Every candidate beats the no-antecedent score (0), so the pass merges every anaphor it is given."""

    def __init__(self) -> None:
        super().__init__()
        self.dummy_score = torch.tensor([0.0])

    def batch_predict(self, m_dict, c_dict, distances):  # type: ignore[override]
        super().batch_predict(m_dict, c_dict, distances)
        return torch.ones(distances.shape[0])


def test_an_ambiguous_surname_is_not_yielded_as_an_anaphor():
    state = _state(_john_mary_coach())
    assert _spans(state) == [(0, 2), (4, 6), (8, 10), (12, 13), (15, 16)], "precondition: the expected mentions"

    examples = _by_span(_examples(state))

    assert (8, 10) not in examples, "Coach Smith is ambiguous between John Smith and Mary Smith"
    assert (15, 16) in examples, "other anaphors are still yielded"
    assert examples[(15, 16)].roots[-1] == 3


def test_a_surname_with_a_single_earlier_full_name_is_still_yielded():
    """AC4: ``John Smith ... Coach Smith`` with no other Smith keeps Coach Smith as an anaphor of John's cluster."""
    state = _state(_john_coach())
    assert _spans(state) == [(0, 2), (4, 6)], "precondition: the expected mentions"

    examples = _by_span(_examples(state))

    assert (4, 6) in examples
    assert examples[(4, 6)].roots == [0]


def test_iter_anaphor_examples_calls_the_module_level_ambiguous_surname(monkeypatch: pytest.MonkeyPatch):
    module = importlib.import_module(NEURAL_EXAMPLES)
    calls: list[tuple[Any, ...]] = []

    def always(*args: Any, **kwargs: Any) -> bool:
        calls.append(args)
        return True

    monkeypatch.setattr(module, "ambiguous_surname", always)
    state = _state(_apple_tech_giant())

    assert _examples(state) == []
    assert calls, "iter_anaphor_examples never consulted ambiguous_surname"
    assert all(args[0] is state and isinstance(args[1], SieveMention) for args in calls)


def test_neural_examples_uses_the_head_match_rule():
    """AC1: one rule, shared with the head-match sieves."""
    from lang3s.nlp.pipeline.coref.sieve_head_match import ambiguous_surname

    module = importlib.import_module(NEURAL_EXAMPLES)

    assert module.ambiguous_surname is ambiguous_surname


def test_neural_pass_never_scores_or_merges_an_ambiguous_surname():
    doc = _john_mary_coach()
    state = _state(doc)
    ranker: Any = PrefersEveryCandidate()

    neural_semantic_pass(state, doc, ranker)

    coach = next(m for m in state.mentions if (m.start, m.end) == (8, 10))
    assert len(state.cluster_of(coach.index).mentions) == 1, "Coach Smith was merged despite the ambiguity"
    scored = [m_dict["emb"][0] for m_dict, _, _ in ranker.calls]
    coach_features = create_coref_mention(coach.annotation)
    assert not any(torch.allclose(emb, coach_features["emb"].float()) for emb in scored)


def test_neural_pass_still_merges_a_surname_with_a_single_earlier_full_name():
    """AC4: ``John Smith spoke . Coach Smith waved .``: the neural pass joins Coach Smith to John Smith."""
    doc = _john_coach()
    state = _state(doc)
    ranker: Any = PrefersEveryCandidate()

    neural_semantic_pass(state, doc, ranker)

    assert ranker.calls, "the neural pass scored nothing"
    assert state.find(1) == state.find(0)


THE_PLAYER = [W("The", "DET"), W("player")]


def _smiths_outside_the_window(second: Sequence[W]) -> Document:
    """``John Smith spoke . <second> smiled . The player won . The player grew . Coach Smith waved .``

    Mentions: John Smith (0, 2), ``second`` (4, 6), The player (8, 10), The player (12, 14), Coach Smith (16, 18).
    """
    return _doc(
        _intrans(JOHN_SMITH, "spoke"),
        _intrans(second, "smiled"),
        _intrans(THE_PLAYER, "won"),
        _intrans(THE_PLAYER, "grew"),
        _intrans(COACH_SMITH, "waved"),
    )


def test_the_ambiguity_check_spans_the_whole_document_not_just_the_window():
    """Regression guard: John Smith and Mary Smith lie outside Coach Smith's ``max_antecedents=2`` window."""
    from lang3s.nlp.pipeline.coref.sieve_head_match import ambiguous_surname

    control = _state(_smiths_outside_the_window(THE_PLAYER))
    assert _spans(control) == [(0, 2), (4, 6), (8, 10), (12, 14), (16, 18)], "precondition: the expected mentions"
    control_examples = _by_span(_examples(control, max_antecedents=2))
    assert control_examples[(16, 18)].roots == [2, 3], "control: with one earlier Smith, Coach Smith is yielded"

    state = _state(_smiths_outside_the_window(MARY_SMITH))
    assert _spans(state) == [(0, 2), (4, 6), (8, 10), (12, 14), (16, 18)], "precondition: the expected mentions"
    coach = state.mentions[4]
    window = [state.cluster_of(2), state.cluster_of(3)]
    assert not ambiguous_surname(state, coach, window), "precondition: the window alone holds no Smith"

    examples = _by_span(_examples(state, max_antecedents=2))

    assert (16, 18) not in examples, "Coach Smith is ambiguous even though both Smiths are outside the window"
    assert examples[(12, 14)].roots == [1, 2], "other anaphors are still yielded"


# ====================================================================================================================
# Story 141 (AC4, AC5): the neural pass merges only past the checkpoint's merge_threshold
# ====================================================================================================================


class MarginRanker(SpyRanker):
    """Every candidate scores ``margin`` against a no-antecedent score of 0, with the given ``merge_threshold``."""

    def __init__(self, margin: float, merge_threshold: float | None) -> None:
        super().__init__()
        self.dummy_score = torch.tensor([0.0])
        self.margin = margin
        self.merge_threshold = merge_threshold

    def batch_predict(self, m_dict, c_dict, distances):  # type: ignore[override]
        super().batch_predict(m_dict, c_dict, distances)
        return torch.full((distances.shape[0],), self.margin)


def _merged_pairs(state: CorefState) -> int:
    return sum(len(c.mentions) - 1 for c in state.clusters())


def _giant_index(state: CorefState) -> int:
    return next(m.index for m in state.mentions if (m.start, m.end) == (4, 7))


@pytest.mark.parametrize(("margin", "threshold"), [(0.5, 1.0), (1.0, 1.0), (0.0, 0.0), (-0.5, 0.0)])
def test_neural_pass_does_not_merge_at_or_below_the_merge_threshold(margin: float, threshold: float):
    doc = _apple_tech_giant()
    state = _state(doc)
    ranker: Any = MarginRanker(margin, threshold)

    neural_semantic_pass(state, doc, ranker)

    assert ranker.calls, "precondition: the pass scored the anaphors"
    assert _merged_pairs(state) == 0


@pytest.mark.parametrize(("margin", "threshold"), [(1.5, 1.0), (0.01, 0.0), (0.5, -1.0)])
def test_neural_pass_merges_above_the_merge_threshold(margin: float, threshold: float):
    doc = _apple_tech_giant()
    state = _state(doc)
    ranker: Any = MarginRanker(margin, threshold)

    neural_semantic_pass(state, doc, ranker)

    assert _merged_pairs(state) > 0
    assert state.find(_giant_index(state)) == 0


def test_neural_pass_compares_the_margin_not_the_raw_score():
    """A candidate scoring 1.5 against a no-antecedent score of 1.0 has margin 0.5: below a threshold of 1.0."""
    doc = _apple_tech_giant()
    state = _state(doc)
    ranker: Any = MarginRanker(1.5, 1.0)
    ranker.dummy_score = torch.tensor([1.0])

    neural_semantic_pass(state, doc, ranker)

    assert _merged_pairs(state) == 0


def test_neural_pass_merges_nothing_when_the_merge_threshold_is_none():
    doc = _apple_tech_giant()
    state = _state(doc)
    ranker: Any = MarginRanker(1e6, None)

    neural_semantic_pass(state, doc, ranker)

    assert _merged_pairs(state) == 0


def test_a_new_ranker_has_merge_threshold_zero():
    ranker = FastCorefRanker(embedding_dim=8, hidden_dim=16, max_distance_bins=10)

    assert ranker.merge_threshold == 0.0


def test_a_real_ranker_with_a_raised_merge_threshold_does_not_merge_its_positive_margins(
    monkeypatch: pytest.MonkeyPatch,
):
    torch.manual_seed(0)
    ranker = FastCorefRanker(embedding_dim=DIM, hidden_dim=16, max_distance_bins=10).eval()
    monkeypatch.setattr(ranker, "batch_predict", lambda m, c, d: torch.full((d.shape[0],), 2.0))
    monkeypatch.setattr(ranker, "no_antecedent_scores", lambda m: torch.zeros(m["emb"].shape[0]))
    doc = _apple_tech_giant()

    ranker.merge_threshold = 3.0
    blocked = _state(doc)
    neural_semantic_pass(blocked, doc, ranker)
    ranker.merge_threshold = 0.0
    merged = _state(doc)
    neural_semantic_pass(merged, doc, ranker)

    assert _merged_pairs(blocked) == 0
    assert _merged_pairs(merged) > 0


# load_ranker reads merge_threshold ----------------------------------------------------------------------------------


@pytest.mark.parametrize("threshold", [0.75, 0.0, -0.25])
def test_load_ranker_reads_the_checkpoints_merge_threshold(models_dir: Path, threshold: float):
    from lang3s.nlp.pipeline.coref.ranker import load_ranker

    _save_checkpoint(models_dir, example_format="hybrid-v1", merge_threshold=threshold)

    ranker = load_ranker(models_dir / "coref.pt", "cpu")

    assert ranker is not None
    assert ranker.merge_threshold == pytest.approx(threshold)


def test_load_ranker_keeps_a_null_merge_threshold(models_dir: Path):
    from lang3s.nlp.pipeline.coref.ranker import load_ranker

    _save_checkpoint(models_dir, example_format="hybrid-v1", merge_threshold=None)

    ranker = load_ranker(models_dir / "coref.pt", "cpu")

    assert ranker is not None
    assert ranker.merge_threshold is None


def test_load_ranker_uses_zero_for_a_checkpoint_without_merge_threshold(models_dir: Path):
    from lang3s.nlp.pipeline.coref.ranker import load_ranker

    _save_checkpoint(models_dir, example_format="hybrid-v1")

    ranker = load_ranker(models_dir / "coref.pt", "cpu")

    assert ranker is not None
    assert ranker.merge_threshold == 0.0


# HybridCorefPipeline.load drops the neural stage for a null merge_threshold -----------------------------------------


def test_hybrid_load_drops_the_neural_stage_and_warns_for_a_null_merge_threshold(
    models_dir: Path, caplog: pytest.LogCaptureFixture
):
    caplog.set_level(logging.DEBUG)
    _save_checkpoint(models_dir, example_format="hybrid-v1", merge_threshold=None)

    pipeline = HybridCorefPipeline.load(path=models_dir / "coref.pt")

    assert "neural" not in pipeline.stages
    assert pipeline.stages == ("sieve", "hobbs")
    warnings = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert warnings, [r.getMessage() for r in caplog.records]
    assert any("neural" in r.getMessage().lower() or "merge_threshold" in r.getMessage() for r in warnings)


def test_hybrid_load_with_a_null_merge_threshold_keeps_only_the_other_requested_stages(models_dir: Path):
    _save_checkpoint(models_dir, example_format="hybrid-v1", merge_threshold=None)

    pipeline = HybridCorefPipeline.load(stages=("sieve", "neural"), path=models_dir / "coref.pt")

    assert pipeline.stages == ("sieve",)


def test_hybrid_load_with_a_null_merge_threshold_never_runs_the_neural_pass(
    models_dir: Path, monkeypatch: pytest.MonkeyPatch
):
    _save_checkpoint(models_dir, example_format="hybrid-v1", merge_threshold=None)
    calls: list[Any] = []
    monkeypatch.setattr(_hybrid, "neural_semantic_pass", lambda *args, **kwargs: calls.append(args))

    HybridCorefPipeline.load(path=models_dir / "coref.pt").run(_apple_tech_giant())

    assert calls == []


@pytest.mark.parametrize("extra", [{"merge_threshold": 0.5}, {"merge_threshold": 0.0}, {}])
def test_hybrid_load_keeps_the_neural_stage_for_a_numeric_or_missing_merge_threshold(
    models_dir: Path, caplog: pytest.LogCaptureFixture, extra: dict[str, Any]
):
    caplog.set_level(logging.DEBUG)
    _save_checkpoint(models_dir, example_format="hybrid-v1", **extra)

    pipeline = HybridCorefPipeline.load(path=models_dir / "coref.pt")

    assert pipeline.stages == ("sieve", "neural", "hobbs")
    assert not [r for r in caplog.records if r.levelno >= logging.WARNING]
