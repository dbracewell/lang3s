"""Story 114: ``HybridCorefPipeline`` unifies the Stanford sieve, ``fastcoref`` neural pass and Cluster-Aware Hobbs.

Interface under test (approved design):

- ``HybridCorefPipeline(stages=("sieve", "neural", "hobbs"), *, neural_backend=None)`` (``hybrid.py``, not re-exported
  by the package) with ``.stages`` and ``.run(document)``. On one shared ``CorefState`` it runs, in this fixed order:
  ``speaker_discourse_pass``, ``exact_string_match``, ``relaxed_exact_string_match``, ``appositive_match``,
  ``predicate_nominative_match``, ``acronym_match``, ``demonym_match``,
  ``strict_head_match``, ``proper_head_noun_match``, ``relaxed_head_match`` (stage ``sieve``),
  ``fastcoref_neural_pass`` (stage ``neural``, skipped without a ``neural_backend``), ``hobbs_pronoun_pass`` (stage
  ``hobbs``), then one finalization. **The stage-ordering tests assume every pass is called through its module-level
  name**: the sieve stage runs through ``run_sieve_stage`` in ``sieve_passes`` (so
  ``monkeypatch.setattr(sieve_passes, "exact_string_match", recorder)`` must intercept the call), while the neural
  and Hobbs passes are looked up in ``_hybrid``.
- ``HybridCorefPipeline.load(device="cpu", stages=..., *, fastcoref_model=None)`` loads ``biu-nlp/f-coref`` by default
  via ``FastCorefBackend.load`` when ``"neural"`` is in ``stages``.
- ``_hybrid.get_hybrid_coref_pipeline()`` is a thread-safe singleton built by ``HybridCorefPipeline.load()``, cached
  in the module global ``_hybrid._hybrid_pipeline`` (tests reset it to ``None``).
- Finalization stamps ``Metadata.COREF``/``Metadata.COREF_TEXT`` of each multi-mention cluster's canonical entity on the
  other members' entity annotations (created when missing, source ``coref@<package version>``) and on pronoun tokens,
  and clears the ``document.text`` caches.
- ``coref_pipeline_step(docs, tasks=None)`` calls ``get_hybrid_coref_pipeline().run(doc.document)`` per document;
  ``coref_pipeline_step.warmup`` preloads the hybrid pipeline.

Documents are hand-built (no spaCy model) with one-hot token embeddings and the gender lexicon is a tiny in-memory
one. The end-to-end checks reuse the installed ``en_core_web_sm`` like ``test_hobbs_coref.py``. Nothing is downloaded
and no GPU is used.
"""

from __future__ import annotations

import importlib
import importlib.metadata
import inspect
import threading
import time
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import numpy as np
import pytest

from lang3s.core import config
from lang3s.nlp.embedding import EmbeddingResult
from lang3s.nlp.pipeline.coref import hybrid as _hybrid
from lang3s.nlp.pipeline.coref import mention_gender as _mention_gender
from lang3s.nlp.pipeline.coref import pipeline_step as _pipeline_step
from lang3s.nlp.pipeline.coref.gender_lexicon import GenderLexicon
from lang3s.nlp.pipeline.coref.hybrid import HybridCorefPipeline
from lang3s.nlp.pipeline.coref.pipeline_step import coref_pipeline_step
from lang3s.nlp.pipeline.coref.sieve_fastcoref import FCOREF_MODEL, FastCorefBackend
from lang3s.nlp.pipeline.coref.sieve_mentions import SieveMention, extract_sieve_mentions
from lang3s.nlp.pipeline.coref.sieve_state import CorefState
from lang3s.nlp.pipeline.typedefs import PipelineDocument
from lang3s.nlp.schema import AnnotationTypes, Document, Metadata

Span = tuple[int, int]
DIM = config.semantic_embedding_dimension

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


def _one_hot(i: int) -> np.ndarray:
    vec = np.zeros(DIM, dtype=np.float32)
    vec[i] = 1.0
    return vec


def _span_embedding(start: int, end: int) -> np.ndarray:
    return np.mean([_one_hot(i) for i in range(start, end)], axis=0).astype(np.float32)


