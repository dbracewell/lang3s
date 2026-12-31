"""The query syntax of sentence search: words, "phrases", brackets, and the operators AND, OR and NOT."""

import re
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Literal

type _TokenKind = Literal["term", "operator", "(", ")"]

MAX_NESTED_BRACKETS = 10

# A phrase with its closing quote (if any), a bracket, or a word, which a quote or bracket ends.
_TOKEN = re.compile(r'"(?P<phrase>[^"]*)(?P<closing_quote>"?)|(?P<bracket>[()])|(?P<word>[^\s"()]+)')


class SearchQueryError(ValueError):
    """The query has a syntax error. The message explains it and is safe to return to clients."""


@dataclass(frozen=True)
class SearchQuery:
    """A parsed search query."""

    pgroonga: str
    """The whole query in PGroonga's syntax, in which every term is a quoted string."""

    semantic_text: str
    """The words and phrases to search by meaning, without operators and excluded terms."""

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

    alternatives: list[_Operand] = field(default_factory=list)
    """The finished sides of OR."""

    wanted: list[_Operand] = field(default_factory=list)
    unwanted: list[_Operand] = field(default_factory=list)
    operator: str | None = None
    """The operator that still needs a term after it."""

    @property
    def is_empty(self) -> bool:
        return not (self.alternatives or self.wanted or self.unwanted or self.operator)

    def add_operator(self, operator: str) -> None:
        if operator == "NOT":
            if self.operator == "NOT":
                raise SearchQueryError("NOT needs a term after it")
        else:
            self._check_operator_has_term()
            if not self.wanted and not self.unwanted:
                raise SearchQueryError(f"{operator} needs a term before it")
            if operator == "OR":
                self._finish_alternative()
        self.operator = operator

    def take_not(self) -> bool:
        """Whether the operand that comes next is under a NOT of its own. It completes the pending operator."""
        is_negated = self.operator == "NOT"
        self.operator = None
        return is_negated

    def add_operand(self, operand: _Operand, is_negated: bool) -> None:
        (self.unwanted if is_negated else self.wanted).append(operand)

    def finish(self) -> _Operand:
        self._check_operator_has_term()
        self._finish_alternative()
        return _any_of(self.alternatives)

    def _check_operator_has_term(self) -> None:
        if self.operator:
            raise SearchQueryError(f"{self.operator} needs a term after it")

    def _finish_alternative(self) -> None:
        if not self.wanted:
            raise SearchQueryError("NOT only excludes, so it needs a term to search for next to it")
        wanted, unwanted = _without_repeats(self.wanted), _without_repeats(self.unwanted)
        if len(wanted) == 1 and not unwanted:
            alternative = wanted[0]
        else:
            parts = [*map(str, wanted), *(f"-{operand}" for operand in unwanted)]
            alternative = _Operand(" ".join(parts), is_compound=True)
        self.alternatives.append(alternative)
        self.wanted, self.unwanted = [], []


def parse_query(q: str) -> SearchQuery:
    """Parse a search query. NOT binds tightest, then AND (which may be left out), then OR.

    Repeats of a part in the same brackets are dropped, because each one would make the search slower.

    Raises:
        SearchQueryError: If the query has a syntax error, no term, too many nested brackets, or only excludes.
    """
    terms: list[str] = []
    excluded: list[_Operand] = []
    groups = [_Group()]
    for kind, value in _tokens(q):
        group = groups[-1]
        if kind == "operator":
            group.add_operator(value)
            continue
        if kind == "(":
            if len(groups) > MAX_NESTED_BRACKETS:
                raise SearchQueryError(f"Brackets can be nested at most {MAX_NESTED_BRACKETS} deep")
            is_negated = group.take_not()
            groups.append(_Group(is_negated=is_negated, is_excluded=is_negated or group.is_excluded))
            continue

        if kind == "term":
            is_negated = group.take_not()
            operand = _Operand(_quote(value))
            if not is_negated and not group.is_excluded:
                terms.append(value)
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
        semantic_text=" ".join(terms),
        highlight_terms=tuple(_without_repeats(terms)),
        excluded=_any_of(excluded).pgroonga if excluded else None,
    )


def _tokens(q: str) -> Iterator[tuple[_TokenKind, str]]:
    # Postgres cannot store NUL, so it separates words like whitespace.
    for match in _TOKEN.finditer(q.replace("\x00", " ")):
        phrase, word = match["phrase"], match["word"]
        if phrase is not None:
            if not match["closing_quote"]:
                raise SearchQueryError("A quote is not closed")
            if not phrase.strip():
                raise SearchQueryError("There is nothing between the quotes")
            yield "term", phrase.strip()
        elif word is not None:
            yield "operator" if word in ("AND", "OR", "NOT") else "term", word
        else:
            yield "(" if match["bracket"] == "(" else ")", match["bracket"]


def _quote(term: str) -> str:
    escaped = term.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


def _without_repeats[T](parts: list[T]) -> list[T]:
    return list(dict.fromkeys(parts))


def _any_of(operands: list[_Operand]) -> _Operand:
    operands = _without_repeats(operands)
    if len(operands) == 1:
        return operands[0]
    return _Operand(" OR ".join(map(str, operands)), is_compound=True)
