"""Speaker/discourse and cluster-aware Hobbs pronoun passes for the multi-pass sieve coreference resolver.

- ``speaker_discourse_pass``: in each attributed speech context (``find_speech_contexts``: closed quotes and unquoted
  direct speech), singular first-person pronouns (``I``, ``me``, ``my``, ``mine``, ``myself``) join the speaker's
  cluster, and quoted singular second-person pronouns (``you``, ``your``, ``yours``, ``yourself``) join the
  addressee's cluster. A quoted ``you`` with no addressee (or one addressed to the speaker) stays unlinked. A quote
  nested in other speech keeps its own speaker. A ``you`` addressed to a pronoun (``... he told him``) waits for the
  Hobbs pass to resolve that pronoun.
- ``hobbs_pronoun_pass``: every other pronoun takes the first antecedent Hobbs' algorithm proposes (Steps 1-9,
  binding Conditions A and B, relative pronouns, grammatical role salience, recency) whose cluster can absorb it.
  Agreement is checked against the candidate's current cluster through ``CorefState.can_merge``, so a gender a
  pronoun adds to a cluster blocks later mismatched pronouns. Condition C is checked at cluster level: a pronoun never
  joins a cluster holding a non-pronoun mention it c-commands.

The Hobbs pass recomputes the speaker pass's decisions and skips the pronouns it links or leaves unlinked, so a
speaker's ``I`` never drifts to another speaker and an unaddressed ``you`` never falls back to an earlier one. Once
every pronoun is resolved it completes the deferred ``you`` links: ``you`` joins its pronoun addressee's cluster unless
that cluster turned out to be the speaker's.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field

from lang3s.nlp.language import get_language
from lang3s.nlp.schema import Document, TextAnnotation
from lang3s.nlp.utils.constituent_tree import ConstituentNode, build_constituent_tree

from ._direct_speech import find_speech_contexts
from ._quotes import QuoteMap, quote_span_by_token
from ._sieve_mentions import SieveMention
from ._sieve_state import CorefState
from .hobbs import (
    FIRST_PERSON_SINGULAR,
    SECOND_PERSON_SINGULAR,
    AgreementCheck,
    HobbsResolver,
    is_singular_pronoun,
)

__all__ = ["hobbs_pronoun_pass", "speaker_discourse_pass"]

# Grammatical person of first- and second-person mentions
FIRST_PERSON = "1"
SECOND_PERSON = "2"


@dataclass
class _Speech:
    """The speaker pass's decisions and the speech context and closed quote of every token."""

    links: dict[int, int | None]
    speech_of_token: QuoteMap
    quote_of_token: QuoteMap
    # Quoted ``you`` addressed to a pronoun: ``you`` -> (addressee, speaker), linked after the Hobbs pass
    deferred: dict[int, tuple[int, int | None]] = field(default_factory=dict)


HeadIndex = dict[int, list[SieveMention]]


def _head_index(state: CorefState) -> HeadIndex:
    """Mentions by the token index of their head, in mention order."""
    index: HeadIndex = {}
    for mention in state.mentions:
        if mention.head is not None:
            index.setdefault(mention.head.start, []).append(mention)
    return index


def _largest(mentions: Iterable[SieveMention]) -> SieveMention | None:
    """The longest of ``mentions``; ties go to the earliest."""
    return max(mentions, key=lambda m: (m.end - m.start, -m.index), default=None)


def _headed_mention(heads: HeadIndex, token: TextAnnotation) -> SieveMention | None:
    """The largest mention headed by ``token``."""
    return _largest(heads.get(token.start, ()))


def _same_person(state: CorefState, a: SieveMention, b: SieveMention) -> bool:
    return state.find(a.index) == state.find(b.index) or a.text.casefold() == b.text.casefold()


def _same_cluster_person(state: CorefState, a: SieveMention, b: SieveMention) -> bool:
    """True if ``a`` and ``b`` share a cluster, or their texts or clusters' canonical mentions are aliases."""
    if _same_person(state, a, b):
        return True
    return state.cluster_of(a.index).canonical.text.casefold() == state.cluster_of(b.index).canonical.text.casefold()


def _speech(state: CorefState, document: Document, heads: HeadIndex) -> _Speech:
    """Map each speech-context pronoun mention to the mention it links to, or ``None`` for an unaddressed ``you``
    (and for a ``you`` addressed to a pronoun, which is deferred)."""
    if document.text is None:
        return _Speech({}, [], [])
    tokens = document.text.tokens
    language = get_language(document.language)
    quotes, speech_of_token = find_speech_contexts(
        tokens, language.speech_verbs, language.attribution_phrases, language.common_person_titles
    )
    quote_of_token = quote_span_by_token(tokens)
    pronoun_at = {m.start: m for m in state.mentions if m.is_pronoun and m.end == m.start + 1}
    attributed = {(q.start, q.end): q for q in quotes}
    # Outer contexts first, so the decisions never depend on set iteration order
    contexts = sorted(
        attributed.keys() | {span for span in quote_of_token if span is not None}, key=lambda s: (s[0], -s[1])
    )

    links: dict[int, int | None] = {}
    deferred: dict[int, tuple[int, int | None]] = {}
    for span in contexts:
        quote = attributed.get(span)
        quoted = quote_of_token[span[0]] == span
        speaker = None if quote is None else _headed_mention(heads, quote.speaker)
        addressee = None if quote is None or quote.addressee is None else _headed_mention(heads, quote.addressee)
        if speaker is not None and addressee is not None and _same_person(state, speaker, addressee):
            addressee = None
        for idx in range(*span):
            pronoun = pronoun_at.get(idx)
            if pronoun is None or speech_of_token[idx] != span:
                continue
            if is_singular_pronoun(tokens, idx, FIRST_PERSON_SINGULAR):
                if speaker is not None:
                    links[pronoun.index] = speaker.index
            elif quoted and is_singular_pronoun(tokens, idx, SECOND_PERSON_SINGULAR):
                if addressee is not None and addressee.is_pronoun:
                    links[pronoun.index] = None
                    deferred[pronoun.index] = (addressee.index, None if speaker is None else speaker.index)
                else:
                    links[pronoun.index] = None if addressee is None else addressee.index
    return _Speech(links, speech_of_token, quote_of_token, deferred)


