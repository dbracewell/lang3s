"""Document-level entity profile extraction for cross-document coreference."""

from __future__ import annotations

import math
from collections import Counter, defaultdict
from collections.abc import Sequence
from typing import TYPE_CHECKING, Any

from lang3s.nlp.ontology.core import Ontology
from lang3s.nlp.pipeline.coref.gender_lexicon import HONORIFICS, get_gender_lexicon

from ._blocking import is_generic_or_descriptive_surface, is_pronoun_surface, select_canonical_name
from ._models import DocEntityProfile

if TYPE_CHECKING:
    from lang3s.nlp.schema import Document, TextAnnotation

_ENTITY_TYPE = "entity"
_COREF_KEY = "coref"
_GENDER_KEY = "gender"
_PRON_POS = "PRON"
_VALID_GENDERS = frozenset({"Masc", "Fem", "Neut"})
_MASCULINE_TITLES = frozenset({"mr", "sir", "lord", "king", "prince", "father", "fr"})
_FEMININE_TITLES = frozenset({"mrs", "ms", "miss", "lady", "madam", "queen", "princess"})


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


def _parse_gender_value(raw: Any) -> frozenset[str]:
    if raw is None:
        return frozenset()
    if isinstance(raw, str):
        parts = [p.strip() for p in raw.replace(",", "|").split("|")]
        return frozenset(p for p in parts if p in _VALID_GENDERS)
    if isinstance(raw, (list, tuple, set, frozenset)):
        return frozenset(str(p).strip() for p in raw if str(p).strip() in _VALID_GENDERS)
    return frozenset()


def _narrow_genders(a: frozenset[str], b: frozenset[str]) -> frozenset[str]:
    if not a:
        return b
    if not b:
        return a
    overlap = a & b
    return overlap if overlap else a


def _title_gender_from_surface(surface: str) -> str | None:
    for word in surface.split():
        cleaned = word.lower().rstrip(".")
        if cleaned in _MASCULINE_TITLES:
            return "Masc"
        if cleaned in _FEMININE_TITLES:
            return "Fem"
    return None


def _infer_cluster_genders(
    mentions: Sequence[TextAnnotation],
    root: TextAnnotation,
    aliases: Sequence[str],
    ontology_path: str,
) -> list[str]:
    genders: frozenset[str] = _parse_gender_value(root.get(_GENDER_KEY))
    for mention in mentions:
        genders = _narrow_genders(genders, _parse_gender_value(mention.get(_GENDER_KEY)))
    if genders:
        return sorted(genders)

    # Fallback for documents annotated before gender persistence: check honorific titles and GenderLexicon.
    for alias in aliases:
        tg = _title_gender_from_surface(alias)
        if tg is not None:
            genders = _narrow_genders(genders, frozenset({tg}))
    if genders:
        return sorted(genders)

    if Ontology.is_ontology_type(ontology_path, "person"):
        lexicon = get_gender_lexicon()
        surnames: set[str] = set()
        for alias in aliases:
            non_honorific = [w.lower().rstrip(".") for w in alias.split() if w.lower().rstrip(".") not in HONORIFICS]
            if len(non_honorific) > 1:
                surnames.add(non_honorific[-1])
        for alias in aliases:
            non_honorific = [w for w in alias.split() if w.lower().rstrip(".") not in HONORIFICS]
            if not non_honorific:
                continue
            if len(non_honorific) == 1 and non_honorific[0].lower().rstrip(".") in surnames:
                continue
            info = lexicon.lookup_name(" ".join(non_honorific))
            if info is not None and info.gender:
                valid = info.gender & _VALID_GENDERS
                if valid:
                    genders = _narrow_genders(genders, valid)

    return sorted(genders)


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
        alias_counts: Counter[str] = Counter()
        seen_aliases: set[str] = set()
        for mention in mentions:
            surface = mention.content.strip()
            if not surface or _is_pronoun_annotation(mention) or is_generic_or_descriptive_surface(surface):
                continue
            alias_counts[surface] += 1
            if surface not in seen_aliases:
                seen_aliases.add(surface)
                aliases.append(surface)

        if not aliases:
            continue

        canonical_name = select_canonical_name(aliases, counts=alias_counts)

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
        genders = _infer_cluster_genders(mentions, root, aliases, ontology_path)

        profiles.append(
            DocEntityProfile(
                document_id=doc.id,
                canonical_name=canonical_name,
                aliases=aliases,
                alias_counts=dict(alias_counts),
                ontology_path=ontology_path,
                mention_ids=mention_ids,
                embedding=embedding,
                genders=genders,
            )
        )

    return profiles