def _build(
    sentences: list[list[Tok]],
    entities: Sequence[tuple[int, int, str]] = (),
    noun_chunks: Sequence[Span] = (),
) -> Document:
    """Build a Document; ``entities`` are ``(start, end, value)`` and ``noun_chunks`` ``(start, end)`` token offsets.

    Token ``i`` has the one-hot embedding ``e_i`` and every span annotation the mean of its tokens' embeddings, so the
    fake ranker can tell mentions apart by the dimensions their embeddings cover.
    """
    flat = [t for sent in sentences for t in sent]
    assert len(flat) < DIM
    text = " ".join(t.text for t in flat)
    doc = Document.create_text_document(
        document_id="doc-hybrid-coref",
        document_title="Hybrid coref",
        text_content=text,
        document_metadata={"language": "en"},
    )
    char = 0
    char_spans: list[tuple[int, int]] = []
    for t in flat:
        char_spans.append((char, char + len(t.text)))
        char += len(t.text) + 1
    sentence_of: dict[int, int] = {}
    offset = 0
    for s_idx, sent in enumerate(sentences):
        doc.text.add_annotation(
            start=offset,
            end=offset + len(sent),
            type_=AnnotationTypes.SENTENCE,
            value="sentence",
            content=" ".join(t.text for t in sent),
            source="core",
            sentence_index=s_idx,
            embedding=_span_embedding(offset, offset + len(sent)),
        )
        for local, t in enumerate(sent):
            idx = offset + local
            sentence_of[idx] = s_idx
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
                embedding=_one_hot(idx),
            )
        offset += len(sent)
    for start, end, value in entities:
        doc.text.add_annotation(
            start=start,
            end=end,
            type_=AnnotationTypes.ENTITY,
            value=value,
            content=" ".join(t.text for t in flat[start:end]),
            source="ner",
            sentence_index=sentence_of[start],
            embedding=_span_embedding(start, end),
        )
    for start, end in noun_chunks:
        doc.text.add_annotation(
            start=start,
            end=end,
            type_=AnnotationTypes.NOUN_CHUNK,
            value="NP",
            content=" ".join(t.text for t in flat[start:end]),
            source="core",
            sentence_index=sentence_of[start],
            embedding=_span_embedding(start, end),
        )
    return doc


@dataclass(frozen=True)
class W:
    """A word of a noun phrase: its text, coarse POS and optional entity label."""

    text: str
    pos: str = "NOUN"
    ent: str | None = None


TAGS = {"DET": "DT", "PROPN": "NNP", "NOUN": "NN", "ADJ": "JJ", "PRON": "PRP"}
MODIFIER_DEPS = {"DET": "det", "ADJ": "amod"}
NOMINAL_DEPS = frozenset({"nsubj", "dobj", "pobj"})
SAY = {Metadata.LEMMA: "say"}


def _np(words: Sequence[W], *, at: int, head: int, dep: str) -> list[Tok]:
    """``words`` placed at sentence-local index ``at``; modifiers attach to the last word, which goes to ``head``."""
    last = at + len(words) - 1
    toks: list[Tok] = []
    for i, w in enumerate(words):
        meta: dict[str, Any] = {} if w.ent is None else {Metadata.ENT_TYPE: w.ent}
        if at + i == last:
            toks.append(Tok(w.text, w.pos, TAGS[w.pos], dep, head, meta))
        else:
            toks.append(Tok(w.text, w.pos, TAGS[w.pos], MODIFIER_DEPS.get(w.pos, "compound"), last, meta))
    return toks


def _intrans(subject: Sequence[W], verb: str = "spoke") -> list[Tok]:
    """``<subject> <verb> .``"""
    n = len(subject)
    return [
        *_np(subject, at=0, head=n, dep="nsubj"),
        Tok(verb, "VERB", "VBD", "ROOT"),
        Tok(".", "PUNCT", ".", "punct", n),
    ]


def _trans(subject: Sequence[W], obj: Sequence[W], verb: str = "sued") -> list[Tok]:
    """``<subject> <verb> <obj> .``"""
    n = len(subject)
    return [
        *_np(subject, at=0, head=n, dep="nsubj"),
        Tok(verb, "VERB", "VBD", "ROOT"),
        *_np(obj, at=n + 1, head=n, dep="dobj"),
        Tok(".", "PUNCT", ".", "punct", n),
    ]


def _pronoun(text: str, verb: str = "left") -> list[Tok]:
    """``<Pronoun> <verb> .``"""
    return [Tok(text, "PRON", "PRP", "nsubj", 1), Tok(verb, "VERB", "VBD", "ROOT"), Tok(".", "PUNCT", ".", "punct", 1)]


def _quoted_i(speaker: str) -> list[Tok]:
    """``" I resigned , " <speaker> said .``"""
    return [
        Tok('"', "PUNCT", "``", "punct", 6),
        Tok("I", "PRON", "PRP", "nsubj", 2),
        Tok("resigned", "VERB", "VBD", "ccomp", 6),
        Tok(",", "PUNCT", ",", "punct", 2),
        Tok('"', "PUNCT", "''", "punct", 6),
        Tok(speaker, "PROPN", "NNP", "nsubj", 6, {Metadata.ENT_TYPE: "PERSON"}),
        Tok("said", "VERB", "VBD", "ROOT", None, dict(SAY)),
        Tok(".", "PUNCT", ".", "punct", 6),
    ]


def _entity_runs(sentences: list[list[Tok]]) -> list[tuple[int, int, str]]:
    """Entities for every maximal run of tokens in one sentence carrying the same ``ENT_TYPE``."""
    runs: list[tuple[int, int, str]] = []
    offset = 0
    for sent in sentences:
        current: tuple[int, str] | None = None
        for local, tok in enumerate([*sent, None]):
            label = tok.meta.get(Metadata.ENT_TYPE) if tok is not None else None
            if current is not None and label != current[1]:
                runs.append((offset + current[0], offset + local, current[1]))
                current = None
            if label is not None and current is None:
                current = (local, label)
        offset += len(sent)
    return runs


