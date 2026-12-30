"""Phrase labels in the style of CoNLL-2000 from a spaCy dependency parse.

The parse becomes a phrase structure tree like those of GUM, and the rules of ``build_data`` label that tree.
``phrase-chunk-label-data`` keeps a sentence only if the labels of the LLM are the same as these.
"""

from collections.abc import Iterable, Sequence

from spacy.tokens import Span, Token

from lang3s.training.phrase_chunk.build_data import ADVERB_TAGS, Node, label_tree

SUBJECTS = frozenset({"nsubj", "nsubjpass", "csubj", "csubjpass", "expl"})
AUXILIARIES = frozenset({"aux", "auxpass"})
# A word with one of these relations is a modifier inside a noun phrase.
NOUN_MODIFIERS = frozenset({"amod", "compound", "nmod", "nummod", "quantmod"})
NOUN_CLASSES = frozenset({"NOUN", "PROPN", "PRON", "NUM", "SYM"})
NOUN_RELATIONS = frozenset({"nsubj", "nsubjpass", "dobj", "pobj", "dative", "attr"})
BRACKETS = {"(": "-LRB-", ")": "-RRB-"}


def label_sentence(sentence: Span) -> list[str]:
    """Return the phrase label of every word of a parsed English sentence."""
    # Usually the only root is the main verb. A span can also cut words off from their heads.
    roots = [token for token in sentence if token.head == token or token.head not in sentence]
    tree = Node("TOP", children=tuple(_phrases(roots)))
    if [word.word for word in tree.words()] != [token.text for token in sentence]:
        # Crossing relations: the tree has the words in another order. Label them without a tree.
        tree = Node("TOP", children=tuple(_word(token) for token in sentence))
    return label_tree(tree)


# --- trees -------------------------------------------------------------------------------------------------------


def _word(token: Token) -> Node:
    return Node(BRACKETS.get(token.text, token.tag_ or "XX"), word=token.text)


def _phrases(tokens: Iterable[Token]) -> list[Node]:
    return [_phrase(token) for token in tokens]


def _phrase(token: Token) -> Node:
    """Return the tree of a word and everything that depends on it."""
    is_modifier = token.dep_ in NOUN_MODIFIERS
    if token.dep_ in ("prep", "agent") or (token.tag_ in ("IN", "TO") and token.n_rights):
        return _preposition(token)
    if token.dep_ == "cc" and token.n_lefts:
        # "as well as"
        return _build("CONJP", token)
    if token.pos_ in ("VERB", "AUX") or token.tag_.startswith("VB"):
        return _modifier("ADJP", token) if is_modifier else _clause(token, list(token.lefts))
    if token.pos_ in NOUN_CLASSES or token.dep_ in NOUN_RELATIONS:
        return _modifier("QP", token) if is_modifier or token.dep_ == "poss" else _build("NP", token)
    if token.dep_ == "prt":
        return _build("PRT", token)
    if token.pos_ == "ADJ":
        return _modifier("ADJP", token) if is_modifier else _build("ADJP", token)
    if token.pos_ == "ADV":
        return _build("ADVP", token)
    if token.pos_ == "INTJ":
        return _build("INTJ", token)
    return _modifier("X", token)


def _build(tag: str, token: Token) -> Node:
    return Node(tag, children=(*_phrases(token.lefts), *_tail(token)))


def _modifier(tag: str, token: Token) -> Node:
    return _build(tag, token) if token.n_lefts or token.n_rights else _word(token)


def _tail(token: Token) -> list[Node]:
    """Return a word and what follows it, with the parts of the words that share its phrase: "rose and fell"."""
    parts = [_word(token)]
    for child in token.rights:
        parts += _tail(child) if _is_joined(child) else [_phrase(child)]
    return parts


def _is_joined(token: Token) -> bool:
    """Whether only a comma or a conjunction separates a word from the word of the same kind before it."""
    between = [other for other in token.head.rights if other.i < token.i]
    return (
        token.dep_ == "conj"
        and token.pos_ == token.head.pos_
        and token.n_lefts == 0
        and all(other.dep_ in ("cc", "punct") and other.n_lefts == 0 for other in between)
    )


def _preposition(token: Token) -> Node:
    following = list(token.rights)
    if token.lower_ == "in" and following and following[0].lower_ == "order" and following[0].n_lefts == 0:
        # The noun of "in order to" is outside. The clause after it depends on that noun.
        order = following[0]
        clause = _phrases([*order.rights, *following[1:]])
        return Node("SBAR", children=(*_phrases(token.lefts), _word(token), _word(order), *clause))
    return _build("PP", token)


def _clause(verb: Token, before: Sequence[Token]) -> Node:
    """Return the clause of a verb from the words in ``before``, which depend on the verb, to its end."""
    mark = next((index for index, token in enumerate(before) if token.dep_ == "mark"), None)
    if mark is not None:
        # The adverb of "even if" belongs to the opening words.
        start = mark - 1 if mark and _is_adverb_before(before[mark - 1], before[mark]) else mark
        opening = [_word(token) for token in before[start : mark + 1]]
        clause = Node("SBAR", children=(*opening, _clause(verb, before[mark + 1 :])))
        return Node("S", "ADV", (*_phrases(before[:start]), clause))

    subject_end = max((index + 1 for index, token in enumerate(before) if token.dep_ in SUBJECTS), default=0)
    auxiliaries = [index for index, token in enumerate(before) if token.dep_ in AUXILIARIES]
    start = next((index for index in auxiliaries if index >= subject_end), len(before))
    if start > subject_end and before[start - 1].dep_ == "neg":
        # "not to go"
        start -= 1
    # An auxiliary before the subject is outside: "did [he] [buy] [it]". Without a verb tag it gets no phrase.
    opening = [
        Node("AUX", word=token.text) if index in auxiliaries else _phrase(token)
        for index, token in enumerate(before[:start])
    ]
    verbs = Node("VP", children=tuple(_tail(verb)))
    # Every auxiliary has the next verb below it: "has (been (seen))".
    for token in reversed(before[start:]):
        below = (verbs,) if token.dep_ in AUXILIARIES else verbs.children
        verbs = Node("VP", children=(_word(token) if token.dep_ in AUXILIARIES else _phrase(token), *below))
    return Node("S", "ADV" if verb.dep_ == "advcl" else "", (*opening, verbs))


def _is_adverb_before(token: Token, other: Token) -> bool:
    return token.tag_ in ADVERB_TAGS and token.i == other.i - 1