def speaker_discourse_pass(state: CorefState, document: Document) -> None:
    """Merge speech-context ``I`` into the speaker's cluster and quoted ``you`` into the addressee's."""
    for pronoun, target in _speech(state, document, _head_index(state)).links.items():
        if target is not None:
            state.merge(target, pronoun)


def _extent(node: ConstituentNode) -> tuple[int, int]:
    """The token range ``node`` and its descendants cover (a node's own span may omit a child's tokens)."""
    nodes = node.iter_bfs()
    return min(n.start for n in nodes), max(n.end for n in nodes)


def _branches(ancestor: ConstituentNode, child: ConstituentNode) -> bool:
    """True if ``ancestor`` holds tokens beyond ``child``: a sibling or a head outside it (a preposition)."""
    if len(ancestor.children) >= 2:
        return True
    head = ancestor.head_token
    start, end = _extent(child)
    return head is not None and not (start <= head.start < end)


def _c_commands(pronoun: ConstituentNode, mention: SieveMention) -> bool:
    """True if ``pronoun``'s first branching ancestor contains ``mention`` and neither span contains the other."""
    if mention.sentence_index != pronoun.sentence_index:
        return False
    if mention.start < pronoun.end and pronoun.start < mention.end:
        return False
    child, ancestor = pronoun, pronoun.parent
    while ancestor is not None and not _branches(ancestor, child):
        child, ancestor = ancestor, ancestor.parent
    if ancestor is None:
        return False
    start, end = _extent(ancestor)
    return start <= mention.start and mention.end <= end


def _candidate_mention(
    heads: HeadIndex, by_span: dict[tuple[int, int], SieveMention], pronoun: SieveMention, node: ConstituentNode
) -> SieveMention | None:
    """The mention for ``node``; for an NP holding the pronoun (a relative clause's head), its largest same-head
    mention that does not."""
    mention = by_span.get((node.start, node.end))
    if mention is None or (mention.start <= pronoun.start and pronoun.end <= mention.end):
        if node.head_token is None:
            return None
        same_head = heads.get(node.head_token.start, ())
        mention = _largest(m for m in same_head if not (m.start <= pronoun.start < m.end))
    return mention


def _person(mention: SieveMention) -> str | None:
    return next(iter(mention.persons), None) if len(mention.persons) == 1 else None


def _agreement(
    state: CorefState,
    heads: HeadIndex,
    by_span: dict[tuple[int, int], SieveMention],
    speech: _Speech,
    pronoun: SieveMention,
) -> AgreementCheck:
    """A Hobbs agreement check of ``pronoun`` against the current cluster of each candidate's mention."""
    person = _person(pronoun)
    # A speaker's "I" never links to another context's "I", nor a quote's "you" to another quote's "you"
    context = {FIRST_PERSON: speech.speech_of_token, SECOND_PERSON: speech.quote_of_token}.get(person or "")

    def agrees(pronoun_node: ConstituentNode, candidate: ConstituentNode) -> bool:
        mention = _candidate_mention(heads, by_span, pronoun, candidate)
        if mention is None or mention.index == pronoun.index:
            return False
        if mention.persons and person is not None and person not in mention.persons:
            return False
        if mention.is_pronoun and context is not None and context[mention.start] != context[pronoun.start]:
            return False
        if not state.can_merge(pronoun.index, mention.index):
            return False
        # Condition C: never join a cluster holding an R-expression the pronoun c-commands
        cluster = state.cluster_of(mention.index)
        return not any(not m.is_pronoun and _c_commands(pronoun_node, m) for m in cluster.mentions)

    return agrees


def hobbs_pronoun_pass(state: CorefState, document: Document) -> None:
    """Merge each pronoun into the first Hobbs candidate whose cluster agrees with it and does not violate binding."""
    if document.text is None:
        return
    language_code = document.language
    trees = [t for t in (build_constituent_tree(s) for s in document.text.sentences) if t is not None]
    heads = _head_index(state)
    speech = _speech(state, document, heads)
    by_span = {(m.start, m.end): m for m in state.mentions}
    hobbs = HobbsResolver()

    for tree_idx, tree in enumerate(trees):
        nodes = sorted((n for n in tree.iter_bfs() if n.label == "NP"), key=lambda n: (n.start, n.end))
        for node in nodes:
            pronoun = by_span.get((node.start, node.end))
            if pronoun is None or not pronoun.is_pronoun or pronoun.index in speech.links:
                continue
            agreement = _agreement(state, heads, by_span, speech, pronoun)
            for candidate in hobbs.generate_candidates(node, trees, tree_idx, language_code, agreement=agreement):
                mention = _candidate_mention(heads, by_span, pronoun, candidate.node)
                if mention is not None and state.merge(pronoun.index, mention.index):
                    break

    # A "you" addressed to a pronoun joins it, unless the pronoun resolved to the speaker
    for you, (addressee, speaker) in speech.deferred.items():
        if speaker is not None and _same_cluster_person(state, state.mentions[speaker], state.mentions[addressee]):
            continue
        state.merge(addressee, you)
