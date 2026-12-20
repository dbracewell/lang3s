"""Hobbs-style pronoun scenarios (classic sentences, binding theory, salience, pleonastic "it") and the coref
pipeline step.

Story 137: every pronoun scenario runs through ``HybridCorefPipeline.run`` and asserts cluster membership. A pronoun
"resolves to" a mention when both are members of one predicted cluster; a pronoun is "unresolved" when its cluster (if
any) holds no earlier mention and no non-pronoun mention.
"""

import pytest

from lang3s.nlp.embedding import EmbeddingResult
from lang3s.nlp.pipeline.coref.hybrid import HybridCorefPipeline
from lang3s.nlp.pipeline.coref.pipeline_step import coref_pipeline_step
from lang3s.nlp.pipeline.spacy import core_nlp
from lang3s.nlp.pipeline.typedefs import PipelineDocument
from lang3s.nlp.schema import AnnotationTypes, Document, Metadata, TextAnnotation
from lang3s.nlp.utils.constituent_tree import build_constituent_tree

# Surface forms of pronoun mentions; an unresolved pronoun may share its cluster only with later pronouns
PRONOUNS = frozenset(
    {
        *("i", "me", "my", "mine", "myself", "we", "us", "our", "ours", "ourselves"),
        *("you", "your", "yours", "yourself", "yourselves"),
        *("he", "him", "his", "himself", "she", "her", "hers", "herself", "it", "its", "itself"),
        *("they", "them", "their", "theirs", "themselves"),
    }
)


def _indices(doc: Document, content: str) -> list[int]:
    """Index of every token whose content equals ``content``, in document order."""
    return [idx for idx, tok in enumerate(doc.text.tokens) if tok.content == content]


def _token_index(doc: Document, pronoun: int | str) -> int:
    """``pronoun`` when it is a token index, else the index of the only token whose content is ``pronoun``."""
    if isinstance(pronoun, int):
        return pronoun
    indices = _indices(doc, pronoun)
    assert len(indices) == 1, f"expected exactly one token {pronoun!r}, found {len(indices)}"
    return indices[0]


def _cluster_ids(doc: Document) -> set[str]:
    """The id of every predicted cluster (the id of its canonical entity)."""
    return {coref_id for entity in doc.text.entities if (coref_id := entity.get(Metadata.COREF))}


def _members(doc: Document, cluster_id: str) -> list[TextAnnotation]:
    """The entity annotations of one cluster: its canonical entity and every entity stamped with its id."""
    return sorted(
        (e for e in doc.text.entities if e.id == cluster_id or e.get(Metadata.COREF) == cluster_id),
        key=lambda e: (e.start, e.end),
    )


def _cluster_of(doc: Document, idx: int) -> str | None:
    """The cluster of the one-token mention at ``idx`` (a stamped pronoun token or a one-token canonical entity)."""
    stamp = doc.text.tokens[idx].get(Metadata.COREF)
    if stamp:
        return stamp
    ids = _cluster_ids(doc)
    for entity in doc.text.entities:
        if (entity.start, entity.end) == (idx, idx + 1):
            if entity.get(Metadata.COREF):
                return entity.get(Metadata.COREF)
            if entity.id in ids:
                return entity.id
    return None


def _clusters_starting_at(doc: Document, idx: int) -> set[str]:
    """The clusters of every clustered mention whose span starts at token ``idx``."""
    ids = _cluster_ids(doc)
    found = {stamp} if (stamp := doc.text.tokens[idx].get(Metadata.COREF)) else set()
    for entity in doc.text.entities:
        if entity.start != idx:
            continue
        if entity.get(Metadata.COREF):
            found.add(entity.get(Metadata.COREF))
        elif entity.id in ids:
            found.add(entity.id)
    return found


def _describe(doc: Document) -> str:
    clusters = [
        "[" + ", ".join(f"{e.start}:{e.content!r}" for e in _members(doc, cluster_id)) + "]"
        for cluster_id in sorted(_cluster_ids(doc))
    ]
    return "; ".join(clusters) or "no clusters"


def _shares_cluster(doc: Document, idx: int, antecedent: int | str) -> bool:
    cluster_id = _cluster_of(doc, idx)
    if cluster_id is None:
        return False
    if isinstance(antecedent, int):
        return cluster_id in _clusters_starting_at(doc, antecedent)
    return any(e.content.upper() == antecedent for e in _members(doc, cluster_id))


def _assert_in_cluster_with(doc: Document, pronoun: int | str, antecedent: int | str) -> None:
    """The pronoun is in one cluster with the mention starting at token ``antecedent`` / with that upper-cased text."""
    idx = _token_index(doc, pronoun)
    assert _shares_cluster(doc, idx, antecedent), (
        f"token {idx} {doc.text.tokens[idx].content!r} is not in a cluster with {antecedent!r}; clusters: "
        f"{_describe(doc)}"
    )


