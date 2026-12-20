"""Story 116 (AC5 precision traps): the head-match sieves must not resolve an ambiguous bare surname.

In the benchmark document ``trap-01`` John Smith and Mary Smith are different people, yet the head-match passes merge
``Coach Smith`` into the ``Mary Smith`` cluster (the closest earlier cluster sharing the head ``Smith``). Required
behaviour: a mention that is a bare surname or a title plus a surname (``Smith``, ``Coach Smith``, ``Mr. Smith``) is
left unmerged by ``strict_head_match``, ``proper_head_noun_match`` and ``relaxed_head_match`` when that surname is
shared by two or more earlier compatible clusters whose persons have different given names. A gendered honorific that
leaves exactly one compatible candidate (``Mr. Smith`` -> John Smith, ``Mrs. Smith`` -> Mary Smith) still resolves, as
it does today through the gender machinery. With a single earlier ``John Smith`` the surname still links to him.

Documents are parsed with the installed ``en_core_web_sm`` (``core_nlp``), like ``test_hobbs_coref.py``, and use the
bundled gender lexicon. Nothing is downloaded and no GPU is used.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from lang3s.nlp.pipeline.coref.hybrid import HybridCorefPipeline
from lang3s.nlp.pipeline.coref.sieve_head_match import proper_head_noun_match, relaxed_head_match, strict_head_match
from lang3s.nlp.pipeline.coref.sieve_mentions import SieveMention, extract_sieve_mentions
from lang3s.nlp.pipeline.coref.sieve_passes import exact_string_match, relaxed_exact_string_match
from lang3s.nlp.pipeline.coref.sieve_state import CorefState
from lang3s.nlp.pipeline.spacy import core_nlp
from lang3s.nlp.schema import Document, Metadata

FIXTURE = Path(__file__).parent / "fixtures" / "coref_benchmark.json"

JOHN_THEN_MARY = "John Smith coaches the team. Mary Smith teaches chemistry. "
MARY_THEN_JOHN = "Mary Smith teaches chemistry. John Smith coaches the team. "


def _make_doc(text: str) -> Document:
    doc = Document.create_text_document(
        document_id="doc-surname",
        document_title="Surname ambiguity",
        text_content=text,
        document_metadata={"language": "en"},
    )
    core_nlp("en", [doc])
    return doc


def _head_match_state(text: str) -> CorefState:
    """Run the string-match passes and then the three head-match sieves, in pipeline order."""
    doc = _make_doc(text)
    state = CorefState(extract_sieve_mentions(doc), language_code=doc.language)
    exact_string_match(state)
    relaxed_exact_string_match(state)
    strict_head_match(state)
    proper_head_noun_match(state)
    relaxed_head_match(state)
    return state


def _mention(state: CorefState, text: str, occurrence: int = 0) -> SieveMention:
    matches = sorted(
        (m for c in state.clusters() for m in c.mentions if m.text == text),
        key=lambda m: m.start,
    )
    assert len(matches) > occurrence, f"no mention {text!r} #{occurrence}; parse changed? clusters: {_dump(state)}"
    return matches[occurrence]


def _last(state: CorefState, text: str) -> SieveMention:
    """The last mention whose text is ``text`` (the anaphor at the end of the document)."""
    matches = sorted(
        (m for c in state.clusters() for m in c.mentions if m.text == text),
        key=lambda m: m.start,
    )
    assert matches, f"no mention {text!r}; parse changed? clusters: {_dump(state)}"
    return matches[-1]


def _same(state: CorefState, a: SieveMention, b: SieveMention) -> bool:
    return state.find(a.index) == state.find(b.index)


def _dump(state: CorefState) -> list[list[str]]:
    return [[m.text for m in c.mentions] for c in state.clusters() if len(c.mentions) > 1]


# --------------------------------------------------------------------------------------------------------------------
# Ambiguous surname: two earlier Smiths with different given names
# --------------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "prefix",
    [JOHN_THEN_MARY, MARY_THEN_JOHN],
    ids=["john-then-mary", "mary-then-john"],
)
@pytest.mark.parametrize(
    "anaphor",
    ["Coach Smith", "Smith"],
    ids=["title-surname", "bare-surname"],
)
def test_ambiguous_surname_is_left_unmerged_by_head_match(prefix: str, anaphor: str) -> None:
    state = _head_match_state(f"{prefix}{anaphor} praised the players.")

    smith = _last(state, anaphor)
    john = _mention(state, "John Smith")
    mary = _mention(state, "Mary Smith")

    assert not _same(state, john, mary), _dump(state)
    assert not _same(state, smith, mary), f"{anaphor!r} merged into Mary Smith: {_dump(state)}"
    assert not _same(state, smith, john), f"{anaphor!r} merged into John Smith despite ambiguity: {_dump(state)}"


def test_ambiguous_title_surname_never_joins_the_wrong_person_in_the_trap_text() -> None:
    """The exact short form of ``trap-01``: ``Coach Smith`` must not be merged with Mary Smith."""
    state = _head_match_state(f"{JOHN_THEN_MARY}Coach Smith praised the players.")

    assert not _same(state, _mention(state, "Coach Smith"), _mention(state, "Mary Smith")), _dump(state)


# --------------------------------------------------------------------------------------------------------------------
# Gendered honorifics that leave one compatible candidate still resolve (existing behaviour, kept)
# --------------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "prefix",
    [JOHN_THEN_MARY, MARY_THEN_JOHN],
    ids=["john-then-mary", "mary-then-john"],
)
@pytest.mark.parametrize(
    "anaphor, expected, other",
    [("Mr. Smith", "John Smith", "Mary Smith"), ("Mrs. Smith", "Mary Smith", "John Smith")],
    ids=["mr->john", "mrs->mary"],
)
def test_gendered_honorific_resolves_to_the_only_compatible_smith(
    prefix: str, anaphor: str, expected: str, other: str
) -> None:
    state = _head_match_state(f"{prefix}{anaphor} praised the players.")

    smith = _mention(state, anaphor)
    assert _same(state, smith, _mention(state, expected)), _dump(state)
    assert not _same(state, smith, _mention(state, other)), _dump(state)


# --------------------------------------------------------------------------------------------------------------------
# Unambiguous surname still links
# --------------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("anaphor", ["Coach Smith", "Smith", "Mr. Smith"], ids=["title", "bare", "honorific"])
def test_unambiguous_surname_still_links_to_the_only_earlier_smith(anaphor: str) -> None:
    state = _head_match_state(f"John Smith coaches the team. {anaphor} praised the players.")

    smith = _last(state, anaphor)
    assert _same(state, smith, _mention(state, "John Smith")), _dump(state)


def test_surname_links_when_earlier_smith_mentions_are_all_one_person() -> None:
    """Two earlier mentions of the same John Smith are one cluster, so ``Smith`` is not ambiguous."""
    state = _head_match_state("John Smith coaches the team. John Smith won a trophy. Smith praised the players.")

    john = _mention(state, "John Smith")
    assert _same(state, john, _mention(state, "John Smith", occurrence=1)), _dump(state)
    assert _same(state, _last(state, "Smith"), john), _dump(state)


# --------------------------------------------------------------------------------------------------------------------
# End to end: the sieve stage of the hybrid pipeline on the benchmark trap document
# --------------------------------------------------------------------------------------------------------------------


def _trap_01_text() -> str:
    data = json.loads(FIXTURE.read_text(encoding="utf-8"))
    documents = data if isinstance(data, list) else data["documents"]
    return next(d["text"] for d in documents if d["name"] == "trap-01")


def test_sieve_stage_does_not_merge_coach_smith_with_mary_smith_in_trap_01() -> None:
    doc = _make_doc(_trap_01_text())
    HybridCorefPipeline(stages=("sieve",)).run(doc)

    entities = {(e.start, e.end): e for e in doc.text.entities}
    by_text: dict[str, list] = {}
    for entity in sorted(entities.values(), key=lambda e: e.start):
        by_text.setdefault(entity.content, []).append(entity)

    mary = by_text["Mary Smith"][0]
    mary_cluster = {mary.id} | {e.id for e in entities.values() if e.get(Metadata.COREF) == mary.id}
    coach = by_text.get("Coach Smith", [])
    assert all(e.id not in mary_cluster for e in coach), (
        "Coach Smith was merged into the Mary Smith cluster: "
        f"{[(e.content, e.get(Metadata.COREF_TEXT)) for e in entities.values()]}"
    )
    # The two Mary Smith mentions are still one person.
    assert by_text["Mary Smith"][1].id in mary_cluster
