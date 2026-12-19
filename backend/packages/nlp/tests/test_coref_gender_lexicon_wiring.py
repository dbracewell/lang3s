"""Story 122: Hobbs and the neural coref ranker consult ``GenderLexicon`` for mention gender.

Every document here is hand-built (no spaCy model) and every lexicon is a small in-memory ``GenderLexicon``
patched in through ``lang3s.nlp.pipeline.coref.mention_gender.get_gender_lexicon``.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest

from lang3s.core import config
from lang3s.nlp.pipeline.coref import mention_gender as _mention_gender
from lang3s.nlp.pipeline.coref.gender_lexicon import GenderInfo, GenderLexicon
from lang3s.nlp.pipeline.coref.hobbs import FEMININE_WORDS, MentionFeatures, check_agreement, extract_mention_features
from lang3s.nlp.pipeline.coref.ranker import GENDER_ANIMACY_MAP, create_coref_mention
from lang3s.nlp.schema import AnnotationTypes, Document, Metadata, Text, TextAnnotation
from lang3s.nlp.utils.constituent_tree import ConstituentNode

MASC = GENDER_ANIMACY_MAP["Masc"]
FEM = GENDER_ANIMACY_MAP["Fem"]
NEUT = GENDER_ANIMACY_MAP["Neut"]
PLUR = GENDER_ANIMACY_MAP["Plur"]


# --------------------------------------------------------------------------------------------------------------------
# Hand-built documents
# --------------------------------------------------------------------------------------------------------------------


@dataclass
class Tok:
    """A token spec; ``head`` is a sentence-local index (``None`` means the token is its own head)."""

    text: str
    pos: str
    tag: str = ""
    dep: str = ""
    head: int | None = None
    meta: dict[str, Any] = field(default_factory=dict)


def _build(
    sentences: list[list[Tok]],
    entities: Sequence[tuple[int, int, str]] = (),
) -> Document:
    """Build a Document from token specs; ``entities`` are ``(start, end, value)`` in document token offsets."""
    flat = [t for sent in sentences for t in sent]
    text = " ".join(t.text for t in flat)
    doc = Document.create_text_document(
        document_id="doc-gender-wiring",
        document_title="Gender Wiring",
        text_content=text,
        document_metadata={"language": "en"},
    )
    char = 0
    offset = 0
    char_spans: list[tuple[int, int]] = []
    for t in flat:
        char_spans.append((char, char + len(t.text)))
        char += len(t.text) + 1
    for s_idx, sent in enumerate(sentences):
        s_start, s_end = offset, offset + len(sent)
        doc.text.add_annotation(
            start=s_start,
            end=s_end,
            type_=AnnotationTypes.SENTENCE,
            value="sentence",
            content=" ".join(t.text for t in sent),
            source="core",
            sentence_index=s_idx,
        )
        for local, t in enumerate(sent):
            idx = offset + local
            metadata: dict[str, Any] = {
                Metadata.TAG: t.tag,
                Metadata.RELATION: t.dep or ("ROOT" if t.head is None else "dep"),
                Metadata.HEAD: offset + (local if t.head is None else t.head),
                Metadata.LEMMA: t.text.lower().rstrip("."),
                Metadata.START_CHAR: char_spans[idx][0],
                Metadata.END_CHAR: char_spans[idx][1],
            }
            metadata.update(t.meta)
            doc.text.add_annotation(
                start=idx,
                end=idx + 1,
                type_=AnnotationTypes.TOKEN,
                value=t.pos,
                content=t.text,
                source="core",
                sentence_index=s_idx,
                metadata_json=metadata,
            )
        offset = s_end
    for start, end, value in entities:
        sent_idx = _sentence_of(sentences, start)
        doc.text.add_annotation(
            start=start,
            end=end,
            type_=AnnotationTypes.ENTITY,
            value=value,
            content=" ".join(t.text for t in flat[start:end]),
            source="ner",
            sentence_index=sent_idx,
        )
    return doc


def _sentence_of(sentences: list[list[Tok]], token_index: int) -> int:
    offset = 0
    for s_idx, sent in enumerate(sentences):
        if offset <= token_index < offset + len(sent):
            return s_idx
        offset += len(sent)
    raise IndexError(token_index)


def _entity(doc: Document, start: int, end: int) -> TextAnnotation:
    for ann in doc.text.annotations_of_type(AnnotationTypes.ENTITY):
        if ann.start == start and ann.end == end:
            return ann
    raise LookupError((start, end))


def _noun_chunk(doc: Document, start: int, end: int) -> TextAnnotation:
    tokens = doc.text.tokens[start:end]
    return doc.text.add_annotation(
        start=start,
        end=end,
        type_=AnnotationTypes.NOUN_CHUNK,
        value="NP",
        content=" ".join(t.content for t in tokens),
        source="core",
        sentence_index=tokens[0].sentence_index,
    )


def _np(doc: Document, start: int, end: int, head: int, annotation: TextAnnotation | None = None) -> ConstituentNode:
    head_token = doc.text.tokens[head]
    return ConstituentNode(
        label="NP",
        start=start,
        end=end,
        sentence_index=head_token.sentence_index,
        head_token=head_token,
        annotation=annotation,
        grammatical_role="subject",
    )


def _hobbs_features(doc: Document, start: int, end: int, head: int, *, entity: bool = False) -> MentionFeatures:
    ann = _entity(doc, start, end) if entity else None
    return extract_mention_features(_np(doc, start, end, head, ann))


def _ranker_gender(annotation: TextAnnotation) -> int:
    return create_coref_mention(annotation)["gender_idx"]


def _person_name_doc(name: str, **head_meta: Any) -> Document:
    """``<name> left .`` with ``<name>`` a PERSON PROPN token and a PERSON entity."""
    return _build(
        [
            [
                Tok(name, "PROPN", "NNP", "nsubj", 1, {Metadata.ENT_TYPE: "PERSON", **head_meta}),
                Tok("left", "VERB", "VBD", "ROOT"),
                Tok(".", "PUNCT", ".", "punct", 1),
            ]
        ],
        entities=[(0, 1, "PERSON")],
    )


def _titled_name_doc(title: str, name: str) -> Document:
    """``<title> <name> left .`` with a two-token PERSON entity."""
    return _build(
        [
            [
                Tok(title, "PROPN", "NNP", "compound", 1, {Metadata.ENT_TYPE: "PERSON"}),
                Tok(name, "PROPN", "NNP", "nsubj", 2, {Metadata.ENT_TYPE: "PERSON"}),
                Tok("left", "VERB", "VBD", "ROOT"),
                Tok(".", "PUNCT", ".", "punct", 2),
            ]
        ],
        entities=[(0, 2, "PERSON")],
    )


def _common_noun_doc(noun: str, **head_meta: Any) -> Document:
    """``the <noun> arrived .`` with ``<noun>`` a common NOUN."""
    return _build(
        [
            [
                Tok("the", "DET", "DT", "det", 1),
                Tok(noun, "NOUN", "NN", "nsubj", 2, dict(head_meta)),
                Tok("arrived", "VERB", "VBD", "ROOT"),
                Tok(".", "PUNCT", ".", "punct", 2),
            ]
        ],
    )


def _smith_doc(with_john_smith: bool) -> Document:
    """``[John Smith arrived .] Smith left . Priya stayed . Mary waved .`` with PERSON entities on every name.

    Token offsets: with the first sentence, ``Smith`` = 4, ``Priya`` = 7, ``Mary`` = 10; without it, 0, 3, 6.
    """
    sentences: list[list[Tok]] = []
    entities: list[tuple[int, int, str]] = []
    offset = 0
    if with_john_smith:
        sentences.append(
            [
                Tok("John", "PROPN", "NNP", "compound", 1, {Metadata.ENT_TYPE: "PERSON"}),
                Tok("Smith", "PROPN", "NNP", "nsubj", 2, {Metadata.ENT_TYPE: "PERSON"}),
                Tok("arrived", "VERB", "VBD", "ROOT"),
                Tok(".", "PUNCT", ".", "punct", 2),
            ]
        )
        entities.append((0, 2, "PERSON"))
        offset = 4
    for name, verb in (("Smith", "left"), ("Priya", "stayed"), ("Mary", "waved")):
        sentences.append(
            [
                Tok(name, "PROPN", "NNP", "nsubj", 1, {Metadata.ENT_TYPE: "PERSON"}),
                Tok(verb, "VERB", "VBD", "ROOT"),
                Tok(".", "PUNCT", ".", "punct", 1),
            ]
        )
        entities.append((offset, offset + 1, "PERSON"))
        offset += 3
    return _build(sentences, entities)


# --------------------------------------------------------------------------------------------------------------------
# Lexicon fixtures
# --------------------------------------------------------------------------------------------------------------------


def _lexicon(
    *,
    given_names: dict[str, list[int]] | None = None,
    heads: dict[str, list[int]] | None = None,
    phrases: dict[str, list[int]] | None = None,
    person_nouns: tuple[str, ...] = (),
) -> GenderLexicon:
    return GenderLexicon(
        data={"given_names": given_names or {}, "heads": heads or {}, "phrases": phrases or {}},
        person_nouns=person_nouns,
    )


STANDARD = {
    "given_names": {
        "priya": [0, 100, 0, 0],
        "boris": [100, 0, 0, 0],
        "mary": [0, 100, 0, 0],
        "john": [100, 0, 0, 0],
        "smith": [5480, 189, 0, 0],
        "okafor": [100, 0, 0, 0],
    },
    "heads": {
        "surgeon": [0, 40, 0, 0],
        "actress": [0, 100, 0, 0],
        "injury": [118, 9, 0, 1],
        "officer": [50, 0, 0, 0],
    },
    "phrases": {"police officer": [0, 50, 0, 0]},
    "person_nouns": ("surgeon", "actress", "officer"),
}


@pytest.fixture(autouse=True)
def empty_lexicon(monkeypatch: pytest.MonkeyPatch) -> GenderLexicon:
    """Default every test to an empty in-memory lexicon so the bundled data is never read."""
    lex = _lexicon()
    monkeypatch.setattr(_mention_gender, "get_gender_lexicon", lambda: lex)
    return lex


@pytest.fixture
def use_lexicon(monkeypatch: pytest.MonkeyPatch):
    def _use(**kwargs: Any) -> GenderLexicon:
        lex = _lexicon(**kwargs)
        monkeypatch.setattr(_mention_gender, "get_gender_lexicon", lambda: lex)
        return lex

    return _use


@pytest.fixture
def standard_lexicon(use_lexicon) -> GenderLexicon:
    return use_lexicon(**STANDARD)


# --------------------------------------------------------------------------------------------------------------------
# AC1: Hobbs consults the lexicon after morphology and titles
# --------------------------------------------------------------------------------------------------------------------


def test_hobbs_morph_gender_tag_beats_conflicting_lexicon(use_lexicon):
    use_lexicon(given_names={"priya": [100, 0, 0, 0]})
    doc = _person_name_doc("Priya", **{Metadata.GENDER: "Fem"})

    feats = _hobbs_features(doc, 0, 1, 0, entity=True)

    assert feats.gender == {"Fem"}
    assert feats.animacy == "animate"


def test_hobbs_title_beats_conflicting_lexicon(use_lexicon):
    use_lexicon(given_names={"okafor": [100, 0, 0, 0]})
    doc = _titled_name_doc("Mrs.", "Okafor")

    feats = _hobbs_features(doc, 0, 2, 1, entity=True)

    assert feats.gender == {"Fem"}
    assert feats.animacy == "animate"


def test_hobbs_masculine_title_beats_feminine_lexicon(use_lexicon):
    use_lexicon(given_names={"okafor": [0, 100, 0, 0]})
    doc = _titled_name_doc("Mr.", "Okafor")

    assert _hobbs_features(doc, 0, 2, 1, entity=True).gender == {"Masc"}


def test_hobbs_feminine_word_list_beats_conflicting_lexicon(use_lexicon):
    assert "actress" in FEMININE_WORDS
    use_lexicon(heads={"actress": [100, 0, 0, 0]}, person_nouns=("actress",))
    doc = _common_noun_doc("actress")

    feats = _hobbs_features(doc, 0, 2, 1)

    assert feats.gender == {"Fem"}
    assert feats.animacy == "animate"


def test_hobbs_person_name_takes_lexicon_gender(standard_lexicon):
    doc = _person_name_doc("Priya")

    feats = _hobbs_features(doc, 0, 1, 0, entity=True)

    assert feats.gender == {"Fem"}
    assert feats.animacy == "animate"


def test_hobbs_person_name_from_ent_type_only_takes_lexicon_gender(standard_lexicon):
    doc = _build(
        [
            [
                Tok("Boris", "PROPN", "NNP", "nsubj", 1, {Metadata.ENT_TYPE: "PERSON"}),
                Tok("left", "VERB", "VBD", "ROOT"),
            ]
        ]
    )

    feats = _hobbs_features(doc, 0, 1, 0)

    assert feats.gender == {"Masc"}
    assert feats.animacy == "animate"


def test_hobbs_person_common_noun_takes_lexicon_gender(standard_lexicon):
    doc = _common_noun_doc("surgeon")

    feats = _hobbs_features(doc, 0, 2, 1)

    assert feats.gender == {"Fem"}
    assert feats.animacy == "animate"


def test_hobbs_common_noun_uses_compound_phrase_before_head(standard_lexicon):
    doc = _build(
        [
            [
                Tok("the", "DET", "DT", "det", 2),
                Tok("police", "NOUN", "NN", "compound", 2),
                Tok("officer", "NOUN", "NN", "nsubj", 3),
                Tok("arrived", "VERB", "VBD", "ROOT"),
            ]
        ]
    )

    feats = _hobbs_features(doc, 0, 3, 2)

    assert feats.gender == {"Fem"}
    assert feats.animacy == "animate"


def test_hobbs_non_person_noun_is_neuter_inanimate(standard_lexicon):
    doc = _common_noun_doc("injury")

    feats = _hobbs_features(doc, 0, 2, 1)

    assert feats.gender == {"Neut"}
    assert feats.animacy == "inanimate"


def test_hobbs_organization_entity_ignores_given_names(use_lexicon):
    use_lexicon(given_names={"okafor": [100, 0, 0, 0]})
    doc = _build(
        [
            [
                Tok("Okafor", "PROPN", "NNP", "nsubj", 1, {Metadata.ENT_TYPE: "ORG"}),
                Tok("expanded", "VERB", "VBD", "ROOT"),
            ]
        ],
        entities=[(0, 1, "ORG")],
    )

    feats = _hobbs_features(doc, 0, 1, 0, entity=True)

    assert feats.gender == {"Neut"}
    assert feats.animacy == "collective"


# --------------------------------------------------------------------------------------------------------------------
# AC2: Hobbs falls back to current behavior for unknown tokens
# --------------------------------------------------------------------------------------------------------------------


def test_hobbs_unknown_person_name_keeps_ambiguous_animate(standard_lexicon):
    doc = _person_name_doc("Zzqx")

    feats = _hobbs_features(doc, 0, 1, 0, entity=True)

    assert feats.gender == {"Masc", "Fem"}
    assert feats.animacy == "animate"
    assert feats.number == "Sing"


def test_hobbs_unknown_common_noun_keeps_neuter_inanimate(standard_lexicon):
    doc = _common_noun_doc("zzqxthing")

    feats = _hobbs_features(doc, 0, 2, 1)

    assert feats.gender == {"Neut"}
    assert feats.animacy == "inanimate"


def test_hobbs_unknown_propn_without_entity_keeps_any(standard_lexicon):
    doc = _build([[Tok("Zzqx", "PROPN", "NNP", "nsubj", 1), Tok("left", "VERB", "VBD", "ROOT")]])

    feats = _hobbs_features(doc, 0, 1, 0)

    assert feats.gender == {"Masc", "Fem", "Neut"}
    assert feats.animacy == "any"


def test_hobbs_below_min_count_entry_is_unknown(use_lexicon):
    use_lexicon(given_names={"priya": [0, 4, 0, 0]})
    doc = _person_name_doc("Priya")

    assert _hobbs_features(doc, 0, 1, 0, entity=True).gender == {"Masc", "Fem"}


def test_hobbs_ambiguous_lexicon_name_stays_ambiguous(use_lexicon):
    use_lexicon(given_names={"taylor": [300, 100, 0, 0]})
    doc = _person_name_doc("Taylor")

    feats = _hobbs_features(doc, 0, 1, 0, entity=True)

    assert feats.gender == {"Masc", "Fem"}
    assert feats.animacy == "animate"


def test_hobbs_pronoun_features_unaffected_by_lexicon(use_lexicon):
    use_lexicon(given_names={"she": [100, 0, 0, 0]}, heads={"she": [100, 0, 0, 0]}, person_nouns=("she",))
    doc = _build([[Tok("She", "PRON", "PRP", "nsubj", 1), Tok("left", "VERB", "VBD", "ROOT")]])

    feats = _hobbs_features(doc, 0, 1, 0)

    assert feats.is_pronoun
    assert feats.gender == {"Fem"}


# --------------------------------------------------------------------------------------------------------------------
# AC3: create_coref_mention populates gender_idx from the lexicon
# --------------------------------------------------------------------------------------------------------------------


def test_ranker_person_entity_ner_idx_is_person():
    doc = _person_name_doc("Priya")
    assert create_coref_mention(_entity(doc, 0, 1))["ner_idx"] == 1


@pytest.mark.parametrize(
    ("name", "expected"),
    [("Priya", FEM), ("Boris", MASC), ("Mary", FEM)],
)
def test_ranker_person_entity_takes_lexicon_gender(standard_lexicon, name: str, expected: int):
    doc = _person_name_doc(name)

    assert _ranker_gender(_entity(doc, 0, 1)) == expected


def test_ranker_ambiguous_name_leaves_gender_idx_zero(use_lexicon):
    use_lexicon(given_names={"jordan": [300, 100, 0, 0]})
    doc = _person_name_doc("Jordan")

    assert _ranker_gender(_entity(doc, 0, 1)) == 0


def test_ranker_unknown_person_leaves_gender_idx_zero(standard_lexicon):
    doc = _person_name_doc("Zzqx")

    assert _ranker_gender(_entity(doc, 0, 1)) == 0


@pytest.mark.parametrize("noun", ["actress", "surgeon"])
def test_ranker_person_common_noun_takes_lexicon_gender(standard_lexicon, noun: str):
    doc = _common_noun_doc(noun)

    assert _ranker_gender(doc.text.tokens[1]) == FEM
    assert _ranker_gender(_noun_chunk(doc, 0, 2)) == FEM


def test_ranker_compound_phrase_beats_head(standard_lexicon):
    doc = _build(
        [
            [
                Tok("the", "DET", "DT", "det", 2),
                Tok("police", "NOUN", "NN", "compound", 2),
                Tok("officer", "NOUN", "NN", "nsubj", 3),
                Tok("arrived", "VERB", "VBD", "ROOT"),
            ]
        ]
    )

    assert _ranker_gender(_noun_chunk(doc, 0, 3)) == FEM


def test_ranker_non_person_noun_stays_neuter(standard_lexicon):
    doc = _common_noun_doc("injury")

    assert _ranker_gender(doc.text.tokens[1]) == NEUT


def test_ranker_unknown_common_noun_stays_neuter(standard_lexicon):
    doc = _common_noun_doc("zzqxthing")

    assert _ranker_gender(doc.text.tokens[1]) == NEUT


def test_ranker_morph_gender_on_head_beats_lexicon(standard_lexicon):
    doc = _person_name_doc("Priya", **{Metadata.GENDER: "Masc"})

    assert _ranker_gender(_entity(doc, 0, 1)) == MASC


def test_ranker_plural_number_beats_lexicon(standard_lexicon):
    doc = _common_noun_doc("surgeon", **{Metadata.NUMBER: "Plur"})

    assert _ranker_gender(doc.text.tokens[1]) == PLUR


def test_ranker_organization_entity_stays_neuter(use_lexicon):
    use_lexicon(given_names={"okafor": [100, 0, 0, 0]})
    doc = _build(
        [[Tok("Okafor", "PROPN", "NNP", "nsubj", 1, {Metadata.ENT_TYPE: "ORG"}), Tok("grew", "VERB", "VBD", "ROOT")]],
        entities=[(0, 1, "ORG")],
    )

    assert _ranker_gender(_entity(doc, 0, 1)) == NEUT


def test_ranker_pronoun_mention_unaffected_by_lexicon(use_lexicon):
    use_lexicon(given_names={"he": [0, 100, 0, 0]}, heads={"he": [0, 100, 0, 0]}, person_nouns=("he",))
    doc = _build(
        [[Tok("He", "PRON", "PRP", "nsubj", 1, {Metadata.GENDER: "Masc"}), Tok("left", "VERB", "VBD", "ROOT")]]
    )

    assert _ranker_gender(doc.text.tokens[0]) == MASC


# --------------------------------------------------------------------------------------------------------------------
# AC4: lookup_name for proper names, lookup_noun for common nouns, surname exemption
# --------------------------------------------------------------------------------------------------------------------


def test_ranker_mr_smith_is_masc_from_title_without_lexicon_entry():
    doc = _titled_name_doc("Mr.", "Smith")

    assert _ranker_gender(_entity(doc, 0, 2)) == MASC


def test_ranker_mr_smith_title_beats_feminine_lexicon(use_lexicon):
    use_lexicon(given_names={"smith": [0, 100, 0, 0]})
    doc = _titled_name_doc("Mr.", "Smith")

    assert _ranker_gender(_entity(doc, 0, 2)) == MASC


def test_ranker_mrs_title_beats_masculine_lexicon(use_lexicon):
    use_lexicon(given_names={"okafor": [100, 0, 0, 0]})
    doc = _titled_name_doc("Mrs.", "Okafor")

    assert _ranker_gender(_entity(doc, 0, 2)) == FEM


def test_hobbs_bare_surname_after_full_name_takes_no_lexicon_gender(standard_lexicon):
    doc = _smith_doc(with_john_smith=True)

    feats = _hobbs_features(doc, 4, 5, 4, entity=True)

    assert feats.gender == {"Masc", "Fem"}
    assert feats.animacy == "animate"


def test_hobbs_bare_given_name_in_same_doc_takes_lexicon_gender(standard_lexicon):
    doc = _smith_doc(with_john_smith=True)

    assert _hobbs_features(doc, 7, 8, 7, entity=True).gender == {"Fem"}
    assert _hobbs_features(doc, 10, 11, 10, entity=True).gender == {"Fem"}


def test_hobbs_full_name_takes_first_name_gender(standard_lexicon):
    doc = _smith_doc(with_john_smith=True)

    assert _hobbs_features(doc, 0, 2, 1, entity=True).gender == {"Masc"}


def test_hobbs_bare_surname_without_full_name_takes_lexicon_gender(standard_lexicon):
    doc = _smith_doc(with_john_smith=False)

    feats = _hobbs_features(doc, 0, 1, 0, entity=True)

    assert feats.gender == {"Masc"}
    assert feats.animacy == "animate"


def test_ranker_bare_surname_after_full_name_leaves_gender_idx_zero(standard_lexicon):
    doc = _smith_doc(with_john_smith=True)

    assert _ranker_gender(_entity(doc, 4, 5)) == 0


def test_ranker_bare_given_name_in_same_doc_takes_lexicon_gender(standard_lexicon):
    doc = _smith_doc(with_john_smith=True)

    assert _ranker_gender(_entity(doc, 7, 8)) == FEM
    assert _ranker_gender(_entity(doc, 10, 11)) == FEM


def test_ranker_full_name_takes_first_name_gender(standard_lexicon):
    doc = _smith_doc(with_john_smith=True)

    assert _ranker_gender(_entity(doc, 0, 2)) == MASC


def test_ranker_bare_surname_without_full_name_takes_lexicon_gender(standard_lexicon):
    doc = _smith_doc(with_john_smith=False)

    assert _ranker_gender(_entity(doc, 0, 1)) == MASC


def test_non_title_honorific_with_known_surname_takes_no_lexicon_gender(standard_lexicon):
    doc = _build(
        [
            [
                Tok("John", "PROPN", "NNP", "compound", 1, {Metadata.ENT_TYPE: "PERSON"}),
                Tok("Smith", "PROPN", "NNP", "nsubj", 2, {Metadata.ENT_TYPE: "PERSON"}),
                Tok("arrived", "VERB", "VBD", "ROOT"),
            ],
            [
                Tok("Dr.", "PROPN", "NNP", "compound", 1, {Metadata.ENT_TYPE: "PERSON"}),
                Tok("Smith", "PROPN", "NNP", "nsubj", 2, {Metadata.ENT_TYPE: "PERSON"}),
                Tok("left", "VERB", "VBD", "ROOT"),
            ],
        ],
        entities=[(0, 2, "PERSON"), (3, 5, "PERSON")],
    )

    assert _hobbs_features(doc, 3, 5, 4, entity=True).gender == {"Masc", "Fem"}
    assert _ranker_gender(_entity(doc, 3, 5)) == 0


def test_the_injury_never_masc_or_fem_even_when_listed_as_a_name(use_lexicon):
    use_lexicon(
        given_names={"injury": [100, 0, 0, 0]},
        heads={"injury": [118, 9, 0, 1]},
        phrases={"the injury": [100, 0, 0, 0]},
    )
    doc = _common_noun_doc("injury")

    feats = _hobbs_features(doc, 0, 2, 1)
    assert not feats.gender & {"Masc", "Fem"}
    assert _ranker_gender(_noun_chunk(doc, 0, 2)) == NEUT
    assert _ranker_gender(doc.text.tokens[1]) == NEUT


# --------------------------------------------------------------------------------------------------------------------
# AC4: helper functions in mention_gender
# --------------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("title", ["Mr", "Mr.", "MR.", "Sir", "Lord", "King", "Prince", "Father", "Fr", "Fr."])
def test_title_gender_masculine(title: str):
    doc = _titled_name_doc(title, "Okafor")
    assert _mention_gender.title_gender(doc.text.tokens[0:2]) == "Masc"


@pytest.mark.parametrize("title", ["Mrs", "Mrs.", "Ms.", "MS", "Miss", "Lady", "Madam", "Queen", "Princess"])
def test_title_gender_feminine(title: str):
    doc = _titled_name_doc(title, "Okafor")
    assert _mention_gender.title_gender(doc.text.tokens[0:2]) == "Fem"


@pytest.mark.parametrize("title", ["Dr.", "Prof.", "Rev.", "Mx."])
def test_title_gender_none_for_ungendered_honorifics(title: str):
    doc = _titled_name_doc(title, "Okafor")
    assert _mention_gender.title_gender(doc.text.tokens[0:2]) is None


def test_title_gender_none_without_title():
    doc = _person_name_doc("Okafor")
    assert _mention_gender.title_gender(doc.text.tokens[0:1]) is None
    assert _mention_gender.title_gender([]) is None


@pytest.mark.parametrize("value", ["PERSON", "person", "per"])
def test_person_surnames_from_entity_annotations(value: str):
    doc = _build(
        [
            [
                Tok("John", "PROPN", "NNP", "compound", 1),
                Tok("Smith", "PROPN", "NNP", "nsubj", 2),
                Tok("met", "VERB", "VBD", "ROOT"),
                Tok("Priya", "PROPN", "NNP", "dobj", 2),
            ]
        ],
        entities=[(0, 2, value), (3, 4, value)],
    )

    assert _mention_gender.person_surnames(doc.text) == frozenset({"smith"})


def test_person_surnames_skip_non_person_entities():
    doc = _build(
        [
            [
                Tok("Smith", "PROPN", "NNP", "compound", 1),
                Tok("Barney", "PROPN", "NNP", "nsubj", 2),
                Tok("grew", "VERB", "VBD", "ROOT"),
            ]
        ],
        entities=[(0, 2, "ORG")],
    )

    assert _mention_gender.person_surnames(doc.text) == frozenset()


def test_person_surnames_from_ent_type_runs():
    doc = _build(
        [
            [
                Tok("Ada", "PROPN", "NNP", "compound", 1, {Metadata.ENT_TYPE: "PERSON"}),
                Tok("Lovelace", "PROPN", "NNP", "nsubj", 2, {Metadata.ENT_TYPE: "PERSON"}),
                Tok("met", "VERB", "VBD", "ROOT"),
                Tok("Babbage", "PROPN", "NNP", "dobj", 2, {Metadata.ENT_TYPE: "PERSON"}),
                Tok("in", "ADP", "IN", "prep", 2),
                Tok("New", "PROPN", "NNP", "compound", 6, {Metadata.ENT_TYPE: "GPE"}),
                Tok("York", "PROPN", "NNP", "pobj", 4, {Metadata.ENT_TYPE: "GPE"}),
            ]
        ]
    )

    assert _mention_gender.person_surnames(doc.text) == frozenset({"lovelace"})


def test_person_surnames_empty_without_people():
    doc = _common_noun_doc("injury")
    assert _mention_gender.person_surnames(doc.text) == frozenset()


def test_lexicon_gender_proper_name(standard_lexicon):
    doc = _person_name_doc("Priya")
    tokens = doc.text.tokens[0:1]

    info = _mention_gender.lexicon_gender(tokens, tokens[0], proper=True, doc_text=doc.text)

    assert info == GenderInfo(gender=frozenset({"Fem"}), number="Sing", animate=True)


def test_lexicon_gender_proper_name_strips_honorifics(standard_lexicon):
    doc = _titled_name_doc("Dr.", "Boris")
    tokens = doc.text.tokens[0:2]

    info = _mention_gender.lexicon_gender(tokens, tokens[1], proper=True, doc_text=doc.text)

    assert info is not None
    assert info.gender == frozenset({"Masc"})


def test_lexicon_gender_proper_known_surname_is_none(standard_lexicon):
    doc = _smith_doc(with_john_smith=True)
    tokens = doc.text.tokens[4:5]

    assert _mention_gender.lexicon_gender(tokens, tokens[0], proper=True, doc_text=doc.text) is None


def test_lexicon_gender_proper_multi_token_name_still_looked_up(standard_lexicon):
    doc = _smith_doc(with_john_smith=True)
    tokens = doc.text.tokens[0:2]

    info = _mention_gender.lexicon_gender(tokens, tokens[1], proper=True, doc_text=doc.text)

    assert info is not None
    assert info.gender == frozenset({"Masc"})


def test_lexicon_gender_proper_unknown_is_none(standard_lexicon):
    doc = _person_name_doc("Zzqx")
    tokens = doc.text.tokens[0:1]

    assert _mention_gender.lexicon_gender(tokens, tokens[0], proper=True, doc_text=doc.text) is None


def test_lexicon_gender_common_uses_compound_phrase(standard_lexicon):
    doc = _build(
        [
            [
                Tok("the", "DET", "DT", "det", 2),
                Tok("police", "NOUN", "NN", "compound", 2),
                Tok("officer", "NOUN", "NN", "nsubj", 3),
                Tok("arrived", "VERB", "VBD", "ROOT"),
            ]
        ]
    )
    tokens = doc.text.tokens[0:3]

    info = _mention_gender.lexicon_gender(tokens, tokens[2], proper=False, doc_text=doc.text)

    assert info == GenderInfo(gender=frozenset({"Fem"}), number="Sing", animate=True)


def test_lexicon_gender_common_head_without_phrase(standard_lexicon):
    doc = _common_noun_doc("officer")
    tokens = doc.text.tokens[0:2]

    info = _mention_gender.lexicon_gender(tokens, tokens[1], proper=False, doc_text=doc.text)

    assert info is not None
    assert info.gender == frozenset({"Masc"})


def test_lexicon_gender_common_non_person_is_neuter(standard_lexicon):
    doc = _common_noun_doc("injury")
    tokens = doc.text.tokens[0:2]

    info = _mention_gender.lexicon_gender(tokens, tokens[1], proper=False, doc_text=doc.text)

    assert info == GenderInfo(gender=frozenset({"Neut"}), number="Sing", animate=False)


def test_lexicon_gender_common_never_uses_given_names(use_lexicon):
    use_lexicon(given_names={"zzqxthing": [100, 0, 0, 0]})
    doc = _common_noun_doc("zzqxthing")
    tokens = doc.text.tokens[0:2]

    assert _mention_gender.lexicon_gender(tokens, tokens[1], proper=False, doc_text=doc.text) is None


# --------------------------------------------------------------------------------------------------------------------
# AC4 (review findings): surname exemption computed once per document, never stale
# --------------------------------------------------------------------------------------------------------------------


def _count_entity_scans(monkeypatch: pytest.MonkeyPatch, text: Text) -> list[int]:
    """Spy on ``Text.annotations_of_type(ENTITY)`` for ``text``; returns a one-element counter list."""
    calls = [0]
    original = Text.annotations_of_type

    def spy(self: Text, annotation_type: str) -> list[TextAnnotation]:
        if self is text and annotation_type == AnnotationTypes.ENTITY:
            calls[0] += 1
        return original(self, annotation_type)

    monkeypatch.setattr(Text, "annotations_of_type", spy)
    return calls


def test_lexicon_gender_scans_document_entities_at_most_once(standard_lexicon, monkeypatch: pytest.MonkeyPatch):
    doc = _smith_doc(with_john_smith=True)
    calls = _count_entity_scans(monkeypatch, doc.text)
    smith = doc.text.tokens[4:5]
    priya = doc.text.tokens[7:8]
    mary = doc.text.tokens[10:11]

    results = []
    for _ in range(20):
        for tokens in (smith, priya, mary):
            results.append(_mention_gender.lexicon_gender(tokens, tokens[0], proper=True, doc_text=doc.text))

    assert results[0] is None
    assert results[1] is not None and results[1].gender == frozenset({"Fem"})
    assert results[2] is not None and results[2].gender == frozenset({"Fem"})
    assert results[3:] == results[:3] * 19
    assert calls[0] <= 1


def test_lexicon_gender_sees_person_entity_added_after_first_lookup(use_lexicon):
    use_lexicon(given_names={"lovelace": [0, 50, 0, 0], "ada": [0, 100, 0, 0]})
    doc = _build(
        [
            [
                Tok("Ada", "PROPN", "NNP", "compound", 1),
                Tok("Lovelace", "PROPN", "NNP", "nsubj", 2),
                Tok("arrived", "VERB", "VBD", "ROOT"),
                Tok(".", "PUNCT", ".", "punct", 2),
            ],
            [
                Tok("Lovelace", "PROPN", "NNP", "nsubj", 1),
                Tok("left", "VERB", "VBD", "ROOT"),
                Tok(".", "PUNCT", ".", "punct", 1),
            ],
        ],
    )
    bare = doc.text.tokens[4:5]

    before = _mention_gender.lexicon_gender(bare, bare[0], proper=True, doc_text=doc.text)
    assert before is not None
    assert before.gender == frozenset({"Fem"})
    assert _mention_gender.person_surnames(doc.text) == frozenset()

    doc.text.add_annotation(
        start=0,
        end=2,
        type_=AnnotationTypes.ENTITY,
        value="PERSON",
        content="Ada Lovelace",
        source="ner",
        sentence_index=0,
    )

    assert _mention_gender.person_surnames(doc.text) == frozenset({"lovelace"})
    assert _mention_gender.lexicon_gender(bare, bare[0], proper=True, doc_text=doc.text) is None


# --------------------------------------------------------------------------------------------------------------------
# AC3 (review findings): ranker precedence -- morphology and number beat titles
# --------------------------------------------------------------------------------------------------------------------


def _titled_name_doc_with_head_meta(title: str, name: str, **head_meta: Any) -> Document:
    return _build(
        [
            [
                Tok(title, "PROPN", "NNP", "compound", 1, {Metadata.ENT_TYPE: "PERSON"}),
                Tok(name, "PROPN", "NNP", "nsubj", 2, {Metadata.ENT_TYPE: "PERSON", **head_meta}),
                Tok("left", "VERB", "VBD", "ROOT"),
                Tok(".", "PUNCT", ".", "punct", 2),
            ]
        ],
        entities=[(0, 2, "PERSON")],
    )


def test_ranker_morph_gender_on_head_beats_title(standard_lexicon):
    doc = _titled_name_doc_with_head_meta("Mr.", "Okafor", **{Metadata.GENDER: "Fem"})

    assert _ranker_gender(_entity(doc, 0, 2)) == FEM


def test_ranker_plural_number_beats_title(standard_lexicon):
    doc = _titled_name_doc_with_head_meta("Mrs.", "Okafor", **{Metadata.NUMBER: "Plur"})

    assert _ranker_gender(_entity(doc, 0, 2)) == PLUR


# --------------------------------------------------------------------------------------------------------------------
# Story 123 AC3: given names take their gender from the bundled lexicon, so titles are no longer overridden
# --------------------------------------------------------------------------------------------------------------------


@pytest.fixture
def bundled_lexicon(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> GenderLexicon:
    """The real lexicon backed by the bundled gender data, with ``config.root_dir`` on an empty directory."""
    monkeypatch.setattr(config, "root_dir", tmp_path)
    lex = GenderLexicon()
    monkeypatch.setattr(_mention_gender, "get_gender_lexicon", lambda: lex)
    return lex


def test_story123_mrs_jordan_is_feminine_from_title(bundled_lexicon):
    doc = _titled_name_doc("Mrs.", "Jordan")

    feats = _hobbs_features(doc, 0, 2, 1, entity=True)

    assert feats.gender == {"Fem"}
    assert feats.animacy == "animate"


def test_story123_bare_jordan_is_ambiguous_from_lexicon(bundled_lexicon):
    doc = _person_name_doc("Jordan")

    feats = _hobbs_features(doc, 0, 1, 0, entity=True)

    assert feats.gender == {"Masc", "Fem"}
    assert feats.animacy == "animate"


class _SpyLexicon:
    """Delegates to a real lexicon and records every ``lookup_name`` call and its result."""

    def __init__(self, inner: GenderLexicon) -> None:
        self.inner = inner
        self.name_calls: list[tuple[str, GenderInfo | None]] = []

    def lookup_name(self, text: str) -> GenderInfo | None:
        info = self.inner.lookup_name(text)
        self.name_calls.append((text, info))
        return info

    def lookup_noun(self, head: str, phrase: str | None = None) -> GenderInfo | None:
        return self.inner.lookup_noun(head, phrase=phrase)


def test_story123_bare_jordan_gender_comes_from_bundled_lexicon_lookup(
    bundled_lexicon: GenderLexicon, monkeypatch: pytest.MonkeyPatch
):
    """The ambiguous Jordan gender is the lexicon's answer, not the animate-name fallback that bypasses it."""
    spy = _SpyLexicon(bundled_lexicon)
    monkeypatch.setattr(_mention_gender, "get_gender_lexicon", lambda: spy)
    doc = _person_name_doc("Jordan")

    feats = _hobbs_features(doc, 0, 1, 0, entity=True)

    assert [text for text, _ in spy.name_calls] == ["Jordan"]
    info = spy.name_calls[0][1]
    assert info is not None
    assert info.gender == frozenset({"Masc", "Fem"})
    assert info.animate is True
    assert feats.gender == set(info.gender)
    assert feats.animacy == "animate"


