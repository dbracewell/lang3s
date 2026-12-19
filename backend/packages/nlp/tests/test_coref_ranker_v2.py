"""Story 130 (AC4, AC5, AC6): the version-2 ``FastCorefRanker``, its per-anaphor no-antecedent score and checkpoints.

Interface under test (approved design):

- ``FastCorefRanker(embedding_dim, hidden_dim, meta_dim=16, max_distance_bins=10, device="cpu", feature_version=2)``
  with attribute ``feature_version``; any version other than 1 or 2 raises ``ValueError``.
  - Version 1 has exactly the legacy parameters (a legacy ``state_dict`` loads strictly), reads only ``emb``,
    ``pos_idx``, ``ner_idx`` and ``gender_idx`` (extra batch keys are ignored), and its
    ``no_antecedent_scores(m_dict)`` is the constant ``dummy_score`` expanded to one value per row.
  - Version 2 also reads ``det_idx``, ``number_idx`` and ``head_emb`` (determiner and number embeddings for both
    sides, the head embeddings and their head-to-head similarity), and ``no_antecedent_scores(m_dict) -> Tensor[n]``
    is a small differentiable scorer over each row's anaphor features; ``dummy_score`` plays no part in it.
- ``neural_semantic_pass`` merges an anaphor into its best candidate only when that candidate's score beats the
  anaphor's own ``ranker.no_antecedent_scores(mention_batch)`` score.
- ``HybridCorefPipeline.load(device="cpu", stages=..., path=None)`` reads ``path`` (default
  ``config.models_dir / "coref.pt"``). A checkpoint with ``"feature_version": 2`` (and ``"meta_dim"``, default 16)
  builds a version-2 ranker; one without ``feature_version`` builds the legacy version-1 ranker and loads it
  unchanged.
- ``InDocumentCoref`` always uses a version-1 ranker: ``InDocumentCoref()`` builds one, ``load_coref_model`` loads a
  legacy checkpoint unchanged, and a ``"feature_version": 2`` checkpoint logs a warning and raises ``ValueError``.

Documents are hand-built with one-hot token embeddings, rankers are tiny in-memory ``FastCorefRanker`` instances or
fakes, and checkpoints are written under ``tmp_path``. No model download, no GPU and no real ``coref.pt``.
"""

from __future__ import annotations

import logging
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, cast

import numpy as np
import pytest
import torch

from lang3s.core import config
from lang3s.nlp.pipeline.coref import (
    MASK_SCORE,
    CorefState,
    FastCorefRanker,
    GenderLexicon,
    HybridCorefPipeline,
    InDocumentCoref,
    _mention_gender,
    extract_sieve_mentions,
    neural_semantic_pass,
)
from lang3s.nlp.schema import AnnotationTypes, Document, Metadata

EMB = 8
DIM = config.semantic_embedding_dimension
MASC, FEM, NEUT, PLUR = 1, 2, 3, 4

# The parameters of the story 129 ranker with embedding_dim=8, hidden_dim=16, meta_dim=16, max_distance_bins=10.
LEGACY_SHAPES = {
    "dummy_score": (1,),
    "pos_embeddings.weight": (18, 16),
    "ner_embeddings.weight": (7, 16),
    "gender_embeddings.weight": (5, 16),
    "scorer.0.weight": (16, 133),
    "scorer.0.bias": (16,),
    "scorer.3.weight": (8, 16),
    "scorer.3.bias": (8,),
    "scorer.5.weight": (1, 8),
    "scorer.5.bias": (1,),
    "distance_embeddings.weight": (10, 10),
}


def _ranker(version: int, seed: int = 0, **kwargs: Any) -> FastCorefRanker:
    torch.manual_seed(seed)
    params: dict[str, Any] = {"embedding_dim": EMB, "hidden_dim": 16, "max_distance_bins": 10}
    params.update(kwargs)
    model = cast(Any, FastCorefRanker)(**params, feature_version=version)
    model.eval()
    return model


def _batch(
    n: int,
    *,
    seed: int = 0,
    gender: Sequence[int] | None = None,
    det: Sequence[int] | None = None,
    number: Sequence[int] | None = None,
    legacy: bool = False,
) -> dict[str, torch.Tensor]:
    gen = torch.Generator().manual_seed(seed)
    batch = {
        "emb": torch.randn(n, EMB, generator=gen),
        "pos_idx": torch.full((n,), 8, dtype=torch.long),
        "ner_idx": torch.full((n,), 2, dtype=torch.long),
        "gender_idx": torch.tensor(list(gender) if gender is not None else [NEUT] * n, dtype=torch.long),
    }
    if not legacy:
        batch["det_idx"] = torch.tensor(list(det) if det is not None else [2] * n, dtype=torch.long)
        batch["number_idx"] = torch.tensor(list(number) if number is not None else [1] * n, dtype=torch.long)
        batch["head_emb"] = torch.randn(n, EMB, generator=gen)
    return batch