def _chunks(sentences: list[list[Tok]]) -> list[Span]:
    """A noun chunk for every non-pronoun nominal argument, spanning the modifiers directly before it."""
    chunks: list[Span] = []
    offset = 0
    for sent in sentences:
        for local, tok in enumerate(sent):
            if tok.dep not in NOMINAL_DEPS or tok.pos == "PRON":
                continue
            start = local
            while start > 0 and sent[start - 1].head == local:
                start -= 1
            chunks.append((offset + start, offset + local + 1))
        offset += len(sent)
    return chunks


# Tokens only hold a weak reference to their Document, so keep every built document alive for the whole test.
_LIVE_DOCUMENTS: list[Document] = []


def _doc(*sentences: list[Tok], entities: Sequence[tuple[int, int, str]] | None = None) -> Document:
    """A document with entities for every ``ENT_TYPE`` run (unless given) and noun chunks for nominal arguments."""
    sents = list(sentences)
    doc = _build(sents, entities=_entity_runs(sents) if entities is None else entities, noun_chunks=_chunks(sents))
    _LIVE_DOCUMENTS.append(doc)
    return doc


@pytest.fixture(autouse=True)
def lexicon(monkeypatch: pytest.MonkeyPatch) -> Iterator[GenderLexicon]:
    """A tiny in-memory lexicon so the bundled data is never read."""
    lex = GenderLexicon(
        data={
            "given_names": {
                "john": [10, 0, 0, 0],
                "bill": [10, 0, 0, 0],
                "mary": [0, 10, 0, 0],
            },
            "heads": {},
            "phrases": {},
        },
        person_nouns=(),
        group_nouns=(),
    )
    monkeypatch.setattr(_mention_gender, "get_gender_lexicon", lambda: lex)
    yield lex
    _LIVE_DOCUMENTS.clear()


# Reusable noun phrases
JOHN_SMITH = [W("John", "PROPN", "PERSON"), W("Smith", "PROPN", "PERSON")]
SMITH = [W("Smith", "PROPN", "PERSON")]
BILL_JONES = [W("Bill", "PROPN", "PERSON"), W("Jones", "PROPN", "PERSON")]
JOHN = [W("John", "PROPN", "PERSON")]
MARY = [W("Mary", "PROPN", "PERSON")]
APPLE = [W("Apple", "PROPN", "ORG")]
SAMSUNG = [W("Samsung", "PROPN", "ORG")]
ACME = [W("Acme", "PROPN", "ORG")]
THE_TECH_GIANT = [W("The", "DET"), W("tech"), W("giant")]
THE_BANK = [W("The", "DET"), W("bank")]


def _john_smith_smith_he() -> Document:
    """``John Smith spoke . Smith smiled . He left .``: John Smith (0, 2), Smith (4, 5), He (7, 8)."""
    return _doc(_intrans(JOHN_SMITH, "spoke"), _intrans(SMITH, "smiled"), _pronoun("He"))


def _apple_tech_giant() -> Document:
    """``Apple sued Samsung . The tech giant won .``: Apple (0, 1), Samsung (2, 3), The tech giant (4, 7)."""
    return _doc(_trans(APPLE, SAMSUNG), _intrans(THE_TECH_GIANT, "won"))


# --------------------------------------------------------------------------------------------------------------------
# State helpers
# --------------------------------------------------------------------------------------------------------------------


def _state(doc: Document) -> CorefState:
    return CorefState(extract_sieve_mentions(doc))


def _mention(state: CorefState, span: Span) -> SieveMention:
    matches = [m for m in state.mentions if (m.start, m.end) == span]
    assert len(matches) == 1, (
        f"expected one mention at {span}, got {[(m.start, m.end, m.text) for m in state.mentions]}"
    )
    return matches[0]


def _same(state: CorefState, a: Span, b: Span) -> bool:
    return state.find(_mention(state, a).index) == state.find(_mention(state, b).index)


def _singleton(state: CorefState, span: Span) -> bool:
    return len(state.cluster_of(_mention(state, span).index).mentions) == 1


def _entity_at(doc: Document, span: Span) -> list[Any]:
    return [e for e in doc.text.entities if (e.start, e.end) == span]


def _the_entity_at(doc: Document, span: Span) -> Any:
    found = _entity_at(doc, span)
    assert len(found) == 1, f"expected one entity at {span}, got {[(e.start, e.end, e.content) for e in found]}"
    return found[0]


def _installed_version() -> str:
    return importlib.metadata.version("lang3s-nlp")


# --------------------------------------------------------------------------------------------------------------------
# Fake neural backend
# --------------------------------------------------------------------------------------------------------------------


def _backend() -> FastCorefBackend:
    return FastCorefBackend(model=SimpleNamespace(predict=lambda *a, **kw: []), model_name=FCOREF_MODEL)


