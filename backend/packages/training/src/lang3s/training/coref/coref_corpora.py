"""Readers that load coreference corpora into one document-and-cluster form.

Three formats are supported:

- OntoGUM 3-column ``.conll`` (token index, token, coreference cell). A token index of 0 starts a new sentence.
- WikiCoref CoNLL-2012 ``.v4_gold_conll`` (the coreference cell is the last column). Each ``#begin document`` part
  is one document.
- JSONL whose ``generated_text`` marks each mention inline as ``<m c="CLUSTER">...</m>`` (tags may nest).

CoNLL tokens are joined with single spaces and sentences with ``"\\n"``. Every mention is an end-exclusive character
span into ``CorefDocument.text``. Clusters are ordered by their first mention and the spans inside a cluster are sorted.
Masked documents (every token made of underscores, such as GUM reddit files) and JSONL records whose tags still carry
the ``c="COREF_ID"`` placeholder are skipped, and the skip count is logged.
"""

import json
import logging
import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path

__all__ = ["CorefDocument", "read_corpora", "read_corpus", "read_jsonl", "read_ontogum", "read_wikicoref"]

logger = logging.getLogger(__name__)

Span = tuple[int, int]

# One part of a CoNLL coreference cell: "(7)" opens and closes, "(7" opens, "7)" closes.
_CONLL_PART = re.compile(r"\(([^()|\s]+)\)|\(([^()|\s]+)|([^()|\s]+)\)")
_MASKED_TOKEN = re.compile(r"_+")
_JSONL_TAG = re.compile(r"""<m\s+c\s*=\s*["']([^"']*)["']\s*>|</m\s*>""")
_PLACEHOLDER_CLUSTER = "COREF_ID"


@dataclass(frozen=True)
class CorefDocument:
    """One coreference document.

    Attributes:
        doc_id: Identifier of the document within its corpus.
        source: Corpus name: ``"ontogum"``, ``"wikicoref"``, or for JSONL the record's non-empty ``source`` string
            (for example ``"wikinews"``), else ``"jsonl"``.
        text: Document text.
        clusters: Coreference clusters of end-exclusive character spans into ``text``.
    """

    doc_id: str
    source: str
    text: str
    clusters: list[list[Span]]


def _ordered_clusters(spans_by_cluster: dict[str, list[Span]]) -> list[list[Span]]:
    """Sort and deduplicate the spans of each cluster, then order the clusters by their first span."""
    clusters = [sorted(set(spans)) for spans in spans_by_cluster.values() if spans]
    return sorted(clusters, key=lambda spans: spans[0])


def _conll_document(doc_id: str, source: str, sentences: Sequence[Sequence[tuple[str, str]]]) -> CorefDocument | None:
    """Build a document from ``(token, coref cell)`` sentences, or return ``None`` when it is masked or empty."""
    tokens = [token for sentence in sentences for token, _ in sentence]
    if not tokens or all(_MASKED_TOKEN.fullmatch(token) for token in tokens):
        return None

    spans: dict[str, list[Span]] = {}
    open_mentions: dict[str, list[int]] = {}
    lines: list[str] = []
    offset = 0
    for sentence in sentences:
        words: list[str] = []
        for token, cell in sentence:
            if words:
                offset += 1  # the joining space
            start, end = offset, offset + len(token)
            for match in _CONLL_PART.finditer(cell):
                single, opened, closed = match.groups()
                if single is not None:
                    spans.setdefault(single, []).append((start, end))
                elif opened is not None:
                    spans.setdefault(opened, [])
                    open_mentions.setdefault(opened, []).append(start)
                elif closed is not None and open_mentions.get(closed):
                    spans.setdefault(closed, []).append((open_mentions[closed].pop(), end))
            words.append(token)
            offset = end
        lines.append(" ".join(words))
        offset += 1  # the joining newline
    return CorefDocument(doc_id=doc_id, source=source, text="\n".join(lines), clusters=_ordered_clusters(spans))


def _log_skipped(skipped: int, what: str, path: Path) -> None:
    if skipped:
        logger.info("Skipped %d %s in %s", skipped, what, path)


def read_ontogum(path: Path) -> list[CorefDocument]:
    """Read an OntoGUM 3-column ``.conll`` file.

    The document id comes from a ``# newdoc id = ...`` comment, else from the file name. Masked documents are skipped.
    """
    path = Path(path)
    documents: list[CorefDocument] = []
    skipped = 0
    doc_id = path.stem
    sentences: list[list[tuple[str, str]]] = []

    def flush() -> None:
        nonlocal skipped
        if not sentences:
            return
        document = _conll_document(doc_id, "ontogum", sentences)
        if document is None:
            skipped += 1
        else:
            documents.append(document)
        sentences.clear()

    for line in path.read_text(encoding="utf-8").splitlines():
        if line.startswith("#"):
            comment = line.lstrip("#").strip()
            if comment.startswith("newdoc id") and "=" in comment:
                flush()
                doc_id = comment.split("=", 1)[1].strip() or path.stem
            elif comment.startswith("begin document"):
                flush()
            elif comment.startswith("end document"):
                flush()
            continue
        columns = line.split("\t")
        if len(columns) < 3:
            continue
        index, token, cell = columns[0], columns[1], columns[2]
        if index == "0" or not sentences:
            sentences.append([])
        sentences[-1].append((token, cell))
    flush()

    _log_skipped(skipped, "masked document(s)", path)
    return documents


