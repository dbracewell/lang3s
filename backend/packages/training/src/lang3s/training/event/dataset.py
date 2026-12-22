"""Build BIO-tagged event trigger datasets mapping FrameNet 1.7 to verb_ontology.json.

Extracts full-text annotated sentences from NLTK's FrameNet 1.7 corpus, aligns each
manual Target span whose frame appears in ``verb_ontology.json`` to spaCy token
boundaries, and emits BIO sequences targeting the ontology leaf categories directly.
Optionally supplements rare ontology leaves in the training split using FrameNet
lexicographic exemplars while keeping validation and test splits strictly full-text.
"""

from __future__ import annotations

import json
import random
from collections import Counter
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

import spacy
from nltk.corpus import framenet as fn
from nltk.corpus import wordnet as wn

import lang3s.nlp.ontology as _ontology_pkg

DEFAULT_ONTOLOGY_PATH = Path(_ontology_pkg.__file__).parent / "verb_ontology.json"
DEFAULT_POS_SUFFIXES = (".v", ".n")

EVENTIVE_NOUN_LEXNAMES = frozenset(
    {
        "noun.act",
        "noun.event",
        "noun.process",
        "noun.state",
        "noun.communication",
        "noun.feeling",
        "noun.cognition",
        "noun.phenomenon",
    }
)
CONCRETE_NOUN_LEXNAMES = frozenset(
    {
        "noun.person",
        "noun.group",
        "noun.artifact",
        "noun.location",
        "noun.body",
        "noun.object",
        "noun.substance",
        "noun.animal",
        "noun.plant",
        "noun.food",
    }
)
_NOMINALIZATION_GROUP_SUFFIXES = ("ing", "tion", "sion", "ment")


@lru_cache(maxsize=8192)
def is_eventive_noun(lemma: str) -> bool:
    """Return True when WordNet classifies ``lemma`` primarily as an eventive/process noun.

    Rejects concrete entity and role nouns (e.g., ``president``, ``senate``, ``staff``,
    ``building``, ``soldier``) that FrameNet occasionally includes inside verbal frames
    such as ``Leadership`` or ``Employing``.
    """
    key = lemma.strip().lower().replace(" ", "_")
    if not key:
        return False
    syns = wn.synsets(key, pos=wn.NOUN)
    if not syns:
        return False
    primary_lexname = syns[0].lexname()
    if primary_lexname in CONCRETE_NOUN_LEXNAMES:
        # Allow eventive nominalizations whose primary WordNet sense is 'noun.group' (e.g., 'meeting').
        if not (primary_lexname == "noun.group" and key.endswith(_NOMINALIZATION_GROUP_SUFFIXES)):
            return False
    return any(syn.lexname() in EVENTIVE_NOUN_LEXNAMES for syn in syns[:3])


def _is_allowed_lu(
    lu_name: str,
    pos_suffixes: tuple[str, ...],
    filter_eventive_nouns: bool,
) -> bool:
    """Check whether a FrameNet lexical unit name passes POS and eventive-noun filters."""
    lu_lower = lu_name.lower()
    if pos_suffixes and not lu_lower.endswith(pos_suffixes):
        return False
    if filter_eventive_nouns and lu_lower.endswith(".n"):
        base_lemma = lu_lower.rsplit(".", 1)[0]
        return is_eventive_noun(base_lemma)
    return True

LabeledSentence = tuple[list[str], list[str]]


@dataclass
class EventDatasetSplits:
    """Train/validation/test BIO datasets and ontology metadata."""

    train: list[LabeledSentence]
    val: list[LabeledSentence]
    test: list[LabeledSentence]
    leaves: list[str]
    frame_to_leaf: dict[str, str]
    train_leaf_counts: Counter[str]
    val_leaf_counts: Counter[str]
    test_leaf_counts: Counter[str]


def load_frame_to_leaf_map(
    ontology_path: Path | None = None,
) -> tuple[dict[str, str], dict[str, list[str]], list[str]]:
    """Load FrameNet-frame -> ontology-leaf mappings from ``verb_ontology.json``.

    Args:
        ontology_path: Optional override path to ``verb_ontology.json``.

    Returns:
        A tuple of ``(frame_to_leaf, leaf_to_frames, sorted_leaves)`` where frame names
        are upper-cased without the ``event:`` prefix.
    """
    path = ontology_path or DEFAULT_ONTOLOGY_PATH
    with open(path, encoding="utf-8") as fp:
        raw = json.load(fp)

    frame_to_leaf: dict[str, str] = {}
    leaf_to_frames: dict[str, list[str]] = {}
    leaves: list[str] = []

    def _walk(node: dict[str, Any]) -> None:
        children = node.get("children", [])
        if not children:
            leaf_name: str = node["name"]
            leaves.append(leaf_name)
            frames_for_leaf: list[str] = []
            for mapping in node.get("mappings", []):
                frame_name = mapping.split(":", 1)[1] if ":" in mapping else mapping
                frame_upper = frame_name.upper()
                frames_for_leaf.append(frame_upper)
                # Keep the first ontology leaf deterministically when a FrameNet frame appears twice.
                frame_to_leaf.setdefault(frame_upper, leaf_name)
            leaf_to_frames[leaf_name] = frames_for_leaf
            return
        for child in children:
            _walk(child)

    for root in raw.values():
        _walk(root)

    return frame_to_leaf, leaf_to_frames, sorted(set(leaves))


