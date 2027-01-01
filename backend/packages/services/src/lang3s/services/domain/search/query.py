"""The query syntax of sentence search: words, "phrases", brackets, and the operators AND, OR and NOT."""

import re
import unicodedata
from collections.abc import Collection, Iterator
from dataclasses import dataclass, field
from typing import Literal, NamedTuple

type _TokenKind = Literal["word", "phrase", "operator", "(", ")"]

MAX_NESTED_BRACKETS = 10

# Punctuation that can be the start or end of a name, as in "C#", "@minister" and "50%".
_NAME_MARKS = "#@%&＃＠％＆"

# A phrase with its closing quote (if any), a bracket, or a word, which a quote or bracket ends.
_TOKEN = re.compile(r'"(?P<phrase>[^"]*)(?P<closing_quote>"?)|(?P<bracket>[()])|(?P<word>[^\s"()]+)')


class _Token(NamedTuple):
    kind: _TokenKind
    """An unquoted word is a "word", and a phrase or any text in quotes a "phrase"."""

    text: str
    """What to search for by keyword, if this is a word or phrase."""

    typed: str


class SearchQueryError(ValueError):
    """The query has a syntax error. The message explains it and is safe to return to clients."""


@dataclass(frozen=True)
class SearchQuery:
    """A parsed search query."""

    q: str
    """The text that the query was parsed from."""

    pgroonga: str
    """The whole query in PGroonga's syntax, in which every term is a quoted string.

    Common words that are ignored for matching are in it, because they add to the score of a match.
    """

    semantic_text: str
    """The words and phrases to search by meaning, as typed, without operators and excluded terms."""

    highlight_terms: tuple[str, ...]
    """The words and phrases used for matching, without common words that are ignored and without excluded terms."""

    excluded: str | None
    """A PGroonga query that matches everything under a NOT, or None if the query has no NOT."""

    loose_words: tuple[str, ...]
    """The words that may be ignored for matching if they are common: wanted, without quotes, and not joined by AND."""


@dataclass(frozen=True)
class _Operand:
    """A part of the query in PGroonga's syntax."""

    pgroonga: str
    terms: tuple[str, ...] = ()
    """The words and phrases to search for in this part, which are none if it is under a NOT."""

    is_compound: bool = False

    def __str__(self) -> str:
        return f"({self.pgroonga})" if self.is_compound else self.pgroonga


@dataclass(frozen=True)
class _Wanted:
    """A term or group to search for."""

    whole: _Operand
    matching: _Operand | None
    """``whole`` without the common words, or None if it has nothing else to search for."""

    loose_words: tuple[str, ...] = ()
    is_word: bool = False


@dataclass
class _Alternative:
    """The terms to search for that AND joins. There are none if all of them are under a NOT."""

    operands: list[_Wanted] = field(default_factory=list)
    is_joined: bool = False
    """Whether there is an AND, also if it only joins a term under a NOT."""


@dataclass
class _Group:
    """The query, or a part of it in brackets, while it is being read."""

    is_negated: bool = False
    is_excluded: bool = False
    """Whether this group is under a NOT, its own or that of a group around it."""

    alternatives: list[_Alternative] = field(default_factory=list)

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
                self.alternatives[-1].is_joined = True
            else:
                self._check_has_wanted()
                self.needs_wanted = True
        self.operator = operator

    def take_not(self) -> bool:
        """Whether the operand that comes next is under a NOT of its own. It completes the pending operator."""
        is_negated = self.operator == "NOT"
        self.operator = None
        return is_negated

    def add_operand(self, operand: _Wanted, is_negated: bool) -> None:
        if not self.joins_next:
            self.alternatives.append(_Alternative())
        self.joins_next = False
        if is_negated:
            self.unwanted.append(operand.whole)
        else:
            self.alternatives[-1].operands.append(operand)
            self.needs_wanted = False

    def finish(self) -> _Wanted:
        self._check_operator_has_term()
        self._check_has_wanted()
        whole: list[list[_Operand]] = []
        matching: list[list[_Operand]] = []
        loose_words: list[str] = []
        for alternative in self.alternatives:
            operands = alternative.operands
            if not operands:
                continue
            whole.append([operand.whole for operand in operands])
            if alternative.is_joined:
                # What AND joins is deliberate, so it stays, even if it has only common words.
                matching.append([operand.matching or operand.whole for operand in operands])
            elif operands[0].matching:
                matching.append([operands[0].matching])
            for operand in operands:
                if not (alternative.is_joined and operand.is_word):
                    loose_words += operand.loose_words
        return _Wanted(
            whole=self._combine(whole),
            matching=self._combine(matching) if matching else None,
            loose_words=tuple(loose_words),
        )

    def _combine(self, alternatives: list[list[_Operand]]) -> _Operand:
        """Join ``alternatives`` by OR, and exclude what is under a NOT."""
        wanted = alternatives[0] if len(alternatives) == 1 else [_any_of([_all_of(each) for each in alternatives])]
        return _all_of([*wanted, *(_Operand(f"-{operand}") for operand in self.unwanted)])

    def _check_operator_has_term(self) -> None:
        if self.operator:
            raise SearchQueryError(f"{self.operator} needs a term after it")

    def _check_has_wanted(self) -> None:
        if self.needs_wanted:
            raise SearchQueryError("NOT only excludes, so it needs a term to search for next to it")