# ====================================================================================================================
# AC4 / AC5: the two ranker versions
# ====================================================================================================================


def test_ac4_the_default_ranker_is_version_2():
    torch.manual_seed(0)
    model = FastCorefRanker(embedding_dim=EMB, hidden_dim=16, max_distance_bins=10)

    assert cast(Any, model).feature_version == 2


@pytest.mark.parametrize("version", [1, 2])
def test_ac4_the_ranker_records_its_feature_version(version: int):
    assert cast(Any, _ranker(version)).feature_version == version


@pytest.mark.parametrize("version", [0, 3, -1])
def test_ac4_an_unknown_feature_version_raises_value_error(version: int):
    with pytest.raises(ValueError):
        cast(Any, FastCorefRanker)(embedding_dim=EMB, hidden_dim=16, max_distance_bins=10, feature_version=version)


def test_ac5_version_1_has_exactly_the_legacy_parameters():
    state = _ranker(1).state_dict()

    assert {k: tuple(v.shape) for k, v in state.items()} == LEGACY_SHAPES


def test_ac5_a_legacy_state_dict_loads_strictly_into_version_1():
    gen = torch.Generator().manual_seed(3)
    legacy = {k: torch.randn(*shape, generator=gen) for k, shape in LEGACY_SHAPES.items()}
    model = _ranker(1)

    model.load_state_dict(legacy, strict=True)

    for key, tensor in legacy.items():
        assert torch.equal(model.state_dict()[key], tensor), key


def test_ac4_version_2_has_more_parameters_than_the_legacy_ranker():
    v1 = _ranker(1).state_dict()
    v2 = _ranker(2).state_dict()

    assert set(v2) != set(v1) or any(v2[k].shape != v1[k].shape for k in v1)
    with pytest.raises(RuntimeError):
        _ranker(2).load_state_dict(v1, strict=True)


def test_ac5_version_1_scores_legacy_batches_and_ignores_the_new_keys():
    model = _ranker(1)
    full_m, full_c = _batch(3, seed=1), _batch(3, seed=2)
    legacy_m = {k: full_m[k] for k in ("emb", "pos_idx", "ner_idx", "gender_idx")}
    legacy_c = {k: full_c[k] for k in ("emb", "pos_idx", "ner_idx", "gender_idx")}
    distances = torch.tensor([0, 1, 2])

    with torch.inference_mode():
        legacy = model.batch_predict(legacy_m, legacy_c, distances)
        extended = model.batch_predict(full_m, full_c, distances)

    assert legacy.shape == (3,)
    assert torch.equal(legacy, extended)


def test_ac5_version_1_no_antecedent_scores_are_the_constant_dummy_score():
    model = _ranker(1)
    with torch.no_grad():
        model.dummy_score.fill_(2.5)

    scores = cast(Any, model).no_antecedent_scores(_batch(4, seed=1))

    assert scores.shape == (4,)
    assert scores.tolist() == [2.5] * 4


def test_ac5_version_1_no_antecedent_scores_follow_the_dummy_score_on_legacy_batches():
    model = _ranker(1)
    with torch.no_grad():
        model.dummy_score.fill_(-1.25)

    scores = cast(Any, model).no_antecedent_scores(_batch(2, seed=1, legacy=True))

    assert scores.tolist() == [-1.25, -1.25]


# ====================================================================================================================
# AC4: the per-anaphor no-antecedent score of version 2
# ====================================================================================================================


def test_ac4_version_2_no_antecedent_scores_have_one_score_per_row():
    model = _ranker(2)

    with torch.inference_mode():
        scores = cast(Any, model).no_antecedent_scores(_batch(5, seed=1))

    assert isinstance(scores, torch.Tensor)
    assert scores.shape == (5,)
    assert scores.dtype.is_floating_point
    assert bool(torch.isfinite(scores).all())


def test_ac4_version_2_gives_different_anaphors_different_no_antecedent_scores():
    model = _ranker(2)

    with torch.inference_mode():
        scores = cast(Any, model).no_antecedent_scores(_batch(4, seed=1))

    assert len({round(float(s), 6) for s in scores}) > 1


