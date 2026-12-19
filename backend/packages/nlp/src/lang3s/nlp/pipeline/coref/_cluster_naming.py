"""Pick the token span that names a coreference cluster when the hybrid pipeline writes it to the document.

``MentionCluster.canonical`` (the longest proper mention) drives clustering, but it often carries padding that makes a
poor entity name: a leading adverb (``even Mr Blair``), a quoted word (``'lies' Tony Blair``), a common-noun role
(``Charity boss Gordon Lishman``) or a role title (``Prime Minister Tony Blair``). ``cluster_name`` picks the name:

1. A proper mention's name span is the contiguous run of proper-noun tokens (and honorifics) around its head, inside
   the mention, with leading role titles from the language's ``common_person_titles`` stripped. Honorifics (``Mr``)
   stay, and a ``the`` directly before the run stays (``the Tories``).
2. Among the proper mentions' names a full name (two or more name words besides honorifics) wins over an honorific
   with a surname or a single word. Ties go to the most frequent name text, then to a mention whose name span can be
   used as is (see below), then to the earliest.
3. Without a proper mention, the earliest nominal (non-pronoun) mention names the cluster, entity nominals first.
4. A cluster of pronouns only is named by its earliest mention.

Non-referring mentions (``SieveMention.is_non_referring``: one-word relative or demonstrative pronouns and ``what``)
never name a cluster; only a cluster made of nothing else falls back to its earliest mention.

The chosen mention's trimmed name span is used only when a member mention or an existing entity annotation (that is
not a mention of another cluster) already covers exactly that span; otherwise the proper mention's own span names the
cluster, so the coref step never creates an entity over a trimmed name and no mention is counted twice.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Collection, Sequence
from dataclasses import dataclass

from lang3s.nlp.schema import Metadata, TextAnnotation

from ._person_names import PERSON_HONORIFICS
from ._sieve_mentions import SieveMention
from ._sieve_state import MentionCluster

__all__ = ["ClusterName", "cluster_name", "proper_name_span"]

Span = tuple[int, int]

# Fine-grained tags of proper nouns (used when the coarse POS is not ``PROPN``)
PROPER_TAGS = frozenset({"NNP", "NNPS"})
# A determiner kept directly before a proper-noun run (``the Tories``)
KEPT_DETERMINER = "the"
# The longest role title, in words, that is stripped in one step (``chief executive officer``)
MAX_TITLE_WORDS = 4
# A full name has at least this many name words besides honorifics
FULL_NAME_WORDS = 2


@dataclass(frozen=True)
class ClusterName:
    """The span ``[start, end)`` that names a cluster and the member mention it was taken from."""

    start: int
    end: int
    mention: SieveMention

    @property
    def span(self) -> Span:
        """The name's token span."""
        return self.start, self.end


def _word(token: TextAnnotation) -> str:
    return token.content.lower().rstrip(".") or token.content.lower()


def _is_name_token(token: TextAnnotation) -> bool:
    return token.value == "PROPN" or token.get(Metadata.TAG) in PROPER_TAGS or _word(token) in PERSON_HONORIFICS


def _strip_titles(tokens: Sequence[TextAnnotation], start: int, head: int, titles: Collection[str]) -> int:
    """Move ``start`` past leading role titles (never past ``head``); honorifics are not stripped."""
    while start < head:
        for size in range(min(MAX_TITLE_WORDS, head - start), 0, -1):
            phrase = " ".join(_word(t) for t in tokens[start : start + size])
            if phrase in titles and phrase not in PERSON_HONORIFICS:
                start += size
                break
        else:
            return start
    return start


def proper_name_span(mention: SieveMention, tokens: Sequence[TextAnnotation], titles: Collection[str]) -> Span:
    """The name inside a proper mention: the proper-noun run around its head without leading padding or titles.

    Args:
        mention: A proper mention.
        tokens: The document's tokens.
        titles: Lowercase person role titles of the document's language.

    Returns:
        The name's token span; the mention's own span when its head is missing or not a proper noun.
    """
    head = mention.head
    if head is None or not (mention.start <= head.start < mention.end) or not _is_name_token(tokens[head.start]):
        return mention.start, mention.end
    start, end = head.start, head.start + 1
    while start > mention.start and _is_name_token(tokens[start - 1]):
        start -= 1
    while end < mention.end and _is_name_token(tokens[end]):
        end += 1
    start = _strip_titles(tokens, start, head.start, titles)
    if start > mention.start and _word(tokens[start - 1]) == KEPT_DETERMINER:
        start -= 1
    return start, end


def _name_words(tokens: Sequence[TextAnnotation], span: Span) -> list[str]:
    return [
        _word(t)
        for t in tokens[span[0] : span[1]]
        if t.value != "PUNCT" and _word(t) not in PERSON_HONORIFICS and _word(t) != KEPT_DETERMINER
    ]


def _name_text(tokens: Sequence[TextAnnotation], span: Span) -> str:
    return " ".join(_word(t) for t in tokens[span[0] : span[1]])


def cluster_name(
    cluster: MentionCluster,
    tokens: Sequence[TextAnnotation],
    titles: Collection[str],
    entity_spans: Collection[Span] = (),
    clustered_spans: Collection[Span] = (),
) -> ClusterName:
    """Pick the span that names ``cluster`` (see the module docstring for the rules).

    Args:
        cluster: A cluster with at least one mention.
        tokens: The document's tokens.
        titles: Lowercase person role titles of the document's language.
        entity_spans: Spans that already carry an entity annotation; a trimmed name span is taken only when it is one
            of these or a member mention.
        clustered_spans: Spans of the mentions of every written cluster; a trimmed name span that is a mention of
            another cluster is not taken.

    Returns:
        The name span and the member mention it comes from.
    """
    referring = [m for m in cluster.mentions if not m.is_non_referring]
    proper = [m for m in referring if m.is_proper]
    if proper:
        members = {(m.start, m.end) for m in cluster.mentions}
        names = {m.index: proper_name_span(m, tokens, titles) for m in proper}
        candidates: list[ClusterName] = []
        for mention in proper:
            span = names[mention.index]
            if span not in members and (span not in entity_spans or span in clustered_spans):
                span = (mention.start, mention.end)
            candidates.append(ClusterName(span[0], span[1], mention))
        frequency = Counter(_name_text(tokens, name) for name in names.values())
        return min(
            candidates,
            key=lambda c: (
                len(_name_words(tokens, names[c.mention.index])) < FULL_NAME_WORDS,
                -frequency[_name_text(tokens, names[c.mention.index])],
                c.span != names[c.mention.index],
                c.start,
                c.mention.index,
            ),
        )
    nominals = [m for m in referring if not m.is_pronoun]
    for group in ([m for m in nominals if m.is_entity], nominals):
        if group:
            mention = min(group, key=lambda m: m.index)
            return ClusterName(mention.start, mention.end, mention)
    mention = (referring or cluster.mentions)[0]
    return ClusterName(mention.start, mention.end, mention)