# ====================================================================================================================
# AC1: precision-ranked passes over one shared CorefState
# ====================================================================================================================

SIEVE_ORDER = [
    "speaker_discourse_pass",
    "exact_string_match",
    "relaxed_exact_string_match",
    "appositive_match",
    "predicate_nominative_match",
    "acronym_match",
    "demonym_match",
    "strict_head_match",
    "proper_head_noun_match",
    "relaxed_head_match",
]
ALL_ORDER = [*SIEVE_ORDER, "fastcoref_neural_pass", "hobbs_pronoun_pass"]


@dataclass
class Recorded:
    name: str
    args: tuple[Any, ...]
    kwargs: dict[str, Any]


@pytest.fixture
def recorder(monkeypatch: pytest.MonkeyPatch) -> list[Recorded]:
    """Replace every pass ``_hybrid`` calls (looked up by module-level name) with a recorder; returns the call log."""
    calls: list[Recorded] = []

    def make(name: str) -> Callable[..., None]:
        def record(*args: Any, **kwargs: Any) -> None:
            calls.append(Recorded(name, args, kwargs))

        return record

    sieve_passes = importlib.import_module("lang3s.nlp.pipeline.coref.sieve_passes")
    for name in SIEVE_ORDER:
        monkeypatch.setattr(sieve_passes, name, make(name))
    for name in ("fastcoref_neural_pass", "hobbs_pronoun_pass"):
        monkeypatch.setattr(_hybrid, name, make(name))
    return calls


def _state_arg(call: Recorded) -> Any:
    return call.args[0] if call.args else call.kwargs["state"]


def _backend_arg(call: Recorded) -> Any:
    return call.args[2] if len(call.args) > 2 else call.kwargs["backend"]


def test_ac1_default_pipeline_runs_every_pass_in_precision_order(recorder: list[Recorded]):
    HybridCorefPipeline(neural_backend=_backend()).run(_john_smith_smith_he())

    assert [c.name for c in recorder] == ALL_ORDER


def test_ac1_every_pass_receives_the_same_coref_state(recorder: list[Recorded]):
    doc = _john_smith_smith_he()
    HybridCorefPipeline(neural_backend=_backend()).run(doc)

    states = [_state_arg(c) for c in recorder]
    assert len(states) == len(ALL_ORDER)
    assert isinstance(states[0], CorefState)
    assert all(s is states[0] for s in states)
    assert [(m.start, m.end) for m in states[0].mentions] == [(m.start, m.end) for m in extract_sieve_mentions(doc)]


def test_ac1_document_passes_and_the_neural_pass_get_the_document_and_backend(recorder: list[Recorded]):
    doc = _john_smith_smith_he()
    backend = _backend()
    HybridCorefPipeline(neural_backend=backend).run(doc)

    by_name = {c.name: c for c in recorder}
    for name in ("speaker_discourse_pass", "hobbs_pronoun_pass", "fastcoref_neural_pass"):
        call = by_name[name]
        document = call.args[1] if len(call.args) > 1 else call.kwargs["document"]
        assert document is doc
    assert _backend_arg(by_name["fastcoref_neural_pass"]) is backend


def test_ac1_stage_order_is_fixed_whatever_order_the_stages_are_given_in(recorder: list[Recorded]):
    HybridCorefPipeline(neural_backend=_backend(), stages=("hobbs", "neural", "sieve")).run(_john_smith_smith_he())

    assert [c.name for c in recorder] == ALL_ORDER


def test_ac1_sieve_and_hobbs_links_reinforce_each_other():
    """``John Smith spoke . Smith smiled . He left .``: a head sieve links Smith, then Hobbs links He."""
    doc = _john_smith_smith_he()
    pipeline = HybridCorefPipeline()
    pipeline.run(doc)

    john_smith = _the_entity_at(doc, (0, 2))
    smith = _the_entity_at(doc, (4, 5))
    he = _the_entity_at(doc, (7, 8))
    assert john_smith.get(Metadata.COREF) is None
    assert smith[Metadata.COREF] == john_smith.id
    assert he[Metadata.COREF] == john_smith.id


def test_ac1_the_speaker_pass_runs_as_part_of_the_sieve_stage():
    """``" I resigned , " John said .``: the quoted ``I`` joins its speaker with only the sieve stage enabled."""
    doc = _doc(_quoted_i("John"))
    HybridCorefPipeline(stages=("sieve",)).run(doc)

    john = _the_entity_at(doc, (5, 6))
    assert doc.text.tokens[1][Metadata.COREF] == john.id


# ====================================================================================================================
# AC3: configurable stages
# ====================================================================================================================


def test_ac3_default_stages_are_all_three():
    assert HybridCorefPipeline(neural_backend=_backend()).stages == ("sieve", "neural", "hobbs")


