"""Document-level entity profile extraction for cross-document coreference."""

from __future__ import annotations

import math
from collections import Counter, defaultdict
from collections.abc import Sequence
from typing import TYPE_CHECKING, Any

from lang3s.nlp.ontology.core import Ontology

from ._blocking import is_pronoun_surface, select_canonical_name
from ._models import DocEntityProfile

if TYPE_CHECKING:
    from lang3s.nlp.schema import Document, TextAnnotation

_ENTITY_TYPE = "entity"
_COREF_KEY = "coref"
_PRON_POS = "PRON"


def _to_float_list(vec: Any) -> list[float]:
    if vec is None:
        return []
    return [float(x) for x in vec]


def _l2_norm(vec: Sequence[float]) -> float:
    return math.sqrt(sum(v * v for v in vec))


def _normalize_vector(vec: Sequence[float]) -> list[float]:
    norm = _l2_norm(vec)
    if norm <= 0.0:
        return [0.0 for _ in vec]
    return [v / norm for v in vec]


def _is_pronoun_annotation(ann: TextAnnotation) -> bool:
    if is_pronoun_surface(ann.content):
        return True
    try:
        tokens = ann.tokens
    except AttributeError:
        tokens = []
    return len(tokens) == 1 and tokens[0].value == _PRON_POS


def _mention_embedding(ann: TextAnnotation, sentences: Sequence[TextAnnotation]) -> list[float]:
    emb = _to_float_list(ann.embedding)
    if emb and _l2_norm(emb) > 0.0:
        return emb
    sent_idx = ann.sentence_index
    if 0 <= sent_idx < len(sentences):
        sent_emb = _to_float_list(sentences[sent_idx].embedding)
        if sent_emb and _l2_norm(sent_emb) > 0.0:
            return sent_emb
    return []


def _mean_normalized_embedding(vectors: Sequence[list[float]], fallback_dim: int) -> list[float]:
    valid = [v for v in vectors if v]
    if not valid:
        return [0.0] * fallback_dim if fallback_dim > 0 else []
    dim = len(valid[0])
    compatible = [v for v in valid if len(v) == dim]
    mean = [sum(v[i] for v in compatible) / len(compatible) for i in range(dim)]
    return _normalize_vector(mean)


def _canonical_ontology_path(ontology: Ontology, value: str) -> str | None:
    if not value or not ontology.is_kb_eligible(value):
        return None
    return ontology[value].path


def extract_doc_entity_profiles(doc: Document, ontology: Ontology) -> list[DocEntityProfile]:
    """Group KB-eligible annotations in ``doc`` by their in-doc coreference cluster.

    Does not mutate ``doc``, any ``TextAnnotation``, or ``Metadata.COREF``.

    Args:
        doc: Parsed document containing entity annotations and optional coreference links.
        ontology: Active ontology used to filter KB-eligible entity types.

    Returns:
        List of ``DocEntityProfile`` instances, one per KB-eligible in-doc coreference cluster.
    """
    text = doc.text
    entities = text.annotations_of_type(_ENTITY_TYPE)
    sentences = text.sentences

    clusters: dict[str, list[TextAnnotation]] = defaultdict(list)
    cluster_roots: dict[str, TextAnnotation] = {}

    for ann in entities:
        coref_id = ann.get(_COREF_KEY)
        root = text.get_annotation(str(coref_id)) if coref_id is not None else None
        if root is None:
            root = ann

        ann_eligible = ontology.is_kb_eligible(ann.value)
        root_eligible = root is not ann and ontology.is_kb_eligible(root.value)
        if not (ann_eligible or root_eligible):
            continue

        clusters[root.id].append(ann)
        cluster_roots[root.id] = root

    profiles: list[DocEntityProfile] = []
    # Order clusters deterministically by earliest mention span.
    ordered_cluster_ids = sorted(
        clusters.keys(),
        key=lambda cid: min((m.start, m.end, m.id) for m in clusters[cid]),
    )

    for cluster_id in ordered_cluster_ids:
        mentions = sorted(clusters[cluster_id], key=lambda m: (m.start, m.end, m.id))
        root = cluster_roots[cluster_id]

        mention_ids = [m.id for m in mentions]

        aliases: list[str] = []
        seen_aliases: set[str] = set()
        for mention in mentions:
            surface = mention.content.strip()
            if not surface or _is_pronoun_annotation(mention):
                continue
            if surface not in seen_aliases:
                seen_aliases.add(surface)
                aliases.append(surface)

        canonical_name = select_canonical_name(aliases) if aliases else root.content.strip()

        type_counts: Counter[str] = Counter()
        for mention in mentions:
            path = _canonical_ontology_path(ontology, mention.value)
            if path is not None:
                type_counts[path] += 1
        root_path = _canonical_ontology_path(ontology, root.value)
        if not type_counts and root_path is not None:
            type_counts[root_path] = 1
        ontology_path = min(
            type_counts.keys(),
            key=lambda p: (-type_counts[p], 0 if p == root_path else 1, -len(p.split(".")), p),
        )

        vectors = [_mention_embedding(m, sentences) for m in mentions]
        fallback_dim = len(_to_float_list(mentions[0].embedding)) if mentions else 0
        embedding = _mean_normalized_embedding(vectors, fallback_dim)

        profiles.append(
            DocEntityProfile(
                document_id=doc.id,
                canonical_name=canonical_name,
                aliases=aliases,
                ontology_path=ontology_path,
                mention_ids=mention_ids,
                embedding=embedding,
            )
        )

    return profiles
