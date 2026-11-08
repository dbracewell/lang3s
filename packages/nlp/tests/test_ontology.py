from lang3s.nlp.ontology import get_ontology
from lang3s.nlp.ontology.core import Ontology
from lang3s.nlp.ontology.json_provider import json_ontology_provider


def test_json_ontology_provider_creation():
    ontology = json_ontology_provider()
    assert isinstance(ontology, Ontology)
    assert ontology.root.name == "ALL"
    assert ontology.root.path == "ALL"
    assert len(ontology.root.children) == 5

    child_names = [c.name for c in ontology.root.children]
    assert "Entity" in child_names
    assert "Process" in child_names
    assert "Event" in child_names
    assert "Relation" in child_names
    assert "State" in child_names


def test_get_ontology_singleton_and_refresh():
    ont1 = get_ontology(refresh=True)
    ont2 = get_ontology(refresh=False)
    assert ont1 is ont2

    ont3 = get_ontology(refresh=True)
    assert ont3 is not None
    assert ont3.root.name == "ALL"


def test_ontology_nodes_and_paths():
    ontology = json_ontology_provider()

    # Access by path and by name
    assert "ALL.Entity" in ontology
    assert "Entity" in ontology
    assert "Person" in ontology
    assert "ALL.Entity.Physical.Animate.Person" in ontology

    person_node = ontology["Person"]
    assert person_node.name == "Person"
    assert person_node.path == "ALL.Entity.Physical.Animate.Person"
    assert person_node.parent_node is not None
    assert person_node.parent_node.name == "Animate"
    assert person_node.parent_id is not None
    assert person_node.parent_id == person_node.parent_node.id
    assert person_node.is_leaf is True


def test_ontology_mappings():
    ontology = json_ontology_provider()

    assert ontology.get_ontology_concept_for_mapping("entity:PERSON") == "ALL.Entity.Physical.Animate.Person"
    assert (
        ontology.get_ontology_concept_for_mapping("entity:GPE")
        == "ALL.Entity.Physical.Inanimate.Spatial_Geographic.Geo_Political_Entity"
    )
    assert ontology.get_ontology_concept_for_mapping("process:killing") == "ALL.Process.Change.Killing"
    assert ontology.get_ontology_concept_for_mapping("event:communication") == "ALL.Event.Communication"
    assert ontology.get_ontology_concept_for_mapping("relation:possession") == "ALL.Relation.Possession"
    assert ontology.get_ontology_concept_for_mapping("state:condition") == "ALL.State.Condition"

    # Empty mappings should not be registered
    assert ontology.get_ontology_concept_for_mapping("") is None


def test_ontology_properties_inheritance():
    ontology = json_ontology_provider()

    # Geo_Political_Entity has isAgentive
    gpe = ontology["Geo_Political_Entity"]
    assert "isAgentive" in gpe.properties
    assert gpe.properties["isAgentive"].value is True

    # Digital_Identifier has ml_tagged = False with inherit = True
    di = ontology["Digital_Identifier"]
    assert "ml_tagged" in di.properties
    assert di.properties["ml_tagged"].value is False

    # Handle, Tag, Locator inherit ml_tagged = False
    for leaf in ["Handle", "Tag", "Locator"]:
        node = ontology[leaf]
        assert "ml_tagged" in node.properties
        assert node.properties["ml_tagged"].value is False
        assert node.properties["ml_tagged"].definedBy == di.path


def test_ontology_compatibility():
    ontology = json_ontology_provider()

    # Same type
    assert ontology.is_compatible("Person", "Person") is True
    assert ontology.compatibility_score("Person", "Person") == 1.0

    # Siblings
    assert ontology.is_compatible("Location", "Facility") is True
    assert ontology.compatibility_score("Location", "Facility") == 0.5

    # Distinct branches under Entity (Physical vs Abstract)
    assert ontology.is_compatible("Person", "Organization") is False
    assert ontology.compatibility_score("Person", "Organization") == 0.0

    # Cross-tree (Entity vs Process)
    assert ontology.is_compatible("Person", "Process") is False
    assert ontology.compatibility_score("Person", "Process") == 0.0


def test_ontology_ancestors_and_labels():
    ontology = json_ontology_provider()

    entity_ancestors = ontology["ALL.Entity"].ancestors
    assert len(entity_ancestors) > 0

    valid_labels = [
        o.name
        for o in entity_ancestors
        if o.is_leaf and (not o.properties.get("ml_tagged") or o.properties["ml_tagged"].value)
    ]

    assert "Person" in valid_labels
    assert "Organization" in valid_labels
    assert "Location" in valid_labels
    # Digital identifiers should be excluded because ml_tagged is False
    assert "Handle" not in valid_labels
    assert "Tag" not in valid_labels
    assert "Locator" not in valid_labels