def parse_query(q: str, common: Collection[str] = ()) -> SearchQuery:
    """Parse a search query. NOT binds tightest, then AND, then OR. A space means OR.

    A NOT excludes from everything in the same brackets, wherever it stands in them. Each side of an OR that is written
    out needs a term to search for, so "tax OR NOT budget" is an error, but "tax OR NOT budget cut" is not.

    Words lose the punctuation at both ends, and a word of only punctuation is ignored. Text in quotes is searched as
    typed.

    Repeats of a part in the same brackets are dropped, because each one would make the search slower.

    ``common`` are words to ignore for matching, spelled as in ``loose_words``. They only add to the score of a match.
    They are ignored only where they are loose, and not if the query would have nothing else to search for.

    Raises:
        SearchQueryError: If the query has a syntax error, no term, too many nested brackets, or only excludes.
    """
    semantic_terms: list[str] = []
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

        if token.kind in ("word", "phrase"):
            is_negated = group.take_not()
            whole = _Operand(quote_term(token.text), terms=(token.text,))
            operand = _Wanted(whole, matching=whole)
            if token.kind == "word":
                is_common = token.text in common
                operand = _Wanted(whole, None if is_common else whole, loose_words=(token.text,), is_word=True)
            if not is_negated and not group.is_excluded:
                semantic_terms.append(token.typed)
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
            excluded.append(operand.whole)

    if len(groups) > 1:
        raise SearchQueryError("An opening bracket is not closed")
    if groups[0].is_empty:
        raise SearchQueryError("The query has no words to search for")
    query = groups[0].finish()
    matching = query.matching or query.whole
    return SearchQuery(
        q=q,
        # Only sentences that match the first part match both. If nothing is ignored, the parts are equal.
        pgroonga=_all_of([matching, query.whole]).pgroonga,
        semantic_text=" ".join(semantic_terms),
        highlight_terms=tuple(_without_repeats(list(matching.terms))),
        excluded=_any_of(excluded).pgroonga if excluded else None,
        loose_words=tuple(_without_repeats(list(query.loose_words))),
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
            yield _Token("phrase", phrase.strip(), phrase.strip())
        elif word is not None:
            if word in ("AND", "OR", "NOT"):
                yield _Token("operator", word, word)
            elif text := _strip_punctuation(word):
                yield _Token("word", text, word)
        else:
            bracket = match["bracket"]
            yield _Token("(" if bracket == "(" else ")", bracket, bracket)


def _strip_punctuation(word: str) -> str:
    """Remove the punctuation at both ends, except for name marks. Nothing is left of a word of only punctuation."""
    punctuation = {char for char in word if unicodedata.category(char).startswith("P")}
    if punctuation.issuperset(word):
        return ""
    return word.strip("".join(punctuation.difference(_NAME_MARKS)))


def quote_term(term: str) -> str:
    """Return the PGroonga query for a word or phrase."""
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
    terms = tuple(term for operand in operands for term in operand.terms)
    return _Operand(separator.join(map(str, operands)), terms, is_compound=True)
