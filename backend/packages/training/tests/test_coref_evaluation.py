"""Story 115: reading predicted clusters from ``Metadata.COREF`` and per-phenomenon / per-profile coref evaluation.

Interface under test (approved design, ``lang3s.training.coref.eval.coref_eval``; the package root re-exports
nothing):

- ``PHENOMENA = ("pronominal", "nominal_alias", "appositive_prednom", "acronym_demonym", "quoted_speech",
  "gender_disambiguation", "precision_trap")``.
- ``GoldCluster(spans, phenomena=frozenset())`` - frozen; token spans ``[start, end)``; an unknown phenomenon raises
  ``ValueError``. ``GoldDocument(document, clusters, name="")``.
- ``mention_key(document, span, match="exact")`` - ``"exact"`` gives the ``(start, end)`` tuple, ``"head"`` the token
  index of the span's head (the first non-punctuation token whose ``Metadata.HEAD`` lies outside the span or is itself
  or ``None``, else the span's last token); any other mode raises ``ValueError``.
- ``extract_predicted_clusters(document, *, match="exact") -> list[frozenset]`` - groups the entity annotations by
  their ``Metadata.COREF`` value, adds the canonical entity whose ``id`` is that value (when present), keys every member
  with ``mention_key`` and returns one frozenset per coref id. Unstamped non-canonical entities are ignored.
- ``evaluate_document(gold_doc, *, match="exact") -> DocumentEvaluation(name, metrics, by_phenomenon)``. Per phenomenon
  P present on the document's gold clusters: gold = the clusters tagged P, predicted = each predicted cluster
  intersected with those clusters' mention keys, empty intersections dropped.
- ``evaluate_corpus(gold_docs, *, match="exact") -> CorpusEvaluation(documents, metrics, by_phenomenon)`` - micro
  averages over documents (per phenomenon: over the documents that have it).
- ``compare_profiles(gold_docs, profiles, *, ranker=None, match="exact") -> ComparisonReport`` - per profile builds
  ``HybridCorefPipeline(ranker=ranker, stages=stages)`` through the module-level name
  ``_coref_eval.HybridCorefPipeline`` (the tests monkeypatch it with a fake), runs it on
  ``document.model_copy(deep=True)`` of each gold document and evaluates the copies. ``ComparisonReport.profiles``
  keeps profile order; ``format_table()`` and ``format_phenomenon_table()`` render percentages with two decimals.

Documents are hand-built with tokens (``Metadata.HEAD`` as document token indices), entity annotations with explicit
ids and ``Metadata.COREF`` stamps, like ``test_hybrid_coref_pipeline.py``. No spaCy model, no ``coref.pt``, no GPU.
Every expected score is calculated by hand in the comments next to it.
"""

from __future__ import annotations

import re
from collections.abc import Collection, Sequence
from dataclasses import dataclass
from typing import Any

import pytest

from lang3s.nlp.schema import AnnotationTypes, Document, Metadata
from lang3s.training.coref.eval import conll_metrics as _conll_metrics
from lang3s.training.coref.eval import coref_eval as _coref_eval
from lang3s.training.coref.eval.conll_metrics import CorefMetrics, Score, micro_average
from lang3s.training.coref.eval.coref_eval import (
    PHENOMENA,
    ComparisonReport,
    CorpusEvaluation,
    DocumentEvaluation,
    GoldCluster,
    GoldDocument,
    compare_profiles,
    evaluate_corpus,
    evaluate_document,
    extract_predicted_clusters,
    mention_key,
)

Span = tuple[int, int]

# --------------------------------------------------------------------------------------------------------------------
# Hand-built documents
# --------------------------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Tok:
    """A token spec; ``head`` is a document token index (``None`` means the token is its own head)."""

    text: str
    pos: str
    dep: str = "dep"
    head: int | None = None


@dataclass(frozen=True)
class Ent:
    """An entity annotation over ``[start, end)`` with an explicit id and an optional ``Metadata.COREF`` stamp."""

    id: str
    start: int
    end: int
    value: str = "PERSON"
    coref: str | None = None