def _align_spans_to_bio(
    nlp: spacy.language.Language,
    text: str,
    target_spans: list[tuple[int, int, str]],
) -> LabeledSentence | None:
    """Tokenize ``text`` and convert ``(start_char, end_char, leaf)`` spans into BIO tags."""
    if not text or not text.strip():
        return None

    doc = nlp.make_doc(text)
    tokens = [tok.text for tok in doc if not tok.is_space]
    char_spans = [(tok.idx, tok.idx + len(tok.text)) for tok in doc if not tok.is_space]
    if not tokens:
        return None

    labels = ["O"] * len(tokens)
    # Sort longest-first so multi-word triggers win over nested single-token overlaps.
    ordered_spans = sorted(target_spans, key=lambda item: (item[0], -(item[1] - item[0])))

    for start_char, end_char, leaf in ordered_spans:
        matched_indices = [
            idx
            for idx, (tok_start, tok_end) in enumerate(char_spans)
            if tok_end > start_char and tok_start < end_char
        ]
        if not matched_indices:
            continue
        if any(labels[idx] != "O" for idx in matched_indices):
            continue
        labels[matched_indices[0]] = f"B-{leaf}"
        for idx in matched_indices[1:]:
            labels[idx] = f"I-{leaf}"

    return tokens, labels


def _extract_sentence_spans(
    sent: Any,
    frame_to_leaf: dict[str, str],
    pos_suffixes: tuple[str, ...],
    filter_eventive_nouns: bool,
) -> tuple[bool, list[tuple[int, int, str]]]:
    """Extract ``(start_char, end_char, leaf)`` spans from a FrameNet full-text sentence.

    Returns ``(has_manual_annotations, spans)``.
    """
    has_manual = False
    spans: list[tuple[int, int, str]] = []

    for aset in sent.annotationSet:
        if aset.get("status") != "MANUAL":
            continue
        has_manual = True
        frame_name = aset.get("frameName")
        lu_name = aset.get("luName") or ""
        if not frame_name:
            continue
        if not _is_allowed_lu(lu_name, pos_suffixes, filter_eventive_nouns):
            continue
        leaf = frame_to_leaf.get(frame_name.upper())
        if not leaf:
            continue
        for start_char, end_char in aset.get("Target", []):
            spans.append((int(start_char), int(end_char), leaf))

    return has_manual, spans


def _count_leaves(sentences: list[LabeledSentence]) -> Counter[str]:
    counts: Counter[str] = Counter()
    for _, labels in sentences:
        for lbl in labels:
            if lbl.startswith("B-"):
                counts[lbl[2:]] += 1
    return counts


def _collect_exemplars_for_leaf(
    nlp: spacy.language.Language,
    leaf: str,
    frame_names_upper: list[str],
    needed: int,
    pos_suffixes: tuple[str, ...],
    filter_eventive_nouns: bool,
    rng: random.Random,
) -> list[LabeledSentence]:
    """Sample FrameNet lexicographic exemplars for a rare ontology leaf."""
    if needed <= 0:
        return []

    # Map upper-case names back to NLTK's canonical FrameNet casing.
    canonical_by_upper = {f.name.upper(): f.name for f in fn.frames()}
    candidates: list[Any] = []
    for upper_name in frame_names_upper:
        canonical = canonical_by_upper.get(upper_name)
        if not canonical:
            continue
        try:
            exemplars = fn.exemplars(frame=canonical)
        except Exception:
            continue
        for ex in exemplars:
            lu_name = ex.get("luName") or ""
            if not _is_allowed_lu(lu_name, pos_suffixes, filter_eventive_nouns):
                continue
            if ex.get("Target"):
                candidates.append(ex)

    rng.shuffle(candidates)
    collected: list[LabeledSentence] = []
    seen_texts: set[str] = set()

    for ex in candidates:
        if len(collected) >= needed:
            break
        text = ex.get("text") or ""
        if not text or text in seen_texts:
            continue
        spans = [(int(s), int(e), leaf) for s, e in ex.get("Target", [])]
        aligned = _align_spans_to_bio(nlp, text, spans)
        if aligned is None:
            continue
        if any(lbl.startswith("B-") for lbl in aligned[1]):
            collected.append(aligned)
            seen_texts.add(text)

    return collected


