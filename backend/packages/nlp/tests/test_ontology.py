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
    assert ontology.get_ontology_concept_for_mapping("event:killing") == "ALL.Process.Change.Killing"
    assert (
        ontology.get_ontology_concept_for_mapping("event:communication")
        == "ALL.Event.Communication.Communication_conversational"
    )
    assert ontology.get_ontology_concept_for_mapping("event:possession") == "ALL.Relation.Possession"
    assert ontology.get_ontology_concept_for_mapping("event:being_operational") == "ALL.State.Condition"

    # Empty mappings should not be registered
    assert ontology.get_ontology_concept_for_mapping("") is None


def test_verb_ontology_leaf_self_mappings_and_cleaned_frames():
    ontology = json_ontology_provider()

    verb_roots = ("Process", "Event", "Relation", "State")
    leaves = [
        node
        for root_name in verb_roots
        for node in ontology[root_name].ancestors
        if node.is_leaf
    ]
    assert len(leaves) > 0
    for leaf in leaves:
        assert ontology.get_ontology_concept_for_mapping(f"event:{leaf.name}") == leaf.path

    for expected_leaf in ("Initiation", "Birth", "Emotion_experience", "Assistance", "Legal_and_Control"):
        assert expected_leaf in ontology
        assert ontology.get_ontology_concept_for_mapping(f"event:{expected_leaf}") == ontology[expected_leaf].path

    removed_concrete_frames = (
        "event:BUILDINGS",
        "event:BUILDING_SUBPARTS",
        "event:FASTENER",
        "event:ORGANIZATION",
    )
    for removed_concrete_frame in removed_concrete_frames:
        assert ontology.get_ontology_concept_for_mapping(removed_concrete_frame) is None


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


def test_ontology_repr_finishes_with_parent_links():
    # Isolate repr so a regression in circular-reference handling cannot hang pytest.
    import subprocess
    import sys

    result = subprocess.run(
        [
            sys.executable,
            "-c",
            "from lang3s.nlp.ontology.json_provider import json_ontology_provider; "
            "ontology = json_ontology_provider(); "
            "print(repr(ontology)); print(repr(ontology['Person']))",
        ],
        capture_output=True,
        text=True,
        timeout=10,
    )
    assert result.returncode == 0, result.stderr
    assert "Ontology(" in result.stdout
    assert "parent_node=" not in result.stdout


def test_set_inheritable_property_preserves_tree():
    from lang3s.nlp.ontology.core import OntologyProperty

    ontology = Ontology()
    parent = ontology.add_node("Parent", "parent", ontology.root)
    child = ontology.add_node("Child", "child", parent)
    grandchild = ontology.add_node("Grandchild", "grandchild", child)
    ontology.set_property(parent, "visible", OntologyProperty(value=True, dataType="boolean", inherit=True))
    assert parent.children == [child]
    assert child.children == [grandchild]
    assert child.properties["visible"].value is True
    assert grandchild.properties["visible"].definedBy == parent.path