def test_ac4_version_2_gives_identical_anaphor_rows_identical_scores():
    model = _ranker(2)
    one = _batch(1, seed=1)
    repeated = {k: v.expand(3, *v.shape[1:]).clone() for k, v in one.items()}

    with torch.inference_mode():
        scores = cast(Any, model).no_antecedent_scores(repeated)

    assert torch.allclose(scores, scores[0].expand(3))


def test_ac4_version_2_no_antecedent_score_reads_the_determiner_class():
    """``the company`` (definite) and ``a company`` (indefinite), otherwise identical, score differently."""
    model = _ranker(2)
    definite = _batch(1, seed=1, det=[2])
    indefinite = {**definite, "det_idx": torch.tensor([5])}

    with torch.inference_mode():
        a = cast(Any, model).no_antecedent_scores(definite)
        b = cast(Any, model).no_antecedent_scores(indefinite)

    assert not torch.allclose(a, b)


def test_ac4_version_2_no_antecedent_score_ignores_the_dummy_score():
    model = _ranker(2)
    batch = _batch(3, seed=1)
    with torch.inference_mode():
        before = cast(Any, model).no_antecedent_scores(batch).clone()
    if hasattr(model, "dummy_score"):
        with torch.no_grad():
            model.dummy_score.fill_(1e6)

    with torch.inference_mode():
        after = cast(Any, model).no_antecedent_scores(batch)

    assert torch.equal(before, after)
    assert not bool((after == 1e6).any())


def test_ac4_version_2_no_antecedent_score_is_differentiable():
    model = _ranker(2)
    model.train()

    cast(Any, model).no_antecedent_scores(_batch(3, seed=1)).sum().backward()

    grads = {name: p.grad for name, p in model.named_parameters() if p.requires_grad}
    assert any(g is not None and float(g.abs().sum()) > 0 for g in grads.values())
    if "dummy_score" in grads:
        dummy_grad = grads["dummy_score"]
        assert dummy_grad is None or float(dummy_grad.abs().sum()) == 0.0


# ====================================================================================================================
# AC3 / AC4: version 2 pair scores
# ====================================================================================================================


def test_ac3_version_2_pair_scores_read_the_head_embeddings():
    model = _ranker(2)
    m, c = _batch(2, seed=1), _batch(2, seed=2)
    other_heads = {**c, "head_emb": torch.randn(2, EMB, generator=torch.Generator().manual_seed(9))}
    distances = torch.tensor([0, 1])

    with torch.inference_mode():
        a = model.batch_predict(m, c, distances)
        b = model.batch_predict(m, other_heads, distances)

    assert not torch.allclose(a, b)


def test_ac3_version_2_pair_scores_read_the_anaphor_head_embedding_too():
    model = _ranker(2)
    m, c = _batch(2, seed=1), _batch(2, seed=2)
    other_heads = {**m, "head_emb": torch.randn(2, EMB, generator=torch.Generator().manual_seed(9))}
    distances = torch.tensor([0, 1])

    with torch.inference_mode():
        a = model.batch_predict(m, c, distances)
        b = model.batch_predict(other_heads, c, distances)

    assert not torch.allclose(a, b)


@pytest.mark.parametrize("key", ["det_idx", "number_idx"])
def test_ac4_version_2_pair_scores_read_the_determiner_and_number(key: str):
    model = _ranker(2)
    m, c = _batch(2, seed=1), _batch(2, seed=2)
    changed = {**c, key: torch.tensor([0, 0])}
    distances = torch.tensor([0, 1])

    with torch.inference_mode():
        a = model.batch_predict(m, c, distances)
        b = model.batch_predict(m, changed, distances)

    assert not torch.allclose(a, b)


@pytest.mark.parametrize("key", ["det_idx", "number_idx", "head_emb"])
def test_ac5_version_1_pair_scores_ignore_the_new_features(key: str):
    model = _ranker(1)
    m, c = _batch(2, seed=1), _batch(2, seed=2)
    replacement = torch.zeros_like(c[key])
    distances = torch.tensor([0, 1])

    with torch.inference_mode():
        a = model.batch_predict(m, c, distances)
        b = model.batch_predict(m, {**c, key: replacement}, distances)

    assert torch.equal(a, b)


def test_ac4_version_2_still_applies_the_hard_masks():
    model = _ranker(2)
    m = _batch(3, seed=1, gender=[MASC, FEM, NEUT])
    c = _batch(3, seed=2, gender=[NEUT, MASC, MASC])

    with torch.inference_mode():
        scores = model.batch_predict(m, c, torch.tensor([1, 1, 1]))

    assert scores.tolist() == [MASK_SCORE] * 3