def _build(sentences: list[list[Tok]], entities: Sequence[Ent] = (), document_id: str = "doc") -> Document:
    flat = [t for sent in sentences for t in sent]
    doc = Document.create_text_document(
        document_id=document_id,
        document_title=document_id,
        text_content=" ".join(t.text for t in flat),
        document_metadata={"language": "en"},
    )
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
            doc.text.add_annotation(
                start=idx,
                end=idx + 1,
                type_=AnnotationTypes.TOKEN,
                value=t.pos,
                content=t.text,
                source="core",
                sentence_index=s_idx,
                metadata_json={
                    Metadata.RELATION: t.dep,
                    Metadata.HEAD: idx if t.head is None else t.head,
                    Metadata.LEMMA: t.text.lower(),
                },
            )
        offset += len(sent)
    for ent in entities:
        metadata: dict[str, Any] = {}
        if ent.coref is not None:
            metadata[Metadata.COREF] = ent.coref
            metadata[Metadata.COREF_TEXT] = ent.coref
        doc.text.add_annotation(
            id=ent.id,
            start=ent.start,
            end=ent.end,
            type_=AnnotationTypes.ENTITY,
            value=ent.value,
            content=" ".join(t.text for t in flat[ent.start : ent.end]),
            source="ner",
            sentence_index=sentence_of[ent.start],
            metadata_json=metadata,
        )
    return doc


# "Barack Obama said he would visit Paris . The president arrived ."
#    0      1     2   3   4     5     6   7  8      9        10    11
OBAMA_SENTENCES = [
    [
        Tok("Barack", "PROPN", "compound", 1),
        Tok("Obama", "PROPN", "nsubj", 2),
        Tok("said", "VERB", "ROOT"),
        Tok("he", "PRON", "nsubj", 5),
        Tok("would", "AUX", "aux", 5),
        Tok("visit", "VERB", "ccomp", 2),
        Tok("Paris", "PROPN", "dobj", 5),
        Tok(".", "PUNCT", "punct", 2),
    ],
    [
        Tok("The", "DET", "det", 9),
        Tok("president", "NOUN", "nsubj", 10),
        Tok("arrived", "VERB", "ROOT"),
        Tok(".", "PUNCT", "punct", 10),
    ],
]


def _obama_document(*, stamped: bool = True) -> Document:
    """Barack Obama (canonical ``e-obama``) with ``he`` and ``The president`` stamped to it; Paris is unstamped."""
    coref = "e-obama" if stamped else None
    return _build(
        OBAMA_SENTENCES,
        [
            Ent("e-obama", 0, 2),
            Ent("e-he", 3, 4, coref=coref),
            Ent("e-paris", 6, 7, value="GPE"),
            Ent("e-president", 8, 10, coref=coref),
        ],
        document_id="obama",
    )


# "Barack Obama said he met Michelle Obama . She smiled ."
#    0      1     2   3   4     5        6   7  8    9    10
TRAP_SENTENCES = [
    [
        Tok("Barack", "PROPN", "compound", 1),
        Tok("Obama", "PROPN", "nsubj", 2),
        Tok("said", "VERB", "ROOT"),
        Tok("he", "PRON", "nsubj", 4),
        Tok("met", "VERB", "ccomp", 2),
        Tok("Michelle", "PROPN", "compound", 6),
        Tok("Obama", "PROPN", "dobj", 4),
        Tok(".", "PUNCT", "punct", 2),
    ],
    [
        Tok("She", "PRON", "nsubj", 9),
        Tok("smiled", "VERB", "ROOT"),
        Tok(".", "PUNCT", "punct", 9),
    ],
]
A: Span = (0, 2)  # Barack Obama
B: Span = (3, 4)  # he
C: Span = (5, 7)  # Michelle Obama
D: Span = (8, 9)  # She

TRAP_GOLD_CLUSTERS = (
    GoldCluster(spans=(A, B), phenomena=frozenset({"pronominal", "precision_trap"})),
    GoldCluster(spans=(C, D), phenomena=frozenset({"gender_disambiguation", "precision_trap"})),
)


def _trap_document(*, he: str | None = None, michelle: str | None = None, she: str | None = None) -> Document:
    """The precision-trap document; keyword arguments set the ``Metadata.COREF`` stamps of B, C and D."""
    return _build(
        TRAP_SENTENCES,
        [
            Ent("e-barack", *A),
            Ent("e-he", *B, coref=he),
            Ent("e-michelle", *C, coref=michelle),
            Ent("e-she", *D, coref=she),
        ],
        document_id="trap",
    )


