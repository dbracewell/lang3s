"""The query syntax of sentence search: words, "phrases", brackets, and the operators AND, OR and NOT."""

import re
import unicodedata
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Literal, NamedTuple

type _TokenKind = Literal["term", "operator", "(", ")"]

MAX_NESTED_BRACKETS = 10

# Punctuation that can be the start or end of a name, as in "C#", "@minister" and "50%".
_NAME_MARKS = "#@%&＃＠％＆"

# A phrase with its closing quote (if any), a bracket, or a word, which a quote or bracket ends.
_TOKEN = re.compile(r'"(?P<phrase>[^"]*)(?P<closing_quote>"?)|(?P<bracket>[()])|(?P<word>[^\s"()]+)')


class _Token(NamedTuple):
    kind: _TokenKind
    text: str
    """What to search for by keyword, if this is a term."""

    typed: str


class SearchQueryError(ValueError):
    """The query has a syntax error. The message explains it and is safe to return to clients."""


@dataclass(frozen=True)
class SearchQuery:
    """A parsed search query."""

    pgroonga: str
    """The whole query in PGroonga's syntax, in which every term is a quoted string."""

    semantic_text: str
    """The words and phrases to search by meaning, as typed, without operators and excluded terms."""

    highlight_terms: tuple[str, ...]
    """The words and phrases that a match may contain."""

    excluded: str | None
    """A PGroonga query that matches everything under a NOT, or None if the query has no NOT."""


@dataclass(frozen=True)
class _Operand:
    """A part of the query in PGroonga's syntax."""

    pgroonga: str
    is_compound: bool = False

    def __str__(self) -> str:
        return f"({self.pgroonga})" if self.is_compound else self.pgroonga


@dataclass
class _Group:
    """The query, or a part of it in brackets, while it is being read."""

    is_negated: bool = False
    is_excluded: bool = False
    """Whether this group is under a NOT, its own or that of a group around it."""

    alternatives: list[list[_Operand]] = field(default_factory=list)
    """The terms to search for. Those joined by AND are in one list, which is empty if all of them are under a NOT."""

    unwanted: list[_Operand] = field(default_factory=list)
    """The terms under a NOT, which exclude from the whole group."""

    operator: str | None = None
    """The operator that still needs a term after it."""

    joins_next: bool = False
    """Whether an AND joins the next term to the last one."""

    needs_wanted: bool = True
    """Whether there is no term to search for yet, or none since the last OR."""

    @property
    def is_empty(self) -> bool:
        return not (self.alternatives or self.operator)

    def add_operator(self, operator: str) -> None:
        if operator == "NOT":
            if self.operator == "NOT":
                raise SearchQueryError("NOT needs a term after it")
        else:
            self._check_operator_has_term()
            if not self.alternatives:
                raise SearchQueryError(f"{operator} needs a term before it")
            if operator == "AND":
                self.joins_next = True
            else:
                self._check_has_wanted()
                self.needs_wanted = True
        self.operator = operator

    def take_not(self) -> bool:
        """Whether the operand that comes next is under a NOT of its own. It completes the pending operator."""
        is_negated = self.operator == "NOT"
        self.operator = None
        return is_negated

    def add_operand(self, operand: _Operand, is_negated: bool) -> None:
        if not self.joins_next:
            self.alternatives.append([])
        self.joins_next = False
        if is_negated:
            self.unwanted.append(operand)
        else:
            self.alternatives[-1].append(operand)
            self.needs_wanted = False

    def finish(self) -> _Operand:
        self._check_operator_has_term()
        self._check_has_wanted()
        alternatives = [operands for operands in self.alternatives if operands]
        wanted = alternatives[0] if len(alternatives) == 1 else [_any_of([_all_of(each) for each in alternatives])]
        return _all_of([*wanted, *(_Operand(f"-{operand}") for operand in self.unwanted)])

    def _check_operator_has_term(self) -> None:
        if self.operator:
            raise SearchQueryError(f"{self.operator} needs a term after it")

    def _check_has_wanted(self) -> None:
        if self.needs_wanted:
            raise SearchQueryError("NOT only excludes, so it needs a term to search for next to it")