def test_ac4_version_2_unmasked_pairs_score_above_mask_score():
    model = _ranker(2)
    m = _batch(2, seed=1, gender=[NEUT, MASC])
    c = _batch(2, seed=2, gender=[NEUT, MASC])

    with torch.inference_mode():
        scores = model.batch_predict(m, c, torch.tensor([1, 2]))

    assert all(s > MASK_SCORE for s in scores.tolist())


# ====================================================================================================================
# AC4 / AC5: ``forward`` on one mention matches ``no_antecedent_scores`` and ``batch_predict``
# ====================================================================================================================


def _rows(batch: dict[str, torch.Tensor]) -> list[dict[str, Any]]:
    """Split a batch (with the version-2 keys) into per-mention feature dicts, as ``create_coref_mention`` builds."""
    n = batch["emb"].shape[0]
    return [
        {
            "emb": batch["emb"][i].numpy(),
            "head_emb": batch["head_emb"][i].numpy(),
            **{key: int(batch[key][i]) for key in ("pos_idx", "ner_idx", "gender_idx", "det_idx", "number_idx")},
        }
        for i in range(n)
    ]


@pytest.mark.parametrize("version", [1, 2])
def test_ac4_forward_is_the_no_antecedent_score_followed_by_the_batch_predict_scores(version: int):
    model = _ranker(version)
    if version == 1:
        with torch.no_grad():
            model.dummy_score.fill_(0.75)
    mention_batch = _batch(1, seed=1, gender=[NEUT])
    candidate_batch = _batch(3, seed=2, gender=[NEUT, MASC, NEUT], det=[1, 2, 3], number=[1, 2, 1])
    distances = torch.tensor([0, 1, 2])
    m_dict = {key: tensor.expand(3, *tensor.shape[1:]) for key, tensor in mention_batch.items()}

    with torch.inference_mode():
        scores = model(_rows(mention_batch)[0], _rows(candidate_batch), distances)
        no_antecedent = cast(Any, model).no_antecedent_scores(mention_batch)
        expected = model.batch_predict(m_dict, candidate_batch, distances)

    assert scores.shape == (4,)
    assert torch.allclose(scores[:1], no_antecedent)
    assert torch.allclose(scores[1:], expected)
    if version == 1:
        assert scores[0].item() == pytest.approx(0.75)


def test_ac4_version_2_forward_uses_the_anaphors_own_no_antecedent_score():
    model = _ranker(2)
    first, second = _rows(_batch(2, seed=1, det=[1, 3], number=[1, 2]))
    candidates = _rows(_batch(2, seed=2))
    distances = torch.tensor([1, 2])

    with torch.inference_mode():
        first_scores = model(first, candidates, distances)
        second_scores = model(second, candidates, distances)

    assert first_scores[0].item() != pytest.approx(second_scores[0].item())


@pytest.mark.parametrize("version", [1, 2])
def test_ac4_forward_without_candidates_returns_only_the_no_antecedent_score(version: int):
    model = _ranker(version)
    if version == 1:
        with torch.no_grad():
            model.dummy_score.fill_(-0.5)
    mention_batch = _batch(1, seed=4)

    with torch.inference_mode():
        scores = model(_rows(mention_batch)[0], [], torch.tensor([], dtype=torch.long))
        no_antecedent = cast(Any, model).no_antecedent_scores(mention_batch)

    assert scores.shape == (1,)
    assert torch.allclose(scores, no_antecedent)
    if version == 1:
        assert scores.item() == pytest.approx(-0.5)


# ====================================================================================================================
# AC4: the neural pass compares against each anaphor's own no-antecedent score
# ====================================================================================================================


@dataclass
class Tok:
    text: str
    pos: str
    tag: str
    dep: str
    head: int | None
    meta: dict[str, Any] = field(default_factory=dict)


def _one_hot(i: int) -> np.ndarray:
    vec = np.zeros(DIM, dtype=np.float32)
    vec[i] = 1.0
    return vec


_LIVE_DOCUMENTS: list[Document] = []


def _np(words: Sequence[tuple[str, str]], *, at: int, head: int, dep: str) -> list[Tok]:
    last = at + len(words) - 1
    tags = {"DET": "DT", "PROPN": "NNP", "NOUN": "NN"}
    out: list[Tok] = []
    for i, (text, pos) in enumerate(words):
        if at + i == last:
            out.append(Tok(text, pos, tags[pos], dep, head, {Metadata.NUMBER: "Sing"}))
        else:
            out.append(Tok(text, pos, tags[pos], "det" if pos == "DET" else "compound", last))
    return out