def _false_merge_gold() -> GoldDocument:
    """Predicted {A, B, C}: ``he`` resolved, Michelle Obama falsely merged into Barack Obama, ``She`` unresolved."""
    return GoldDocument(
        document=_trap_document(he="e-barack", michelle="e-barack"),
        clusters=TRAP_GOLD_CLUSTERS,
        name="trap",
    )


# Hand calculation for gold {A,B},{C,D} vs predicted {A,B,C}:
#   MUC   recall:    {A,B} -> 1 part -> 1/1; {C,D} -> {C}, {D missing} -> 0/1             -> 1/2
#         precision: {A,B,C} -> {A,B},{C} -> (3-2)/(3-1)                                    -> 1/2      F1 1/2
#   B3    recall:    {A,B}: 4/2 = 2; {C,D}: 1/2 -> 2.5 / 4                                  -> 5/8
#         precision: {A,B,C}: (4 + 1)/3 = 5/3 -> (5/3) / 3                                  -> 5/9      F1 10/17
#   CEAF-e phi4({A,B},{A,B,C}) = 4/5, phi4({C,D},{A,B,C}) = 2/5 -> best 4/5
#         recall 0.8/2 = 0.4, precision 0.8/1 = 0.8                                                     F1 8/15
FALSE_MERGE_CONLL = (1 / 2 + 10 / 17 + 8 / 15) / 3  # = 0.540523 -> "54.05"

# gender_disambiguation projection: gold {C,D} vs predicted {A,B,C} & {C,D} = {C}
#   MUC   recall: {C},{D missing} -> 0/1; precision: singleton {C} -> 0/0             F1 0
#   B3    recall: (1/2) / 2 = 1/4; precision: 1/1 = 1                                  F1 2*(1/4)/(5/4) = 2/5
#   CEAF-e phi4({C,D},{C}) = 2/3 -> recall 2/3, precision 2/3                          F1 2/3
GENDER_CONLL = (0 + 2 / 5 + 2 / 3) / 3  # = 16/45 = 0.355556 -> "35.56"


def _assert_prf(score: Score, precision: float, recall: float, f1: float) -> None:
    assert score.precision == pytest.approx(precision)
    assert score.recall == pytest.approx(recall)
    assert score.f1 == pytest.approx(f1)


# --------------------------------------------------------------------------------------------------------------------
# Package exports
# --------------------------------------------------------------------------------------------------------------------


def test_package_exports_evaluation_names() -> None:
    expected = {
        "PHENOMENA",
        "ComparisonReport",
        "CorefMetrics",
        "CorpusEvaluation",
        "DocumentEvaluation",
        "GoldCluster",
        "GoldDocument",
        "Score",
        "b_cubed",
        "ceaf_e",
        "compare_profiles",
        "evaluate_corpus",
        "evaluate_document",
        "evaluate_partitions",
        "extract_predicted_clusters",
        "kuhn_munkres",
        "mention_key",
        "micro_average",
        "muc",
    }
    # Story 138: the names are public from the ``eval`` modules, not re-exported by the coref package.
    public = set(_coref_eval.__all__) | set(_conll_metrics.__all__)
    assert expected <= public
    for name in expected:
        assert hasattr(_coref_eval, name) or hasattr(_conll_metrics, name)


def test_phenomena_are_the_story_categories() -> None:
    assert PHENOMENA == (
        "pronominal",
        "nominal_alias",
        "appositive_prednom",
        "acronym_demonym",
        "quoted_speech",
        "gender_disambiguation",
        "precision_trap",
    )


# --------------------------------------------------------------------------------------------------------------------
# Gold data
# --------------------------------------------------------------------------------------------------------------------


def test_gold_cluster_accepts_known_phenomena() -> None:
    cluster = GoldCluster(spans=((0, 2), (3, 4)), phenomena=frozenset(PHENOMENA))
    assert cluster.spans == ((0, 2), (3, 4))
    assert cluster.phenomena == frozenset(PHENOMENA)
    assert GoldCluster(spans=((0, 1),)).phenomena == frozenset()


