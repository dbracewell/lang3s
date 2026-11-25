from sqlalchemy_utils import Ltree

from lang3s.services.common.text_models import (
    DocumentModel,
    TextAnnotationModel,
    TextModel,
)
from lang3s.services.domain.ontology.models import AnnotationOntologyMappingModel, OntologyModel


def test_ontology_models_instantiation_and_repr():
    ontology = OntologyModel(
        id=1,
        name="Entity",
        description="Root entity concept",
        color="#ff0000",
        path=Ltree("ALL.Entity"),
        properties={"ml_tagged": True},
    )
    assert repr(ontology) == "<OntologyModel id=1>"
    assert ontology.name == "Entity"
    assert ontology.path.path == "ALL.Entity"

    mapping = AnnotationOntologyMappingModel(
        id=10,
        mapping="entity:PERSON",
        ontology_id=1,
    )
    assert repr(mapping) == "<AnnotationOntologyMappingModel id=10>"
    assert mapping.mapping == "entity:PERSON"
    assert mapping.ontology_id == 1


def test_text_models_instantiation_and_repr():
    doc = DocumentModel(
        id="doc-100",
        title="Test Document",
        metadata_json={"author": "Alice"},
    )
    assert doc.id == "doc-100"
    assert doc.title == "Test Document"
    assert doc.metadata_json["author"] == "Alice"

    text = TextModel(
        id="text-100",
        document_id="doc-100",
        content="Testing models.",
        metadata_json={},
    )
    assert text.id == "text-100"
    assert text.document_id == "doc-100"
    assert text.content == "Testing models."

    annotation = TextAnnotationModel(
        id="anno-1",
        content="Testing",
        cleaned="test",
        normalized="testing",
        start=0,
        end=1,
        type_="token",
        value="Testing",
        source="core",
        mapping="none",
        sentence_index=0,
        sentence_id="sent-1",
        is_stopword=False,
    )
    assert annotation.id == "anno-1"
    assert annotation.start == 0
    assert annotation.end == 1
    assert annotation.type_ == "token"
