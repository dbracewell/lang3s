from lang3s.nlp.schema import AnnotationTypes, Document, Metadata
from lang3s.nlp.utils.dependency_tree import print_dependency_tree


def test_print_dependency_tree(capsys):
    doc = Document.create_text_document(
        document_id="doc-tree",
        document_title="Tree Test",
        text_content="Cats catch mice.",
    )
    doc.text.add_annotation(
        start=0,
        end=3,
        type_=AnnotationTypes.SENTENCE,
        value="sentence",
        content="Cats catch mice.",
        source="core",
        sentence_index=0,
    )
    # Head token: catch (ROOT)
    # Child 1: Cats (nsubj)
    # Child 2: mice (dobj)
    # Child 3: . (punct)
    catch = doc.text.add_annotation(
        start=1,
        end=2,
        type_=AnnotationTypes.TOKEN,
        value="catch",
        content="catch",
        source="core",
        sentence_index=0,
        metadata_json={Metadata.RELATION: "ROOT"},
    )
    doc.text.add_annotation(
        start=0,
        end=1,
        type_=AnnotationTypes.TOKEN,
        value="Cats",
        content="Cats",
        source="core",
        sentence_index=0,
        metadata_json={Metadata.RELATION: "nsubj", Metadata.HEAD: catch.start},
    )
    doc.text.add_annotation(
        start=2,
        end=3,
        type_=AnnotationTypes.TOKEN,
        value="mice",
        content="mice",
        source="core",
        sentence_index=0,
        metadata_json={Metadata.RELATION: "dobj", Metadata.HEAD: catch.start},
    )

    print_dependency_tree(catch)
    captured = capsys.readouterr()
    assert "catch (ROOT)" in captured.out
    assert "Cats (nsubj)" in captured.out
    assert "mice (dobj)" in captured.out