def test_gold_cluster_rejects_unknown_phenomenon() -> None:
    with pytest.raises(ValueError):
        GoldCluster(spans=((0, 1),), phenomena=frozenset({"pronominal", "telepathy"}))


def test_gold_document_name_defaults_to_empty() -> None:
    gold = GoldDocument(document=_obama_document(), clusters=[])
    assert gold.name == ""


# --------------------------------------------------------------------------------------------------------------------
# mention_key
# --------------------------------------------------------------------------------------------------------------------


def test_mention_key_exact_is_the_span() -> None:
    doc = _obama_document()
    assert mention_key(doc, (8, 10)) == (8, 10)
    assert mention_key(doc, (8, 10), "exact") == (8, 10)


def test_mention_key_head_uses_dependency_head() -> None:
    doc = _obama_document()
    # "Barack" -> head 1 inside the span; "Obama" -> head 2 outside -> 1
    assert mention_key(doc, (0, 2), "head") == 1
    assert mention_key(doc, (3, 4), "head") == 3
    # "The" -> head 9 inside; "president" -> head 10 outside -> 9
    assert mention_key(doc, (8, 10), "head") == 9
    # A whole sentence: "said" is its own head (ROOT)
    assert mention_key(doc, (0, 8), "head") == 2


def test_mention_key_head_skips_punctuation() -> None:
    # '" Obama' : the quote's head (2) is outside the span but punctuation is skipped -> "Obama" (1)
    doc = _build(
        [
            [
                Tok('"', "PUNCT", "punct", 2),
                Tok("Obama", "PROPN", "nsubj", 2),
                Tok("spoke", "VERB", "ROOT"),
            ]
        ]
    )
    assert mention_key(doc, (0, 2), "head") == 1


def test_mention_key_head_falls_back_to_last_token() -> None:
    # Both tokens point at each other inside the span -> the span's last token.
    doc = _build(
        [
            [
                Tok("New", "PROPN", "compound", 1),
                Tok("York", "PROPN", "compound", 0),
                Tok("sleeps", "VERB", "ROOT"),
            ]
        ]
    )
    assert mention_key(doc, (0, 2), "head") == 1


def test_mention_key_rejects_unknown_mode() -> None:
    with pytest.raises(ValueError):
        mention_key(_obama_document(), (0, 2), "fuzzy")  # type: ignore[arg-type]


# --------------------------------------------------------------------------------------------------------------------
# extract_predicted_clusters
# --------------------------------------------------------------------------------------------------------------------


def test_extract_exact_clusters_from_coref_stamps() -> None:
    clusters = extract_predicted_clusters(_obama_document())
    # Canonical Barack Obama plus the stamped "he" and "The president"; unstamped Paris is ignored.
    assert clusters == [frozenset({(0, 2), (3, 4), (8, 10)})]


def test_extract_head_clusters_maps_spans_to_head_tokens() -> None:
    clusters = extract_predicted_clusters(_obama_document(), match="head")
    assert clusters == [frozenset({1, 3, 9})]


def test_extract_without_stamps_is_empty() -> None:
    assert extract_predicted_clusters(_obama_document(stamped=False)) == []


def test_extract_without_text_is_empty() -> None:
    doc = _obama_document()
    doc.detach()
    assert doc.text is None
    assert extract_predicted_clusters(doc) == []


def test_extract_groups_one_cluster_per_coref_id() -> None:
    doc = _trap_document(he="e-barack", she="e-michelle")
    clusters = extract_predicted_clusters(doc)
    assert len(clusters) == 2
    assert set(clusters) == {frozenset({A, B}), frozenset({C, D})}


def test_extract_without_canonical_entity_keeps_stamped_members() -> None:
    # Both stamps point at an id with no entity annotation: the cluster is just the stamped members.
    doc = _trap_document(he="missing", she="missing")
    assert extract_predicted_clusters(doc) == [frozenset({B, D})]


def test_extract_deduplicates_mentions() -> None:
    # A second entity annotation over the canonical span, also stamped to the canonical: one key, not two.
    doc = _build(
        OBAMA_SENTENCES,
        [
            Ent("e-obama", 0, 2),
            Ent("e-obama-dup", 0, 2, coref="e-obama"),
            Ent("e-he", 3, 4, coref="e-obama"),
        ],
    )
    clusters = extract_predicted_clusters(doc)
    assert clusters == [frozenset({(0, 2), (3, 4)})]