def _assert_not_in_cluster_with(doc: Document, pronoun: int | str, antecedent: int | str) -> None:
    idx = _token_index(doc, pronoun)
    assert not _shares_cluster(doc, idx, antecedent), (
        f"token {idx} {doc.text.tokens[idx].content!r} is in a cluster with {antecedent!r}; clusters: {_describe(doc)}"
    )


def _assert_unresolved(doc: Document, pronoun: int | str) -> None:
    """The pronoun has no antecedent: its cluster, if any, holds only itself and later pronouns."""
    idx = _token_index(doc, pronoun)
    cluster_id = _cluster_of(doc, idx)
    if cluster_id is None:
        return
    antecedents = [
        e
        for e in _members(doc, cluster_id)
        if not (e.start <= idx < e.end) and (e.start < idx or e.content.lower() not in PRONOUNS)
    ]
    assert not antecedents, (
        f"token {idx} {doc.text.tokens[idx].content!r} is resolved to "
        f"{[(e.start, e.content) for e in antecedents]}; clusters: {_describe(doc)}"
    )


def _make_doc(text: str, doc_id: str = "doc1") -> Document:
    doc = Document.create_text_document(
        document_id=doc_id,
        document_title="Test Document",
        text_content=text,
        document_metadata={"language": "en"},
    )
    core_nlp("en", [doc])
    return doc


def _coref_doc(text: str) -> Document:
    doc = _make_doc(text)
    HybridCorefPipeline().run(doc)
    return doc


def _make_pipeline_doc(doc: Document) -> PipelineDocument:
    return PipelineDocument(
        doc,
        embedding=EmbeddingResult(
            mapping=[],
            sentence_embeddings=[],
            word_embeddings=[],
            token_embeddings=[],
        ),
    )


def test_hobbs_classic_camelot_sentence():
    doc = _coref_doc("The castle in Camelot remained the residence of the king until 536 when he moved it to London.")
    _assert_in_cluster_with(doc, "he", "THE KING")
    _assert_in_cluster_with(doc, "it", "THE CASTLE")


def test_intrasentential_clauses_and_reflexive():
    doc = _coref_doc("John said he saw Mary before she left the building by herself.")
    _assert_in_cluster_with(doc, "he", "JOHN")
    _assert_in_cluster_with(doc, "she", "MARY")
    _assert_in_cluster_with(doc, "herself", "MARY")


def test_possessive_pronouns_and_multi_sentence():
    doc = _coref_doc("John lost his keys. Mary found her book and gave it to him.")
    _assert_in_cluster_with(doc, "his", "JOHN")
    _assert_in_cluster_with(doc, "her", "MARY")
    _assert_in_cluster_with(doc, "it", "HER BOOK")
    _assert_in_cluster_with(doc, "him", "JOHN")


def test_coordinated_np_plural_agreement():
    plural_doc = _coref_doc("The students went to their house. They loved it.")
    _assert_in_cluster_with(plural_doc, "their", "THE STUDENTS")
    _assert_in_cluster_with(plural_doc, "They", "THE STUDENTS")
    _assert_in_cluster_with(plural_doc, "it", "THEIR HOUSE")

    coord_doc = _coref_doc("John and Mary went to their house. They loved it.")
    assert not any(e.content.upper() == "JOHN AND MARY" for e in coord_doc.text.entities)
    _assert_in_cluster_with(coord_doc, "it", "THEIR HOUSE")


def test_binding_theory_condition_a_and_b():
    # Condition A: Reflexive bound in local clause
    _assert_in_cluster_with(_coref_doc("John saw himself in the mirror."), "himself", "JOHN")

    # Condition A + gender agreement: Reflexive binds to object when subject mismatches gender
    _assert_in_cluster_with(_coref_doc("Mary told Bill about himself."), "himself", "BILL")

    # Condition A: Reflexive cannot bind across a finite clause with its own subject
    _assert_unresolved(_coref_doc("John said Mary saw himself."), "himself")

    # Condition B: Non-reflexive pronoun cannot bind to co-argument in the same simple clause
    _assert_unresolved(_coref_doc("John saw him."), "him")

    # Condition B: Possessor inside subject NP has an intervening NP node and CAN bind object pronoun
    _assert_in_cluster_with(_coref_doc("John's brother saw him."), "him", "JOHN")


