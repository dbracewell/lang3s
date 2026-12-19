"""Story 125 (AC3): group-noun mentions get ``gender_idx`` ``Plur`` (4) in ``create_coref_mention``.

Group nouns from story 124 (``band``, ``team``) are collective, animate and Neut in ``GenderLexicon``; the ranker
treats them as plural so they can pair with "they". ``GENDER_ANIMACY_MAP`` and the checkpoint schema do not change.

Every document is hand-built (no spaCy model) and the lexicon is a small in-memory ``GenderLexicon`` patched in
through ``lang3s.nlp.pipeline.coref.mention_gender.get_gender_lexicon``.
"""

from __future__ import annotations

from typing import Any

import pytest

from lang3s.nlp.pipeline.coref import mention_gender as _mention_gender
from lang3s.nlp.pipeline.coref.gender_lexicon import GenderLexicon
from lang3s.nlp.pipeline.coref.ranker import GENDER_ANIMACY_MAP, create_coref_mention
from lang3s.nlp.schema import AnnotationTypes, Document, Metadata, TextAnnotation

MASC, FEM, NEUT, PLUR = 1, 2, 3, 4


def _common_noun_doc(noun: str, **head_meta: Any) -> Document:
    """``the <noun> arrived .`` with ``<noun>`` a common NOUN at token 1."""
    words = [
        ("the", "DET", "det", 1),
        (noun, "NOUN", "nsubj", 2),
        ("arrived", "VERB", "ROOT", 2),
        (".", "PUNCT", "punct", 2),
    ]
    text = " ".join(w[0] for w in words)
    doc = Document.create_text_document(
        document_id="doc-group-nouns",
        document_title="Group nouns",
        text_content=text,
        document_metadata={"language": "en"},
    )
    doc.text.add_annotation(
        start=0,
        end=len(words),
        type_=AnnotationTypes.SENTENCE,
        value="sentence",
        content=text,
        source="core",
        sentence_index=0,
    )
    char = 0
    for idx, (word, pos, dep, head) in enumerate(words):
        metadata: dict[str, Any] = {
            Metadata.RELATION: dep,
            Metadata.HEAD: head,
            Metadata.LEMMA: word.lower(),
            Metadata.START_CHAR: char,
            Metadata.END_CHAR: char + len(word),
        }
        if idx == 1:
            metadata.update(head_meta)
        doc.text.add_annotation(
            start=idx,
            end=idx + 1,
            type_=AnnotationTypes.TOKEN,
            value=pos,
            content=word,
            source="core",
            sentence_index=0,
            metadata_json=metadata,
        )
        char += len(word) + 1
    return doc


def _noun_chunk(doc: Document) -> TextAnnotation:
    tokens = doc.text.tokens[0:2]
    return doc.text.add_annotation(
        start=0,
        end=2,
        type_=AnnotationTypes.NOUN_CHUNK,
        value="NP",
        content=" ".join(t.content for t in tokens),
        source="core",
        sentence_index=0,
    )


@pytest.fixture(autouse=True)
def lexicon(monkeypatch: pytest.MonkeyPatch) -> GenderLexicon:
    lex = GenderLexicon(
        data={
            "given_names": {},
            # ``band`` carries masculine head counts on purpose: group membership wins over counts.
            "heads": {"actress": [0, 100, 0, 0], "injury": [118, 9, 0, 1], "band": [80, 0, 0, 0]},
            "phrases": {},
        },
        person_nouns=("actress",),
        group_nouns=("band", "team"),
    )
    monkeypatch.setattr(_mention_gender, "get_gender_lexicon", lambda: lex)
    return lex


def _gender_idx(annotation: TextAnnotation) -> int:
    return create_coref_mention(annotation)["gender_idx"]


@pytest.mark.parametrize("noun", ["band", "team"])
def test_group_noun_token_is_plural(noun: str):
    doc = _common_noun_doc(noun)

    assert _gender_idx(doc.text.tokens[1]) == PLUR


@pytest.mark.parametrize("noun", ["band", "team"])
def test_group_noun_chunk_is_plural(noun: str):
    doc = _common_noun_doc(noun)

    assert _gender_idx(_noun_chunk(doc)) == PLUR


def test_non_group_non_person_noun_stays_neuter():
    doc = _common_noun_doc("injury")

    assert _gender_idx(doc.text.tokens[1]) == NEUT
    assert _gender_idx(_noun_chunk(doc)) == NEUT


def test_unknown_common_noun_stays_neuter():
    doc = _common_noun_doc("zzqxthing")

    assert _gender_idx(doc.text.tokens[1]) == NEUT


def test_person_noun_keeps_lexicon_gender():
    doc = _common_noun_doc("actress")

    assert _gender_idx(doc.text.tokens[1]) == FEM
    assert _gender_idx(_noun_chunk(doc)) == FEM


@pytest.mark.parametrize(("gender", "expected"), [("Masc", MASC), ("Fem", FEM), ("Neut", NEUT)])
def test_explicit_head_gender_beats_group_noun(gender: str, expected: int):
    doc = _common_noun_doc("band", **{Metadata.GENDER: gender})

    assert _gender_idx(doc.text.tokens[1]) == expected


def test_gender_animacy_map_is_unchanged():
    assert GENDER_ANIMACY_MAP == {"Masc": 1, "Fem": 2, "Neut": 3, "Plur": 4}


def test_group_noun_gender_idx_fits_the_existing_gender_embedding_table():
    """``Plur`` reuses an existing index, so the ranker's gender embedding (and the checkpoint) keep their shape."""
    from lang3s.nlp.pipeline.coref.ranker import FastCorefRanker

    ranker = FastCorefRanker(embedding_dim=4, hidden_dim=8)
    doc = _common_noun_doc("band")

    assert ranker.gender_embeddings.num_embeddings == len(GENDER_ANIMACY_MAP) + 1
    assert _gender_idx(doc.text.tokens[1]) < ranker.gender_embeddings.num_embeddings
