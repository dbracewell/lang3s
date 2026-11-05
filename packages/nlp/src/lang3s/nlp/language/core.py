import abc
from collections.abc import Sequence, Set
from typing import Any, Protocol

from spacy.tokens import Span, Token


class HasTokens(Protocol):
    @property
    def document(self) -> Any: ...
    @property
    def tokens(self) -> Sequence[Any]: ...


class Language(abc.ABC):
    @property
    @abc.abstractmethod
    def name(self) -> str: ...

    @property
    @abc.abstractmethod
    def code(self) -> str: ...

    @property
    @abc.abstractmethod
    def uses_whitespace(self) -> bool: ...

    @property
    @abc.abstractmethod
    def common_person_titles(self) -> Set[str]: ...

    @property
    @abc.abstractmethod
    def acronym_expansions(self) -> dict[str, str]: ...

    @property
    @abc.abstractmethod
    def personal_pronouns(self) -> Set[str]: ...

    def is_person_pronoun(
        self,
        word: Token | Span | str | HasTokens,
    ) -> bool:
        if isinstance(word, Span) or isinstance(word, Token):
            return len(word) == 1 and (word[0].tag_ == "PRP" or word.text.lower() in self.personal_pronouns)  # type: ignore
        elif isinstance(word, str):
            return word.lower() in self.personal_pronouns

        return len(word.tokens) == 1 and (word.tokens[0].content.lower() in self.personal_pronouns)


class DefaultLanugage(Language):
    def __init__(self, code: str) -> None:
        self._code = code

    @property
    def name(self) -> str:
        return self._code

    @property
    def code(self) -> str:
        return self._code

    @property
    def uses_whitespace(self) -> bool:
        return self._code not in ("zh", "ja")

    @property
    def common_person_titles(self) -> Set[str]:
        return set()

    @property
    def acronym_expansions(self) -> dict[str, str]:
        return {}

    @property
    def personal_pronouns(self) -> Set[str]:
        return set()
