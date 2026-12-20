"""Coreference evaluation of documents against gold clusters, per phenomenon and per pipeline stage profile.

Predicted clusters are read from a document's ``Metadata.COREF`` stamps: every entity annotation stamped with a coref
id joins that id's cluster, together with the canonical entity whose ``id`` is the coref id. Mentions are keyed by
their exact token span or, for boundary-tolerant diagnostics, by their head token. Gold clusters may be tagged with
the phenomena they exercise; each phenomenon is scored on the gold clusters tagged with it against the predicted
clusters projected onto those clusters' mentions. ``compare_profiles`` runs ``HybridCorefPipeline`` with several stage
profiles on copies of the same gold documents and renders the results as plain-text tables.
"""

from __future__ import annotations

from collections.abc import Collection, Hashable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Literal

from lang3s.nlp.pipeline.coref.hybrid import HybridCorefPipeline
from lang3s.nlp.pipeline.coref.sieve_fastcoref import FastCorefBackend
from lang3s.nlp.pipeline.coref.sieve_mentions import span_head
from lang3s.nlp.schema import Document, Metadata

from .conll_metrics import CorefMetrics, Score, evaluate_partitions, micro_average

__all__ = [
    "PHENOMENA",
    "ComparisonReport",
    "CorpusEvaluation",
    "DocumentEvaluation",
    "GoldCluster",
    "GoldDocument",
    "MatchMode",
    "compare_profiles",
    "evaluate_corpus",
    "evaluate_document",
    "extract_predicted_clusters",
    "mention_key",
]

# Coreference phenomena a gold cluster can be tagged with, in report order
PHENOMENA = (
    "pronominal",
    "nominal_alias",
    "appositive_prednom",
    "acronym_demonym",
    "quoted_speech",
    "gender_disambiguation",
    "precision_trap",
)

MatchMode = Literal["exact", "head"]
MATCH_MODES = ("exact", "head")

Span = tuple[int, int]


@dataclass(frozen=True)
class GoldCluster:
    """A gold coreference cluster of token spans ``[start, end)`` and the phenomena it exercises."""

    spans: tuple[Span, ...]
    phenomena: frozenset[str] = frozenset()

    def __post_init__(self) -> None:
        unknown = self.phenomena.difference(PHENOMENA)
        if unknown:
            raise ValueError(f"Unknown coreference phenomena: {sorted(unknown)}")


@dataclass(frozen=True)
class GoldDocument:
    """A document to run coreference on and its gold clusters."""

    document: Document
    clusters: Sequence[GoldCluster]
    name: str = ""


@dataclass(frozen=True)
class DocumentEvaluation:
    """Scores of one document, overall and for each phenomenon its gold clusters are tagged with."""

    name: str
    metrics: CorefMetrics
    by_phenomenon: dict[str, CorefMetrics]


@dataclass(frozen=True)
class CorpusEvaluation:
    """Per-document scores and their micro averages, overall and per phenomenon."""

    documents: list[DocumentEvaluation]
    metrics: CorefMetrics
    by_phenomenon: dict[str, CorefMetrics]


def _check_mode(match: str) -> None:
    if match not in MATCH_MODES:
        raise ValueError(f"Unknown mention match mode: {match!r}")


def mention_key(document: Document, span: Span, match: MatchMode = "exact") -> Hashable:
    """The key a mention over the token span ``span`` is matched by.

    Args:
        document: The document the span belongs to.
        span: Token span ``[start, end)``.
        match: ``"exact"`` keys by the span itself, ``"head"`` by the token index of the span's head.

    Raises:
        ValueError: If ``match`` is not a known mode.
    """
    _check_mode(match)
    start, end = span
    if match == "exact":
        return (start, end)
    tokens = document.text.tokens if document.text is not None else []
    head = span_head(tokens, start, end)
    return head.start if head is not None else end - 1


def extract_predicted_clusters(document: Document, *, match: MatchMode = "exact") -> list[frozenset[Hashable]]:
    """The coreference clusters stamped on ``document``'s entities, one per ``Metadata.COREF`` id.

    Raises:
        ValueError: If ``match`` is not a known mode.
    """
    _check_mode(match)
    if document.text is None:
        return []
    entities = document.text.entities
    members: dict[str, set[Hashable]] = {}
    for entity in entities:
        coref_id = entity.get(Metadata.COREF)
        if coref_id:
            members.setdefault(coref_id, set()).add(mention_key(document, (entity.start, entity.end), match))
    for entity in entities:
        if entity.id in members:
            members[entity.id].add(mention_key(document, (entity.start, entity.end), match))
    return [frozenset(keys) for keys in members.values()]


def evaluate_document(gold_doc: GoldDocument, *, match: MatchMode = "exact") -> DocumentEvaluation:
    """Score the coreference stamped on ``gold_doc.document`` against its gold clusters.

    Raises:
        ValueError: If ``match`` is not a known mode.
    """
    predicted = extract_predicted_clusters(gold_doc.document, match=match)
    gold = [
        (frozenset(mention_key(gold_doc.document, span, match) for span in cluster.spans), cluster.phenomena)
        for cluster in gold_doc.clusters
    ]
    by_phenomenon: dict[str, CorefMetrics] = {}
    for phenomenon in PHENOMENA:
        tagged = [keys for keys, phenomena in gold if phenomenon in phenomena]
        if not tagged:
            continue
        tagged_keys = frozenset[Hashable]().union(*tagged)
        projected = [cluster & tagged_keys for cluster in predicted]
        by_phenomenon[phenomenon] = evaluate_partitions(tagged, [cluster for cluster in projected if cluster])
    return DocumentEvaluation(
        name=gold_doc.name,
        metrics=evaluate_partitions([keys for keys, _ in gold], predicted),
        by_phenomenon=by_phenomenon,
    )