def test_extract_rejects_unknown_mode() -> None:
    with pytest.raises(ValueError):
        extract_predicted_clusters(_obama_document(), match="fuzzy")  # type: ignore[arg-type]


# --------------------------------------------------------------------------------------------------------------------
# evaluate_document and per-phenomenon metrics
# --------------------------------------------------------------------------------------------------------------------


def test_evaluate_document_overall_metrics() -> None:
    result = evaluate_document(_false_merge_gold())
    assert isinstance(result, DocumentEvaluation)
    assert result.name == "trap"
    _assert_prf(result.metrics.muc, 0.5, 0.5, 0.5)
    _assert_prf(result.metrics.b_cubed, 5 / 9, 5 / 8, 10 / 17)
    _assert_prf(result.metrics.ceaf_e, 0.8, 0.4, 8 / 15)
    assert result.metrics.conll_f1 == pytest.approx(FALSE_MERGE_CONLL)


def test_evaluate_document_only_reports_present_phenomena() -> None:
    result = evaluate_document(_false_merge_gold())
    assert set(result.by_phenomenon) == {"pronominal", "gender_disambiguation", "precision_trap"}


def test_pronominal_resolved_while_precision_trap_falsely_merged() -> None:
    result = evaluate_document(_false_merge_gold())
    # pronominal: gold {A,B}; predicted {A,B,C} & {A,B} = {A,B} -> perfect
    pronominal = result.by_phenomenon["pronominal"]
    for score in (pronominal.muc, pronominal.b_cubed, pronominal.ceaf_e):
        _assert_prf(score, 1.0, 1.0, 1.0)
    assert pronominal.conll_f1 == pytest.approx(1.0)
    # precision_trap: gold {A,B},{C,D}; predicted {A,B,C} & {A,B,C,D} = {A,B,C} -> same as overall
    trap = result.by_phenomenon["precision_trap"]
    assert trap == result.metrics
    assert trap.conll_f1 == pytest.approx(FALSE_MERGE_CONLL)
    assert trap.conll_f1 < pronominal.conll_f1


def test_projection_keeps_singletons() -> None:
    # gender_disambiguation: gold {C,D}; predicted projects to the singleton {C}, which is kept.
    gender = evaluate_document(_false_merge_gold()).by_phenomenon["gender_disambiguation"]
    assert gender.muc == Score(precision_num=0.0, precision_den=0.0, recall_num=0.0, recall_den=1.0)
    _assert_prf(gender.b_cubed, 1.0, 0.25, 0.4)
    _assert_prf(gender.ceaf_e, 2 / 3, 2 / 3, 2 / 3)
    assert gender.conll_f1 == pytest.approx(GENDER_CONLL)


def test_projection_drops_empty_intersections() -> None:
    # Correct prediction {A,B},{C,D}: for pronominal, {C,D} & {A,B} is empty and must not become an empty cluster
    # (an empty cluster would add a CEAF-e precision denominator of 2 instead of 1).
    gold = GoldDocument(
        document=_trap_document(he="e-barack", she="e-michelle"),
        clusters=TRAP_GOLD_CLUSTERS,
    )
    pronominal = evaluate_document(gold).by_phenomenon["pronominal"]
    assert pronominal.ceaf_e == Score(precision_num=1.0, precision_den=1.0, recall_num=1.0, recall_den=1.0)
    assert pronominal.conll_f1 == pytest.approx(1.0)


def test_evaluate_document_without_predictions() -> None:
    gold = GoldDocument(document=_trap_document(), clusters=TRAP_GOLD_CLUSTERS)
    result = evaluate_document(gold)
    # Gold {A,B},{C,D}, nothing predicted: MUC recall 0/2, B3 recall 0/4, CEAF-e recall 0/2; precisions 0/0.
    assert result.metrics.muc == Score(recall_den=2.0)
    assert result.metrics.b_cubed == Score(recall_den=4.0)
    assert result.metrics.ceaf_e == Score(recall_den=2.0)
    assert result.metrics.conll_f1 == 0.0


