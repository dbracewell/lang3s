"""Story 140: the neural pass must not link an ambiguous surname.

In the benchmark document ``trap-01`` ("John Smith ... Mary Smith ... Coach Smith said ... Mary Smith said ...") the
head-match sieves leave ``Coach Smith`` unmerged because two earlier Smiths with different given names exist, but the
neural semantic pass then links it to ``Mary Smith``. Required behaviour: ``iter_anaphor_examples`` skips an anaphor
that the shared ``ambiguous_surname`` rule finds ambiguous, so a ranker that prefers ``Mary Smith`` above the
no-antecedent score can no longer merge ``Coach Smith`` into her cluster (AC3). A surname with a single earlier full
name is still linked by the neural pass (AC4).

The trap document is parsed with the installed ``en_core_web_sm`` through ``load_benchmark`` (as the story 116 gate
does), restricted to ``trap-01``. Embeddings are deterministic: every token gets its own seeded random vector with a
zero marker dimension, except the tokens of the preferred person's mentions, whose marker dimension is set. Span
annotations get the mean of their tokens' vectors. The fake ranker scores a candidate cluster above the
no-antecedent score exactly when its (mean) embedding carries the marker. Nothing is downloaded and no GPU is used.
"""

from __future__ import annotations

import json
from collections.abc import Collection, Iterable
from pathlib import Path
from typing import Any, cast

import numpy as np
import pytest
import torch

from lang3s.core import config
from lang3s.nlp.pipeline.coref.eval.benchmark import BenchmarkDocument, align_char_span, load_benchmark
from lang3s.nlp.pipeline.coref.eval.coref_eval import extract_predicted_clusters
from lang3s.nlp.pipeline.coref.hybrid import HybridCorefPipeline
from lang3s.nlp.pipeline.spacy import core_nlp
from lang3s.nlp.schema import AnnotationTypes, Document

FIXTURE = Path(__file__).parent / "fixtures" / "coref_benchmark.json"
DIM = config.semantic_embedding_dimension
MARKER = 0
LINK_SCORE = 5.0
NO_LINK_SCORE = -5.0

Span = tuple[int, int]


class MarkerRanker:
    """``FastCorefRanker`` stand-in: a candidate scores above the no-antecedent score (0) iff it carries the marker."""

    def __init__(self) -> None:
        self.max_distance_bins = 10
        self.device = "cpu"
        self.calls = 0

    def eval(self) -> MarkerRanker:
        return self

    def batch_predict(
        self, m_dict: dict[str, torch.Tensor], c_dict: dict[str, torch.Tensor], distances: torch.Tensor
    ) -> torch.Tensor:
        self.calls += 1
        marked = c_dict["emb"][:, MARKER] > 1.0
        return torch.where(marked, torch.tensor(LINK_SCORE), torch.tensor(NO_LINK_SCORE))

    def no_antecedent_scores(self, m_dict: dict[str, torch.Tensor]) -> torch.Tensor:
        return torch.zeros(m_dict["emb"].shape[0])


def _mark(document: Document, marked: Iterable[Span], seed: int = 0) -> None:
    """Seeded random token vectors with the marker dimension set only on the ``marked`` spans' tokens."""
    rng = np.random.default_rng(seed)
    marked_tokens = {i for start, end in marked for i in range(start, end)}
    tokens = document.text.tokens
    for token in tokens:
        vector = rng.standard_normal(DIM).astype(np.float32)
        vector[MARKER] = 10.0 if token.start in marked_tokens else 0.0
        token.embedding = vector
    for annotation in document.text.annotations:
        if annotation.type_ in (AnnotationTypes.TOKEN, AnnotationTypes.SENTENCE):
            continue
        annotation.embedding = np.mean([t.embedding for t in tokens[annotation.start : annotation.end]], axis=0)


def _cluster_of(document: Document, span: Span) -> frozenset[Any]:
    return next((c for c in extract_predicted_clusters(document) if span in c), frozenset({span}))


def _clusters(document: Document) -> list[list[Any]]:
    return [sorted(c) for c in extract_predicted_clusters(document)]


