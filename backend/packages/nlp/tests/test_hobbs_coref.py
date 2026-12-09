import pytest

from lang3s.nlp.embedding import EmbeddingResult
from lang3s.nlp.pipeline.coref import coref_pipeline_step
from lang3s.nlp.pipeline.coref._hobbs import (
    HobbsCoref,
    get_hobbs_coref_model,
)
from lang3s.nlp.pipeline.coref._indoc_coref import InDocumentCoref
from lang3s.nlp.pipeline.spacy import core_nlp
from lang3s.nlp.pipeline.typedefs import PipelineDocument
from lang3s.nlp.schema import AnnotationTypes, Document, Metadata
from lang3s.nlp.utils.constituent_tree import build_constituent_tree


def _make_doc(text: str, doc_id: str = "doc1") -> Document:
    doc = Document.create_text_document(
        document_id=doc_id,
        document_title="Test Document",
        text_content=text,
        document_metadata={"language": "en"},
    )
    core_nlp("en", [doc])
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


def _resolved_map(doc: Document) -> dict[tuple[int, int, str], str]:
    hobbs = HobbsCoref()
    resolutions = hobbs.resolve_document_pronouns(doc)
    return {(pron.start, pron.end, pron.text): ant.text for pron, ant, _ in resolutions}


def test_hobbs_classic_camelot_sentence():
    doc = _make_doc("The castle in Camelot remained the residence of the king until 536 when he moved it to London.")
    res = _resolved_map(doc)
    by_pron = {pron_text: ant_text for (_, _, pron_text), ant_text in res.items()}

    assert by_pron["he"] == "the king"
    assert by_pron["it"] == "The castle"


def test_intrasentential_clauses_and_reflexive():
    doc = _make_doc("John said he saw Mary before she left the building by herself.")
    res = _resolved_map(doc)
    by_pron = {pron_text: ant_text for (_, _, pron_text), ant_text in res.items()}

    assert by_pron["he"] == "John"
    assert by_pron["she"] == "Mary"
    assert by_pron["herself"] == "Mary"


def test_possessive_pronouns_and_multi_sentence():
    doc = _make_doc("John lost his keys. Mary found her book and gave it to him.")
    res = _resolved_map(doc)
    by_pron = {pron_text: ant_text for (_, _, pron_text), ant_text in res.items()}

    assert by_pron["his"] == "John"
    assert by_pron["her"] == "Mary"
    assert by_pron["it"] == "her book"
    assert by_pron["him"] == "John"


def test_coordinated_np_plural_agreement():
    doc = _make_doc("John and Mary went to their house. They loved it.")
    res = _resolved_map(doc)
    by_pron = {pron_text: ant_text for (_, _, pron_text), ant_text in res.items()}

    assert by_pron["their"] == "John and Mary"
    assert by_pron["They"] == "John and Mary"
    assert by_pron["it"] == "their house"


def test_binding_theory_condition_a_and_b():
    # Condition A: Reflexive bound in local clause
    doc1 = _make_doc("John saw himself in the mirror.")
    res1 = _resolved_map(doc1)
    assert any(p == "himself" and ant == "John" for (_, _, p), ant in res1.items())

    # Condition A + gender agreement: Reflexive binds to object when subject mismatches gender
    doc2 = _make_doc("Mary told Bill about himself.")
    res2 = _resolved_map(doc2)
    assert any(p == "himself" and ant == "Bill" for (_, _, p), ant in res2.items())

    # Condition A: Reflexive cannot bind across a finite clause with its own subject
    doc3 = _make_doc("John said Mary saw himself.")
    res3 = _resolved_map(doc3)
    assert not any(p == "himself" for (_, _, p) in res3)

    # Condition B: Non-reflexive pronoun cannot bind to co-argument in the same simple clause
    doc4 = _make_doc("John saw him.")
    res4 = _resolved_map(doc4)
    assert not any(p == "him" for (_, _, p) in res4)

    # Condition B: Possessor inside subject NP has an intervening NP node and CAN bind object pronoun
    doc5 = _make_doc("John's brother saw him.")
    res5 = _resolved_map(doc5)
    assert any(p == "him" and ant == "John" for (_, _, p), ant in res5.items())


def test_cataphora_and_condition_c():
    # Hobbs Step 8: Cataphora in fronted adverbial clause
    doc1 = _make_doc("Before he left, John locked the door.")
    res1 = _resolved_map(doc1)
    assert any(p == "he" and ant == "John" for (_, _, p), ant in res1.items())

    # Condition C: Matrix subject pronoun cannot cataphorically bind embedded R-expression
    doc2 = _make_doc("He said John was happy.")
    res2 = _resolved_map(doc2)
    assert not any(p == "He" for (_, _, p) in res2)


def test_subject_salience_and_recency():
    # Grammatical role / Hobbs distance: Subject ("John") prioritized over Object ("Bill")
    doc1 = _make_doc("John saw Bill. He waved.")
    res1 = _resolved_map(doc1)
    assert any(p == "He" and ant == "John" for (_, _, p), ant in res1.items())

    # Recency: Most recent sentence's subject ("Bill") prioritized over earlier sentence's ("John")
    doc2 = _make_doc("John walked in. Bill sat down. He smiled.")
    res2 = _resolved_map(doc2)
    assert any(p == "He" and ant == "Bill" for (_, _, p), ant in res2.items())


def test_pleonastic_it_ignored():
    doc = _make_doc("The castle stood on the hill. It rained yesterday.")
    res = _resolved_map(doc)
    assert not any(p.lower() == "it" for (_, _, p) in res)


def test_perform_coref_annotations_and_pipeline_step(monkeypatch: pytest.MonkeyPatch):
    # Story 001: passes with no model files under ROOT_DIR, using an in-memory InDocumentCoref.
    in_memory_model = InDocumentCoref()
    monkeypatch.setattr(
        "lang3s.nlp.pipeline.coref._pipeline_step.get_in_document_coref_model",
        lambda: in_memory_model,
    )
    monkeypatch.setattr("lang3s.nlp.pipeline.coref._indoc_coref._coref", None)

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

    # Verify constituent tree builder and singleton accessor
    tree = build_constituent_tree(doc.text.sentences[0])
    assert tree is not None
    assert tree.label == "S"
    assert get_hobbs_coref_model() is not None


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


def test_hobbs_perform_coref_with_preexisting_pronoun_entities():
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

    HobbsCoref().perform_coref(doc)
    assert len(doc.text.entities) == 2
