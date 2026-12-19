"""Story 130 (AC1, AC2, AC3, AC6): the mention features nominal anaphors need, from ``create_coref_mention``.

Interface under test (approved design, ``_coref_ranker.py`` (now ``ranker.py``) and ``nominal_classes.py``; since story
138 the names are public from those modules and the ``lang3s.nlp.pipeline.coref`` package re-exports nothing):

- ``DETERMINER_MAP = {"proper": 1, "definite": 2, "demonstrative": 3, "possessive": 4, "indefinite": 5, "bare": 6}``
  (0 is unknown) and feature key ``det_idx``. English rules on the mention's head: a ``PROPN`` head is proper, a
  ``PRON`` head unknown; otherwise the head's dependents (tokens whose ``Metadata.HEAD`` is the head's start) decide,
  in precedence order: a ``poss``/``nmod:poss`` dependent or a ``PRP$`` possessive pronoun is possessive, a determiner
  ``this``/``that``/``these``/``those`` demonstrative, ``the`` definite, ``a``/``an``/``another``/``some``/``any``
  indefinite, and none of them bare. A document in another language gets 0.
- ``NUMBER_MAP = {"Sing": 1, "Plur": 2}`` (0 is unknown) from the head's ``Metadata.NUMBER``, feature key
  ``number_idx``; ``gender_idx`` keeps its own rules.
- A non-entity mention whose common-noun head lemma is listed in the nominal classes gets ``NER_MAP[class]`` as its
  ``ner_idx`` (``nominal_classes.nominal_class(lemma)``, which reads ``nominal_classes.load_nominal_classes()``
  through its module-level name, so tests patch that loader with an in-memory list). Entity mentions keep their NER
  type, and ``gender_idx`` is computed from the NER index before the nominal class is applied.
- Feature key ``head_emb``: the head token's embedding as a float32 tensor next to the span mean ``emb`` (the span
  embedding when the head token has none). Cluster-enriched candidate features (``iter_anaphor_examples``) use the
  canonical mention's ``head_emb``, and ``batch_anaphor_examples`` batches ``det_idx``, ``number_idx`` (1-D long)
  and ``head_emb`` (2-D float32) for both sides.

Documents are hand-built (no spaCy model) with one-hot token embeddings, and the gender lexicon is a tiny in-memory
one. Nothing is downloaded and no GPU is used. The new names are imported inside each test, so their absence fails
each test rather than collection.
"""

from __future__ import annotations

import importlib
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field
from typing import Any

import numpy as np
import pytest
import torch

from lang3s.core import config
from lang3s.nlp.pipeline.coref import mention_gender as _mention_gender
from lang3s.nlp.pipeline.coref.gender_lexicon import GenderLexicon
from lang3s.nlp.pipeline.coref.ranker import GENDER_ANIMACY_MAP, NER_MAP, create_coref_mention
from lang3s.nlp.pipeline.coref.sieve_mentions import extract_sieve_mentions
from lang3s.nlp.pipeline.coref.sieve_passes import exact_string_match
from lang3s.nlp.pipeline.coref.sieve_state import CorefState
from lang3s.nlp.schema import AnnotationTypes, Document, Metadata, TextAnnotation

DIM = config.semantic_embedding_dimension
NOMINAL_CLASSES_MODULE = "lang3s.nlp.pipeline.coref.nominal_classes"

PROPER, DEFINITE, DEMONSTRATIVE, POSSESSIVE, INDEFINITE, BARE, UNKNOWN = 1, 2, 3, 4, 5, 6, 0
SING, PLUR = 1, 2

# In-memory nominal classes (never the bundled file).
TEST_CLASSES = {
    "company": "organization",
    "city": "geo_political_entity",
    "teacher": "person",
    "river": "location",
    "airport": "facility",
    "smartphone": "product",
}


def _det_map() -> dict[str, int]:
    from lang3s.nlp.pipeline.coref.ranker import DETERMINER_MAP

    return DETERMINER_MAP


def _number_map() -> dict[str, int]:
    from lang3s.nlp.pipeline.coref.ranker import NUMBER_MAP

    return NUMBER_MAP


# --------------------------------------------------------------------------------------------------------------------
# Hand-built single-sentence documents
# --------------------------------------------------------------------------------------------------------------------


@dataclass
class Tok:
    """A token spec; ``head`` is a sentence index (``None``: its own head), ``lemma`` defaults to the lowercase text."""

    text: str
    pos: str
    tag: str
    dep: str
    head: int | None
    lemma: str | None = None
    meta: dict[str, Any] = field(default_factory=dict)


def _one_hot(i: int) -> np.ndarray:
    vec = np.zeros(DIM, dtype=np.float32)
    vec[i] = 1.0
    return vec


# Tokens only hold a weak reference to their Document, so keep every built document alive for the whole test.
_LIVE_DOCUMENTS: list[Document] = []