# "Obama spoke . The president smiled ."
#    0     1   2  3      4        5    6
ALIAS_SENTENCES = [
    [Tok("Obama", "PROPN", "nsubj", 1), Tok("spoke", "VERB", "ROOT"), Tok(".", "PUNCT", "punct", 1)],
    [
        Tok("The", "DET", "det", 4),
        Tok("president", "NOUN", "nsubj", 5),
        Tok("smiled", "VERB", "ROOT"),
        Tok(".", "PUNCT", "punct", 5),
    ],
]


def _alias_gold() -> GoldDocument:
    """Gold marks "The president" (3, 5) but the system's entity covers only "president" (4, 5)."""
    doc = _build(ALIAS_SENTENCES, [Ent("e-obama", 0, 1), Ent("e-pres", 4, 5, coref="e-obama")], document_id="alias")
    return GoldDocument(
        document=doc,
        clusters=[GoldCluster(spans=((0, 1), (3, 5)), phenomena=frozenset({"nominal_alias"}))],
        name="alias",
    )


def test_exact_mode_penalizes_boundary_mismatch() -> None:
    # gold {(0,1),(3,5)} vs predicted {(0,1),(4,5)}: MUC 0/1 both ways -> F1 0
    result = evaluate_document(_alias_gold())
    assert result.metrics.muc == Score(precision_num=0.0, precision_den=1.0, recall_num=0.0, recall_den=1.0)
    assert result.metrics.conll_f1 < 1.0


def test_head_mode_matches_boundary_mismatched_span() -> None:
    # Heads: gold {0, 4} vs predicted {0, 4} -> perfect
    result = evaluate_document(_alias_gold(), match="head")
    for score in (result.metrics.muc, result.metrics.b_cubed, result.metrics.ceaf_e):
        _assert_prf(score, 1.0, 1.0, 1.0)
    assert result.metrics.conll_f1 == pytest.approx(1.0)
    assert result.by_phenomenon["nominal_alias"].conll_f1 == pytest.approx(1.0)


# --------------------------------------------------------------------------------------------------------------------
# evaluate_corpus
# --------------------------------------------------------------------------------------------------------------------


def _missed_pronoun_gold() -> GoldDocument:
    """Gold {Barack Obama, he} tagged pronominal; nothing is stamped."""
    return GoldDocument(
        document=_obama_document(stamped=False),
        clusters=[GoldCluster(spans=((0, 2), (3, 4)), phenomena=frozenset({"pronominal"}))],
        name="missed",
    )


def test_evaluate_corpus_micro_averages_documents() -> None:
    corpus = evaluate_corpus([_false_merge_gold(), _missed_pronoun_gold()])
    assert isinstance(corpus, CorpusEvaluation)
    assert [d.name for d in corpus.documents] == ["trap", "missed"]
    assert corpus.metrics == micro_average(d.metrics for d in corpus.documents)
    # MUC: trap recall 1/2 precision 1/2; missed recall 0/1 precision 0/0 -> recall 1/3, precision 1/2
    assert corpus.metrics.muc == Score(precision_num=1.0, precision_den=2.0, recall_num=1.0, recall_den=3.0)


def test_evaluate_corpus_by_phenomenon_only_uses_documents_with_it() -> None:
    corpus = evaluate_corpus([_false_merge_gold(), _missed_pronoun_gold(), _alias_gold()])
    trap_doc, missed_doc, alias_doc = corpus.documents
    assert set(corpus.by_phenomenon) == {"pronominal", "nominal_alias", "gender_disambiguation", "precision_trap"}
    # pronominal: trap doc MUC 1/1 both ways, missed doc recall 0/1 precision 0/0 -> recall 1/2, precision 1/1
    pronominal = corpus.by_phenomenon["pronominal"]
    assert pronominal == trap_doc.by_phenomenon["pronominal"] + missed_doc.by_phenomenon["pronominal"]
    assert pronominal.muc.recall == pytest.approx(0.5)
    assert pronominal.muc.precision == pytest.approx(1.0)
    # Phenomena that only one document has equal that document's metrics.
    assert corpus.by_phenomenon["gender_disambiguation"] == trap_doc.by_phenomenon["gender_disambiguation"]
    assert corpus.by_phenomenon["nominal_alias"] == alias_doc.by_phenomenon["nominal_alias"]