def _intrans(words: Sequence[tuple[str, str]], verb: str) -> list[Tok]:
    n = len(words)
    return [
        *_np(words, at=0, head=n, dep="nsubj"),
        Tok(verb, "VERB", "VBD", "ROOT", None),
        Tok(".", "PUNCT", ".", "punct", n),
    ]


def _trans(subject: Sequence[tuple[str, str]], obj: Sequence[tuple[str, str]], verb: str) -> list[Tok]:
    n = len(subject)
    return [
        *_np(subject, at=0, head=n, dep="nsubj"),
        Tok(verb, "VERB", "VBD", "ROOT", None),
        *_np(obj, at=n + 1, head=n, dep="dobj"),
        Tok(".", "PUNCT", ".", "punct", n),
    ]


def _doc(sentences: Sequence[Sequence[Tok]], entities: Sequence[tuple[int, int, str]]) -> Document:
    """Sentences with sentence-local heads, one-hot token embeddings, entities and nsubj/dobj noun chunks."""
    flat = [t for sent in sentences for t in sent]
    assert len(flat) < DIM
    doc = Document.create_text_document(
        document_id="doc-ranker-v2",
        document_title="Ranker v2",
        text_content=" ".join(t.text for t in flat),
        document_metadata={"language": "en"},
    )
    offset = 0
    char = 0
    sentence_of: dict[int, int] = {}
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
            doc.text.add_annotation(
                start=idx,
                end=idx + 1,
                type_=AnnotationTypes.TOKEN,
                value=t.pos,
                content=t.text,
                source="core",
                sentence_index=s_idx,
                metadata_json={
                    Metadata.TAG: t.tag,
                    Metadata.RELATION: t.dep,
                    Metadata.HEAD: offset + (local if t.head is None else t.head),
                    Metadata.LEMMA: t.text.lower(),
                    Metadata.START_CHAR: char,
                    Metadata.END_CHAR: char + len(t.text),
                    **t.meta,
                },
                embedding=_one_hot(idx),
            )
            char += len(t.text) + 1
        for local, t in enumerate(sent):
            if t.dep in ("nsubj", "dobj") and t.pos != "PRON":
                start = local
                while start > 0 and sent[start - 1].head == local:
                    start -= 1
                doc.text.add_annotation(
                    start=offset + start,
                    end=offset + local + 1,
                    type_=AnnotationTypes.NOUN_CHUNK,
                    value="NP",
                    content=" ".join(x.text for x in sent[start : local + 1]),
                    source="core",
                    sentence_index=s_idx,
                    embedding=np.mean([_one_hot(offset + i) for i in range(start, local + 1)], axis=0).astype(
                        np.float32
                    ),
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
            embedding=np.mean([_one_hot(i) for i in range(start, end)], axis=0).astype(np.float32),
        )
    _LIVE_DOCUMENTS.append(doc)
    return doc


@pytest.fixture(autouse=True)
def lexicon(monkeypatch: pytest.MonkeyPatch) -> Iterator[GenderLexicon]:
    """A tiny in-memory lexicon so the bundled gender data is never read."""
    lex = GenderLexicon(data={"given_names": {}, "heads": {}, "phrases": {}}, person_nouns=(), group_nouns=())
    monkeypatch.setattr(_mention_gender, "get_gender_lexicon", lambda: lex)
    yield lex
    _LIVE_DOCUMENTS.clear()


APPLE = [("Apple", "PROPN")]
SAMSUNG = [("Samsung", "PROPN")]
THE_TECH_GIANT = [("The", "DET"), ("tech", "NOUN"), ("giant", "NOUN")]
THE_FIRM = [("The", "DET"), ("firm", "NOUN")]
GIANT_TOKEN, FIRM_TOKEN = 6, 10


def _three_sentences() -> Document:
    """``Apple sued Samsung . The tech giant won . The firm grew .``: Apple (0, 1), Samsung (2, 3), the giant (4, 7)
    with head token 6, the firm (9, 11) with head token 10."""
    return _doc(
        [_trans(APPLE, SAMSUNG, "sued"), _intrans(THE_TECH_GIANT, "won"), _intrans(THE_FIRM, "grew")],
        [(0, 1, "ORG"), (2, 3, "ORG")],
    )


def _state(doc: Document) -> CorefState:
    return CorefState(extract_sieve_mentions(doc))


def _cluster_of(state: CorefState, span: tuple[int, int]) -> int:
    mention = next(m for m in state.mentions if (m.start, m.end) == span)
    return state.find(mention.index)