def _doc(toks: Sequence[Tok], *, language: str = "en", token_embeddings: bool = True) -> Document:
    text = " ".join(t.text for t in toks)
    doc = Document.create_text_document(
        document_id="doc-nominal-features",
        document_title="Nominal features",
        text_content=text,
        document_metadata={"language": language},
    )
    doc.text.add_annotation(
        start=0,
        end=len(toks),
        type_=AnnotationTypes.SENTENCE,
        value="sentence",
        content=text,
        source="core",
        sentence_index=0,
    )
    char = 0
    for idx, t in enumerate(toks):
        metadata: dict[str, Any] = {
            Metadata.TAG: t.tag,
            Metadata.RELATION: t.dep,
            Metadata.HEAD: idx if t.head is None else t.head,
            Metadata.LEMMA: t.lemma if t.lemma is not None else t.text.lower(),
            Metadata.START_CHAR: char,
            Metadata.END_CHAR: char + len(t.text),
            **t.meta,
        }
        doc.text.add_annotation(
            start=idx,
            end=idx + 1,
            type_=AnnotationTypes.TOKEN,
            value=t.pos,
            content=t.text,
            source="core",
            sentence_index=0,
            metadata_json=metadata,
            embedding=_one_hot(idx) if token_embeddings else None,
        )
        char += len(t.text) + 1
    _LIVE_DOCUMENTS.append(doc)
    return doc


def _span(doc: Document, start: int, end: int, *, entity: str | None = None) -> TextAnnotation:
    """A noun chunk over ``[start, end)``, or an entity with value ``entity``, with the mean token embedding."""
    tokens = doc.text.tokens[start:end]
    return doc.text.add_annotation(
        start=start,
        end=end,
        type_=AnnotationTypes.NOUN_CHUNK if entity is None else AnnotationTypes.ENTITY,
        value="NP" if entity is None else entity,
        content=" ".join(t.content for t in tokens),
        source="core" if entity is None else "ner",
        sentence_index=0,
        embedding=np.mean([_one_hot(i) for i in range(start, end)], axis=0).astype(np.float32),
    )


SING_META = {Metadata.NUMBER: "Sing"}
PLUR_META = {Metadata.NUMBER: "Plur"}


def _det_noun(det: Tok | None, noun: str = "company", *, noun_meta: dict[str, Any] | None = None) -> list[Tok]:
    """``[<det>] <noun> grew .`` with the noun (NOUN, nsubj of ``grew``) as the mention head."""
    toks: list[Tok] = []
    noun_idx = 0 if det is None else 1
    if det is not None:
        det.head = noun_idx
        toks.append(det)
    meta = dict(SING_META if noun_meta is None else noun_meta)
    toks.append(
        Tok(noun, "NOUN", "NN" if meta.get(Metadata.NUMBER) != "Plur" else "NNS", "nsubj", noun_idx + 1, meta=meta)
    )
    toks.append(Tok("grew", "VERB", "VBD", "ROOT", None))
    toks.append(Tok(".", "PUNCT", ".", "punct", noun_idx + 1))
    return toks


def _features_of(toks: Sequence[Tok], start: int, end: int, *, entity: str | None = None, **kwargs: Any) -> dict:
    doc = _doc(toks, **kwargs)
    return create_coref_mention(_span(doc, start, end, entity=entity))


def DET(text: str) -> Tok:  # noqa: N802 - reads like a constructor
    return Tok(text, "DET", "DT", "det", None)


@pytest.fixture(autouse=True)
def lexicon(monkeypatch: pytest.MonkeyPatch) -> Iterator[GenderLexicon]:
    """A tiny in-memory lexicon so the bundled gender data is never read."""
    lex = GenderLexicon(
        data={"given_names": {"john": [10, 0, 0, 0], "mary": [0, 10, 0, 0]}, "heads": {}, "phrases": {}},
        person_nouns=(),
        group_nouns=(),
    )
    monkeypatch.setattr(_mention_gender, "get_gender_lexicon", lambda: lex)
    yield lex
    _LIVE_DOCUMENTS.clear()


def _patch_nominal_classes(monkeypatch: pytest.MonkeyPatch, classes: dict[str, str]) -> None:
    """Replace ``nominal_classes.load_nominal_classes`` with an in-memory list.

    Before the module exists there is nothing to patch; the tests then fail on their assertions (missing behavior)
    instead of erroring in the fixture.
    """
    try:
        module = importlib.import_module(NOMINAL_CLASSES_MODULE)
    except ModuleNotFoundError:
        return
    monkeypatch.setattr(module, "load_nominal_classes", lambda path=None: dict(classes))


@pytest.fixture
def nominal_classes(monkeypatch: pytest.MonkeyPatch) -> dict[str, str]:
    """Patch the nominal-class loader with ``TEST_CLASSES`` (the bundled file is never read)."""
    _patch_nominal_classes(monkeypatch, TEST_CLASSES)
    return TEST_CLASSES