def test_evaluate_corpus_head_mode() -> None:
    corpus = evaluate_corpus([_alias_gold()], match="head")
    assert corpus.metrics.conll_f1 == pytest.approx(1.0)


def test_evaluate_empty_corpus() -> None:
    corpus = evaluate_corpus([])
    assert corpus.documents == []
    assert corpus.metrics == CorefMetrics()
    assert corpus.by_phenomenon == {}


# --------------------------------------------------------------------------------------------------------------------
# compare_profiles
# --------------------------------------------------------------------------------------------------------------------


class FakeHybridPipeline:
    """Stands in for ``HybridCorefPipeline``; stamps the trap document depending on its stages.

    - ``hobbs`` resolves ``he`` -> Barack Obama.
    - ``sieve`` falsely merges Michelle Obama into Barack Obama (shared head "Obama").
    - ``hobbs`` without ``sieve`` also resolves ``She`` -> Michelle Obama (with the sieve, Michelle is already taken).
    """

    built: list[FakeHybridPipeline] = []

    def __init__(
        self, stages: Collection[str] = ("sieve", "neural", "hobbs"), *, neural_backend: object = None
    ) -> None:
        self.neural_backend = neural_backend
        self.stages = tuple(stages)
        self.documents: list[Document] = []
        FakeHybridPipeline.built.append(self)

    def run(self, document: Document) -> None:
        self.documents.append(document)
        by_id = {e.id: e for e in document.text.entities}
        if "e-barack" not in by_id:
            return
        stamps: dict[str, str] = {}
        if "hobbs" in self.stages:
            stamps["e-he"] = "e-barack"
            if "sieve" not in self.stages:
                stamps["e-she"] = "e-michelle"
        if "sieve" in self.stages:
            stamps["e-michelle"] = "e-barack"
        for entity_id, canonical in stamps.items():
            by_id[entity_id][Metadata.COREF] = canonical
            by_id[entity_id][Metadata.COREF_TEXT] = canonical
        document.text.clear_cache()


PROFILES = {"hobbs": ["hobbs"], "full": ["sieve", "neural", "hobbs"]}


@pytest.fixture
def fake_pipeline(monkeypatch: pytest.MonkeyPatch) -> type[FakeHybridPipeline]:
    FakeHybridPipeline.built = []
    monkeypatch.setattr(_coref_eval, "HybridCorefPipeline", FakeHybridPipeline)
    return FakeHybridPipeline


def _clean_trap_gold() -> GoldDocument:
    return GoldDocument(document=_trap_document(), clusters=TRAP_GOLD_CLUSTERS, name="trap")


def _has_coref_stamps(document: Document) -> bool:
    return any(Metadata.COREF in e.metadata_json for e in document.text.entities)


def test_compare_profiles_builds_one_pipeline_per_profile(fake_pipeline: type[FakeHybridPipeline]) -> None:
    backend = object()
    compare_profiles([_clean_trap_gold()], PROFILES, neural_backend=backend)  # type: ignore[arg-type]
    assert [p.stages for p in fake_pipeline.built] == [("hobbs",), ("sieve", "neural", "hobbs")]
    assert all(p.neural_backend is backend for p in fake_pipeline.built)


def test_compare_profiles_without_backend_passes_none(fake_pipeline: type[FakeHybridPipeline]) -> None:
    compare_profiles([_clean_trap_gold()], {"hobbs": ("hobbs",)})
    assert [p.neural_backend for p in fake_pipeline.built] == [None]


def test_compare_profiles_report_per_profile_in_order(fake_pipeline: type[FakeHybridPipeline]) -> None:
    report = compare_profiles([_clean_trap_gold()], PROFILES)
    assert isinstance(report, ComparisonReport)
    assert list(report.profiles) == ["hobbs", "full"]
    assert all(isinstance(e, CorpusEvaluation) for e in report.profiles.values())
    # hobbs: predicted {A,B},{C,D} == gold -> perfect
    hobbs = report.profiles["hobbs"]
    assert hobbs.metrics.conll_f1 == pytest.approx(1.0)
    assert {name: m.conll_f1 for name, m in hobbs.by_phenomenon.items()} == pytest.approx(
        {"pronominal": 1.0, "gender_disambiguation": 1.0, "precision_trap": 1.0}
    )
    # full: predicted {A,B,C} -> the false-merge numbers
    full = report.profiles["full"]
    assert full.metrics.conll_f1 == pytest.approx(FALSE_MERGE_CONLL)
    assert full.by_phenomenon["pronominal"].conll_f1 == pytest.approx(1.0)
    assert full.by_phenomenon["gender_disambiguation"].conll_f1 == pytest.approx(GENDER_CONLL)
    assert full.by_phenomenon["precision_trap"].conll_f1 == pytest.approx(FALSE_MERGE_CONLL)