@pytest.mark.parametrize("noun", ["mason", "Mason"])
def test_story123_the_mason_is_animate_from_bundled_lexicon(bundled_lexicon: GenderLexicon, noun: str):
    """``mason`` left the Hobbs word lists but is still a person noun, so ``the mason`` stays animate."""
    doc = _common_noun_doc(noun)

    feats = _hobbs_features(doc, 0, 2, 1)

    assert feats.animacy == "animate"
    assert feats.gender != {"Neut"}
    assert feats.gender
    assert feats.gender <= {"Masc", "Fem"}


@pytest.mark.parametrize(("name", "expected"), [("Mary", {"Fem"}), ("John", {"Masc"})])
def test_story123_common_given_names_keep_gender_from_bundled_lexicon(bundled_lexicon, name: str, expected: set[str]):
    doc = _person_name_doc(name)

    feats = _hobbs_features(doc, 0, 1, 0, entity=True)

    assert feats.gender == expected
    assert feats.animacy == "animate"


@pytest.mark.parametrize("name", ["Mary", "John", "Jordan"])
def test_story123_given_names_are_not_hardcoded(name: str):
    """With the default empty lexicon, a given name has no gender of its own: it comes only from the lexicon."""
    doc = _person_name_doc(name)

    feats = _hobbs_features(doc, 0, 1, 0, entity=True)

    assert feats.gender == {"Masc", "Fem"}
    assert feats.animacy == "animate"