def build_framenet_dataset(
    ontology_path: Path | None = None,
    *,
    val_ratio: float = 0.1,
    test_ratio: float = 0.1,
    seed: int = 42,
    pos_suffixes: tuple[str, ...] = DEFAULT_POS_SUFFIXES,
    filter_eventive_nouns: bool = True,
    supplement_rare_leaves: int = 50,
    keep_negative_sentences: bool = True,
) -> EventDatasetSplits:
    """Build document-split train/val/test BIO datasets from FrameNet 1.7.

    Full-text FrameNet documents are split by document so sentences from the same article
    never leak across splits. When ``supplement_rare_leaves > 0``, leaves with fewer than
    that many training triggers are topped up from FrameNet lexicographic exemplars
    (training split only).
    """
    frame_to_leaf, leaf_to_frames, leaves = load_frame_to_leaf_map(ontology_path)
    nlp = spacy.blank("en")
    rng = random.Random(seed)

    docs = list(fn.docs())
    doc_sentences: list[list[LabeledSentence]] = []

    for doc in docs:
        sents_in_doc: list[LabeledSentence] = []
        for sent in doc.sentence:
            has_manual, spans = _extract_sentence_spans(
                sent, frame_to_leaf, pos_suffixes, filter_eventive_nouns
            )
            if not has_manual:
                continue
            if not spans and not keep_negative_sentences:
                continue
            aligned = _align_spans_to_bio(nlp, sent.text, spans)
            if aligned is not None:
                sents_in_doc.append(aligned)
        if sents_in_doc:
            doc_sentences.append(sents_in_doc)

    rng.shuffle(doc_sentences)
    n_docs = len(doc_sentences)
    n_test = max(1, int(round(n_docs * test_ratio))) if test_ratio > 0 else 0
    n_val = max(1, int(round(n_docs * val_ratio))) if val_ratio > 0 else 0
    n_train = max(1, n_docs - n_val - n_test)

    train_docs = doc_sentences[:n_train]
    val_docs = doc_sentences[n_train : n_train + n_val]
    test_docs = doc_sentences[n_train + n_val :]

    train = [sent for d in train_docs for sent in d]
    val = [sent for d in val_docs for sent in d]
    test = [sent for d in test_docs for sent in d]

    if supplement_rare_leaves > 0:
        train_counts = _count_leaves(train)
        for leaf in leaves:
            shortfall = supplement_rare_leaves - train_counts.get(leaf, 0)
            if shortfall > 0:
                extra = _collect_exemplars_for_leaf(
                    nlp=nlp,
                    leaf=leaf,
                    frame_names_upper=leaf_to_frames.get(leaf, []),
                    needed=shortfall,
                    pos_suffixes=pos_suffixes,
                    filter_eventive_nouns=filter_eventive_nouns,
                    rng=rng,
                )
                train.extend(extra)

    rng.shuffle(train)

    return EventDatasetSplits(
        train=train,
        val=val,
        test=test,
        leaves=leaves,
        frame_to_leaf=frame_to_leaf,
        train_leaf_counts=_count_leaves(train),
        val_leaf_counts=_count_leaves(val),
        test_leaf_counts=_count_leaves(test),
    )


def load_leaf_descriptions(ontology_path: Path | None = None) -> dict[str, str]:
    """Load ``leaf_name -> description`` for every leaf in ``verb_ontology.json``."""
    path = ontology_path or DEFAULT_ONTOLOGY_PATH
    with open(path, encoding="utf-8") as fp:
        raw = json.load(fp)

    descriptions: dict[str, str] = {}

    def _walk(node: dict[str, Any]) -> None:
        children = node.get("children", [])
        if not children:
            descriptions[node["name"]] = node.get("description", "")
            return
        for child in children:
            _walk(child)

    for root in raw.values():
        _walk(root)

    return dict(sorted(descriptions.items()))


def read_conll(path: Path) -> list[LabeledSentence]:
    """Read two-column CoNLL BIO sentences from ``path``."""
    sentences: list[LabeledSentence] = []
    tokens: list[str] = []
    labels: list[str] = []
    with open(path, encoding="utf-8") as fp:
        for raw_line in fp:
            line = raw_line.strip()
            if not line:
                if tokens:
                    sentences.append((tokens, labels))
                    tokens, labels = [], []
                continue
            parts = line.split("\t") if "\t" in line else line.split()
            if len(parts) < 2:
                continue
            tokens.append(parts[0])
            labels.append(parts[-1])
    if tokens:
        sentences.append((tokens, labels))
    return sentences


def write_conll(sentences: list[LabeledSentence], path: Path, *, append: bool = False) -> None:
    """Write BIO-tagged sentences in standard two-column CoNLL format."""
    path.parent.mkdir(parents=True, exist_ok=True)
    mode = "a" if append else "w"
    with open(path, mode, encoding="utf-8") as fp:
        for tokens, labels in sentences:
            for tok, lbl in zip(tokens, labels, strict=True):
                fp.write(f"{tok}\t{lbl}\n")
            fp.write("\n")