def test_cataphora_and_condition_c():
    # Hobbs Step 8: Cataphora in fronted adverbial clause
    _assert_in_cluster_with(_coref_doc("Before he left, John locked the door."), "he", "JOHN")

    # Condition C: Matrix subject pronoun cannot cataphorically bind embedded R-expression
    doc = _coref_doc("He said John was happy.")
    _assert_unresolved(doc, "He")
    _assert_not_in_cluster_with(doc, "He", "JOHN")


def test_subject_salience_and_recency():
    # Grammatical role / Hobbs distance: Subject ("John") prioritized over Object ("Bill")
    doc1 = _coref_doc("John saw Bill. He waved.")
    _assert_in_cluster_with(doc1, "He", "JOHN")

    # Recency: Most recent sentence's subject ("Bill") prioritized over earlier sentence's ("John")
    doc2 = _coref_doc("John walked in. Bill sat down. He smiled.")
    _assert_in_cluster_with(doc2, "He", "BILL")


def test_pleonastic_it_ignored():
    doc = _coref_doc("The castle stood on the hill. It rained yesterday.")
    _assert_unresolved(doc, "It")


def test_coref_pipeline_step_annotations(monkeypatch: pytest.MonkeyPatch):
    # Story 001: passes with no model files under ROOT_DIR. Story 114: the step runs a ranker-less HybridCorefPipeline.
    monkeypatch.setattr(
        "lang3s.nlp.pipeline.coref.pipeline_step.get_hybrid_coref_pipeline",
        lambda: HybridCorefPipeline(),
    )

    doc = _make_doc("John entered the room. He opened his laptop.")
    coref_pipeline_step([_make_pipeline_doc(doc)])

    entities = doc.text.entities
    coref_entities = [e for e in entities if e.get(Metadata.COREF) is not None]
    assert len(coref_entities) == 2

    for ent in coref_entities:
        assert ent.coref.content == "John"
        assert ent[Metadata.COREF_TEXT] == "JOHN"

    # Verify token-level coref and text_with_coref()
    sent2 = doc.text.sentences[1]
    assert sent2.text_with_coref() == "John opened John laptop."

    # Verify constituent tree builder
    tree = build_constituent_tree(doc.text.sentences[0])
    assert tree is not None
    assert tree.label == "S"


def test_build_constituent_tree_with_phrase_chunks():
    doc = _make_doc("Although he was very tired, John and Mary quickly picked up President Donald Trump's book.")
    sent = doc.text.sentences[0]
    chunks = [
        ("SBAR", 0, 1),  # Although
        ("NP", 1, 2),  # he
        ("VP", 2, 3),  # was
        ("ADJP", 3, 5),  # very tired
        ("NP", 6, 9),  # John and Mary
        ("ADVP", 9, 10),  # quickly
        ("VP", 10, 11),  # picked
        ("PRT", 11, 12),  # up
        ("NP", 12, 15),  # President Donald Trump
        ("NP", 15, 17),  # 's book
    ]
    for label, start, end in chunks:
        doc.text.add_annotation(
            content=" ".join(t.content for t in sent.tokens[start:end]),
            start=start,
            end=end,
            sentence_index=0,
            type_=AnnotationTypes.PHRASE_CHUNK,
            source="phrase_chunk",
            value=label,
        )

    tree = build_constituent_tree(sent)
    assert tree is not None
    nodes = tree.iter_bfs()
    by_label_span = {(n.label, n.start, n.end): n for n in nodes}

    assert ("SBAR", 0, 1) in by_label_span
    assert ("ADJP", 3, 5) in by_label_span
    assert ("ADVP", 9, 10) in by_label_span
    assert ("PRT", 11, 12) in by_label_span
    assert ("NP", 6, 9) in by_label_span
    assert by_label_span[("NP", 6, 9)].is_coordinated is True
    assert ("NP", 6, 7) in by_label_span
    assert ("NP", 8, 9) in by_label_span
    assert ("NP", 12, 17) in by_label_span
    assert ("NP", 12, 15) in by_label_span
    assert by_label_span[("NP", 12, 15)].grammatical_role == "possessor"


def test_hybrid_pipeline_with_preexisting_pronoun_entities():
    doc = _make_doc("He saw her.")
    for token in doc.text.tokens:
        if token.content.lower() in ("he", "her"):
            doc.text.add_annotation(
                content=token.content,
                type_=AnnotationTypes.ENTITY,
                value="Person",
                start=token.start,
                end=token.end,
                source="ner@gliner",
                sentence_index=token.sentence_index,
                embedding=token.embedding,
            )
    doc.text.clear_cache()

    # Accessing token.entities populates each token's _annotations cache before coref runs
    for token in doc.text.tokens:
        _ = token.entities

    HybridCorefPipeline().run(doc)
    assert len(doc.text.entities) == 2