# --------------------------------------------------------------------------------------------------------------------
# Story 124 AC3: group-of-people nouns are collective in Hobbs, so both ``it`` and ``they`` agree with them
# --------------------------------------------------------------------------------------------------------------------


def _use_group_lexicon(monkeypatch: pytest.MonkeyPatch) -> GenderLexicon:
    """An in-memory lexicon where ``band`` is male-skewed in ``heads`` but listed as a group noun."""
    lex = GenderLexicon(
        data={
            "given_names": {},
            "heads": {"band": [120, 10, 0, 2], "injury": [0, 0, 40, 0], "surgeon": [0, 40, 0, 0]},
            "phrases": {"girl band": [0, 80, 0, 0]},
        },
        person_nouns=("surgeon",),
        group_nouns=("band", "crew"),
    )
    monkeypatch.setattr(_mention_gender, "get_gender_lexicon", lambda: lex)
    return lex


def _pronoun(word: str) -> MentionFeatures:
    doc = _build([[Tok(word, "PRON", "PRP", "nsubj", 1), Tok("left", "VERB", "VBD", "ROOT")]])
    return _hobbs_features(doc, 0, 1, 0)


def test_story124_hobbs_group_noun_is_collective_any_number(monkeypatch: pytest.MonkeyPatch):
    _use_group_lexicon(monkeypatch)
    doc = _common_noun_doc("band")

    feats = _hobbs_features(doc, 0, 2, 1)

    assert feats.animacy == "collective"
    assert feats.number == "any"
    assert feats.gender == {"Neut"}