_BEGIN_DOCUMENT = re.compile(r"#begin document \((?P<name>.*)\);\s*part\s+(?P<part>\d+)")


def read_wikicoref(path: Path) -> list[CorefDocument]:
    """Read a CoNLL-2012 ``.v4_gold_conll`` file; part ``000`` keeps the document name, others get ``:<part>``."""
    path = Path(path)
    documents: list[CorefDocument] = []
    skipped = 0
    doc_id: str | None = None
    sentences: list[list[tuple[str, str]]] = []

    def flush() -> None:
        nonlocal skipped
        if doc_id is not None and any(sentences):
            document = _conll_document(doc_id, "wikicoref", [s for s in sentences if s])
            if document is None:
                skipped += 1
            else:
                documents.append(document)
        sentences.clear()

    for line in path.read_text(encoding="utf-8").splitlines():
        if line.startswith("#begin document"):
            flush()
            match = _BEGIN_DOCUMENT.match(line)
            name, part = (match["name"], match["part"]) if match else (path.stem, "000")
            doc_id = name if int(part) == 0 else f"{name}:{part}"
            sentences.append([])
            continue
        if line.startswith("#end document"):
            flush()
            doc_id = None
            continue
        if not line.strip():
            sentences.append([])
            continue
        columns = line.split()
        if len(columns) < 5:
            continue
        if not sentences:
            sentences.append([])
        sentences[-1].append((columns[3], columns[-1]))
    flush()

    _log_skipped(skipped, "masked document(s)", path)
    return documents


def _jsonl_document(doc_id: str, source: str, generated: str) -> CorefDocument | None:
    """Strip the ``<m c="...">`` tags, or return ``None`` for a record with a placeholder cluster id."""
    parts: list[str] = []
    offset = 0
    spans: dict[str, list[Span]] = {}
    stack: list[tuple[str, int]] = []
    last = 0
    for match in _JSONL_TAG.finditer(generated):
        chunk = generated[last : match.start()]
        parts.append(chunk)
        offset += len(chunk)
        last = match.end()
        cluster = match.group(1)
        if cluster is not None:
            if cluster.strip() == _PLACEHOLDER_CLUSTER:
                return None
            stack.append((cluster.strip(), offset))
        elif stack:
            cluster_id, start = stack.pop()
            spans.setdefault(cluster_id, []).append((start, offset))
    parts.append(generated[last:])
    return CorefDocument(doc_id=doc_id, source=source, text="".join(parts), clusters=_ordered_clusters(spans))


def read_jsonl(path: Path) -> list[CorefDocument]:
    """Read JSONL records with inline mention tags; document ids are ``<file stem>:<1-based line number>``.

    A document's source is the record's ``source`` field when it is a non-empty string, else ``"jsonl"``.
    """
    path = Path(path)
    documents: list[CorefDocument] = []
    skipped = 0
    with path.open(encoding="utf-8") as handle:
        for line_number, line in enumerate(handle, start=1):
            if not line.strip():
                continue
            record = json.loads(line)
            generated = record.get("generated_text") if isinstance(record, dict) else None
            if not isinstance(generated, str):
                skipped += 1
                continue
            source = record.get("source")
            source = source if isinstance(source, str) and source else "jsonl"
            document = _jsonl_document(f"{path.stem}:{line_number}", source, generated)
            if document is None:
                skipped += 1
            else:
                documents.append(document)

    _log_skipped(skipped, "record(s) without usable cluster ids", path)
    return documents


def read_corpus(path: Path) -> list[CorefDocument]:
    """Read a corpus file by extension: ``.v4_gold_conll`` (checked first), ``.conll`` or ``.jsonl``."""
    path = Path(path)
    name = path.name.lower()
    if name.endswith(".v4_gold_conll"):
        return read_wikicoref(path)
    if name.endswith(".conll"):
        return read_ontogum(path)
    if name.endswith(".jsonl"):
        return read_jsonl(path)
    raise ValueError(f"unsupported coreference corpus file: {path}")


def read_corpora(paths: Iterable[Path]) -> list[CorefDocument]:
    """Read every corpus file in ``paths`` in order."""
    return [document for path in paths for document in read_corpus(path)]