@pytest.mark.parametrize(
    ("stages", "expected"),
    [
        (("sieve",), SIEVE_ORDER),
        (("neural",), ["fastcoref_neural_pass"]),
        (("hobbs",), ["hobbs_pronoun_pass"]),
        (("sieve", "neural"), [*SIEVE_ORDER, "fastcoref_neural_pass"]),
        (("sieve", "hobbs"), [*SIEVE_ORDER, "hobbs_pronoun_pass"]),
        (("neural", "hobbs"), ["fastcoref_neural_pass", "hobbs_pronoun_pass"]),
        (("sieve", "neural", "hobbs"), ALL_ORDER),
    ],
)
def test_ac3_each_stage_subset_runs_only_its_passes(
    recorder: list[Recorded], stages: tuple[str, ...], expected: list[str]
):
    HybridCorefPipeline(neural_backend=_backend(), stages=stages).run(_john_smith_smith_he())

    assert [c.name for c in recorder] == expected


def test_ac3_stages_accept_any_collection(recorder: list[Recorded]):
    pipeline = HybridCorefPipeline(neural_backend=_backend(), stages=["hobbs"])
    pipeline.run(_john_smith_smith_he())

    assert [c.name for c in recorder] == ["hobbs_pronoun_pass"]
    assert pipeline.stages == ("hobbs",)


def test_ac3_neural_stage_is_skipped_without_a_backend(recorder: list[Recorded]):
    HybridCorefPipeline(neural_backend=None).run(_john_smith_smith_he())

    assert [c.name for c in recorder] == [*SIEVE_ORDER, "hobbs_pronoun_pass"]


def test_ac3_sieve_only_leaves_pronouns_unlinked():
    doc = _john_smith_smith_he()
    HybridCorefPipeline(stages=("sieve",)).run(doc)

    john_smith = _the_entity_at(doc, (0, 2))
    assert _the_entity_at(doc, (4, 5))[Metadata.COREF] == john_smith.id
    assert not [e for e in _entity_at(doc, (7, 8)) if e.get(Metadata.COREF) is not None]
    assert doc.text.tokens[7].get(Metadata.COREF) is None


def test_ac3_hobbs_only_links_the_pronoun_but_not_the_shortened_name():
    doc = _john_smith_smith_he()
    HybridCorefPipeline(stages=("hobbs",)).run(doc)

    smith = _the_entity_at(doc, (4, 5))
    assert smith.get(Metadata.COREF) is None
    assert _the_entity_at(doc, (0, 2)).get(Metadata.COREF) is None
    assert _the_entity_at(doc, (7, 8))[Metadata.COREF] == smith.id
    assert doc.text.tokens[7][Metadata.COREF] == smith.id


@pytest.mark.parametrize("stages", [(), [], ("sieve", "coref"), ("unknown",), ("Sieve",)])
def test_ac3_empty_or_unknown_stages_raise_value_error(stages: Any):
    with pytest.raises(ValueError):
        HybridCorefPipeline(stages=stages)


# ====================================================================================================================
# AC4: shared pipeline singleton
# ====================================================================================================================


