"""Bergsma and Lin (2006) dependency-path bootstrapping of gender, number, and animacy counts.

A noun is credited with a pronoun's slot when the parse links them through a path where they almost always corefer:

- possessive co-argument: the noun is the subject of a verb whose direct object has a possessive pronoun
  (``John lost his keys``);
- reflexive: the noun is the subject of a verb whose direct object is a reflexive pronoun (``Mary saw herself``);
- subject clause: the noun is the subject of a verb whose clausal complement has a pronoun subject
  (``the doctor said she left``); a neutral ``it`` there is usually pleonastic (``Walter said it was late``), so only
  gendered and plural pronouns count on this path.

Coordinated subjects (``Agassi and Graf lost their match``) are never credited, since the pronoun refers to the group.

Honorific prefixes (``Mr. Patel``) credit the name they precede with the honorific's gender, but only when that name
lies inside a ``PERSON`` entity, so titles in ``Lord Mayor`` or ``Lady Chapel`` are not credited.
"""

import re
from collections.abc import Collection, Iterable, Iterator
from typing import TYPE_CHECKING

from lang3s.training.coref.gender_counts import (
    FEMALE,
    GIVEN_NAMES,
    HEADS,
    MALE,
    NEUTRAL,
    PHRASES,
    PRONOUN_SLOTS,
    GenderData,
)

if TYPE_CHECKING:
    from spacy.tokens import Doc, Span, Token

HONORIFICS: dict[str, int] = {
    **dict.fromkeys(["mr", "mr.", "sir", "lord"], MALE),
    **dict.fromkeys(["mrs", "mrs.", "ms", "ms.", "miss", "madam", "lady", "dame"], FEMALE),
}
REFLEXIVES = frozenset({"himself", "herself", "itself", "themselves"})

_SUBJECT_DEPS = frozenset({"nsubj", "nsubjpass"})
_OBJECT_DEPS = frozenset({"dobj", "obj"})
_MODIFIER_DEPS = frozenset({"compound", "flat"})
_HONORIFIC_DEPS = frozenset({"compound", "flat", "appos"})
_NOUN_POS = frozenset({"NOUN", "PROPN"})
_NAME_PARTICLES = frozenset({"van", "de", "von", "al", "da", "del", "di", "du", "la", "le"})
_INITIALS = re.compile(r"[A-Za-z]\.?|(?:[A-Za-z]\.)+")


def extract_counts(docs: Iterable["Doc"]) -> GenderData:
    """Count pronoun slots for every noun linked to a pronoun by a Bergsma and Lin path in ``docs``."""
    data = GenderData()
    for doc in docs:
        persons = {token.i: span for span in doc.ents if span.label_ == "PERSON" for token in span}
        for noun, slot in _credits(doc, persons.keys()):
            _record(data, noun, slot, persons.get(noun.i))
    return data


def _credits(doc: "Doc", person_tokens: Collection[int]) -> Iterable[tuple["Token", int]]:
    """Every (noun, slot) credit in ``doc``; honorific credits need the name's head in ``person_tokens``."""
    for token in doc:
        for slot in _path_slots(token):
            for subject in token.children:
                if subject.dep_ in _SUBJECT_DEPS and _is_noun(subject) and not _is_coordinated(subject):
                    yield subject, slot
        name = _honorific_target(doc, token)
        if name is not None and name.i in person_tokens:
            yield name, HONORIFICS[token.text.lower()]


def _path_slots(verb: "Token") -> Iterator[int]:
    """Every pronoun slot that a verb's objects and clausal complements assign to its subject."""
    for child in verb.children:
        if child.dep_ in _OBJECT_DEPS:
            if child.text.lower() in REFLEXIVES:
                yield PRONOUN_SLOTS[child.text.lower()]
            for possessor in child.children:
                if possessor.dep_ == "poss" and possessor.text.lower() in PRONOUN_SLOTS:
                    yield PRONOUN_SLOTS[possessor.text.lower()]
        elif child.dep_ == "ccomp":
            for subject in child.children:
                slot = PRONOUN_SLOTS.get(subject.text.lower()) if subject.dep_ in _SUBJECT_DEPS else None
                if slot is not None and slot != NEUTRAL:
                    yield slot


def _honorific_target(doc: "Doc", token: "Token") -> "Token | None":
    """The head noun of the name an honorific modifies, or ``None`` when ``token`` is not an honorific.

    The token must be a modifier of the following proper noun or of that name's head, so the verb in
    ``I miss John`` and the noun in ``a near miss Monday`` are not honorifics. Callers credit the returned head only
    when it lies inside a ``PERSON`` entity span.
    """
    if token.text.lower() not in HONORIFICS or token.pos_ == "VERB" or token.i + 1 >= len(doc):
        return None
    name = doc[token.i + 1]
    if name.pos_ != "PROPN" or token.dep_ not in _HONORIFIC_DEPS or token.head.i not in (name.i, name.head.i):
        return None
    while name.dep_ in _MODIFIER_DEPS and name.head.i != name.i and name.head.pos_ == "PROPN":
        name = name.head
    return name


def _is_coordinated(token: "Token") -> bool:
    return token.dep_ == "conj" or any(child.dep_ == "conj" for child in token.children)


def _is_noun(token: "Token") -> bool:
    return token.pos_ in _NOUN_POS and token.text.lower() not in PRONOUN_SLOTS


def _record(data: GenderData, noun: "Token", slot: int, person: "Span | None") -> None:
    if person is not None:
        tokens = _strip_honorific(list(person))
        if len(tokens) >= 2 and tokens[0].pos_ == "PROPN" and _is_given_name(tokens[0].text):
            data.add(GIVEN_NAMES, tokens[0].text.lower(), slot)
    else:
        modifiers = (child for child in noun.children if child.dep_ in _MODIFIER_DEPS)
        tokens = _strip_honorific(sorted([noun, *modifiers], key=lambda t: t.i))
    words = [token.text.lower() for token in tokens]
    if words:
        data.add(PHRASES, " ".join(words), slot)
    data.add(HEADS, (noun.lemma_ or noun.text).lower(), slot)


def _is_given_name(text: str) -> bool:
    """Reject initials (``J.``, ``A.J.``), lowercase particles (``van``), and tokens that do not look like names."""
    if _INITIALS.fullmatch(text) or text in _NAME_PARTICLES:
        return False
    letters = text.replace("-", "").replace("'", "")
    return text[:1].isupper() and letters.isalpha()


def _strip_honorific(tokens: list["Token"]) -> list["Token"]:
    """Drop a leading honorific only when a name follows it, so a standalone ``lady`` keeps its phrase entry."""
    return tokens[1:] if len(tokens) >= 2 and tokens[0].text.lower() in HONORIFICS else tokens