def test_story124_hobbs_group_noun_without_heads_entry_is_collective(monkeypatch: pytest.MonkeyPatch):
    _use_group_lexicon(monkeypatch)
    doc = _common_noun_doc("crew")

    feats = _hobbs_features(doc, 0, 2, 1)

    assert feats.animacy == "collective"
    assert feats.number == "any"
    assert feats.gender == {"Neut"}


def test_story124_hobbs_group_noun_with_gendered_compound_stays_collective(monkeypatch: pytest.MonkeyPatch):
    _use_group_lexicon(monkeypatch)
    doc = _build(
        [
            [
                Tok("the", "DET", "DT", "det", 2),
                Tok("girl", "NOUN", "NN", "compound", 2),
                Tok("band", "NOUN", "NN", "nsubj", 3),
                Tok("arrived", "VERB", "VBD", "ROOT"),
            ]
        ]
    )

    feats = _hobbs_features(doc, 0, 3, 2)

    assert feats.animacy == "collective"
    assert feats.number == "any"
    assert feats.gender == {"Neut"}


@pytest.mark.parametrize("pronoun", ["it", "they", "them", "its", "their"])
def test_story124_it_and_they_both_agree_with_the_band(monkeypatch: pytest.MonkeyPatch, pronoun: str):
    _use_group_lexicon(monkeypatch)
    band = _hobbs_features(_common_noun_doc("band"), 0, 2, 1)

    assert check_agreement(_pronoun(pronoun), band)