@pytest.fixture
def empty_models_dir(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    """Point ``config.root_dir`` at an empty directory."""
    monkeypatch.setattr(config, "root_dir", tmp_path)
    return config.models_dir


@pytest.fixture
def fresh_singleton(monkeypatch: pytest.MonkeyPatch, empty_models_dir: Path) -> None:
    """Reset the cached hybrid pipeline (assumed module global ``_hybrid._hybrid_pipeline``)."""
    monkeypatch.setattr(_hybrid, "_hybrid_pipeline", None)
    monkeypatch.setattr(
        _hybrid.FastCorefBackend,
        "load",
        classmethod(lambda cls, model_name="biu-nlp/f-coref", device="cpu": None),
    )


def test_ac4_shared_pipeline_is_built_once_and_cached(fresh_singleton: None):
    first = _hybrid.get_hybrid_coref_pipeline()
    second = _hybrid.get_hybrid_coref_pipeline()

    assert isinstance(first, HybridCorefPipeline)
    assert first is second
    assert first.stages == ("sieve", "hobbs")


def test_ac4_shared_pipeline_is_built_once_under_concurrent_access(
    fresh_singleton: None, monkeypatch: pytest.MonkeyPatch
):
    built: list[HybridCorefPipeline] = []

    def slow_load(*args: Any, **kwargs: Any) -> HybridCorefPipeline:
        time.sleep(0.05)
        pipeline = HybridCorefPipeline()
        built.append(pipeline)
        return pipeline

    monkeypatch.setattr(HybridCorefPipeline, "load", staticmethod(slow_load))
    results: list[HybridCorefPipeline] = []
    threads = [threading.Thread(target=lambda: results.append(_hybrid.get_hybrid_coref_pipeline())) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=10)

    assert len(built) == 1
    assert len(results) == 8
    assert all(r is built[0] for r in results)


# ====================================================================================================================
# AC5: one finalization pass
# ====================================================================================================================


def test_ac5_existing_entities_get_the_canonical_stamps():
    doc = _john_smith_smith_he()
    HybridCorefPipeline().run(doc)

    john_smith = _the_entity_at(doc, (0, 2))
    smith = _the_entity_at(doc, (4, 5))
    assert smith[Metadata.COREF] == john_smith.id
    assert smith[Metadata.COREF_TEXT] == "JOHN SMITH"
    assert smith.value == "PERSON"
    assert smith.source == "ner"


def test_ac5_pronouns_get_a_new_entity_and_token_stamps():
    doc = _john_smith_smith_he()
    HybridCorefPipeline().run(doc)

    john_smith = _the_entity_at(doc, (0, 2))
    he = _the_entity_at(doc, (7, 8))
    assert he[Metadata.COREF] == john_smith.id
    assert he[Metadata.COREF_TEXT] == "JOHN SMITH"
    assert he.value == "PERSON"
    assert he.source == f"coref@{_installed_version()}"
    token = doc.text.tokens[7]
    assert token[Metadata.COREF] == john_smith.id
    assert token[Metadata.COREF_TEXT] == "JOHN SMITH"
    assert doc.text.sentences[2].text_with_coref() == "John Smith left ."


def test_ac5_canonical_without_an_entity_gets_a_new_misc_entity():
    """``The bank spoke . The bank smiled .``: no entities; exact match links both noun phrases."""
    doc = _doc(_intrans(THE_BANK, "spoke"), _intrans(THE_BANK, "smiled"))
    assert not doc.text.entities

    HybridCorefPipeline().run(doc)

    canonical = _the_entity_at(doc, (0, 2))
    other = _the_entity_at(doc, (4, 6))
    assert canonical.value == "MISC"
    assert canonical.source == f"coref@{_installed_version()}"
    assert canonical.get(Metadata.COREF) is None
    assert other.value == "MISC"
    assert other.source == f"coref@{_installed_version()}"
    assert other[Metadata.COREF] == canonical.id
    assert other[Metadata.COREF_TEXT] == "THE BANK"


def test_ac5_cluster_type_is_the_most_common_entity_value():
    """``Acme spoke . Acme smiled . Acme left .`` tagged ``ORG``, ``ORG``, ``GPE``: every member becomes ``ORG``."""
    sents = [_intrans(ACME, "spoke"), _intrans(ACME, "smiled"), _intrans(ACME, "left")]
    doc = _doc(*sents, entities=[(0, 1, "ORG"), (3, 4, "ORG"), (6, 7, "GPE")])

    HybridCorefPipeline().run(doc)

    first = _the_entity_at(doc, (0, 1))
    for span in ((3, 4), (6, 7)):
        member = _the_entity_at(doc, span)
        assert member[Metadata.COREF] == first.id
        assert member.value == "ORG"


def test_ac5_an_existing_canonical_entity_with_an_empty_value_gets_the_cluster_type():
    """``Acme spoke . Acme smiled . Acme left .`` tagged ``""``, ``ORG``, ``""``: the first ``Acme`` is the canonical
    mention (same-length proper nouns, earliest wins), and the whole cluster, canonical included, becomes ``ORG``."""
    sents = [_intrans(ACME, "spoke"), _intrans(ACME, "smiled"), _intrans(ACME, "left")]
    doc = _doc(*sents, entities=[(0, 1, ""), (3, 4, "ORG"), (6, 7, "")])

    HybridCorefPipeline().run(doc)

    canonical = _the_entity_at(doc, (0, 1))
    members = [_the_entity_at(doc, span) for span in ((3, 4), (6, 7))]
    assert all(m[Metadata.COREF] == canonical.id for m in members), "precondition: (0, 1) is the canonical entity"
    assert canonical.get(Metadata.COREF) is None
    assert canonical.value == "ORG"
    assert [m.value for m in members] == ["ORG", "ORG"]
    assert {e.value for e in (canonical, *members)} == {"ORG"}


def test_ac5_an_untyped_cluster_with_an_empty_canonical_entity_is_misc_throughout():
    """``Acme spoke . Acme smiled .`` with both entities untyped: no member has a type, so every entity is ``MISC``."""
    doc = _doc(_intrans(ACME, "spoke"), _intrans(ACME, "smiled"), entities=[(0, 1, ""), (3, 4, "")])

    HybridCorefPipeline().run(doc)

    canonical = _the_entity_at(doc, (0, 1))
    other = _the_entity_at(doc, (3, 4))
    assert other[Metadata.COREF] == canonical.id, "precondition: (0, 1) is the canonical entity"
    assert canonical.value == "MISC"
    assert other.value == "MISC"


def test_ac5_singleton_clusters_are_left_untouched():
    """``John Smith spoke . Mary smiled .``: two singletons, so nothing is created or stamped."""
    doc = _doc(_intrans(JOHN_SMITH, "spoke"), _intrans(MARY, "smiled"))
    before = {a.id: (a.type_, a.value, dict(a.metadata_json)) for a in doc.text.annotations}

    HybridCorefPipeline().run(doc)

    after = {a.id: (a.type_, a.value, dict(a.metadata_json)) for a in doc.text.annotations}
    assert after == before


def test_ac5_text_caches_are_cleared():
    doc = _john_smith_smith_he()
    sentence = doc.text.sentences[2]
    assert sentence.entities == []  # populate the sentence's annotation cache before the run

    HybridCorefPipeline().run(doc)

    assert [(e.start, e.end) for e in doc.text.sentences[2].entities] == [(7, 8)]
    assert [(e.start, e.end) for e in sentence.entities] == [(7, 8)]


def test_ac5_finalization_runs_even_with_no_passes():
    pipeline = HybridCorefPipeline(stages=("neural",), neural_backend=None)
    doc = _doc(_intrans(THE_BANK, "spoke"), _intrans(THE_BANK, "smiled"))

    pipeline.run(doc)

    assert not doc.text.entities


def test_ac5_a_document_without_text_is_a_no_op():
    document = cast(Document, SimpleNamespace(text=None, language="en", metadata_json={"language": "en"}))

    HybridCorefPipeline().run(document)
    HybridCorefPipeline(neural_backend=_backend()).run(document)


# --------------------------------------------------------------------------------------------------------------------
# AC5: coref_pipeline_step delegates to the hybrid pipeline
# --------------------------------------------------------------------------------------------------------------------


def _pipeline_doc(doc: Document) -> PipelineDocument:
    return PipelineDocument(
        doc,
        embedding=EmbeddingResult(mapping=[], sentence_embeddings=[], word_embeddings=[], token_embeddings=[]),
    )


class RecordingPipeline:
    def __init__(self) -> None:
        self.documents: list[Document] = []

    def run(self, document: Document) -> None:
        self.documents.append(document)


def test_ac5_pipeline_step_keeps_its_signature():
    params = list(inspect.signature(coref_pipeline_step).parameters.values())

    assert [p.name for p in params] == ["docs", "tasks"]
    assert params[1].default is None


def test_ac5_pipeline_step_runs_the_hybrid_pipeline_on_every_document(monkeypatch: pytest.MonkeyPatch):
    recording = RecordingPipeline()
    calls: list[int] = []

    def get() -> RecordingPipeline:
        calls.append(1)
        return recording

    monkeypatch.setattr(_pipeline_step, "get_hybrid_coref_pipeline", get)
    first, second = _john_smith_smith_he(), _apple_tech_giant()

    coref_pipeline_step([_pipeline_doc(first), _pipeline_doc(second)], tasks=["coref"])

    assert calls
    assert recording.documents == [first, second]


def test_ac5_pipeline_step_with_no_documents_does_nothing(monkeypatch: pytest.MonkeyPatch):
    recording = RecordingPipeline()
    monkeypatch.setattr(_pipeline_step, "get_hybrid_coref_pipeline", lambda: recording)

    coref_pipeline_step([])

    assert recording.documents == []


def test_ac5_pipeline_step_warmup_preloads_the_hybrid_pipeline(monkeypatch: pytest.MonkeyPatch):
    calls: list[int] = []
    monkeypatch.setattr(_pipeline_step, "get_hybrid_coref_pipeline", lambda: calls.append(1) or RecordingPipeline())

    warmup = getattr(coref_pipeline_step, "warmup")
    warmup()

    assert calls == [1]


def test_ac5_pipeline_step_warmup_without_a_checkpoint_does_not_crash(fresh_singleton: None):
    getattr(coref_pipeline_step, "warmup")()

    assert isinstance(_hybrid.get_hybrid_coref_pipeline(), HybridCorefPipeline)


def test_ac5_pipeline_step_end_to_end_on_a_hand_built_document(fresh_singleton: None):
    doc = _john_smith_smith_he()

    coref_pipeline_step([_pipeline_doc(doc)])

    john_smith = _the_entity_at(doc, (0, 2))
    assert _the_entity_at(doc, (4, 5))[Metadata.COREF] == john_smith.id
    assert _the_entity_at(doc, (7, 8))[Metadata.COREF] == john_smith.id


def test_ac5_end_to_end_with_spacy(monkeypatch: pytest.MonkeyPatch):
    """``John entered the room. He opened his laptop.`` parsed by the installed ``en_core_web_sm``, no ranker."""
    from lang3s.nlp.pipeline.spacy import core_nlp

    monkeypatch.setattr(_pipeline_step, "get_hybrid_coref_pipeline", lambda: HybridCorefPipeline())
    doc = Document.create_text_document(
        document_id="doc-hybrid-e2e",
        document_title="Hybrid end to end",
        text_content="John entered the room. He opened his laptop.",
        document_metadata={"language": "en"},
    )
    core_nlp("en", [doc])

    coref_pipeline_step([_pipeline_doc(doc)])

    coref_entities = [e for e in doc.text.entities if e.get(Metadata.COREF) is not None]
    assert sorted(e.content for e in coref_entities) == ["He", "his"]
    for ent in coref_entities:
        assert ent.coref.content == "John"
        assert ent[Metadata.COREF_TEXT] == "JOHN"
        assert ent.source == f"coref@{_installed_version()}"
    assert doc.text.sentences[1].text_with_coref() == "John opened John laptop."


def test_story_148_pipeline_creates_no_coref_entity_for_coordinated_np():
    person = {Metadata.ENT_TYPE: "PERSON"}
    doc = _build(
        [
            [
                Tok("Dennis", "PROPN", "NNP", "compound", 1, person),
                Tok("Bergkamp", "PROPN", "NNP", "nsubj", 6, person),
                Tok("and", "CCONJ", "CC", "cc", 1),
                Tok("Jose", "PROPN", "NNP", "compound", 5, person),
                Tok("Antonio", "PROPN", "NNP", "compound", 5, person),
                Tok("Reyes", "PROPN", "NNP", "conj", 1, person),
                Tok("scored", "VERB", "VBD", "ROOT"),
                Tok(".", "PUNCT", ".", "punct", 6),
            ],
            [
                Tok("They", "PRON", "PRP", "nsubj", 1),
                Tok("celebrated", "VERB", "VBD", "ROOT"),
                Tok(".", "PUNCT", ".", "punct", 1),
            ],
        ],
        entities=[(0, 2, "PERSON"), (3, 6, "PERSON")],
    )

    HybridCorefPipeline().run(doc)

    assert not any(
        e.source.startswith("coref@") and (e.start, e.end) == (0, 6) for e in doc.text.entities
    )
    assert _the_entity_at(doc, (0, 2)).content == "Dennis Bergkamp"
    assert _the_entity_at(doc, (3, 6)).content == "Jose Antonio Reyes"


def test_story_148_pipeline_creates_no_coref_entity_for_broad_np_wrapping_entity():
    person = {Metadata.ENT_TYPE: "PERSON"}
    org = {Metadata.ENT_TYPE: "ORG"}
    doc = _build(
        [
            [
                Tok("Gunners", "PROPN", "NNP", "compound", 3, org),
                Tok("boss", "NOUN", "NN", "compound", 3),
                Tok("Arsene", "PROPN", "NNP", "compound", 3, person),
                Tok("Wenger", "PROPN", "NNP", "nsubj", 4, person),
                Tok("spoke", "VERB", "VBD", "ROOT"),
                Tok(".", "PUNCT", ".", "punct", 4),
            ],
            [
                Tok("He", "PRON", "PRP", "nsubj", 1),
                Tok("smiled", "VERB", "VBD", "ROOT"),
                Tok(".", "PUNCT", ".", "punct", 1),
            ],
        ],
        entities=[(2, 4, "PERSON")],
        noun_chunks=[(0, 4)],
    )

    HybridCorefPipeline().run(doc)

    assert not any(
        e.source.startswith("coref@") and (e.start, e.end) == (0, 4) for e in doc.text.entities
    )
    wenger = _the_entity_at(doc, (2, 4))
    he = _the_entity_at(doc, (6, 7))
    assert he[Metadata.COREF] == wenger.id


def test_story_166_hybrid_coref_persists_cluster_gender_on_entities():
    person = {Metadata.ENT_TYPE: "PERSON"}
    doc = _build(
        [
            [
                Tok("Alex", "PROPN", "NNP", "nsubj", 1, person),
                Tok("arrived", "VERB", "VBD", "ROOT"),
                Tok(".", "PUNCT", ".", "punct", 1),
            ],
            [
                Tok("She", "PRON", "PRP", "nsubj", 1),
                Tok("smiled", "VERB", "VBD", "ROOT"),
                Tok(".", "PUNCT", ".", "punct", 1),
            ],
        ],
        entities=[(0, 1, "PERSON")],
        noun_chunks=[(0, 1)],
    )

    HybridCorefPipeline().run(doc)

    alex = _the_entity_at(doc, (0, 1))
    assert alex.get(Metadata.GENDER) == ["Fem"]


def test_story_167_interrogative_wh_np_is_non_referring():
    from lang3s.nlp.pipeline.coref.sieve_mentions import extract_sieve_mentions

    doc = _build(
        [
            [
                Tok("How", "ADV", "WRB", "advmod", 1),
                Tok("many", "ADJ", "JJ", "amod", 2),
                Tok("people", "NOUN", "NNS", "nsubj", 3),
                Tok("arrived", "VERB", "VBD", "ROOT"),
                Tok("?", "PUNCT", ".", "punct", 3),
            ],
            [
                Tok("They", "PRON", "PRP", "nsubj", 1),
                Tok("left", "VERB", "VBD", "ROOT"),
                Tok(".", "PUNCT", ".", "punct", 1),
            ],
        ],
        entities=[],
        noun_chunks=[(0, 3)],
    )

    mentions = extract_sieve_mentions(doc)
    wh_mentions = [m for m in mentions if (m.start, m.end) == (0, 3)]
    assert len(wh_mentions) == 1
    assert wh_mentions[0].is_non_referring is True

    HybridCorefPipeline().run(doc)
    assert not any((e.start, e.end) == (0, 3) for e in doc.text.entities)
