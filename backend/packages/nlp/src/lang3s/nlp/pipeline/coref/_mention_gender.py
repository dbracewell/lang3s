"""Mention-level gender lookups shared by Hobbs and the neural coref ranker.

Wraps ``GenderLexicon`` with the mention context both resolvers need: honorific titles, compound modifiers for
common nouns, and the surname exemption (a bare token that ends a multi-token ``PERSON`` mention in the same
document is a surname, so the given-name counts say nothing about it).

``get_gender_lexicon`` is looked up on this module at call time, so tests can patch it here.
"""

from __future__ import annotations

import weakref
from collections.abc import Sequence

from lang3s.nlp.ontology import Ontology, get_ontology
from lang3s.nlp.schema import AnnotationTypes, Metadata, Text, TextAnnotation

from ._gender_lexicon import HONORIFICS, GenderInfo, get_gender_lexicon

__all__ = ["get_gender_lexicon", "lexicon_gender", "person_surnames", "title_gender"]

MASCULINE_TITLES = frozenset({"mr", "sir", "lord", "king", "prince", "father", "fr"})
FEMININE_TITLES = frozenset({"mrs", "ms", "miss", "lady", "madam", "queen", "princess"})
_PERSON_ENTITY_VALUES = frozenset({"person", "per"})


def _normalize(token: TextAnnotation) -> str:
    return token.content.lower().rstrip(".")


def title_gender(tokens: Sequence[TextAnnotation]) -> str | None:
    """Return ``"Masc"`` or ``"Fem"`` for the first gendered title among ``tokens``, else ``None``."""
    for token in tokens:
        text = _normalize(token)
        if text in MASCULINE_TITLES:
            return "Masc"
        if text in FEMININE_TITLES:
            return "Fem"
    return None


def _is_person_entity(annotation: TextAnnotation) -> bool:
    if annotation.value.lower() in _PERSON_ENTITY_VALUES:
        return True
    concept = (get_ontology().get_ontology_concept_for_mapping(annotation.mapping) or "").lower()
    return bool(concept) and Ontology.is_ontology_type(concept, "person")


def _is_full_name(tokens: Sequence[TextAnnotation]) -> bool:
    """A full name has at least two non-honorific tokens, so ``Dr. Boris`` does not make ``boris`` a surname."""
    return sum(1 for t in tokens if _normalize(t) not in HONORIFICS) > 1


# Per-document surname cache. Weak keys drop an entry when its ``Text`` is collected, so nothing leaks across
# documents. The version key is the identity and length of ``Text.annotations``: ``add_annotation`` appends to that
# list and ``remove_annotations`` replaces it, so either change forces a recompute, and checking it is O(1).
_SURNAME_CACHE: weakref.WeakKeyDictionary[Text, tuple[list[TextAnnotation], int, frozenset[str]]] = (
    weakref.WeakKeyDictionary()
)


def person_surnames(doc_text: Text) -> frozenset[str]:
    """Lowercased last tokens of every multi-token ``PERSON`` mention (entities and ``ENT_TYPE`` runs).

    Honorifics do not count toward the length, so a titled single name contributes no surname. The result is
    cached per document and recomputed when annotations are added or removed.
    """
    annotations = doc_text.annotations
    cached = _SURNAME_CACHE.get(doc_text)
    if cached is not None and cached[0] is annotations and cached[1] == len(annotations):
        return cached[2]
    surnames = _scan_person_surnames(doc_text)
    _SURNAME_CACHE[doc_text] = (annotations, len(annotations), surnames)
    return surnames


def _scan_person_surnames(doc_text: Text) -> frozenset[str]:
    tokens = doc_text.tokens
    surnames: set[str] = set()
    for ann in doc_text.annotations_of_type(AnnotationTypes.ENTITY):
        if 0 <= ann.start < ann.end <= len(tokens) and _is_person_entity(ann):
            span = tokens[ann.start : ann.end]
            if _is_full_name(span):
                surnames.add(_normalize(span[-1]))

    run: list[TextAnnotation] = []
    for token in [*tokens, None]:
        if (
            token is not None
            and token.get(Metadata.ENT_TYPE) == "PERSON"
            and (not run or run[-1].sentence_index == token.sentence_index)
        ):
            run.append(token)
            continue
        if _is_full_name(run):
            surnames.add(_normalize(run[-1]))
        run = [token] if token is not None and token.get(Metadata.ENT_TYPE) == "PERSON" else []
    return frozenset(surnames)


def _compound_phrase(tokens: Sequence[TextAnnotation], head: TextAnnotation) -> str:
    modifiers = [
        t.content.lower()
        for t in tokens
        if t.start != head.start and t.get(Metadata.RELATION) == "compound" and t.get(Metadata.HEAD) == head.start
    ]
    return " ".join([*modifiers, head.content.lower()])


def lexicon_gender(
    tokens: Sequence[TextAnnotation],
    head: TextAnnotation,
    *,
    proper: bool,
    doc_text: Text,
) -> GenderInfo | None:
    """Look up a mention's gender in the shared ``GenderLexicon``.

    Proper names use ``lookup_name`` on the non-honorific tokens, except that a single remaining token that is a
    known surname in ``doc_text`` is not looked up. Common nouns use ``lookup_noun`` with the head and its compound
    modifiers as the phrase.
    """
    if not proper:
        return get_gender_lexicon().lookup_noun(head.content, phrase=_compound_phrase(tokens, head))

    names = [t for t in tokens if _normalize(t) not in HONORIFICS]
    proper_names = [t for t in names if t.value == "PROPN"]
    if proper_names:
        names = proper_names
    if not names:
        return None
    if len(names) == 1 and _normalize(names[0]) in person_surnames(doc_text):
        return None
    return get_gender_lexicon().lookup_name(" ".join(t.content for t in names))