class PerAnaphorRanker:
    """A ranker stand-in: pairs with Apple (token 0) score ``link``, others ``-5``; the no-antecedent score of an
    anaphor whose embedding covers a token in ``low`` is ``-10``, every other anaphor's ``10``. Its global
    ``dummy_score`` is ``dummy``, which a version-2 pass must ignore."""

    def __init__(self, low: Sequence[int] = (), *, link: float = 5.0, high: float = 10.0, dummy: float = 0.0) -> None:
        self.low = list(low)
        self.link = link
        self.high = high
        self.dummy_score = torch.tensor([dummy])
        self.max_distance_bins = 10
        self.device = "cpu"
        self.feature_version = 2
        self.no_antecedent_calls: list[dict[str, torch.Tensor]] = []

    def eval(self) -> PerAnaphorRanker:
        return self

    def batch_predict(
        self, m_dict: dict[str, torch.Tensor], c_dict: dict[str, torch.Tensor], distances: torch.Tensor
    ) -> torch.Tensor:
        return torch.where(c_dict["emb"][:, 0] > 0, torch.tensor(self.link), torch.tensor(-5.0))

    def no_antecedent_scores(self, m_dict: dict[str, torch.Tensor]) -> torch.Tensor:
        self.no_antecedent_calls.append({k: v.clone() for k, v in m_dict.items()})
        emb = m_dict["emb"]
        scores = torch.full((emb.shape[0],), self.high)
        for token in self.low:
            scores = torch.where(emb[:, token] > 0, torch.tensor(-10.0), scores)
        return scores


def test_ac4_pass_merges_only_anaphors_whose_candidate_beats_their_own_no_antecedent_score():
    """The firm's own score (-10) is beaten by Apple (5); the giant's and Samsung's (10) are not, even though Apple
    beats the global dummy score (0)."""
    doc = _three_sentences()
    state = _state(doc)

    neural_semantic_pass(state, doc, cast(Any, PerAnaphorRanker(low=[FIRM_TOKEN], dummy=0.0)))

    assert _cluster_of(state, (9, 11)) == _cluster_of(state, (0, 1))
    assert _cluster_of(state, (4, 7)) != _cluster_of(state, (0, 1))
    assert _cluster_of(state, (2, 3)) != _cluster_of(state, (0, 1))


def test_ac4_pass_does_not_merge_when_the_candidate_beats_only_the_global_dummy():
    doc = _three_sentences()
    state = _state(doc)

    neural_semantic_pass(state, doc, cast(Any, PerAnaphorRanker(low=[], dummy=-100.0)))

    assert all(len(c.mentions) == 1 for c in state.clusters())


def test_ac4_pass_merges_when_the_candidate_beats_the_own_score_but_not_the_global_dummy():
    doc = _three_sentences()
    state = _state(doc)

    neural_semantic_pass(state, doc, cast(Any, PerAnaphorRanker(low=[GIANT_TOKEN], dummy=100.0)))

    assert _cluster_of(state, (4, 7)) == _cluster_of(state, (0, 1))


def test_ac4_pass_does_not_merge_on_a_tie_with_the_own_score():
    doc = _three_sentences()
    state = _state(doc)

    neural_semantic_pass(state, doc, cast(Any, PerAnaphorRanker(low=[], link=10.0, high=10.0, dummy=-100.0)))

    assert all(len(c.mentions) == 1 for c in state.clusters())


def test_ac4_pass_asks_for_the_no_antecedent_score_of_each_anaphors_own_rows():
    from lang3s.nlp.pipeline.coref import batch_anaphor_examples, iter_anaphor_examples

    doc = _three_sentences()
    expected = [batch_anaphor_examples([e]).mention_batch for e in iter_anaphor_examples(_state(doc))]
    ranker = PerAnaphorRanker(low=[])

    neural_semantic_pass(_state(doc), doc, cast(Any, ranker))

    assert len(ranker.no_antecedent_calls) == len(expected) == 3
    for got, want in zip(ranker.no_antecedent_calls, expected):
        assert torch.equal(got["emb"], want["emb"])
        for key in ("det_idx", "number_idx", "head_emb"):
            assert torch.equal(got[key], want[key]), key


def test_ac5_pass_with_a_real_version_1_ranker_compares_against_its_dummy_score():
    doc = _three_sentences()
    ranker = _ranker(1, embedding_dim=DIM)

    with torch.no_grad():
        ranker.dummy_score.fill_(1e9)
    never = _state(doc)
    neural_semantic_pass(never, doc, ranker)

    with torch.no_grad():
        ranker.dummy_score.fill_(-1e9)
    always = _state(doc)
    neural_semantic_pass(always, doc, ranker)

    assert all(len(c.mentions) == 1 for c in never.clusters())
    assert any(len(c.mentions) > 1 for c in always.clusters())