def evaluate_corpus(gold_docs: Iterable[GoldDocument], *, match: MatchMode = "exact") -> CorpusEvaluation:
    """Score every document and micro-average overall and per phenomenon (over the documents that have it)."""
    documents = [evaluate_document(gold_doc, match=match) for gold_doc in gold_docs]
    by_phenomenon: dict[str, CorefMetrics] = {}
    for phenomenon in PHENOMENA:
        scores = [d.by_phenomenon[phenomenon] for d in documents if phenomenon in d.by_phenomenon]
        if scores:
            by_phenomenon[phenomenon] = micro_average(scores)
    return CorpusEvaluation(
        documents=documents,
        metrics=micro_average(d.metrics for d in documents),
        by_phenomenon=by_phenomenon,
    )


def _percent(value: float) -> str:
    return f"{100 * value:.2f}"


def _render(rows: list[list[str]]) -> str:
    """Render ``rows`` (the first is the header) as aligned columns: the first left-aligned, the rest right-aligned."""
    widths = [max(len(row[i]) for row in rows) for i in range(len(rows[0]))]
    lines = [
        "  ".join(cell.ljust(widths[i]) if i == 0 else cell.rjust(widths[i]) for i, cell in enumerate(row)).rstrip()
        for row in rows
    ]
    return "\n".join(lines)


@dataclass(frozen=True)
class ComparisonReport:
    """Corpus evaluations of several stage profiles, in profile order."""

    profiles: dict[str, CorpusEvaluation] = field(default_factory=dict)

    def format_table(
        self,
        *,
        baseline: str | None = None,
        trap_counts: Mapping[str, int] | None = None,
        timings: Mapping[str, float] | None = None,
    ) -> str:
        """One row per profile: MUC, B3 and CEAF-e precision/recall/F1 and the CoNLL F1, as percentages.

        When ``baseline`` is present in ``self.profiles``, adds a ``Delta`` column in percentage points relative to
        ``baseline``. When ``trap_counts`` or ``timings`` are provided, adds ``Traps`` and ``Time (s)`` columns.
        """
        show_delta = baseline is not None and baseline in self.profiles
        baseline_f1 = self.profiles[baseline].metrics.conll_f1 if show_delta and baseline is not None else 0.0
        header = ["Profile"]
        for metric in ("MUC", "B3", "CEAF-e"):
            header += [f"{metric} P", f"{metric} R", f"{metric} F1"]
        header.append("CoNLL F1")
        if show_delta:
            header.append("Delta")
        if trap_counts is not None:
            header.append("Traps")
        if timings is not None:
            header.append("Time (s)")
        rows = [header]
        for name, evaluation in self.profiles.items():
            metrics = evaluation.metrics
            scores: list[Score] = [metrics.muc, metrics.b_cubed, metrics.ceaf_e]
            row = [name]
            for score in scores:
                row += [_percent(score.precision), _percent(score.recall), _percent(score.f1)]
            row.append(_percent(metrics.conll_f1))
            if show_delta:
                delta = 100 * (metrics.conll_f1 - baseline_f1)
                row.append(f"{delta:+.2f}")
            if trap_counts is not None:
                row.append(str(trap_counts.get(name, 0)))
            if timings is not None:
                row.append(f"{timings.get(name, 0.0):.2f}")
            rows.append(row)
        return _render(rows)

    def format_phenomenon_table(self) -> str:
        """One row per phenomenon present in any profile, with each profile's CoNLL F1 as a percentage."""
        rows = [["Phenomenon", *self.profiles]]
        for phenomenon in PHENOMENA:
            if not any(phenomenon in e.by_phenomenon for e in self.profiles.values()):
                continue
            rows.append(
                [
                    phenomenon,
                    *(
                        _percent(e.by_phenomenon[phenomenon].conll_f1) if phenomenon in e.by_phenomenon else "-"
                        for e in self.profiles.values()
                    ),
                ]
            )
        return _render(rows)


def compare_profiles(
    gold_docs: Iterable[GoldDocument],
    profiles: Mapping[str, Collection[str]],
    *,
    neural_backend: FastCorefBackend | None = None,
    match: MatchMode = "exact",
) -> ComparisonReport:
    """Run ``HybridCorefPipeline`` with each named stage profile on copies of ``gold_docs`` and evaluate them.

    Args:
        gold_docs: The gold documents; they are never modified.
        profiles: Profile name to the pipeline stages it runs (a subset of ``("sieve", "neural", "hobbs")``).
        neural_backend: Optional ``FastCorefBackend`` passed to every pipeline.
        match: The mention match mode.

    Returns:
        The corpus evaluation of every profile, in ``profiles`` order.
    """
    gold_docs = list(gold_docs)
    results: dict[str, CorpusEvaluation] = {}
    for name, stages in profiles.items():
        pipeline = HybridCorefPipeline(stages=stages, neural_backend=neural_backend)
        copies: list[GoldDocument] = []
        for gold_doc in gold_docs:
            document = gold_doc.document.model_copy(deep=True)
            pipeline.run(document)
            copies.append(GoldDocument(document=document, clusters=gold_doc.clusters, name=gold_doc.name))
        results[name] = evaluate_corpus(copies, match=match)
    return ComparisonReport(profiles=results)