@pytest.mark.parametrize("pronoun", ["he", "she"])
def test_story124_gendered_animate_pronouns_do_not_agree_with_the_band(monkeypatch: pytest.MonkeyPatch, pronoun: str):
    _use_group_lexicon(monkeypatch)
    band = _hobbs_features(_common_noun_doc("band"), 0, 2, 1)

    assert not check_agreement(_pronoun(pronoun), band)


def test_story124_the_injury_stays_inanimate_singular(monkeypatch: pytest.MonkeyPatch):
    _use_group_lexicon(monkeypatch)
    injury = _hobbs_features(_common_noun_doc("injury"), 0, 2, 1)

    assert injury.animacy == "inanimate"
    assert injury.number == "Sing"
    assert injury.gender == {"Neut"}
    assert check_agreement(_pronoun("it"), injury)
    assert not check_agreement(_pronoun("they"), injury)


def test_story124_person_noun_is_not_collective(monkeypatch: pytest.MonkeyPatch):
    _use_group_lexicon(monkeypatch)
    feats = _hobbs_features(_common_noun_doc("surgeon"), 0, 2, 1)

    assert feats.animacy == "animate"
    assert feats.gender == {"Fem"}
    assert feats.number == "Sing"


def test_story124_band_is_inanimate_when_not_a_group_noun(monkeypatch: pytest.MonkeyPatch):
    lex = GenderLexicon(
        data={"given_names": {}, "heads": {"band": [120, 10, 0, 2]}, "phrases": {}},
        person_nouns=(),
        group_nouns=(),
    )
    monkeypatch.setattr(_mention_gender, "get_gender_lexicon", lambda: lex)

    feats = _hobbs_features(_common_noun_doc("band"), 0, 2, 1)

    assert feats.animacy == "inanimate"
    assert feats.number == "Sing"
    assert not check_agreement(_pronoun("they"), feats)


@pytest.mark.parametrize("noun", ["band", "team", "crew", "family", "audience"])
def test_story124_bundled_group_nouns_are_collective_in_hobbs(bundled_lexicon: GenderLexicon, noun: str):
    feats = _hobbs_features(_common_noun_doc(noun), 0, 2, 1)

    assert feats.animacy == "collective"
    assert feats.number == "any"
    assert check_agreement(_pronoun("they"), feats)
    assert check_agreement(_pronoun("it"), feats)


def test_story124_bundled_the_injury_stays_inanimate(bundled_lexicon: GenderLexicon):
    feats = _hobbs_features(_common_noun_doc("injury"), 0, 2, 1)

    assert feats.animacy == "inanimate"
    assert feats.number == "Sing"
    assert not check_agreement(_pronoun("they"), feats)