def test_ac4_pass_with_a_real_version_2_ranker_uses_its_per_anaphor_scores(monkeypatch: pytest.MonkeyPatch):
    doc = _three_sentences()
    ranker = _ranker(2, embedding_dim=DIM)
    if hasattr(ranker, "dummy_score"):
        with torch.no_grad():
            ranker.dummy_score.fill_(-1e9)

    monkeypatch.setattr(ranker, "no_antecedent_scores", lambda m: torch.full((m["emb"].shape[0],), 1e9))
    never = _state(doc)
    neural_semantic_pass(never, doc, ranker)

    monkeypatch.setattr(ranker, "no_antecedent_scores", lambda m: torch.full((m["emb"].shape[0],), -1e9))
    always = _state(doc)
    neural_semantic_pass(always, doc, ranker)

    assert all(len(c.mentions) == 1 for c in never.clusters())
    assert any(len(c.mentions) > 1 for c in always.clusters())


def test_ac4_pass_runs_a_real_version_2_ranker_end_to_end():
    """No patching: the version-2 ranker scores the builder's batches (with head embeddings) without crashing."""
    doc = _three_sentences()
    state = _state(doc)

    neural_semantic_pass(state, doc, _ranker(2, embedding_dim=DIM))

    assert len(state.mentions) == 4


# ====================================================================================================================
# AC5: checkpoints in HybridCorefPipeline.load
# ====================================================================================================================