def test_compare_profiles_runs_on_copies_and_leaves_gold_unmodified(
    fake_pipeline: type[FakeHybridPipeline],
) -> None:
    trap = _clean_trap_gold()
    other = GoldDocument(document=_obama_document(stamped=False), clusters=[], name="other")
    report = compare_profiles([trap, other], PROFILES)
    for pipeline in fake_pipeline.built:
        assert len(pipeline.documents) == 2
        assert pipeline.documents[0] is not trap.document
        assert pipeline.documents[1] is not other.document
        assert pipeline.documents[0].id == trap.document.id
    for evaluation in report.profiles.values():
        assert [d.name for d in evaluation.documents] == ["trap", "other"]
    assert not _has_coref_stamps(trap.document)
    assert not _has_coref_stamps(other.document)
    assert extract_predicted_clusters(trap.document) == []
    # Profiles do not leak stamps into each other: hobbs still scores perfectly although "full" ran on the same gold.
    assert report.profiles["hobbs"].by_phenomenon["precision_trap"].conll_f1 == pytest.approx(1.0)


def test_compare_profiles_head_mode(fake_pipeline: type[FakeHybridPipeline]) -> None:
    report = compare_profiles([_clean_trap_gold()], {"hobbs": ["hobbs"]}, match="head")
    assert report.profiles["hobbs"].metrics.conll_f1 == pytest.approx(1.0)


_NUMBER = re.compile(r"\d+\.\d{2}")


def _line_with(table: str, needle: str) -> str:
    lines = [line for line in table.splitlines() if needle in line]
    assert len(lines) == 1, f"expected exactly one line containing {needle!r} in:\n{table}"
    return lines[0]


def test_format_table(fake_pipeline: type[FakeHybridPipeline]) -> None:
    table = compare_profiles([_clean_trap_gold()], PROFILES).format_table()
    lines = table.splitlines()
    assert "MUC" in table
    assert "CEAF" in table
    assert "CoNLL" in table
    hobbs_row = _line_with(table, "hobbs")
    full_row = _line_with(table, "full")
    assert lines.index(hobbs_row) < lines.index(full_row)
    assert _NUMBER.findall(hobbs_row) == ["100.00"] * 10
    # MUC P/R/F1, B3 P/R/F1, CEAF-e P/R/F1, CoNLL F1 (see the hand calculation above FALSE_MERGE_CONLL)
    assert _NUMBER.findall(full_row) == [
        "50.00",
        "50.00",
        "50.00",
        "55.56",
        "62.50",
        "58.82",
        "80.00",
        "40.00",
        "53.33",
        "54.05",
    ]


def test_format_phenomenon_table(fake_pipeline: type[FakeHybridPipeline]) -> None:
    table = compare_profiles([_clean_trap_gold()], PROFILES).format_phenomenon_table()
    lines = table.splitlines()
    header = lines[0]
    assert header.index("hobbs") < header.index("full")
    pronominal = _line_with(table, "pronominal")
    gender = _line_with(table, "gender_disambiguation")
    trap = _line_with(table, "precision_trap")
    # Rows follow PHENOMENA order and only phenomena present in some profile appear.
    assert lines.index(pronominal) < lines.index(gender) < lines.index(trap)
    for absent in ("nominal_alias", "appositive_prednom", "acronym_demonym", "quoted_speech"):
        assert absent not in table
    # One CoNLL F1 column per profile: hobbs, full
    assert _NUMBER.findall(pronominal) == ["100.00", "100.00"]
    assert _NUMBER.findall(gender) == ["100.00", "35.56"]
    assert _NUMBER.findall(trap) == ["100.00", "54.05"]
