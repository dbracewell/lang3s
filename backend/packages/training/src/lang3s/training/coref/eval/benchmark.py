"""Multi-genre coreference benchmark: gold loading, stage-profile runs and error analysis.

``load_benchmark`` reads the JSON benchmark (documents with character-offset gold clusters, negative-pair precision
traps and non-referential spans), validates it, parses every document with ``core_nlp`` and aligns every mention to
spaCy token spans. ``load_conll`` reads CoNLL-2012 ``.v4_gold_conll`` files the same way, and ``load_dataset``
dispatches on the file suffix. ``run_profiles`` runs ``HybridCorefPipeline`` with each stage profile on deep copies of
the documents and evaluates them with story 115's ``evaluate_corpus``. ``false_merges``, ``false_splits`` and
``trap_violations`` list the error clusters and the precision traps a prediction falls into.
"""

from __future__ import annotations

import json
import re
import time
from collections.abc import Collection, Hashable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, StrictInt

from lang3s.nlp.pipeline.coref.hybrid import HybridCorefPipeline
from lang3s.nlp.pipeline.coref.ranker import FastCorefRanker
from lang3s.nlp.pipeline.coref.sieve_fastcoref import FastCorefBackend
from lang3s.nlp.pipeline.spacy import core_nlp
from lang3s.nlp.schema import Document, Metadata

from .coref_eval import (
    PHENOMENA,
    CorpusEvaluation,
    GoldCluster,
    GoldDocument,
    evaluate_corpus,
    extract_predicted_clusters,
)

__all__ = [
    "GENRES",
    "PROFILES",
    "TRAP_KINDS",
    "BenchmarkAlignmentError",
    "BenchmarkDocument",
    "ErrorCluster",
    "ProfileRun",
    "TrapViolation",
    "align_char_span",
    "false_merges",
    "false_splits",
    "load_benchmark",
    "load_conll",
    "load_dataset",
    "run_profiles",
    "trap_violations",
]

# Benchmark genres, in report order
GENRES = ("political_news", "business_ma", "narrative_dialogue", "technical", "precision_trap")
# Kinds of precision traps: negative pairs that must stay apart and spans that must stay out of every cluster
TRAP_KINDS = ("same_surname", "korea", "us_pronoun", "pleonastic_it", "unattributed_quote")
# Stage profiles the benchmark compares, in report order
PROFILES: dict[str, frozenset[str]] = {
    "hobbs": frozenset({"hobbs"}),
    "sieve": frozenset({"sieve"}),
    "sieve+hobbs": frozenset({"sieve", "hobbs"}),
    "hybrid": frozenset({"sieve", "neural", "hobbs"}),
}
# Genre of documents read from CoNLL-2012 files
CONLL_GENRE = "conll"
BENCHMARK_LANGUAGE = "en"

Span = tuple[int, int]

_BEGIN_DOCUMENT = re.compile(r"#begin document \((?P<name>.*)\); part (?P<part>\d+)")
_END_DOCUMENT = "#end document"
_CONLL_MENTION = re.compile(r"(?P<open>\()?(?P<chain>\d+)(?P<close>\))?")


class BenchmarkAlignmentError(ValueError):
    """A gold mention that does not match its document's text or does not align to token boundaries."""


@dataclass(frozen=True)
class BenchmarkDocument(GoldDocument):
    """A gold document with its genre and precision traps.

    Attributes:
        genre: One of ``GENRES`` (``"conll"`` for documents read from CoNLL-2012 files).
        negative_pairs: Token spans ``(a, b, kind)`` that must never share a predicted cluster.
        non_referential: Token spans ``(span, kind)`` that must never be in a predicted cluster.
    """

    genre: str = ""
    negative_pairs: tuple[tuple[Span, Span, str], ...] = ()
    non_referential: tuple[tuple[Span, str], ...] = ()


@dataclass(frozen=True)
class ProfileRun:
    """The resolved copies of the documents for one stage profile, in input order, and their evaluation."""

    name: str
    documents: list[Document]
    evaluation: CorpusEvaluation
    elapsed_seconds: float = 0.0


@dataclass(frozen=True)
class ErrorCluster:
    """A false merge (a predicted cluster mixing gold entities) or a false split (a gold cluster spread out).

    Attributes:
        document: The gold document's name.
        mentions: The cluster's mention texts, in document order.
        entities: The gold entities the predicted cluster mixes, or the predicted pieces the gold cluster is split into.
    """

    document: str
    mentions: tuple[str, ...]
    entities: int