def parse_query(q: str) -> SearchQuery:
    """Parse a search query. NOT binds tightest, then AND, then OR. A space means OR.

    A NOT excludes from everything in the same brackets, wherever it stands in them. Each side of an OR that is written
    out needs a term to search for, so "tax OR NOT budget" is an error, but "tax OR NOT budget cut" is not.

    Words lose the punctuation at both ends, and a word of only punctuation is ignored. Text in quotes is searched as
    typed.

    Repeats of a part in the same brackets are dropped, because each one would make the search slower.

    Raises:
        SearchQueryError: If the query has a syntax error, no term, too many nested brackets, or only excludes.
    """
    terms: list[_Token] = []
    excluded: list[_Operand] = []
    groups = [_Group()]
    for token in _tokens(q):
        group = groups[-1]
        if token.kind == "operator":
            group.add_operator(token.text)
            continue
        if token.kind == "(":
            if len(groups) > MAX_NESTED_BRACKETS:
                raise SearchQueryError(f"Brackets can be nested at most {MAX_NESTED_BRACKETS} deep")
            is_negated = group.take_not()
            groups.append(_Group(is_negated=is_negated, is_excluded=is_negated or group.is_excluded))
            continue

        if token.kind == "term":
            is_negated = group.take_not()
            operand = _Operand(_quote(token.text))
            if not is_negated and not group.is_excluded:
                terms.append(token)
        else:
            if len(groups) == 1:
                raise SearchQueryError("A closing bracket has no opening bracket")
            if group.is_empty:
                raise SearchQueryError("There is nothing between the brackets")
            is_negated = group.is_negated
            operand = group.finish()
            groups.pop()
            group = groups[-1]
        group.add_operand(operand, is_negated)
        # A NOT inside another NOT does not exclude anything by itself.
        if is_negated and not group.is_excluded:
            excluded.append(operand)

    if len(groups) > 1:
        raise SearchQueryError("An opening bracket is not closed")
    if groups[0].is_empty:
        raise SearchQueryError("The query has no words to search for")
    return SearchQuery(
        pgroonga=groups[0].finish().pgroonga,
        semantic_text=" ".join(term.typed for term in terms),
        highlight_terms=tuple(_without_repeats([term.text for term in terms])),
        excluded=_any_of(excluded).pgroonga if excluded else None,
    )


def _tokens(q: str) -> Iterator[_Token]:
    # Postgres cannot store NUL, so it separates words like whitespace.
    for match in _TOKEN.finditer(q.replace("\x00", " ")):
        phrase, word = match["phrase"], match["word"]
        if phrase is not None:
            if not match["closing_quote"]:
                raise SearchQueryError("A quote is not closed")
            if not phrase.strip():
                raise SearchQueryError("There is nothing between the quotes")
            yield _Token("term", phrase.strip(), phrase.strip())
        elif word is not None:
            if word in ("AND", "OR", "NOT"):
                yield _Token("operator", word, word)
            elif text := _strip_punctuation(word):
                yield _Token("term", text, word)
        else:
            bracket = match["bracket"]
            yield _Token("(" if bracket == "(" else ")", bracket, bracket)


def _strip_punctuation(word: str) -> str:
    """Remove the punctuation at both ends, except for name marks. Nothing is left of a word of only punctuation."""
    punctuation = {char for char in word if unicodedata.category(char).startswith("P")}
    if punctuation.issuperset(word):
        return ""
    return word.strip("".join(punctuation.difference(_NAME_MARKS)))


def _quote(term: str) -> str:
    escaped = term.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


def _without_repeats[T](parts: list[T]) -> list[T]:
    return list(dict.fromkeys(parts))


def _any_of(operands: list[_Operand]) -> _Operand:
    return _join(" OR ", operands)


def _all_of(operands: list[_Operand]) -> _Operand:
    return _join(" ", operands)


def _join(separator: str, operands: list[_Operand]) -> _Operand:
    operands = _without_repeats(operands)
    if len(operands) == 1:
        return operands[0]
    return _Operand(separator.join(map(str, operands)), is_compound=True)
