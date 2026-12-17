"""Base language abstractions, token protocol, and default fallback implementations.

Defines the abstract `Language` interface defining linguistic behaviors (whitespace rules,
honorific titles, acronym expansions, demonyms, personal pronouns, speech verbs, quote attribution phrases)
and the fallback `DefaultLanugage`.
"""

import abc
from collections.abc import Mapping, Sequence, Set
from typing import Any, Protocol

from spacy.tokens import Span, Token


class HasTokens(Protocol):
    """Structural typing protocol for objects providing access to tokens and parent document."""

    @property
    def document(self) -> Any:
        """Return parent document reference."""
        ...

    @property
    def tokens(self) -> Sequence[Any]:
        """Return sequence of contained tokens."""
        ...


class Language(abc.ABC):
    """Abstract base class specifying language-specific lexical resources and syntactic conventions."""

    @property
    @abc.abstractmethod
    def name(self) -> str:
        """Full human-readable language name (e.g. 'English', 'Spanish')."""
        ...

    @property
    @abc.abstractmethod
    def code(self) -> str:
        """Standard ISO language code (e.g. 'en', 'es', 'zh')."""
        ...

    @property
    @abc.abstractmethod
    def uses_whitespace(self) -> bool:
        """Return True if words are delimited by whitespace; False for languages like Chinese/Japanese."""
        ...

    @property
    @abc.abstractmethod
    def common_person_titles(self) -> Set[str]:
        """Set of common person titles and honorifics (e.g. 'Mr.', 'Dr.', 'Senator')."""
        ...

    @property
    @abc.abstractmethod
    def acronym_expansions(self) -> dict[str, str]:
        """Dictionary mapping common abbreviations and acronyms to their expanded forms."""
        ...

    @property
    @abc.abstractmethod
    def demonyms(self) -> Mapping[str, frozenset[str]]:
        """Mapping from a lowercase demonym (e.g. 'french') to the lowercase places it names (e.g. 'france')."""
        ...

    @property
    @abc.abstractmethod
    def personal_pronouns(self) -> Set[str]:
        """Set of personal and possessive pronouns (e.g. 'he', 'she', 'they', 'hers')."""
        ...

    @property
    @abc.abstractmethod
    def speech_verbs(self) -> Set[str]:
        """Set of verb lemmas that attribute quoted speech to their subject (e.g. 'say', 'tell')."""
        ...

    @property
    @abc.abstractmethod
    def attribution_phrases(self) -> Set[str]:
        """Set of lowercase phrases whose prepositional object names a quote's speaker (e.g. 'according to')."""
        ...

    def is_person_pronoun(
        self,
        word: Token | Span | str | HasTokens,
    ) -> bool:
        """Check whether an input token, span, or string represents a personal pronoun.

        Supports spaCy `Token`/`Span` objects, raw strings, and `HasTokens` instances.

        Args:
            word: Target text object or string to evaluate.

        Returns:
            True if the input is identified as a personal pronoun, False otherwise.
        """
        if isinstance(word, Token):
            return word.tag_ == "PRP" or word.text.lower() in self.personal_pronouns
        if isinstance(word, Span):
            return len(word) == 1 and (word[0].tag_ == "PRP" or word.text.lower() in self.personal_pronouns)  # type: ignore
        elif isinstance(word, str):
            return word.lower() in self.personal_pronouns

        return len(word.tokens) == 1 and (word.tokens[0].content.lower() in self.personal_pronouns)


class DefaultLanugage(Language):
    """Fallback language implementation providing generic defaults for unspecialized languages.

    Assumes whitespace tokenization for non-CJK languages and provides empty lexical tables.
    """

    def __init__(self, code: str) -> None:
        """Initialize the fallback language handler with an ISO code.

        Args:
            code: ISO language code (e.g. 'fr', 'de').
        """
        self._code = code

    @property
    def name(self) -> str:
        """Return the language code as name."""
        return self._code

    @property
    def code(self) -> str:
        """Return the language ISO code."""
        return self._code

    @property
    def uses_whitespace(self) -> bool:
        """Return True for all languages except Chinese ('zh') and Japanese ('ja')."""
        return self._code not in ("zh", "ja")

    @property
    def common_person_titles(self) -> Set[str]:
        """Return empty set for unspecialized fallback language."""
        return set()

    @property
    def acronym_expansions(self) -> dict[str, str]:
        """Return empty dictionary for unspecialized fallback language."""
        return {}

    @property
    def demonyms(self) -> Mapping[str, frozenset[str]]:
        """Return empty mapping for unspecialized fallback language."""
        return {}

    @property
    def personal_pronouns(self) -> Set[str]:
        """Return empty set for unspecialized fallback language."""
        return set()

    @property
    def speech_verbs(self) -> Set[str]:
        """Return empty set for unspecialized fallback language."""
        return set()

    @property
    def attribution_phrases(self) -> Set[str]:
        """Return empty set for unspecialized fallback language."""
        return set()