@pytest.fixture
def models_dir(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    monkeypatch.setattr(config, "root_dir", tmp_path / "root")
    config.models_dir.mkdir(parents=True, exist_ok=True)
    return config.models_dir


def _save(path: Path, model: FastCorefRanker, **extra: Any) -> dict[str, torch.Tensor]:
    state = {k: v.detach().clone() for k, v in model.state_dict().items()}
    payload = {
        "embedding_dim": model.embedding_dim,
        "hidden_dim": model.hidden_dim,
        "max_distance_bins": model.max_distance_bins,
        "model_state_dict": state,
        "example_format": "hybrid-v1",
        **extra,
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    torch.save(payload, path)
    return state


def _assert_state(model: Any, saved: dict[str, torch.Tensor]) -> None:
    loaded = model.state_dict()
    assert set(loaded) == set(saved)
    for key, tensor in saved.items():
        assert torch.equal(loaded[key], tensor), key


def _warnings(caplog: pytest.LogCaptureFixture) -> list[logging.LogRecord]:
    return [r for r in caplog.records if r.levelno >= logging.WARNING]


def test_ac5_hybrid_load_builds_a_version_2_ranker_from_a_version_2_checkpoint(
    models_dir: Path, caplog: pytest.LogCaptureFixture
):
    caplog.set_level(logging.DEBUG)
    saved = _save(models_dir / "coref.pt", _ranker(2, seed=4), feature_version=2, meta_dim=16)

    pipeline = HybridCorefPipeline.load()

    assert pipeline.ranker is not None
    assert cast(Any, pipeline.ranker).feature_version == 2
    _assert_state(pipeline.ranker, saved)
    assert pipeline.stages == ("sieve", "neural", "hobbs")
    assert _warnings(caplog) == []


def test_ac5_hybrid_load_uses_the_checkpoints_meta_dim(models_dir: Path):
    saved = _save(models_dir / "coref.pt", _ranker(2, seed=4, meta_dim=8), feature_version=2, meta_dim=8)

    pipeline = HybridCorefPipeline.load()

    assert pipeline.ranker is not None
    _assert_state(pipeline.ranker, saved)
    assert tuple(pipeline.ranker.pos_embeddings.weight.shape) == (18, 8)


def test_ac5_hybrid_load_of_a_version_2_checkpoint_scores_per_anaphor(models_dir: Path):
    model = _ranker(2, seed=4)
    _save(models_dir / "coref.pt", model, feature_version=2, meta_dim=16)
    batch = _batch(3, seed=1)

    pipeline = HybridCorefPipeline.load()

    assert pipeline.ranker is not None
    with torch.inference_mode():
        got = cast(Any, pipeline.ranker).no_antecedent_scores(batch)
        want = cast(Any, model).no_antecedent_scores(batch)
    assert torch.allclose(got, want)


def test_ac5_hybrid_load_of_a_legacy_checkpoint_builds_the_unchanged_version_1_ranker(
    models_dir: Path, caplog: pytest.LogCaptureFixture
):
    caplog.set_level(logging.DEBUG)
    legacy = _ranker(1, seed=5)
    with torch.no_grad():
        legacy.dummy_score.fill_(0.75)
    saved = _save(models_dir / "coref.pt", legacy)

    pipeline = HybridCorefPipeline.load()

    assert pipeline.ranker is not None
    assert cast(Any, pipeline.ranker).feature_version == 1
    _assert_state(pipeline.ranker, saved)
    assert {k: tuple(v.shape) for k, v in pipeline.ranker.state_dict().items()} == LEGACY_SHAPES
    scores = cast(Any, pipeline.ranker).no_antecedent_scores(_batch(2, seed=1, legacy=True))
    assert scores.tolist() == [0.75, 0.75]
    assert _warnings(caplog) == []


def test_ac5_hybrid_load_of_a_legacy_checkpoint_scores_legacy_batches_as_before(models_dir: Path):
    legacy = _ranker(1, seed=5)
    _save(models_dir / "coref.pt", legacy)
    m, c = _batch(3, seed=1, legacy=True), _batch(3, seed=2, legacy=True)
    distances = torch.tensor([0, 1, 2])

    pipeline = HybridCorefPipeline.load()

    assert pipeline.ranker is not None
    with torch.inference_mode():
        assert torch.equal(pipeline.ranker.batch_predict(m, c, distances), legacy.batch_predict(m, c, distances))


def test_ac5_hybrid_load_of_an_explicit_version_1_checkpoint_builds_version_1(models_dir: Path):
    saved = _save(models_dir / "coref.pt", _ranker(1, seed=5), feature_version=1)

    pipeline = HybridCorefPipeline.load()

    assert pipeline.ranker is not None
    assert cast(Any, pipeline.ranker).feature_version == 1
    _assert_state(pipeline.ranker, saved)


@pytest.mark.parametrize("version", [1, 2])
def test_ac5_hybrid_load_reads_an_explicit_path(models_dir: Path, tmp_path: Path, version: int):
    path = tmp_path / "elsewhere" / f"coref-{version}.pt"
    extra: dict[str, Any] = {"feature_version": 2, "meta_dim": 16} if version == 2 else {}
    saved = _save(path, _ranker(version, seed=6), **extra)
    assert not (models_dir / "coref.pt").exists()

    pipeline = cast(Any, HybridCorefPipeline).load(path=path)

    assert pipeline.ranker is not None
    assert pipeline.ranker.feature_version == version
    _assert_state(pipeline.ranker, saved)


def test_ac5_hybrid_load_of_a_missing_explicit_path_warns_and_runs_without_the_ranker(
    models_dir: Path, tmp_path: Path, caplog: pytest.LogCaptureFixture
):
    caplog.set_level(logging.DEBUG)

    pipeline = cast(Any, HybridCorefPipeline).load(path=tmp_path / "missing.pt")

    assert pipeline.ranker is None
    assert pipeline.stages == ("sieve", "hobbs")
    assert _warnings(caplog)


# ====================================================================================================================
# AC5: InDocumentCoref keeps the legacy ranker and refuses version 2
# ====================================================================================================================


def test_ac5_in_document_coref_builds_a_version_1_ranker():
    model = InDocumentCoref()

    assert cast(Any, model._model).feature_version == 1  # pyright: ignore[reportPrivateUsage]


def test_ac5_in_document_coref_loads_a_legacy_checkpoint_unchanged(models_dir: Path):
    saved = _save(models_dir / "coref.pt", _ranker(1, seed=7))

    loaded = InDocumentCoref.load_coref_model()

    ranker = cast(Any, loaded._model)  # pyright: ignore[reportPrivateUsage]
    assert ranker.feature_version == 1
    _assert_state(ranker, saved)


def test_ac5_in_document_coref_loads_an_explicit_version_1_checkpoint(models_dir: Path):
    saved = _save(models_dir / "coref.pt", _ranker(1, seed=7), feature_version=1)

    loaded = InDocumentCoref.load_coref_model()

    _assert_state(loaded._model, saved)  # pyright: ignore[reportPrivateUsage]


def test_ac5_in_document_coref_refuses_a_version_2_checkpoint_with_a_warning(
    models_dir: Path, caplog: pytest.LogCaptureFixture
):
    caplog.set_level(logging.DEBUG)
    _save(models_dir / "coref.pt", _ranker(2, seed=7), feature_version=2, meta_dim=16)

    with pytest.raises(ValueError):
        InDocumentCoref.load_coref_model()

    warnings = _warnings(caplog)
    assert warnings, "refusing a version-2 checkpoint must log a warning"
    assert any("feature_version" in r.getMessage() or "version" in r.getMessage().lower() for r in warnings)