@dataclass(frozen=True)
class TrapViolation:
    """A negative pair sharing a predicted cluster, or a non-referential span inside one."""

    document: str
    kind: str
    mentions: tuple[str, ...]


# --------------------------------------------------------------------------------------------------------------------
# The JSON fixture schema (validated at the trust boundary)
# --------------------------------------------------------------------------------------------------------------------


def _known(allowed: tuple[str, ...], what: str) -> AfterValidator:
    def check(value: str) -> str:
        if value not in allowed:
            raise ValueError(f"unknown {what}: {value!r}")
        return value

    return AfterValidator(check)


Phenomenon = Annotated[str, _known(PHENOMENA, "phenomenon")]
TrapKind = Annotated[str, _known(TRAP_KINDS, "precision-trap kind")]
Genre = Annotated[str, _known(GENRES, "genre")]


class _Mention(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    text: str = Field(min_length=1)
    start: StrictInt = Field(ge=0)


class _Cluster(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    phenomena: list[Phenomenon] = Field(default_factory=list)
    mentions: list[_Mention]


class _NegativePair(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    kind: TrapKind
    a: _Mention
    b: _Mention


class _NonReferential(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    kind: TrapKind
    mention: _Mention


class _BenchmarkEntry(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    name: str = Field(min_length=1)
    genre: Genre
    text: str
    clusters: list[_Cluster]
    negative_pairs: list[_NegativePair] = Field(default_factory=list)
    non_referential: list[_NonReferential] = Field(default_factory=list)


class _BenchmarkFile(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    version: Literal[1]
    documents: list[_BenchmarkEntry]


# --------------------------------------------------------------------------------------------------------------------
# Alignment
# --------------------------------------------------------------------------------------------------------------------


def align_char_span(document: Document, start_char: int, end_char: int) -> Span | None:
    """The token span ``[start, end)`` whose first token starts at ``start_char`` and last token ends at ``end_char``.

    Returns:
        The token span, or ``None`` if either offset falls off a token boundary.
    """
    start = end = None
    for token in document.text.tokens:
        if start is None and token.get(Metadata.START_CHAR) == start_char:
            start = token.start
        if start is not None and token.get(Metadata.END_CHAR) == end_char:
            end = token.start + 1
            break
    if start is None or end is None:
        return None
    return start, end


def _parse(documents: Sequence[Document]) -> None:
    if documents:
        core_nlp(BENCHMARK_LANGUAGE, list(documents))


def _new_document(name: str, text: str) -> Document:
    return Document.create_text_document(
        document_id=name,
        document_title=name,
        text_content=text,
        document_metadata={"language": BENCHMARK_LANGUAGE},
    )


def _align(document: Document, name: str, mention: _Mention) -> Span:
    """The token span of a gold mention, or ``BenchmarkAlignmentError`` naming the document and the mention."""
    end_char = mention.start + len(mention.text)
    if document.text.content[mention.start : end_char] != mention.text:
        raise BenchmarkAlignmentError(
            f"Document {name!r}: mention {mention.text!r} does not match the text at offset {mention.start}"
        )
    span = align_char_span(document, mention.start, end_char)
    if span is None:
        raise BenchmarkAlignmentError(
            f"Document {name!r}: mention {mention.text!r} at offset {mention.start} does not align to token boundaries"
        )
    return span


# --------------------------------------------------------------------------------------------------------------------
# Loading
# --------------------------------------------------------------------------------------------------------------------


def load_benchmark(path: str | Path) -> list[BenchmarkDocument]:
    """Load, parse and align the JSON coreference benchmark at ``path``.

    Raises:
        ValueError: If the file is not a valid benchmark (``pydantic.ValidationError`` included).
        BenchmarkAlignmentError: If a mention does not match its text or does not align to token boundaries.
    """
    data = _BenchmarkFile.model_validate(json.loads(Path(path).read_text(encoding="utf-8")))
    documents = [_new_document(entry.name, entry.text) for entry in data.documents]
    _parse(documents)
    return [_benchmark_document(entry, document) for entry, document in zip(data.documents, documents, strict=True)]


def _benchmark_document(entry: _BenchmarkEntry, document: Document) -> BenchmarkDocument:
    def align(mention: _Mention) -> Span:
        return _align(document, entry.name, mention)

    return BenchmarkDocument(
        document=document,
        clusters=[
            GoldCluster(spans=tuple(align(m) for m in cluster.mentions), phenomena=frozenset(cluster.phenomena))
            for cluster in entry.clusters
        ],
        name=entry.name,
        genre=entry.genre,
        negative_pairs=tuple((align(p.a), align(p.b), p.kind) for p in entry.negative_pairs),
        non_referential=tuple((align(n.mention), n.kind) for n in entry.non_referential),
    )


@dataclass
class _ConllPart:
    """The words and gold chains (word spans ``[start, end)`` by chain id) of one CoNLL-2012 document part."""

    name: str
    words: list[str]
    chains: dict[str, list[Span]]


def _read_conll_parts(lines: Iterable[str], source: str) -> list[_ConllPart]:
    parts: list[_ConllPart] = []
    current: _ConllPart | None = None
    open_mentions: dict[str, list[int]] = {}
    for number, raw in enumerate(lines, start=1):
        line = raw.strip()
        begin = _BEGIN_DOCUMENT.match(line)
        if begin is not None:
            current = _ConllPart(name=f"{begin['name']}_{begin['part']}", words=[], chains={})
            open_mentions = {}
            continue
        if line.startswith(_END_DOCUMENT):
            if current is None:
                raise ValueError(f"{source}:{number}: '#end document' without '#begin document'")
            unclosed = sorted(chain for chain, starts in open_mentions.items() if starts)
            if unclosed:
                raise ValueError(f"{source}: document {current.name!r} has unclosed mentions of chains {unclosed}")
            parts.append(current)
            current = None
            continue
        if not line or line.startswith("#"):
            continue
        if current is None:
            raise ValueError(f"{source}:{number}: token line outside a '#begin document' block")
        columns = line.split()
        if len(columns) < 5:
            raise ValueError(f"{source}:{number}: expected at least 5 columns, got {len(columns)}")
        index = len(current.words)
        current.words.append(columns[3])
        _read_coref_column(columns[-1], index, current, open_mentions, f"{source}:{number}")
    if current is not None:
        raise ValueError(f"{source}: document {current.name!r} has no '#end document'")
    return parts


def _read_coref_column(
    column: str, index: int, part: _ConllPart, open_mentions: dict[str, list[int]], where: str
) -> None:
    if column == "-":
        return
    for item in column.split("|"):
        match = _CONLL_MENTION.fullmatch(item)
        if match is None or not (match["open"] or match["close"]):
            raise ValueError(f"{where}: malformed coreference column {column!r}")
        chain = match["chain"]
        if match["open"]:
            open_mentions.setdefault(chain, []).append(index)
        if match["close"]:
            starts = open_mentions.get(chain)
            if not starts:
                raise ValueError(f"{where}: chain {chain} closes a mention it never opened")
            part.chains.setdefault(chain, []).append((starts.pop(), index + 1))


def _conll_document(part: _ConllPart, document: Document) -> BenchmarkDocument:
    offsets: list[int] = []
    position = 0
    for word in part.words:
        offsets.append(position)
        position += len(word) + 1

    def align(span: Span) -> Span:
        start, end = span
        text = " ".join(part.words[start:end])
        return _align(document, part.name, _Mention(text=text, start=offsets[start]))

    return BenchmarkDocument(
        document=document,
        clusters=[
            GoldCluster(spans=tuple(align(span) for span in sorted(spans)))
            for spans in part.chains.values()
            if len(spans) >= 2
        ],
        name=part.name,
        genre=CONLL_GENRE,
    )


def load_conll(path: str | Path) -> list[BenchmarkDocument]:
    """Load every document part of a CoNLL-2012 ``.v4_gold_conll`` file as a parsed, aligned benchmark document.

    The text is the words joined by single spaces and the gold clusters are the chains with two or more mentions.

    Raises:
        ValueError: If the file is malformed (for example a mention that is never closed).
        BenchmarkAlignmentError: If a gold mention does not align to the parse's token boundaries.
    """
    path = Path(path)
    parts = _read_conll_parts(path.read_text(encoding="utf-8").splitlines(), path.name)
    documents = [_new_document(part.name, " ".join(part.words)) for part in parts]
    _parse(documents)
    return [_conll_document(part, document) for part, document in zip(parts, documents, strict=True)]


def load_dataset(path: str | Path) -> list[BenchmarkDocument]:
    """Load a JSON benchmark (``.json``) or a CoNLL-2012 file (``*_conll`` or ``.conll``).

    Raises:
        ValueError: If the suffix is not supported or the file is invalid.
    """
    path = Path(path)
    if path.suffix == ".json":
        return load_benchmark(path)
    if path.suffix == ".conll" or path.suffix.endswith("_conll"):
        return load_conll(path)
    raise ValueError(f"Unsupported dataset {path.name!r}: expected a .json benchmark or a *_conll / .conll file")


# --------------------------------------------------------------------------------------------------------------------
# Profile runs
# --------------------------------------------------------------------------------------------------------------------


def run_profiles(
    docs: Iterable[BenchmarkDocument],
    profiles: Mapping[str, Collection[str]],
    *,
    ranker: FastCorefRanker | None = None,
    neural_backend: FastCorefBackend | None = None,
) -> dict[str, ProfileRun]:
    """Run ``HybridCorefPipeline`` with each stage profile on deep copies of ``docs`` and evaluate the copies.

    Args:
        docs: The gold documents; they are never modified.
        profiles: Profile name to the pipeline stages it runs.
        ranker: The neural ranker passed to every pipeline.
        neural_backend: Optional pluggable ``FastCorefBackend`` passed to every pipeline.

    Returns:
        One run per profile, in ``profiles`` order.
    """
    docs = list(docs)
    runs: dict[str, ProfileRun] = {}
    for name, stages in profiles.items():
        started = time.perf_counter()
        if neural_backend is None:
            pipeline = HybridCorefPipeline(ranker=ranker, stages=stages)
        else:
            pipeline = HybridCorefPipeline(ranker=ranker, stages=stages, neural_backend=neural_backend)
        copies: list[Document] = []
        for doc in docs:
            copy = doc.document.model_copy(deep=True)
            pipeline.run(copy)
            copies.append(copy)
        elapsed_seconds = time.perf_counter() - started
        evaluation = evaluate_corpus(
            GoldDocument(document=copy, clusters=doc.clusters, name=doc.name)
            for copy, doc in zip(copies, docs, strict=True)
        )
        runs[name] = ProfileRun(
            name=name,
            documents=copies,
            evaluation=evaluation,
            elapsed_seconds=elapsed_seconds,
        )
    return runs


# --------------------------------------------------------------------------------------------------------------------
# Error analysis
# --------------------------------------------------------------------------------------------------------------------


def _surface(document: Document, span: Span) -> str:
    tokens = document.text.tokens[span[0] : span[1]]
    return document.text.content[tokens[0].get(Metadata.START_CHAR) : tokens[-1].get(Metadata.END_CHAR)]


def _spans(cluster: Iterable[Hashable]) -> list[Span]:
    return sorted(key for key in cluster if isinstance(key, tuple))


def _ranked(errors: list[ErrorCluster]) -> list[ErrorCluster]:
    return sorted(errors, key=lambda e: (-e.entities, -len(e.mentions)))


def false_merges(gold: BenchmarkDocument, predicted: Document) -> list[ErrorCluster]:
    """Predicted clusters that mix two or more gold entities (a mention in no gold cluster is its own entity)."""
    gold_of = {span: k for k, cluster in enumerate(gold.clusters) for span in cluster.spans}
    errors: list[ErrorCluster] = []
    for cluster in extract_predicted_clusters(predicted):
        spans = _spans(cluster)
        entities = len({gold_of[s] for s in spans if s in gold_of}) + sum(s not in gold_of for s in spans)
        if entities >= 2:
            errors.append(ErrorCluster(gold.name, tuple(_surface(predicted, s) for s in spans), entities))
    return _ranked(errors)


def false_splits(gold: BenchmarkDocument, predicted: Document) -> list[ErrorCluster]:
    """Gold clusters spread over two or more predicted pieces (a mention in no predicted cluster is its own piece)."""
    predicted_of = {
        span: k for k, cluster in enumerate(extract_predicted_clusters(predicted)) for span in _spans(cluster)
    }
    errors: list[ErrorCluster] = []
    for cluster in gold.clusters:
        spans = sorted(cluster.spans)
        pieces = len({predicted_of[s] for s in spans if s in predicted_of}) + sum(s not in predicted_of for s in spans)
        if pieces >= 2:
            errors.append(ErrorCluster(gold.name, tuple(_surface(gold.document, s) for s in spans), pieces))
    return _ranked(errors)


def trap_violations(gold: BenchmarkDocument, predicted: Document) -> list[TrapViolation]:
    """Negative pairs that share a predicted cluster and non-referential spans inside any predicted cluster."""
    clusters = extract_predicted_clusters(predicted)
    violations = [
        TrapViolation(gold.name, kind, (_surface(predicted, a), _surface(predicted, b)))
        for a, b, kind in gold.negative_pairs
        if any(a in cluster and b in cluster for cluster in clusters)
    ]
    violations += [
        TrapViolation(gold.name, kind, (_surface(predicted, span),))
        for span, kind in gold.non_referential
        if any(span in cluster for cluster in clusters)
    ]
    return violations
