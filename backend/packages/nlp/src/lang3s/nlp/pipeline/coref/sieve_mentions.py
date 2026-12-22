"""Mention extraction for the Stanford-style multi-pass sieve coreference resolver.

Walks every sentence's constituent tree in left-to-right, breadth-first order and emits ordered ``SieveMention``
records for ``NP`` nodes (which include pronouns) and entity annotations. Entities that do not match a tree node follow
the smallest ``NP`` that contains them. Coordinated ``NP`` nodes without an exact matching coreferent entity are
dropped (their conjuncts stay), as are ``NP`` nodes without an exact match that strictly contain a coreferent entity
covering the ``NP``'s head token. Non-coreferent entity types (dates, cardinals, money, ...), pleonastic ``it``,
existential ``there`` (tag ``EX`` or dependency ``expl``) and duplicate spans are dropped. One-word relative pronouns,
demonstratives and ``what`` stay mentions for clustering but are flagged ``is_non_referring``: they name nothing, so the
coref step writes no entity or stamp over them. Each mention carries the gender, number, animacy, person and NER
attributes that ``MentionCluster`` accumulates when sieves merge clusters. An empty attribute set means "unknown".
"""

from __future__ import annotations

import dataclasses
from collections.abc import Sequence
from dataclasses import dataclass

from lang3s.nlp.language import get_language
from lang3s.nlp.ontology import get_ontology
from lang3s.nlp.schema import AnnotationTypes, Document, Metadata, TextAnnotation
from lang3s.nlp.utils.constituent_tree import ConstituentNode, build_constituent_tree

from .direct_speech import find_speech_contexts
from .helper import NO_COREF_ONTOLOGY_TYPES
from .hobbs import STANDALONE_POSSESSIVES, MentionFeatures, extract_mention_features, is_singular_pronoun
from .quotes import NON_COREF_ENT_TYPES

__all__ = ["SieveMention", "extract_sieve_mentions", "span_head"]

# Constituent labels whose nodes are mention candidates
MENTION_LABELS = frozenset({"NP", "PRON"})
# The unconstrained gender set ``MentionFeatures`` uses for "any gender"; it is stored as unknown (empty)
ANY_GENDER = frozenset({"Masc", "Fem", "Neut"})
# ``MentionFeatures.number`` values that carry agreement information
KNOWN_NUMBERS = frozenset({"Sing", "Plur"})
# Speech-context participants that head no tree NP become mentions when they look like a person
PERSON_ENT_TYPE = "PERSON"
PROPER_NOUN_POS = "PROPN"
# ``MentionFeatures.animacy`` values that carry agreement information (``collective`` is flagged separately)
KNOWN_ANIMACIES = frozenset({"animate", "inanimate"})
# Fine-grained tag and dependency of existential ``there``
EXISTENTIAL_TAG = "EX"
EXPLETIVE_RELATION = "expl"
# One-word mentions that name nothing: relative pronouns, demonstratives and ``what``
NON_REFERRING_WORDS = frozenset({"which", "that", "who", "whom", "whose", "this", "these", "those", "what"})
# Fine-grained WH tags and leading interrogative words that make multi-word WH-NPs non-referring
WH_TAGS = frozenset({"WDT", "WP", "WP$", "WRB"})
WH_LEADING_WORDS = frozenset({"what", "which", "whose", "how", "who", "whom"})


@dataclass(frozen=True, kw_only=True)
class SieveMention:
    """A coreference mention: token span ``[start, end)``, its sentence, text, head and agreement attributes."""

    index: int
    start: int
    end: int
    sentence_index: int
    text: str
    head: TextAnnotation | None = None
    annotation: TextAnnotation | None = None
    is_pronoun: bool = False
    is_proper: bool = False
    is_entity: bool = False
    is_collective: bool = False
    is_non_referring: bool = False
    genders: frozenset[str] = frozenset()
    numbers: frozenset[str] = frozenset()
    animacies: frozenset[str] = frozenset()
    ner_types: frozenset[str] = frozenset()
    persons: frozenset[str] = frozenset()
    speakers: frozenset[str] = frozenset()


def span_head(tokens: list[TextAnnotation], start: int, end: int) -> TextAnnotation | None:
    """Return the token of ``[start, end)`` whose dependency head lies outside the span (skipping punctuation)."""
    span = tokens[start:end]
    if not span:
        return None
    for token in span:
        if token.get(Metadata.RELATION) in ("case", "punct") or token.value == "PUNCT":
            continue
        head = token.get(Metadata.HEAD)
        if head is None or head == token.start or not (start <= head < end):
            return token
    return span[-1]