@pytest.fixture
def no_nominal_classes(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_nominal_classes(monkeypatch, {})


# ====================================================================================================================
# AC1: the determiner and number maps
# ====================================================================================================================


def test_ac1_determiner_map_is_exported_with_the_pinned_indices():
    import lang3s.nlp.pipeline.coref.ranker as ranker

    assert _det_map() == {
        "proper": 1,
        "definite": 2,
        "demonstrative": 3,
        "possessive": 4,
        "indefinite": 5,
        "bare": 6,
    }
    assert hasattr(ranker, "DETERMINER_MAP")


def test_ac1_number_map_is_exported_with_the_pinned_indices():
    import lang3s.nlp.pipeline.coref.ranker as ranker

    assert _number_map() == {"Sing": 1, "Plur": 2}
    assert hasattr(ranker, "NUMBER_MAP")


# ====================================================================================================================
# AC1: determiner classes of the story's examples
# ====================================================================================================================


def test_ac1_the_company_is_definite_and_singular(no_nominal_classes: None):
    features = _features_of(_det_noun(DET("the")), 0, 2)

    assert features["det_idx"] == _det_map()["definite"] == DEFINITE
    assert features["number_idx"] == _number_map()["Sing"] == SING


def test_ac1_this_company_is_demonstrative(no_nominal_classes: None):
    features = _features_of(_det_noun(DET("this")), 0, 2)

    assert features["det_idx"] == DEMONSTRATIVE


def test_ac1_its_company_is_possessive(no_nominal_classes: None):
    its = Tok("its", "PRON", "PRP$", "poss", None, meta={Metadata.POSS: "Yes"})

    features = _features_of(_det_noun(its), 0, 2)

    assert features["det_idx"] == POSSESSIVE


def test_ac1_a_company_is_indefinite(no_nominal_classes: None):
    features = _features_of(_det_noun(DET("a")), 0, 2)

    assert features["det_idx"] == INDEFINITE


def test_ac1_companies_is_bare_and_plural(no_nominal_classes: None):
    toks = _det_noun(None, "companies", noun_meta=PLUR_META)
    toks[0].lemma = "company"

    features = _features_of(toks, 0, 1)

    assert features["det_idx"] == BARE
    assert features["number_idx"] == PLUR


def test_ac1_acme_is_proper(no_nominal_classes: None):
    toks = [
        Tok("Acme", "PROPN", "NNP", "nsubj", 1, meta={**SING_META, Metadata.ENT_TYPE: "ORG"}),
        Tok("grew", "VERB", "VBD", "ROOT", None),
        Tok(".", "PUNCT", ".", "punct", 1),
    ]

    features = _features_of(toks, 0, 1, entity="ORG")

    assert features["det_idx"] == PROPER
    assert features["number_idx"] == SING


def test_ac1_the_story_examples_each_get_a_different_class(no_nominal_classes: None):
    """The six story examples cover all six determiner classes."""
    its = Tok("its", "PRON", "PRP$", "poss", None)
    plural = _det_noun(None, "companies", noun_meta=PLUR_META)
    acme = [Tok("Acme", "PROPN", "NNP", "nsubj", 1), Tok("grew", "VERB", "VBD", "ROOT", None)]
    got = {
        "the company": _features_of(_det_noun(DET("the")), 0, 2)["det_idx"],
        "this company": _features_of(_det_noun(DET("this")), 0, 2)["det_idx"],
        "its company": _features_of(_det_noun(its), 0, 2)["det_idx"],
        "a company": _features_of(_det_noun(DET("a")), 0, 2)["det_idx"],
        "companies": _features_of(plural, 0, 1)["det_idx"],
        "Acme": _features_of(acme, 0, 1)["det_idx"],
    }

    assert got == {
        "the company": DEFINITE,
        "this company": DEMONSTRATIVE,
        "its company": POSSESSIVE,
        "a company": INDEFINITE,
        "companies": BARE,
        "Acme": PROPER,
    }


# ====================================================================================================================
# AC1: determiner rule details
# ====================================================================================================================


@pytest.mark.parametrize("word", ["this", "that", "these", "those", "This", "THAT"])
def test_ac1_every_demonstrative_determiner_is_demonstrative(word: str, no_nominal_classes: None):
    det = DET(word)
    det.lemma = word.lower()

    assert _features_of(_det_noun(det), 0, 2)["det_idx"] == DEMONSTRATIVE


@pytest.mark.parametrize("word", ["a", "an", "another", "some", "any", "A", "An"])
def test_ac1_every_indefinite_determiner_is_indefinite(word: str, no_nominal_classes: None):
    det = DET(word)
    det.lemma = word.lower()

    assert _features_of(_det_noun(det), 0, 2)["det_idx"] == INDEFINITE


def test_ac1_capitalized_the_is_definite(no_nominal_classes: None):
    det = DET("The")
    det.lemma = "the"

    assert _features_of(_det_noun(det), 0, 2)["det_idx"] == DEFINITE


def test_ac1_nmod_poss_dependent_is_possessive(no_nominal_classes: None):
    its = Tok("its", "PRON", "PRP$", "nmod:poss", None)

    assert _features_of(_det_noun(its), 0, 2)["det_idx"] == POSSESSIVE


def test_ac1_possessive_pronoun_tag_without_a_poss_relation_is_possessive(no_nominal_classes: None):
    """``their company`` parsed with the possessive attached as ``det``: the ``PRP$`` tag decides."""
    their = Tok("their", "PRON", "PRP$", "det", None)

    assert _features_of(_det_noun(their), 0, 2)["det_idx"] == POSSESSIVE


def test_ac1_noun_possessor_is_possessive(no_nominal_classes: None):
    """``Apple 's company grew .``: ``Apple`` is a ``poss`` dependent of ``company``."""
    toks = [
        Tok("Apple", "PROPN", "NNP", "poss", 2),
        Tok("'s", "PART", "POS", "case", 0),
        Tok("company", "NOUN", "NN", "nsubj", 3, meta=dict(SING_META)),
        Tok("grew", "VERB", "VBD", "ROOT", None),
        Tok(".", "PUNCT", ".", "punct", 3),
    ]

    assert _features_of(toks, 0, 3)["det_idx"] == POSSESSIVE


def test_ac1_possessive_takes_precedence_over_a_determiner(no_nominal_classes: None):
    """``the its company`` (a possessive and ``the`` both on the head): possessive comes first."""
    toks = [
        Tok("the", "DET", "DT", "det", 2),
        Tok("its", "PRON", "PRP$", "poss", 2),
        Tok("company", "NOUN", "NN", "nsubj", 3, meta=dict(SING_META)),
        Tok("grew", "VERB", "VBD", "ROOT", None),
        Tok(".", "PUNCT", ".", "punct", 3),
    ]

    assert _features_of(toks, 0, 3)["det_idx"] == POSSESSIVE


def test_ac1_adjectives_alone_leave_a_noun_bare(no_nominal_classes: None):
    """``big companies grew .``: an ``amod`` dependent is no determiner."""
    toks = [
        Tok("big", "ADJ", "JJ", "amod", 1),
        Tok("companies", "NOUN", "NNS", "nsubj", 2, lemma="company", meta=dict(PLUR_META)),
        Tok("grew", "VERB", "VBD", "ROOT", None),
        Tok(".", "PUNCT", ".", "punct", 2),
    ]

    assert _features_of(toks, 0, 2)["det_idx"] == BARE


def test_ac1_only_the_heads_own_dependents_count(no_nominal_classes: None):
    """``the chief of companies grew .``: ``the`` hangs off ``chief``, so the mention ``companies`` is bare."""
    toks = [
        Tok("the", "DET", "DT", "det", 1),
        Tok("chief", "NOUN", "NN", "nsubj", 4, meta=dict(SING_META)),
        Tok("of", "ADP", "IN", "prep", 1),
        Tok("companies", "NOUN", "NNS", "pobj", 2, lemma="company", meta=dict(PLUR_META)),
        Tok("grew", "VERB", "VBD", "ROOT", None),
        Tok(".", "PUNCT", ".", "punct", 4),
    ]

    assert _features_of(toks, 3, 4)["det_idx"] == BARE
    assert _features_of(toks, 0, 2)["det_idx"] == DEFINITE


def test_ac1_proper_noun_head_is_proper_even_with_a_determiner(no_nominal_classes: None):
    """``the Netherlands grew .``: a ``PROPN`` head is proper whatever its determiner."""
    toks = [
        Tok("the", "DET", "DT", "det", 1),
        Tok("Netherlands", "PROPN", "NNP", "nsubj", 2),
        Tok("grew", "VERB", "VBD", "ROOT", None),
        Tok(".", "PUNCT", ".", "punct", 2),
    ]

    assert _features_of(toks, 0, 2, entity="GPE")["det_idx"] == PROPER


def test_ac1_pronoun_head_is_unknown(no_nominal_classes: None):
    toks = [
        Tok("It", "PRON", "PRP", "nsubj", 1, lemma="it", meta={Metadata.NUMBER: "Sing"}),
        Tok("grew", "VERB", "VBD", "ROOT", None),
        Tok(".", "PUNCT", ".", "punct", 1),
    ]

    features = create_coref_mention(_doc(toks).text.tokens[0])

    assert features["det_idx"] == UNKNOWN


@pytest.mark.parametrize("language", ["es", "de", "fr"])
def test_ac1_non_english_document_gets_unknown_determiner_class(language: str, no_nominal_classes: None):
    """``la empresa`` with ``la`` tagged like an English definite determiner: still unknown outside English."""
    det = DET("the")
    features = _features_of(_det_noun(det, "empresa"), 0, 2, language=language)

    assert features["det_idx"] == UNKNOWN


def test_ac1_non_english_proper_noun_is_unknown_too(no_nominal_classes: None):
    toks = [Tok("Acme", "PROPN", "NNP", "nsubj", 1), Tok("creció", "VERB", "VBD", "ROOT", None)]

    assert _features_of(toks, 0, 1, entity="ORG", language="es")["det_idx"] == UNKNOWN


def test_ac1_number_without_a_number_tag_is_unknown(no_nominal_classes: None):
    features = _features_of(_det_noun(DET("the"), noun_meta={}), 0, 2)

    assert features["number_idx"] == UNKNOWN


def test_ac1_unrecognized_number_value_is_unknown(no_nominal_classes: None):
    features = _features_of(_det_noun(DET("the"), noun_meta={Metadata.NUMBER: "Dual"}), 0, 2)

    assert features["number_idx"] == UNKNOWN


def test_ac1_number_index_is_separate_from_gender_index(no_nominal_classes: None):
    """``companies``: number is Plur (2) while gender keeps its own Plur value (4); a masculine singular head keeps
    ``Masc`` gender and ``Sing`` number."""
    plural = _features_of(_det_noun(None, "companies", noun_meta=PLUR_META), 0, 1)
    john = _features_of(
        [
            Tok("John", "PROPN", "NNP", "nsubj", 1, meta={Metadata.NUMBER: "Sing", Metadata.GENDER: "Masc"}),
            Tok("grew", "VERB", "VBD", "ROOT", None),
        ],
        0,
        1,
        entity="PERSON",
    )

    assert plural["number_idx"] == PLUR
    assert plural["gender_idx"] == GENDER_ANIMACY_MAP["Plur"]
    assert john["number_idx"] == SING
    assert john["gender_idx"] == GENDER_ANIMACY_MAP["Masc"]


def test_ac1_number_is_read_in_other_languages_too(no_nominal_classes: None):
    features = _features_of(_det_noun(DET("la"), "empresa"), 0, 2, language="es")

    assert features["number_idx"] == SING


def test_ac1_existing_feature_keys_are_kept(no_nominal_classes: None):
    features = _features_of(_det_noun(DET("the")), 0, 2)

    for key in ("emb", "text", "id", "type", "cleaned", "value", "pos_idx", "ner_idx", "gender_idx"):
        assert key in features, key
    assert {"det_idx", "number_idx", "head_emb"} <= set(features)
    assert isinstance(features["det_idx"], int)
    assert isinstance(features["number_idx"], int)


# ====================================================================================================================
# AC2: nominal classes as ner_idx of non-entity mentions
# ====================================================================================================================


def test_ac2_the_company_is_an_organization(nominal_classes: dict[str, str]):
    features = _features_of(_det_noun(DET("the")), 0, 2)

    assert features["ner_idx"] == NER_MAP["organization"]


def test_ac2_the_city_is_a_geo_political_entity(nominal_classes: dict[str, str]):
    features = _features_of(_det_noun(DET("the"), "city"), 0, 2)

    assert features["ner_idx"] == NER_MAP["geo_political_entity"]


@pytest.mark.parametrize(
    ("noun", "cls"),
    [
        ("teacher", "person"),
        ("river", "location"),
        ("airport", "facility"),
        ("smartphone", "product"),
    ],
)
def test_ac2_every_class_maps_to_its_ner_index(noun: str, cls: str, nominal_classes: dict[str, str]):
    features = _features_of(_det_noun(DET("the"), noun), 0, 2)

    assert features["ner_idx"] == NER_MAP[cls]


def test_ac2_the_lookup_uses_the_head_lemma(nominal_classes: dict[str, str]):
    """``the companies``: the plural surface form is looked up by its lemma ``company``."""
    toks = _det_noun(DET("the"), "companies", noun_meta=PLUR_META)
    toks[1].lemma = "company"

    assert _features_of(toks, 0, 2)["ner_idx"] == NER_MAP["organization"]


def test_ac2_the_lookup_uses_the_head_not_a_modifier(nominal_classes: dict[str, str]):
    """``the city council``: the head ``council`` is not listed, so the modifier ``city`` does not classify it."""
    toks = [
        Tok("the", "DET", "DT", "det", 2),
        Tok("city", "NOUN", "NN", "compound", 2, meta=dict(SING_META)),
        Tok("council", "NOUN", "NN", "nsubj", 3, meta=dict(SING_META)),
        Tok("met", "VERB", "VBD", "ROOT", None),
        Tok(".", "PUNCT", ".", "punct", 3),
    ]

    assert _features_of(toks, 0, 3)["ner_idx"] == 0


@pytest.mark.parametrize(
    ("text", "pos", "tag", "expected"),
    [
        ("Apple", "PROPN", "NNP", 0),
        ("apple", "NOUN", "NN", NER_MAP["product"]),
    ],
    ids=["propn-head-keeps-zero", "noun-head-gets-class"],
)
def test_ac2_nominal_classes_apply_only_to_common_noun_heads(
    text: str, pos: str, tag: str, expected: int, monkeypatch: pytest.MonkeyPatch, nominal_classes: dict[str, str]
):
    """``apple`` is listed as a product: an untagged ``Apple`` (``PROPN`` head) keeps ``ner_idx`` 0, while a common
    noun ``apple`` (``NOUN`` head) gets the product class."""
    _patch_nominal_classes(monkeypatch, {**nominal_classes, "apple": "product"})
    toks = [
        Tok(text, pos, tag, "nsubj", 1, lemma="apple", meta=dict(SING_META)),
        Tok("grew", "VERB", "VBD", "ROOT", None),
        Tok(".", "PUNCT", ".", "punct", 1),
    ]

    assert _features_of(toks, 0, 1)["ner_idx"] == expected


def test_ac2_an_unlisted_head_keeps_ner_index_zero(nominal_classes: dict[str, str]):
    features = _features_of(_det_noun(DET("the"), "banana"), 0, 2)

    assert features["ner_idx"] == 0


def test_ac2_without_nominal_classes_the_company_has_no_ner_index(no_nominal_classes: None):
    assert _features_of(_det_noun(DET("the")), 0, 2)["ner_idx"] == 0


def test_ac2_entity_mentions_keep_their_ner_type(nominal_classes: dict[str, str]):
    """An entity tagged ``GPE`` over ``the company`` stays a geo-political entity, not an organization."""
    features = _features_of(_det_noun(DET("the")), 0, 2, entity="GPE")

    assert features["ner_idx"] == NER_MAP["geo_political_entity"]


def test_ac2_organization_entity_stays_organization(nominal_classes: dict[str, str]):
    toks = [Tok("Acme", "PROPN", "NNP", "nsubj", 1), Tok("grew", "VERB", "VBD", "ROOT", None)]

    assert _features_of(toks, 0, 1, entity="ORG")["ner_idx"] == NER_MAP["organization"]


def test_ac2_gender_comes_from_the_ner_index_before_the_nominal_class(nominal_classes: dict[str, str]):
    """``the teacher`` is classed ``person`` (ner 1), but its gender stays the common-noun Neut it had before."""
    with_class = _features_of(_det_noun(DET("the"), "teacher"), 0, 2)

    assert with_class["ner_idx"] == NER_MAP["person"]
    assert with_class["gender_idx"] == GENDER_ANIMACY_MAP["Neut"]


def test_ac2_nominal_class_does_not_change_gender_of_any_class(
    monkeypatch: pytest.MonkeyPatch, nominal_classes: dict[str, str]
):
    nouns = ["company", "city", "teacher", "river", "airport", "smartphone", "banana"]
    with_classes = [_features_of(_det_noun(DET("the"), n), 0, 2)["gender_idx"] for n in nouns]
    _patch_nominal_classes(monkeypatch, {})
    without = [_features_of(_det_noun(DET("the"), n), 0, 2)["gender_idx"] for n in nouns]

    assert with_classes == without


# ====================================================================================================================
# AC3: the head token's embedding
# ====================================================================================================================


def test_ac3_head_embedding_is_the_head_tokens_embedding(no_nominal_classes: None):
    """``the tech giant grew .``: ``emb`` is the span mean, ``head_emb`` the one-hot of ``giant`` (token 2)."""
    toks = [
        Tok("the", "DET", "DT", "det", 2),
        Tok("tech", "NOUN", "NN", "compound", 2),
        Tok("giant", "NOUN", "NN", "nsubj", 3, meta=dict(SING_META)),
        Tok("grew", "VERB", "VBD", "ROOT", None),
        Tok(".", "PUNCT", ".", "punct", 3),
    ]

    features = _features_of(toks, 0, 3)

    head_emb = features["head_emb"]
    assert isinstance(head_emb, torch.Tensor)
    assert head_emb.dtype == torch.float32
    assert head_emb.shape == (DIM,)
    assert torch.equal(head_emb, torch.from_numpy(_one_hot(2)))
    assert torch.allclose(features["emb"], torch.from_numpy(np.mean([_one_hot(i) for i in range(3)], axis=0)))
    assert not torch.equal(features["emb"], head_emb)


def test_ac3_single_token_mention_head_embedding_is_its_own_embedding(no_nominal_classes: None):
    doc = _doc([Tok("It", "PRON", "PRP", "nsubj", 1), Tok("grew", "VERB", "VBD", "ROOT", None)])

    features = create_coref_mention(doc.text.tokens[0])

    assert torch.equal(features["head_emb"], torch.from_numpy(_one_hot(0)))


def test_ac3_float64_head_embedding_becomes_float32(no_nominal_classes: None):
    doc = _doc(_det_noun(DET("the")))
    doc.text.tokens[1].embedding = np.ones(DIM, dtype=np.float64)

    features = create_coref_mention(_span(doc, 0, 2))

    assert features["head_emb"].dtype == torch.float32
    assert torch.equal(features["head_emb"], torch.ones(DIM))


def test_ac3_head_without_an_embedding_falls_back_to_the_span_embedding(no_nominal_classes: None):
    doc = _doc(_det_noun(DET("the")), token_embeddings=False)
    span = _span(doc, 0, 2)

    features = create_coref_mention(span)

    assert torch.equal(features["head_emb"], features["emb"])


# ====================================================================================================================
# AC3: cluster-enriched candidates and the batches
# ====================================================================================================================


def _np_tokens(words: Sequence[tuple[str, str]], *, at: int, head: int, dep: str) -> list[Tok]:
    """``(text, pos)`` words at sentence index ``at``; modifiers attach to the last word, which attaches to ``head``."""
    last = at + len(words) - 1
    out: list[Tok] = []
    for i, (text, pos) in enumerate(words):
        tag = {"DET": "DT", "PROPN": "NNP", "NOUN": "NN"}[pos]
        if at + i == last:
            out.append(Tok(text, pos, tag, dep, head, meta=dict(SING_META)))
        else:
            out.append(Tok(text, pos, tag, "det" if pos == "DET" else "compound", last))
    return out


def _multi_sentence_doc(sentences: Sequence[Sequence[Tok]], entities: Sequence[tuple[int, int, str]]) -> Document:
    """Several sentences (token heads are sentence-local) with entities and noun chunks for nominal arguments."""
    flat: list[tuple[Tok, int, int]] = []
    offset = 0
    for s_idx, sent in enumerate(sentences):
        for local, t in enumerate(sent):
            flat.append((t, s_idx, offset))
        offset += len(sent)
    text = " ".join(t.text for t, _, _ in flat)
    doc = Document.create_text_document(
        document_id="doc-nominal-clusters",
        document_title="Nominal clusters",
        text_content=text,
        document_metadata={"language": "en"},
    )
    offset = 0
    char = 0
    for s_idx, sent in enumerate(sentences):
        doc.text.add_annotation(
            start=offset,
            end=offset + len(sent),
            type_=AnnotationTypes.SENTENCE,
            value="sentence",
            content=" ".join(t.text for t in sent),
            source="core",
            sentence_index=s_idx,
        )
        for local, t in enumerate(sent):
            idx = offset + local
            doc.text.add_annotation(
                start=idx,
                end=idx + 1,
                type_=AnnotationTypes.TOKEN,
                value=t.pos,
                content=t.text,
                source="core",
                sentence_index=s_idx,
                metadata_json={
                    Metadata.TAG: t.tag,
                    Metadata.RELATION: t.dep,
                    Metadata.HEAD: offset + (local if t.head is None else t.head),
                    Metadata.LEMMA: t.lemma if t.lemma is not None else t.text.lower(),
                    Metadata.START_CHAR: char,
                    Metadata.END_CHAR: char + len(t.text),
                    **t.meta,
                },
                embedding=_one_hot(idx),
            )
            char += len(t.text) + 1
        for local, t in enumerate(sent):
            if t.dep in ("nsubj", "dobj") and t.pos != "PRON":
                start = local
                while start > 0 and sent[start - 1].head == local:
                    start -= 1
                doc.text.add_annotation(
                    start=offset + start,
                    end=offset + local + 1,
                    type_=AnnotationTypes.NOUN_CHUNK,
                    value="NP",
                    content=" ".join(x.text for x in sent[start : local + 1]),
                    source="core",
                    sentence_index=s_idx,
                    embedding=np.mean([_one_hot(offset + i) for i in range(start, local + 1)], axis=0).astype(
                        np.float32
                    ),
                )
        offset += len(sent)
    sentence_of = {i: s for i, (_, s, _) in enumerate(flat)}
    for start, end, value in entities:
        doc.text.add_annotation(
            start=start,
            end=end,
            type_=AnnotationTypes.ENTITY,
            value=value,
            content=" ".join(t.text for t, _, _ in flat[start:end]),
            source="ner",
            sentence_index=sentence_of[start],
            embedding=np.mean([_one_hot(i) for i in range(start, end)], axis=0).astype(np.float32),
        )
    _LIVE_DOCUMENTS.append(doc)
    return doc


def _intrans(words: Sequence[tuple[str, str]], verb: str) -> list[Tok]:
    n = len(words)
    return [
        *_np_tokens(words, at=0, head=n, dep="nsubj"),
        Tok(verb, "VERB", "VBD", "ROOT", None),
        Tok(".", "PUNCT", ".", "punct", n),
    ]


def _trans(subject: Sequence[tuple[str, str]], obj: Sequence[tuple[str, str]], verb: str) -> list[Tok]:
    n = len(subject)
    return [
        *_np_tokens(subject, at=0, head=n, dep="nsubj"),
        Tok(verb, "VERB", "VBD", "ROOT", None),
        *_np_tokens(obj, at=n + 1, head=n, dep="dobj"),
        Tok(".", "PUNCT", ".", "punct", n),
    ]


APPLE = [("Apple", "PROPN")]
SAMSUNG = [("Samsung", "PROPN")]
ACME = [("Acme", "PROPN")]
ACME_CORP = [("Acme", "PROPN"), ("Corp", "PROPN")]
THE_TECH_GIANT = [("The", "DET"), ("tech", "NOUN"), ("giant", "NOUN")]


def _examples(state: CorefState) -> dict[tuple[int, int], Any]:
    from lang3s.nlp.pipeline.coref.neural_examples import iter_anaphor_examples

    return {(e.anaphor.start, e.anaphor.end): e for e in iter_anaphor_examples(state)}


def test_ac3_anaphor_features_carry_the_head_embedding(no_nominal_classes: None):
    """``Apple sued Samsung . The tech giant won .``: the giant's ``head_emb`` is the one-hot of ``giant`` (6)."""
    doc = _multi_sentence_doc(
        [_trans(APPLE, SAMSUNG, "sued"), _intrans(THE_TECH_GIANT, "won")], [(0, 1, "ORG"), (2, 3, "ORG")]
    )
    state = CorefState(extract_sieve_mentions(doc))

    giant = _examples(state)[(4, 7)]

    assert torch.equal(torch.as_tensor(giant.anaphor_features["head_emb"]).float(), torch.from_numpy(_one_hot(6)))


def test_ac3_cluster_candidate_uses_the_canonical_mentions_head_embedding(no_nominal_classes: None):
    """``Acme Corp spoke . Acme smiled . The tech giant grew .``: the merged cluster's canonical mention is
    ``Acme Corp`` (head ``Corp``, token 1), so the candidate's ``head_emb`` is ``Corp``'s embedding while its ``emb``
    is the members' mean."""
    doc = _multi_sentence_doc(
        [_intrans(ACME_CORP, "spoke"), _intrans(ACME, "smiled"), _intrans(THE_TECH_GIANT, "grew")],
        [(4, 5, "ORG")],
    )
    state = CorefState(extract_sieve_mentions(doc))
    assert [(m.start, m.end) for m in state.mentions] == [(0, 2), (4, 5), (7, 10)]
    assert state.merge(0, 1)
    canonical = state.cluster_of(0).canonical
    assert (canonical.start, canonical.end) == (0, 2), "precondition: Acme Corp is the canonical mention"
    assert canonical.annotation is not None

    giant = _examples(state)[(7, 10)]

    assert giant.roots == [0]
    candidate = giant.candidate_features[0]
    expected = create_coref_mention(canonical.annotation)["head_emb"]
    assert torch.equal(torch.as_tensor(candidate["head_emb"]).float(), expected.float())
    assert torch.equal(expected.float(), torch.from_numpy(_one_hot(1)))
    assert not torch.equal(torch.as_tensor(candidate["head_emb"]).float(), torch.as_tensor(candidate["emb"]).float())


def test_ac3_cluster_with_a_pronoun_canonical_uses_the_first_non_pronoun_members_head_embedding(
    no_nominal_classes: None,
):
    """``It spoke . The firm smiled . The tech giant grew .``: merged with ``It``, the cluster has no proper or entity
    mention, so its canonical mention is the earliest one, the pronoun ``It``. Pronouns carry no candidate features,
    so the candidate's ``head_emb`` falls back to the first non-pronoun member, ``The firm`` (head ``firm``,
    token 4)."""
    it_spoke = [
        Tok("It", "PRON", "PRP", "nsubj", 1, lemma="it", meta=dict(SING_META)),
        Tok("spoke", "VERB", "VBD", "ROOT", None),
        Tok(".", "PUNCT", ".", "punct", 1),
    ]
    doc = _multi_sentence_doc(
        [it_spoke, _intrans([("The", "DET"), ("firm", "NOUN")], "smiled"), _intrans(THE_TECH_GIANT, "grew")],
        [],
    )
    state = CorefState(extract_sieve_mentions(doc))
    assert [(m.start, m.end) for m in state.mentions] == [(0, 1), (3, 5), (7, 10)]
    assert state.mentions[0].is_pronoun
    assert state.merge(0, 1)
    cluster = state.cluster_of(1)
    canonical = cluster.canonical
    assert (canonical.start, canonical.end) == (0, 1), "precondition: the pronoun It is the canonical mention"
    assert canonical.is_pronoun
    firm = state.mentions[1]
    assert firm.annotation is not None

    giant = _examples(state)[(7, 10)]

    assert giant.roots == [state.find(1)]
    candidate = giant.candidate_features[0]
    expected = create_coref_mention(firm.annotation)["head_emb"].float()
    assert torch.equal(torch.as_tensor(candidate["head_emb"]).float(), expected)
    assert torch.equal(expected, torch.from_numpy(_one_hot(4)))


def test_ac3_cluster_candidate_head_embedding_is_not_the_members_mean(no_nominal_classes: None):
    """``Apple sued Samsung . Apple won . The tech giant grew .``: after exact match the Apple cluster's ``emb`` is the
    mean of tokens 0 and 4, but its ``head_emb`` is the canonical mention's head token alone."""
    doc = _multi_sentence_doc(
        [_trans(APPLE, SAMSUNG, "sued"), _intrans(APPLE, "won"), _intrans(THE_TECH_GIANT, "grew")],
        [(0, 1, "ORG"), (2, 3, "ORG"), (4, 5, "ORG")],
    )
    state = CorefState(extract_sieve_mentions(doc))
    exact_string_match(state)
    cluster = state.cluster_of(0)
    assert len(cluster.mentions) == 2
    canonical = cluster.canonical
    assert canonical.annotation is not None

    giant = _examples(state)[(7, 10)]

    apple = giant.candidate_features[giant.roots.index(state.find(0))]
    expected = create_coref_mention(canonical.annotation)["head_emb"].float()
    assert torch.equal(torch.as_tensor(apple["head_emb"]).float(), expected)
    assert float(torch.as_tensor(apple["head_emb"]).sum()) == pytest.approx(1.0)
    assert float(torch.as_tensor(apple["emb"])[0]) == pytest.approx(0.5)


def test_ac3_batches_carry_determiner_number_and_head_embedding(no_nominal_classes: None):
    from lang3s.nlp.pipeline.coref.neural_examples import batch_anaphor_examples

    doc = _multi_sentence_doc(
        [_trans(APPLE, SAMSUNG, "sued"), _intrans(THE_TECH_GIANT, "won")], [(0, 1, "ORG"), (2, 3, "ORG")]
    )
    examples = list(_examples(CorefState(extract_sieve_mentions(doc))).values())

    pairs = batch_anaphor_examples(examples)

    n = pairs.distances.shape[0]
    for batch in (pairs.mention_batch, pairs.candidate_batch):
        assert {"emb", "pos_idx", "ner_idx", "gender_idx", "det_idx", "number_idx", "head_emb"} == set(batch)
        assert batch["head_emb"].dtype == torch.float32
        assert batch["head_emb"].shape == (n, DIM)
        for key in ("det_idx", "number_idx"):
            assert batch[key].dtype == torch.long
            assert batch[key].shape == (n,)
    rows = [(e, k) for e in examples for k in range(len(e.roots))]
    for row, (example, k) in enumerate(rows):
        candidate = example.candidate_features[k]
        for key in ("det_idx", "number_idx"):
            assert int(pairs.mention_batch[key][row]) == int(example.anaphor_features[key])
            assert int(pairs.candidate_batch[key][row]) == int(candidate[key])
        assert torch.equal(pairs.mention_batch["head_emb"][row], torch.as_tensor(example.anaphor_features["head_emb"]))
        assert torch.equal(pairs.candidate_batch["head_emb"][row], torch.as_tensor(candidate["head_emb"]))


def test_ac3_the_giant_is_definite_against_proper_candidates_in_the_batch(no_nominal_classes: None):
    from lang3s.nlp.pipeline.coref.neural_examples import batch_anaphor_examples

    doc = _multi_sentence_doc(
        [_trans(APPLE, SAMSUNG, "sued"), _intrans(THE_TECH_GIANT, "won")], [(0, 1, "ORG"), (2, 3, "ORG")]
    )
    giant = _examples(CorefState(extract_sieve_mentions(doc)))[(4, 7)]

    pairs = batch_anaphor_examples([giant])

    assert pairs.mention_batch["det_idx"].tolist() == [DEFINITE, DEFINITE]
    assert pairs.candidate_batch["det_idx"].tolist() == [PROPER, PROPER]
    assert pairs.mention_batch["number_idx"].tolist() == [SING, SING]
