import copy
import json
from pathlib import Path
from types import SimpleNamespace

import nltk.corpus
import pytest

from lang3s.training.event.build_verb_ontology import (
    ONTOLOGY_HIERARCHY,
    build_verb_ontology,
    validate_ontology_against_framenet,
)


def test_build_preserves_hierarchy_and_qualifies_mappings():
    original = copy.deepcopy(ONTOLOGY_HIERARCHY)
    result = build_verb_ontology()
    pairs = [(original[key], result[key]) for key in original]
    while pairs:
        source, built = pairs.pop()
        assert built["name"] == source["name"]
        assert len(built["children"]) == len(source["children"])
        assert len({c["name"] for c in built["children"]}) == len(built["children"])
        expected = [m if m.lower().startswith("event:") else f"event:{m}" for m in source["mappings"]]
        if not source["children"]:
            self_mapping = f"event:{source['name']}"
            if self_mapping.lower() not in {m.lower() for m in expected}:
                expected.insert(0, self_mapping)
        assert built["mappings"] == expected
        pairs.extend(zip(source["children"], built["children"]))
    assert ONTOLOGY_HIERARCHY == original
    assert build_verb_ontology() == result
    result["Process"]["children"].clear()
    assert ONTOLOGY_HIERARCHY == original


def test_bundled_ontology_matches_generator():
    packages = Path(__file__).resolve().parents[2]
    bundled = packages / "nlp/src/lang3s/nlp/ontology/verb_ontology.json"
    assert json.loads(bundled.read_text()) == build_verb_ontology()


def test_validate_ontology_against_framenet_reports_invalid_frames(monkeypatch: pytest.MonkeyPatch):
    fake_frames = [
        SimpleNamespace(name="Killing", lexUnit={"kill.v": {}}),
        SimpleNamespace(name="Buildings", lexUnit={"house.n": {}, "building.n": {}}),
    ]
    monkeypatch.setattr(nltk.corpus, "framenet", SimpleNamespace(frames=lambda: fake_frames))

    bad_hierarchy = {
        "Process": {
            "name": "Process",
            "description": "root",
            "mappings": [],
            "children": [
                {"name": "LeafA", "description": "a", "children": [], "mappings": ["KILLING", "BUILDINGS"]},
                {"name": "LeafB", "description": "b", "children": [], "mappings": ["KILLING", "NONEXISTENT_FRAME"]},
            ],
        }
    }

    errors = validate_ontology_against_framenet(bad_hierarchy)
    assert any("Non-verbal FrameNet frame 'BUILDINGS'" in e for e in errors)
    assert any("Duplicate frame 'KILLING'" in e for e in errors)
    assert any("Unknown FrameNet frame 'NONEXISTENT_FRAME'" in e for e in errors)