def _is_non_coref_entity(entity: TextAnnotation) -> bool:
    if entity.value.upper() in NON_COREF_ENT_TYPES:
        return True
    concept = get_ontology().get_ontology_concept_for_mapping(entity.mapping)
    return concept is not None and concept != "ALL" and concept in NO_COREF_ONTOLOGY_TYPES


def _has_head_covering_entity(node: ConstituentNode, coref_entities: Sequence[TextAnnotation]) -> bool:
    """True when ``node`` strictly contains a coreferent entity whose span covers ``node.head_token``."""
    head = node.head_token
    if head is None:
        return False
    return any(
        node.start <= e.start
        and e.end <= node.end
        and (e.start, e.end) != (node.start, node.end)
        and e.start <= head.start < e.end
        for e in coref_entities
    )


def _entity_node(entity: TextAnnotation, tokens: list[TextAnnotation], sentence_index: int) -> ConstituentNode | None:
    head = span_head(tokens, entity.start, entity.end)
    if head is None:
        return None
    return ConstituentNode(
        label="NP",
        start=entity.start,
        end=entity.end,
        sentence_index=sentence_index,
        head_token=head,
        annotation=entity,
    )


def _features(node: ConstituentNode, entity: TextAnnotation | None, language_code: str) -> MentionFeatures:
    """Features of ``node``, computed against ``entity`` when the node's own annotation is not that entity."""
    if entity is not None and node.annotation is not entity:
        node = dataclasses.replace(node, annotation=entity, features=None, children=list(node.children))
    return extract_mention_features(node, language_code)


def _ordered_candidates(
    tree: ConstituentNode, entities: list[TextAnnotation], tokens: list[TextAnnotation]
) -> list[tuple[ConstituentNode, TextAnnotation | None]]:
    """Tree mention nodes in BFS order, with unmatched entities placed right after their smallest enclosing NP."""
    nodes = [n for n in tree.iter_bfs() if n.label in MENTION_LABELS]
    entity_by_span = {(e.start, e.end): e for e in entities}
    keyed: list[tuple[tuple[int, int, int], ConstituentNode, TextAnnotation | None]] = [
        ((pos, 0, node.start), node, entity_by_span.get((node.start, node.end))) for pos, node in enumerate(nodes)
    ]
    node_spans = {(n.start, n.end) for n in nodes}
    for entity in entities:
        if (entity.start, entity.end) in node_spans:
            continue
        node = _entity_node(entity, tokens, tree.sentence_index)
        if node is None:
            continue
        enclosing = [
            (n.end - n.start, pos)
            for pos, n in enumerate(nodes)
            if n.label == "NP" and n.start <= entity.start and entity.end <= n.end
        ]
        pos = min(enclosing)[1] if enclosing else len(nodes)
        keyed.append(((pos, 1, entity.start), node, entity))
    keyed.sort(key=lambda item: item[0])
    return [(node, entity) for _, node, entity in keyed]


def _is_existential(node: ConstituentNode, tokens: list[TextAnnotation]) -> bool:
    """True for a one-token mention tagged ``EX`` or attached as ``expl`` (existential ``there``)."""
    if node.end - node.start != 1:
        return False
    token = tokens[node.start]
    return token.get(Metadata.TAG) == EXISTENTIAL_TAG or token.get(Metadata.RELATION) == EXPLETIVE_RELATION


def _is_non_referring(node: ConstituentNode, feats: MentionFeatures, tokens: Sequence[TextAnnotation]) -> bool:
    """True for a one-word relative/demonstrative pronoun or ``what``, or a multi-word interrogative WH-NP."""
    if node.end - node.start == 1:
        if node.head_token is None:
            return False
        return feats.is_relative or node.head_token.content.lower() in NON_REFERRING_WORDS
    if node.start < len(tokens):
        first = tokens[node.start]
        if first.get(Metadata.TAG) in WH_TAGS or first.content.lower() in WH_LEADING_WORDS:
            return True
    return False


def _mention(
    index: int,
    node: ConstituentNode,
    entity: TextAnnotation | None,
    feats: MentionFeatures,
    tokens: Sequence[TextAnnotation],
) -> SieveMention:
    head = node.head_token
    is_proper = (
        not feats.is_pronoun
        and head is not None
        and (head.value == "PROPN" or head.get(Metadata.TAG) in ("NNP", "NNPS"))
    )
    genders = frozenset(feats.gender)
    return SieveMention(
        index=index,
        start=node.start,
        end=node.end,
        sentence_index=node.sentence_index,
        text=node.text,
        head=head,
        annotation=entity if entity is not None else node.annotation,
        is_pronoun=feats.is_pronoun,
        is_proper=is_proper,
        is_entity=entity is not None,
        is_collective=feats.animacy == "collective",
        is_non_referring=_is_non_referring(node, feats, tokens),
        genders=frozenset() if genders >= ANY_GENDER else genders,
        numbers=frozenset({feats.number}) & KNOWN_NUMBERS,
        animacies=frozenset({feats.animacy}) & KNOWN_ANIMACIES,
        ner_types=frozenset({entity.value}) if entity is not None else frozenset(),
        persons=frozenset({feats.person}) if feats.person else frozenset(),
    )