def _run(document: Document, ranker: MarkerRanker, stages: Collection[str] | None = None) -> Document:
    """A resolved deep copy of ``document``; ``stages=None`` runs the pipeline's default stages."""
    resolved = document.model_copy(deep=True)
    options: dict[str, Any] = {} if stages is None else {"stages": stages}
    HybridCorefPipeline(ranker=cast(Any, ranker), **options).run(resolved)
    return resolved


# --------------------------------------------------------------------------------------------------------------------
# AC3: trap-01
# --------------------------------------------------------------------------------------------------------------------


@pytest.fixture(scope="module")
def trap_01(tmp_path_factory: pytest.TempPathFactory) -> BenchmarkDocument:
    """``trap-01`` alone, loaded (parsed and aligned) exactly as the story 116 benchmark loads it."""
    data = json.loads(FIXTURE.read_text(encoding="utf-8"))
    data["documents"] = [d for d in data["documents"] if d["name"] == "trap-01"]
    assert len(data["documents"]) == 1, "the benchmark fixture has no trap-01 document"
    path = tmp_path_factory.mktemp("trap-01") / "benchmark.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    (doc,) = load_benchmark(path)
    return doc


def _spans(doc: BenchmarkDocument, text: str) -> list[Span]:
    content = doc.document.text.content
    spans: list[Span] = []
    start = content.find(text)
    while start >= 0:
        span = align_char_span(doc.document, start, start + len(text))
        assert span is not None, f"{text!r} at {start} does not align to tokens"
        spans.append(span)
        start = content.find(text, start + 1)
    return spans


def test_trap_01_has_the_expected_smiths(trap_01: BenchmarkDocument):
    assert len(_spans(trap_01, "John Smith")) == 1
    assert len(_spans(trap_01, "Mary Smith")) == 2
    assert len(_spans(trap_01, "Coach Smith")) == 1


def test_neural_pass_does_not_merge_coach_smith_into_mary_smith_in_trap_01(trap_01: BenchmarkDocument):
    mary = _spans(trap_01, "Mary Smith")
    (coach,) = _spans(trap_01, "Coach Smith")
    _mark(trap_01.document, mary)
    ranker = MarkerRanker()

    resolved = _run(trap_01.document, ranker)

    assert ranker.calls > 0, "the fake ranker was never consulted"
    mary_cluster = _cluster_of(resolved, mary[0])
    assert mary[1] in mary_cluster, f"the two Mary Smith mentions are one person: {_clusters(resolved)}"
    assert coach not in mary_cluster, f"Coach Smith was merged into Mary Smith's cluster: {_clusters(resolved)}"


# --------------------------------------------------------------------------------------------------------------------
# AC4: a surname with a single earlier full name is still linked by the neural pass
# --------------------------------------------------------------------------------------------------------------------

JOHN_THEN_COACH = "John Smith coaches the soccer team. Coach Smith said his players would win on Saturday."


def _parse(text: str) -> Document:
    doc = Document.create_text_document(
        document_id="doc-single-smith",
        document_title="Single Smith",
        text_content=text,
        document_metadata={"language": "en"},
    )
    core_nlp("en", [doc])
    return doc


def _text_span(document: Document, text: str) -> Span:
    start = document.text.content.index(text)
    span = align_char_span(document, start, start + len(text))
    assert span is not None, f"{text!r} does not align to tokens"
    return span


def test_neural_pass_still_links_a_surname_with_a_single_earlier_full_name():
    """Only the neural stage runs, so the link comes from the neural pass rather than the head-match sieves."""
    document = _parse(JOHN_THEN_COACH)
    john = _text_span(document, "John Smith")
    coach = _text_span(document, "Coach Smith")
    _mark(document, [john])
    ranker = MarkerRanker()

    resolved = _run(document, ranker, stages=("neural",))

    assert ranker.calls > 0, "the fake ranker was never consulted"
    assert coach in _cluster_of(resolved, john), f"Coach Smith was not linked to John Smith: {_clusters(resolved)}"
