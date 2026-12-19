"""Story 125 (AC2): ranking helpers shared by coref training and inference.

``is_ranker_mention``, ``candidate_start``, ``CandidatePairs`` and ``build_candidate_pairs`` are extracted from
``InDocumentCoref`` so ``lang3s.training.coref.train_coref_ranker`` builds the exact same mention filter, antecedent
window and distance buckets as inference. Every document here is hand-built (no spaCy model, no checkpoint).

The helpers are imported inside each test so a missing name fails that test, not collection of the module.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

import pytest
import torch

from lang3s.nlp.pipeline.coref import GenderLexicon, _mention_gender
from lang3s.nlp.schema import AnnotationTypes, Document, Metadata, TextAnnotation


def _coref() -> Any:
    import lang3s.nlp.pipeline.coref as coref

    return coref


# --------------------------------------------------------------------------------------------------------------------
# Hand-built documents
# --------------------------------------------------------------------------------------------------------------------


@dataclass
class Tok:
    """``head`` is a sentence-local index; ``None`` means the token is the sentence root."""

    text: str
    pos: str
    dep: str = ""
    head: int | None = None


def _build(sentences: list[list[Tok]], entities: Sequence[tuple[int, int, str]] = ()) -> Document:
    """Build a Document; ``entities`` are ``(start, end, value)`` in document token offsets."""
    flat = [t for sent in sentences for t in sent]
    text = " ".join(t.text for t in flat)
    doc = Document.create_text_document(
        document_id="doc-ranking-helpers",
        document_title="Ranking helpers",
        text_content=text,
        document_metadata={"language": "en"},
    )
    char = 0
    spans: list[tuple[int, int]] = []
    for t in flat:
        spans.append((char, char + len(t.text)))
        char += len(t.text) + 1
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
            doc.text.add_annotation(
                start=idx,
                end=idx + 1,
                type_=AnnotationTypes.TOKEN,
                value=t.pos,
                content=t.text,
                source="core",
                sentence_index=s_idx,
                metadata_json={
                    Metadata.RELATION: t.dep or ("ROOT" if t.head is None else "dep"),
                    Metadata.HEAD: offset + (local if t.head is None else t.head),
                    Metadata.LEMMA: t.text.lower(),
                    Metadata.START_CHAR: spans[idx][0],
                    Metadata.END_CHAR: spans[idx][1],
                },
            )
        offset += len(sent)
    for start, end, value in entities:
        sent_idx = next(i for i, s in enumerate(doc.text.sentences) if s.start <= start < s.end)
        doc.text.add_annotation(
            start=start,
            end=end,
            type_=AnnotationTypes.ENTITY,
            value=value,
            content=" ".join(t.text for t in flat[start:end]),
            source="ner",
            sentence_index=sent_idx,
        )
    return doc


class _NoHobbs:
    def perform_coref(self, document: Document) -> None:
        return None


def _entity(doc: Document, start: int, end: int) -> TextAnnotation:
    for ann in doc.text.annotations_of_type(AnnotationTypes.ENTITY):
        if ann.start == start and ann.end == end:
            return ann
    raise LookupError((start, end))


# ``Alice Smith met Acme on Monday . She thanked him . It rained .``
#   0     1     2   3    4  5      6 7   8       9   10 11 12     13
SENTENCES = [
    [
        Tok("Alice", "PROPN", "compound", 1),
        Tok("Smith", "PROPN", "nsubj", 2),
        Tok("met", "VERB", "ROOT"),
        Tok("Acme", "PROPN", "dobj", 2),
        Tok("on", "ADP", "prep", 2),
        Tok("Monday", "PROPN", "pobj", 4),
        Tok(".", "PUNCT", "punct", 2),
    ],
    [
        Tok("She", "PRON", "nsubj", 1),
        Tok("thanked", "VERB", "ROOT"),
        # Mis-tagged as PROPN: the person-pronoun check must still exclude it.
        Tok("him", "PROPN", "dobj", 1),
        Tok(".", "PUNCT", "punct", 1),
    ],
    [
        # Mis-tagged as NOUN: the PRONOUN_FEATURES check must still exclude it.
        Tok("It", "NOUN", "nsubj", 1),
        Tok("rained", "VERB", "ROOT"),
        Tok(".", "PUNCT", "punct", 1),
    ],
]
ENTITIES = [
    (0, 2, "Person"),
    (3, 4, "ORG"),
    (5, 6, "DATE"),
    (7, 8, "Person"),
    (9, 10, "Person"),
    (11, 12, "ORG"),
]


@pytest.fixture
def doc() -> Document:
    return _build(SENTENCES, ENTITIES)


# --------------------------------------------------------------------------------------------------------------------
# Public exports
# --------------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "name",
    [
        "is_ranker_mention",
        "candidate_start",
        "CandidatePairs",
        "build_candidate_pairs",
        "create_coref_mention",
        "FastCorefRanker",
        "GENDER_ANIMACY_MAP",
        "InDocumentCoref",
    ],
)
def test_ranking_helpers_are_exported_from_the_coref_package(name: str):
    coref = _coref()

    assert hasattr(coref, name)
    assert name in coref.__all__


def test_exported_helpers_are_the_ranker_objects():
    # Story 135: the pair helpers moved from ``_indoc_coref`` to the public ``ranker`` module.
    from lang3s.nlp.pipeline.coref import ranker

    coref = _coref()
    assert coref.build_candidate_pairs is ranker.build_candidate_pairs
    assert coref.is_ranker_mention is ranker.is_ranker_mention
    assert coref.candidate_start is ranker.candidate_start
    assert coref.CandidatePairs is ranker.CandidatePairs


# --------------------------------------------------------------------------------------------------------------------
# is_ranker_mention: the exact predicate perform_coref uses
# --------------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("start", "end", "expected"),
    [
        pytest.param(0, 2, True, id="multi-token person name"),
        pytest.param(3, 4, True, id="single-token organization"),
        pytest.param(5, 6, False, id="date has no coref-eligible ontology type"),
        pytest.param(7, 8, False, id="PRON entity"),
        pytest.param(9, 10, False, id="person pronoun tagged PROPN"),
        pytest.param(11, 12, False, id="PRONOUN_FEATURES word tagged NOUN"),
    ],
)
def test_is_ranker_mention_on_entities(doc: Document, start: int, end: int, expected: bool):
    assert _coref().is_ranker_mention(_entity(doc, start, end), "en") is expected


def test_is_ranker_mention_rejects_non_entity_annotations(doc: Document):
    coref = _coref()
    chunk = doc.text.add_annotation(
        start=0,
        end=2,
        type_=AnnotationTypes.NOUN_CHUNK,
        value="NP",
        content="Alice Smith",
        source="core",
        sentence_index=0,
    )

    assert coref.is_ranker_mention(doc.text.tokens[0], "en") is False
    assert coref.is_ranker_mention(chunk, "en") is False


def test_is_ranker_mention_matches_the_mentions_perform_coref_ranks(doc: Document, monkeypatch: pytest.MonkeyPatch):
    """perform_coref hands exactly the is_ranker_mention entities, sorted by (start, -end), to the ranker."""
    from lang3s.nlp.pipeline.coref import _indoc_coref

    coref = _coref()
    seen: list[list[tuple[int, int]]] = []

    def record(self: Any, language: str, mentions: list[TextAnnotation], features: list[dict[str, Any]]) -> None:
        seen.append([(m.start, m.end) for m in mentions])

    monkeypatch.setattr(_indoc_coref.InDocumentCoref, "process_document_batched", record)
    monkeypatch.setattr(_indoc_coref, "get_hobbs_coref_model", lambda: _NoHobbs())
    monkeypatch.setattr(
        _mention_gender, "get_gender_lexicon", lambda: GenderLexicon(data={}, person_nouns=(), group_nouns=())
    )
    for tok in doc.text.tokens:
        tok.embedding = torch.zeros(4).numpy()

    _indoc_coref.InDocumentCoref().perform_coref(doc)

    expected = sorted(
        ((e.start, e.end) for e in doc.text.entities if coref.is_ranker_mention(e, "en")),
        key=lambda se: (se[0], -se[1]),
    )
    assert seen == [expected]
    assert expected == [(0, 2), (3, 4)]


# --------------------------------------------------------------------------------------------------------------------
# candidate_start: the antecedent window
# --------------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("index", "max_antecedents", "expected"),
    [
        (0, 50, 0),
        (3, 50, 0),
        (50, 50, 0),
        (60, 50, 10),
        (7, 3, 4),
    ],
)
def test_candidate_start_for_entity_mentions(doc: Document, index: int, max_antecedents: int, expected: int):
    mention = _entity(doc, 0, 2)

    assert _coref().candidate_start(mention, index, max_antecedents) == expected


@pytest.mark.parametrize(
    ("index", "max_antecedents", "expected"),
    [
        (0, 50, 0),
        (10, 50, 0),
        (25, 50, 0),
        (60, 50, 35),
        (60, 51, 35),
        (7, 4, 5),
    ],
)
def test_candidate_start_for_token_mentions_uses_half_the_window(
    doc: Document, index: int, max_antecedents: int, expected: int
):
    token = doc.text.tokens[7]
    assert token.type_ == AnnotationTypes.TOKEN

    assert _coref().candidate_start(token, index, max_antecedents) == expected


# --------------------------------------------------------------------------------------------------------------------
# build_candidate_pairs
# --------------------------------------------------------------------------------------------------------------------


def _features(n: int, dim: int = 4) -> list[dict[str, Any]]:
    return [
        {
            "emb": torch.arange(dim, dtype=torch.float64) + 10 * i,
            "pos_idx": 12 if i % 2 == 0 else 8,
            "ner_idx": i % 3,
            "gender_idx": i % 5,
            "id": f"m{i}",
        }
        for i in range(n)
    ]


def _entity_mentions(doc: Document, n: int) -> list[TextAnnotation]:
    ent = _entity(doc, 0, 2)
    return [ent] * n


def test_build_candidate_pairs_returns_none_without_pairs(doc: Document):
    coref = _coref()

    assert coref.build_candidate_pairs([], [], max_antecedents=50, max_distance_bins=10) is None
    one = _entity_mentions(doc, 1)
    assert coref.build_candidate_pairs(one, _features(1), max_antecedents=50, max_distance_bins=10) is None


def test_build_candidate_pairs_pairs_order_window_and_routing(doc: Document):
    coref = _coref()
    mentions = _entity_mentions(doc, 4)
    feats = _features(4)

    pairs = coref.build_candidate_pairs(mentions, feats, max_antecedents=2, max_distance_bins=10)

    assert isinstance(pairs, coref.CandidatePairs)
    # i=1: j=0; i=2: j=0,1; i=3: j=1,2
    expected = [(1, 0), (2, 0), (2, 1), (3, 1), (3, 2)]
    assert dict(pairs.routing) == {1: [0], 2: [1, 2], 3: [3, 4]}
    assert pairs.distances.tolist() == [i - j for i, j in expected]
    for key in ("pos_idx", "ner_idx", "gender_idx"):
        assert pairs.mention_batch[key].tolist() == [feats[i][key] for i, _ in expected]
        assert pairs.candidate_batch[key].tolist() == [feats[j][key] for _, j in expected]
    assert torch.equal(pairs.mention_batch["emb"], torch.stack([feats[i]["emb"] for i, _ in expected]).float())
    assert torch.equal(pairs.candidate_batch["emb"], torch.stack([feats[j]["emb"] for _, j in expected]).float())


def test_build_candidate_pairs_batches_have_exactly_the_ranker_keys_and_float_embeddings(doc: Document):
    coref = _coref()

    pairs = coref.build_candidate_pairs(
        _entity_mentions(doc, 3), _features(3), max_antecedents=50, max_distance_bins=10
    )

    assert set(pairs.mention_batch) == {"emb", "pos_idx", "ner_idx", "gender_idx"}
    assert set(pairs.candidate_batch) == {"emb", "pos_idx", "ner_idx", "gender_idx"}
    assert pairs.mention_batch["emb"].dtype == torch.float32
    assert pairs.candidate_batch["emb"].dtype == torch.float32
    assert pairs.mention_batch["emb"].shape == (3, 4)
    assert pairs.distances.shape == (3,)


def test_build_candidate_pairs_caps_distance_at_last_bin(doc: Document):
    coref = _coref()

    pairs = coref.build_candidate_pairs(_entity_mentions(doc, 6), _features(6), max_antecedents=50, max_distance_bins=3)

    assert pairs.routing[5] == list(range(10, 15))
    # mention 5 against candidates 0..4: raw distances 5,4,3,2,1 capped at bin 2
    assert pairs.distances[pairs.routing[5]].tolist() == [2, 2, 2, 2, 1]
    assert int(pairs.distances.max()) == 2


def test_build_candidate_pairs_uses_half_window_for_token_mentions(doc: Document):
    coref = _coref()
    ent = _entity(doc, 0, 2)
    token = doc.text.tokens[7]
    mentions = [ent, ent, ent, ent, token]

    pairs = coref.build_candidate_pairs(mentions, _features(5), max_antecedents=4, max_distance_bins=10)

    token_pairs = pairs.routing[4]
    assert len(token_pairs) == 2
    assert pairs.candidate_batch["gender_idx"][token_pairs].tolist() == [2, 3]
    assert pairs.distances[token_pairs].tolist() == [2, 1]


def test_shared_window_matches_build_candidate_pairs(doc: Document):
    """Every routed pair for mention i covers exactly candidate_start(...) .. i-1."""
    coref = _coref()
    ent = _entity(doc, 0, 2)
    token = doc.text.tokens[7]
    mentions = [ent, token, ent, ent, token, ent, token]
    feats = _features(len(mentions))

    pairs = coref.build_candidate_pairs(mentions, feats, max_antecedents=4, max_distance_bins=10)

    for i in range(1, len(mentions)):
        start = coref.candidate_start(mentions[i], i, 4)
        assert pairs.candidate_batch["gender_idx"][pairs.routing[i]].tolist() == [
            feats[j]["gender_idx"] for j in range(start, i)
        ]


# --------------------------------------------------------------------------------------------------------------------
# process_document_batched keeps its behavior and uses the shared helper
# --------------------------------------------------------------------------------------------------------------------


def test_process_document_batched_uses_build_candidate_pairs(doc: Document, monkeypatch: pytest.MonkeyPatch):
    from lang3s.nlp.pipeline.coref import _indoc_coref

    calls: list[dict[str, Any]] = []
    real = _indoc_coref.build_candidate_pairs

    def spy(mentions: Any, features: Any, **kwargs: Any) -> Any:
        calls.append(kwargs)
        return real(mentions, features, **kwargs)

    monkeypatch.setattr(_indoc_coref, "build_candidate_pairs", spy)
    model = _indoc_coref.InDocumentCoref(max_antecedents=7)
    mentions = _entity_mentions(doc, 3)

    model.process_document_batched("en", mentions, _features(3, dim=model._model.embedding_dim))

    assert len(calls) == 1
    assert calls[0]["max_antecedents"] == 7
    assert calls[0]["max_distance_bins"] == model._model.max_distance_bins


def test_process_document_batched_scores_match_a_reference_pair_loop(doc: Document, monkeypatch: pytest.MonkeyPatch):
    """The sieve sees the same candidates and scores the pre-refactor loop produced."""
    from lang3s.nlp.pipeline.coref import _indoc_coref

    torch.manual_seed(0)
    model = _indoc_coref.InDocumentCoref(max_antecedents=4)
    dim = model._model.embedding_dim
    ent = _entity(doc, 0, 2)
    token = doc.text.tokens[7]
    mentions = [ent, ent, token, ent, ent, token, ent]
    feats = _features(len(mentions), dim=dim)

    seen: list[tuple[list[str], torch.Tensor]] = []

    def sieve(language: str, mention: Any, candidates: Any, all_scores: torch.Tensor, threshold: float = -1.5) -> int:
        seen.append(([c["id"] for c in candidates], all_scores.detach().clone()))
        return 0

    monkeypatch.setattr(_indoc_coref, "_apply_nominal_sieve", sieve)

    model.process_document_batched("en", mentions, feats)

    ranker = model._model
    expected: list[tuple[list[str], torch.Tensor]] = []
    with torch.inference_mode():
        for i in range(1, len(mentions)):
            start = max(0, i - 4) if mentions[i].type_ != AnnotationTypes.TOKEN else max(0, i - 2)
            js = list(range(start, i))
            m = {
                "emb": torch.stack([feats[i]["emb"] for _ in js]).float(),
                **{k: torch.tensor([feats[i][k] for _ in js]) for k in ("pos_idx", "ner_idx", "gender_idx")},
            }
            c = {
                "emb": torch.stack([feats[j]["emb"] for j in js]).float(),
                **{k: torch.tensor([feats[j][k] for j in js]) for k in ("pos_idx", "ner_idx", "gender_idx")},
            }
            d = torch.tensor([min(i - j, ranker.max_distance_bins - 1) for j in js])
            scores = torch.cat([ranker.dummy_score.view(1), ranker.batch_predict(m, c, d)])
            expected.append(([feats[j]["id"] for j in js], scores))

    assert [ids for ids, _ in seen] == [ids for ids, _ in expected]
    for (_, got), (_, want) in zip(seen, expected):
        assert torch.allclose(got, want, atol=1e-5)