def _speech_participants(document: Document, tokens: list[TextAnnotation]) -> list[TextAnnotation]:
    """Speaker and addressee tokens of every speech context that look like a person, in token order."""
    language = get_language(document.language)
    quotes, _ = find_speech_contexts(
        tokens, language.speech_verbs, language.attribution_phrases, language.common_person_titles
    )
    participants = {
        token.start: token
        for quote in quotes
        for token in (quote.speaker, quote.addressee)
        if token is not None
        and (token.value == PROPER_NOUN_POS or str(token.get(Metadata.ENT_TYPE) or "").upper() == PERSON_ENT_TYPE)
    }
    return [participants[start] for start in sorted(participants)]


def _participant_mention(index: int, token: TextAnnotation, sentence_index: int, language_code: str) -> SieveMention:
    """A single-token proper, animate, singular mention for a speech participant that heads no tree NP."""
    node = ConstituentNode(
        label="NP", start=token.start, end=token.end, sentence_index=sentence_index, head_token=token
    )
    genders = frozenset(extract_mention_features(node, language_code).gender)
    return SieveMention(
        index=index,
        start=token.start,
        end=token.end,
        sentence_index=sentence_index,
        text=token.content,
        head=token,
        is_proper=True,
        genders=frozenset() if genders >= ANY_GENDER else genders,
        numbers=frozenset({"Sing"}),
        animacies=frozenset({"animate"}),
    )


def _standalone_possessives(tokens: list[TextAnnotation], start: int, end: int) -> list[TextAnnotation]:
    """Standalone possessive pronoun tokens in ``[start, end)``, skipping look-alikes (the verb or noun "mine").

    The tagger may tag a predicative one ("The decision is mine") ADJ, so no tree NP holds it.
    """
    return [tokens[idx] for idx in range(start, end) if is_singular_pronoun(tokens, idx, STANDALONE_POSSESSIVES)]


def extract_sieve_mentions(document: Document) -> list[SieveMention]:
    """Return the document's mentions in sentence order, then left-to-right breadth-first tree order.

    A standalone possessive pronoun that heads no mention (a predicative "mine" the tree builds no NP for) follows its
    sentence's tree mentions as a single-token pronoun mention. A speech-context speaker or addressee that heads no
    mention (a transcript label the tree builds no NP for) follows them as a single-token proper mention.
    """
    if document.text is None:
        return []
    language_code = document.language
    tokens = document.text.tokens
    participants = _speech_participants(document, tokens)
    mentions: list[SieveMention] = []
    seen: set[tuple[int, int]] = set()
    for sentence in document.text.sentences:
        tree = build_constituent_tree(sentence)
        if tree is None:
            continue
        entities = [
            e
            for e in sentence.entities
            if sentence.start <= e.start < e.end <= sentence.end and e.type_ == AnnotationTypes.ENTITY
        ]
        coref_entities = [e for e in entities if not _is_non_coref_entity(e)]
        for node, entity in _ordered_candidates(tree, entities, tokens):
            span = (node.start, node.end)
            if span in seen:
                continue
            if (entity is not None and _is_non_coref_entity(entity)) or _is_existential(node, tokens):
                seen.add(span)
                continue
            if (
                node.label == "NP"
                and entity is None
                and (node.is_coordinated or _has_head_covering_entity(node, coref_entities))
            ):
                seen.add(span)
                continue
            feats = _features(node, entity, language_code)
            if feats.animacy == "non_coref" or feats.is_pleonastic:
                seen.add(span)
                continue
            seen.add(span)
            mentions.append(_mention(len(mentions), node, entity, feats, tokens))
        heads = {m.head.start for m in mentions if m.head is not None}
        for token in _standalone_possessives(tokens, sentence.start, sentence.end):
            span = (token.start, token.end)
            if token.start in heads or span in seen:
                continue
            node = ConstituentNode(
                label="NP", start=token.start, end=token.end, sentence_index=tree.sentence_index, head_token=token
            )
            seen.add(span)
            heads.add(token.start)
            mentions.append(_mention(len(mentions), node, None, extract_mention_features(node, language_code), tokens))
        for token in participants:
            span = (token.start, token.end)
            if not (sentence.start <= token.start < sentence.end) or token.start in heads or span in seen:
                continue
            seen.add(span)
            mentions.append(_participant_mention(len(mentions), token, tree.sentence_index, language_code))
    return mentions
