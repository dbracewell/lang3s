import copy
import json
from pathlib import Path

from lang3s.training.event.build_verb_ontology import ONTOLOGY_HIERARCHY, build_verb_ontology


def test_build_preserves_hierarchy_and_qualifies_mappings():
    original = copy.deepcopy(ONTOLOGY_HIERARCHY)
    result = build_verb_ontology()
    pairs = [(original[key], result[key]) for key in original]
    while pairs:
        source, built = pairs.pop()
        assert built["name"] == source["name"]
        assert len(built["children"]) == len(source["children"])
        assert len({c["name"] for c in built["children"]}) == len(built["children"])
        assert built["mappings"] == [m if m.lower().startswith("event:") else f"event:{m}" for m in source["mappings"]]
        pairs.extend(zip(source["children"], built["children"]))
    assert "event:process:change" in result["Process"]["children"][0]["mappings"]
    assert ONTOLOGY_HIERARCHY == original
    assert build_verb_ontology() == result
    result["Process"]["children"].clear()
    assert ONTOLOGY_HIERARCHY == original


def test_bundled_ontology_matches_generator():
    packages = Path(__file__).resolve().parents[2]
    bundled = packages / "nlp/src/lang3s/nlp/ontology/verb_ontology.json"
    assert json.loads(bundled.read_text()) == build_verb_ontology()
