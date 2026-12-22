"""Story 159: cross-document coreference engine in ``lang3s.nlp.pipeline.kb``."""

from __future__ import annotations

import json
import math
import os
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from lang3s.nlp.ontology.json_provider import json_ontology_provider
from lang3s.nlp.schema import AnnotationTypes, Document, Metadata


def _kb() -> Any:
    """Import ``lang3s.nlp.pipeline.kb`` lazily so each Red-phase test fails cleanly while missing."""
    import importlib

    return importlib.import_module("lang3s.nlp.pipeline.kb")


def _unit(vec: Sequence[float]) -> list[float]:
    norm = math.sqrt(sum(v * v for v in vec))
    return [v / norm for v in vec] if norm > 0 else list(vec)


def _make_doc(
    doc_id: str,
    text: str,
    sentences: list[tuple[int, int, str, list[float] | None]],
    entities: list[dict[str, Any]],
) -> Document:
    """Build a lightweight Document with sentences and entity annotations (no heavy NLP models)."""
    doc = Document.create_text_document(
        document_id=doc_id,
        document_title=f"Title {doc_id}",
        text_content=text,
    )
    for idx, (start, end, content, emb) in enumerate(sentences):
        doc.text.add_annotation(
            id=f"{doc_id}-sent-{idx}",
            content=content,
            start=start,
            end=end,
            sentence_index=idx,
            type_=AnnotationTypes.SENTENCE,
            value="SENTENCE",
            source="test",
            embedding=np.array(emb, dtype=np.float32) if emb is not None else np.zeros(4, dtype=np.float32),
        )
    for ent in entities:
        emb = ent.get("embedding")
        doc.text.add_annotation(
            id=ent["id"],
            content=ent["content"],
            start=ent["start"],
            end=ent["end"],
            sentence_index=ent.get("sentence_index", 0),
            type_=AnnotationTypes.ENTITY,
            value=ent["value"],
            source="test",
            embedding=np.array(emb, dtype=np.float32) if emb is not None else np.zeros(4, dtype=np.float32),
            metadata_json=dict(ent.get("metadata", {})),
        )
    return doc


# --------------------------------------------------------------------------------------------------------------------
# Criterion 1: extract_doc_entity_profiles
# --------------------------------------------------------------------------------------------------------------------


def test_extract_doc_entity_profiles_groups_coref_clusters_and_handles_pronouns():
    kb = _kb()
    ontology = json_ontology_provider()

    doc = _make_doc(
        "doc-1",
        "Dr. Jane Doe met Acme Corp. She praised Doe on Monday for $100.",
        sentences=[
            (0, 6, "Dr. Jane Doe met Acme Corp.", [1.0, 0.0, 0.0, 0.0]),
            (6, 13, "She praised Doe on Monday for $100.", [0.0, 1.0, 0.0, 0.0]),
        ],
        entities=[
            {
                "id": "m-jane",
                "content": "Dr. Jane Doe",
                "start": 0,
                "end": 3,
                "sentence_index": 0,
                "value": "ALL.Entity.Physical.Animate.Person",
                "embedding": [3.0, 0.0, 0.0, 0.0],
            },
            {
                "id": "m-she",
                "content": "She",
                "start": 6,
                "end": 7,
                "sentence_index": 1,
                "value": "ALL.Entity.Physical.Animate.Person",
                "embedding": [0.0, 0.0, 0.0, 0.0],  # falls back to sentence 1 embedding [0, 1, 0, 0]
                "metadata": {Metadata.COREF: "m-jane"},
            },
            {
                "id": "m-doe",
                "content": "Doe",
                "start": 8,
                "end": 9,
                "sentence_index": 1,
                "value": "ALL.Entity.Physical.Animate.Person",
                "embedding": [0.0, 3.0, 0.0, 0.0],
                "metadata": {Metadata.COREF: "m-jane"},
            },
            {
                "id": "m-acme",
                "content": "Acme Corp.",
                "start": 4,
                "end": 6,
                "sentence_index": 0,
                "value": "ALL.Entity.Abstract.Social_And_Collective.Organization",
                "embedding": [0.0, 0.0, 2.0, 0.0],
            },
            # Non-KB-eligible annotations must be excluded:
            {
                "id": "m-monday",
                "content": "Monday",
                "start": 10,
                "end": 11,
                "sentence_index": 1,
                "value": "ALL.Entity.Abstract.Temporal_And_Occurrence.Date",
                "embedding": [0.0, 0.0, 0.0, 1.0],
            },
            {
                "id": "m-money",
                "content": "$100",
                "start": 12,
                "end": 13,
                "sentence_index": 1,
                "value": "ALL.Entity.Abstract.Value_And_Quantification.Money",
                "embedding": [0.0, 0.0, 0.0, 1.0],
            },
        ],
    )

    profiles = kb.extract_doc_entity_profiles(doc, ontology)
    assert len(profiles) == 2

    by_name = {p.canonical_name: p for p in profiles}
    assert "Dr. Jane Doe" in by_name
    assert "Acme Corp." in by_name

    jane = by_name["Dr. Jane Doe"]
    assert jane.document_id == "doc-1"
    assert jane.ontology_path == "ALL.Entity.Physical.Animate.Person"
    assert set(jane.mention_ids) == {"m-jane", "m-she", "m-doe"}
    assert "Dr. Jane Doe" in jane.aliases
    assert "Doe" in jane.aliases
    assert all(alias.lower() != "she" for alias in jane.aliases)
    # Embedding must be L2-normalized and combine mention/sentence vectors.
    assert math.isclose(math.sqrt(sum(v * v for v in jane.embedding)), 1.0, rel_tol=1e-5)
    assert jane.embedding[0] > 0 and jane.embedding[1] > 0

    acme = by_name["Acme Corp."]
    assert acme.mention_ids == ["m-acme"]
    assert acme.aliases == ["Acme Corp."]
    assert acme.ontology_path == "ALL.Entity.Abstract.Social_And_Collective.Organization"
    assert acme.embedding == pytest.approx([0.0, 0.0, 1.0, 0.0], abs=1e-5)


# --------------------------------------------------------------------------------------------------------------------
# Criterion 2: Blocking key generation
# --------------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("surface", "expected_keys"),
    [
        ("Dr. John Smith", {"john smith", "smith", "js"}),
        ("The Acme Corp., Inc.", {"acme"}),
        ("United Nations", {"united nations", "nations", "un"}),
        ("United States of America", {"united states of america", "america", "usa"}),
        ("OpenAI LLC", {"openai"}),
        ("Mrs. Angela Merkel", {"angela merkel", "merkel", "am"}),
        ("U.N.", {"un"}),
        ("Barack Hussein Obama", {"barack hussein obama", "obama", "bho"}),
    ],
)
def test_generate_blocking_keys_normalization_surname_and_acronym(surface: str, expected_keys: set[str]):
    kb = _kb()
    keys = set(kb.generate_blocking_keys(surface))
    assert expected_keys <= keys, f"for {surface!r}, expected {expected_keys} <= {keys}"


def test_normalize_surface_form_strips_honorifics_the_punctuation_and_corporate_suffixes():
    kb = _kb()
    assert kb.normalize_surface_form("The Microsoft Corporation, Inc.") == "microsoft"
    assert kb.normalize_surface_form("Prof. Alan Turing") == "alan turing"
    assert kb.normalize_surface_form("Widget Co. Ltd.") == "widget"
    assert kb.normalize_surface_form("General Electric") == "general electric"


# --------------------------------------------------------------------------------------------------------------------
# Criterion 3: Scoring, incompatible ontology rejection, and homonym separation
# --------------------------------------------------------------------------------------------------------------------


def test_crossdoc_resolver_strictly_rejects_incompatible_ontology_types():
    kb = _kb()
    ontology = json_ontology_provider()
    resolver = kb.CrossDocResolver(ontology=ontology)

    profile = kb.DocEntityProfile(
        document_id="doc-1",
        canonical_name="Apple",
        aliases=["Apple"],
        ontology_path="ALL.Entity.Abstract.Social_And_Collective.Organization",
        mention_ids=["m1"],
        embedding=[1.0, 0.0, 0.0, 0.0],
    )
    incompatible_candidate = kb.KBCandidate(
        id=1,
        canonical_name="Apple",
        aliases=["Apple"],
        ontology_path="ALL.Entity.Physical.Animate.Person",
        type_counts={"ALL.Entity.Physical.Animate.Person": 2},
        embedding=[1.0, 0.0, 0.0, 0.0],
        cluster_count=2,
        mention_count=2,
    )

    assert resolver.score_pair(profile, incompatible_candidate) == 0.0

    result = resolver.resolve([profile], lookup=lambda _keys, _emb: [incompatible_candidate])
    assert len(result.created) == 1
    assert result.updated == []
    assert result.links[0].kb_entity_id == result.created[0].id
    assert result.links[0].kb_entity_id != incompatible_candidate.id


def test_crossdoc_resolver_separates_homonyms_via_context_embeddings():
    kb = _kb()
    ontology = json_ontology_provider()
    resolver = kb.CrossDocResolver(ontology=ontology)

    # Same name and same ontology type, but orthogonal context embeddings -> must NOT merge.
    basketball_jordan = kb.KBCandidate(
        id=10,
        canonical_name="Jordan",
        aliases=["Jordan"],
        ontology_path="ALL.Entity.Physical.Animate.Person",
        type_counts={"ALL.Entity.Physical.Animate.Person": 1},
        embedding=[1.0, 0.0, 0.0, 0.0],
        cluster_count=1,
        mention_count=1,
    )
    scientist_jordan = kb.DocEntityProfile(
        document_id="doc-2",
        canonical_name="Jordan",
        aliases=["Jordan"],
        ontology_path="ALL.Entity.Physical.Animate.Person",
        mention_ids=["m-sci"],
        embedding=[0.0, 1.0, 0.0, 0.0],
    )

    result = resolver.resolve([scientist_jordan], lookup=lambda _keys, _emb: [basketball_jordan])
    assert len(result.created) == 1
    assert result.updated == []
    assert result.links[0].kb_entity_id == result.created[0].id


def test_crossdoc_resolver_links_acronym_and_surname_with_compatible_context():
    kb = _kb()
    ontology = json_ontology_provider()
    resolver = kb.CrossDocResolver(ontology=ontology)

    un_candidate = kb.KBCandidate(
        id=20,
        canonical_name="UN",
        aliases=["UN"],
        ontology_path="ALL.Entity.Abstract.Social_And_Collective.Organization",
        type_counts={"ALL.Entity.Abstract.Social_And_Collective.Organization": 1},
        embedding=_unit([0.9, 0.1, 0.0, 0.0]),
        cluster_count=1,
        mention_count=1,
    )
    un_profile = kb.DocEntityProfile(
        document_id="doc-3",
        canonical_name="United Nations",
        aliases=["United Nations"],
        ontology_path="ALL.Entity.Abstract.Social_And_Collective.Organization",
        mention_ids=["m-un"],
        embedding=_unit([0.88, 0.12, 0.0, 0.0]),
    )

    result = resolver.resolve([un_profile], lookup=lambda _keys, _emb: [un_candidate])
    assert result.created == []
    assert len(result.updated) == 1
    updated = result.updated[0]
    assert updated.id == 20
    # Canonical name prefers full proper name over acronym.
    assert updated.canonical_name == "United Nations"
    assert set(updated.aliases) == {"UN", "United Nations"}
    assert result.links[0].kb_entity_id == 20


# --------------------------------------------------------------------------------------------------------------------
# Criteria 4 & 5: Incremental resolution, in-batch linking, majority ontology type, weighted embedding, canonical name
# --------------------------------------------------------------------------------------------------------------------


def test_crossdoc_resolver_in_batch_linking_and_majority_type_updates():
    kb = _kb()
    ontology = json_ontology_provider()
    resolver = kb.CrossDocResolver(ontology=ontology)

    # Profile 1 creates a new KB entity with surname "Obama" and parent type "Spatial_Geographic" vs leaf?
    # Use compatible Location/Geo_Political_Entity/Spatial_Geographic for type-tie/majority test!
    p1 = kb.DocEntityProfile(
        document_id="doc-1",
        canonical_name="NYC",
        aliases=["NYC"],
        ontology_path="ALL.Entity.Physical.Inanimate.Spatial_Geographic",
        mention_ids=["m1"],
        embedding=_unit([1.0, 0.0, 0.0, 0.0]),
    )
    p2 = kb.DocEntityProfile(
        document_id="doc-2",
        canonical_name="New York City",
        aliases=["New York City", "NYC"],
        ontology_path="ALL.Entity.Physical.Inanimate.Spatial_Geographic.Geo_Political_Entity",
        mention_ids=["m2", "m3"],
        embedding=_unit([0.9, 0.4, 0.0, 0.0]),
    )
    p3 = kb.DocEntityProfile(
        document_id="doc-3",
        canonical_name="New York City",
        aliases=["New York City"],
        ontology_path="ALL.Entity.Physical.Inanimate.Spatial_Geographic.Location",
        mention_ids=["m4"],
        embedding=_unit([0.95, 0.3, 0.0, 0.0]),
    )

    result = resolver.resolve([p1, p2, p3], lookup=lambda _keys, _emb: [])
    # All three should link into ONE newly created KB entity from p1.
    assert len(result.created) == 1
    assert result.updated == []

    entity = result.created[0]
    assert entity.cluster_count == 3
    assert entity.mention_count == 4
    assert entity.canonical_name == "New York City"
    assert set(entity.aliases) == {"NYC", "New York City"}
    assert entity.type_counts == {
        "ALL.Entity.Physical.Inanimate.Spatial_Geographic": 1,
        "ALL.Entity.Physical.Inanimate.Spatial_Geographic.Geo_Political_Entity": 1,
        "ALL.Entity.Physical.Inanimate.Spatial_Geographic.Location": 1,
    }
    # Tie count=1 across 3 paths: deeper paths (depth 6) beat depth 5,
    # and alphabetically Geo_Political_Entity < Location.
    assert entity.ontology_path == "ALL.Entity.Physical.Inanimate.Spatial_Geographic.Geo_Political_Entity"
    assert math.isclose(math.sqrt(sum(v * v for v in entity.embedding)), 1.0, rel_tol=1e-5)

    # All 4 mention IDs link to the same KB entity.
    assert {link.annotation_id for link in result.links} == {"m1", "m2", "m3", "m4"}
    assert {link.kb_entity_id for link in result.links} == {entity.id}


def test_crossdoc_resolver_majority_type_wins_and_weighted_mean_embedding():
    kb = _kb()
    ontology = json_ontology_provider()
    resolver = kb.CrossDocResolver(ontology=ontology)

    existing = kb.KBCandidate(
        id=99,
        canonical_name="Paris",
        aliases=["Paris"],
        ontology_path="ALL.Entity.Physical.Inanimate.Spatial_Geographic.Geo_Political_Entity",
        type_counts={
            "ALL.Entity.Physical.Inanimate.Spatial_Geographic.Geo_Political_Entity": 1,
            "ALL.Entity.Physical.Inanimate.Spatial_Geographic.Location": 1,
        },
        embedding=_unit([1.0, 0.0, 0.0, 0.0]),
        cluster_count=2,
        mention_count=5,
    )
    incoming = kb.DocEntityProfile(
        document_id="doc-9",
        canonical_name="Paris",
        aliases=["Paris"],
        ontology_path="ALL.Entity.Physical.Inanimate.Spatial_Geographic.Location",
        mention_ids=["m-paris"],
        embedding=_unit([0.8, 0.6, 0.0, 0.0]),
    )

    result = resolver.resolve([incoming], lookup=lambda _keys, _emb: [existing])
    assert len(result.updated) == 1
    updated = result.updated[0]
    assert updated.cluster_count == 3
    assert updated.mention_count == 6
    assert updated.type_counts["ALL.Entity.Physical.Inanimate.Spatial_Geographic.Location"] == 2
    assert updated.ontology_path == "ALL.Entity.Physical.Inanimate.Spatial_Geographic.Location"
    # Weighted mean: (2 * [1, 0, 0, 0] + 1 * [0.8, 0.6, 0, 0]) / 3 normalized.
    expected_emb = _unit([(2.0 + 0.8) / 3.0, 0.6 / 3.0, 0.0, 0.0])
    assert updated.embedding == pytest.approx(expected_emb, abs=1e-5)


# --------------------------------------------------------------------------------------------------------------------
# Criterion 6: Same-document non-coref clusters resolve to one KB entity without mutating Document
# --------------------------------------------------------------------------------------------------------------------


def test_same_document_non_coref_clusters_resolve_to_one_kb_entity_without_mutating_doc():
    kb = _kb()
    ontology = json_ontology_provider()
    resolver = kb.CrossDocResolver(ontology=ontology)

    doc = _make_doc(
        "doc-same",
        "Barack Obama spoke in Chicago. Later, Obama greeted the crowd.",
        sentences=[
            (0, 6, "Barack Obama spoke in Chicago.", [1.0, 0.0, 0.0, 0.0]),
            (6, 12, "Later, Obama greeted the crowd.", [0.95, 0.1, 0.0, 0.0]),
        ],
        entities=[
            {
                "id": "e-full",
                "content": "Barack Obama",
                "start": 0,
                "end": 2,
                "sentence_index": 0,
                "value": "ALL.Entity.Physical.Animate.Person",
                "embedding": [0.95, 0.1, 0.0, 0.0],
                # No Metadata.COREF linking e-last to e-full: two distinct in-doc clusters.
            },
            {
                "id": "e-last",
                "content": "Obama",
                "start": 7,
                "end": 8,
                "sentence_index": 1,
                "value": "ALL.Entity.Physical.Animate.Person",
                "embedding": [0.96, 0.08, 0.0, 0.0],
            },
        ],
    )

    before_snapshot = [
        (ann.id, ann.content, ann.value, dict(ann.metadata_json)) for ann in doc.text.annotations
    ]

    profiles = kb.extract_doc_entity_profiles(doc, ontology)
    assert len(profiles) == 2

    result = resolver.resolve(profiles, lookup=lambda _keys, _emb: [])
    assert len(result.created) == 1
    kb_id = result.created[0].id
    assert result.created[0].canonical_name == "Barack Obama"
    assert {(link.annotation_id, link.kb_entity_id) for link in result.links} == {
        ("e-full", kb_id),
        ("e-last", kb_id),
    }

    # Document annotations and Metadata.COREF must be completely untouched.
    after_snapshot = [
        (ann.id, ann.content, ann.value, dict(ann.metadata_json)) for ann in doc.text.annotations
    ]
    assert after_snapshot == before_snapshot


# --------------------------------------------------------------------------------------------------------------------
# Lightweight package import hygiene
# --------------------------------------------------------------------------------------------------------------------


def test_kb_package_import_loads_no_heavy_libraries(tmp_path: Path):
    env = dict(os.environ)
    env["ROOT_DIR"] = str(tmp_path / "does-not-exist")
    env.pop("LANG3S_ENV_FILE", None)
    script = (
        "import json, sys, lang3s.nlp.pipeline.kb; "
        "heavy = ['numpy', 'torch', 'spacy', 'gliner', 'transformers', 'sklearn']; "
        "print('@@LEAKED@@' + json.dumps([m for m in heavy if m in sys.modules]))"
    )
    proc = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, env=env, timeout=60)
    assert proc.returncode == 0, proc.stderr
    lines = [line for line in proc.stdout.splitlines() if line.startswith("@@LEAKED@@")]
    assert len(lines) == 1, proc.stdout
    assert json.loads(lines[0].removeprefix("@@LEAKED@@")) == []


# --------------------------------------------------------------------------------------------------------------------
# Story 166: Pronoun-only cluster filtering, gender persistence/fallback, and person sieve constraints
# --------------------------------------------------------------------------------------------------------------------


def test_story_166_skips_pronoun_only_clusters_but_keeps_coreferent_pronouns():
    kb = _kb()
    ontology = json_ontology_provider()
    person_path = "ALL.Entity.Physical.Animate.Person"

    # Doc with: (1) a pronoun-only cluster ("he" -> "him"), and (2) a named cluster ("Alice" -> "she").
    doc = _make_doc(
        "doc-pronouns",
        "He told him that Alice said she agreed.",
        sentences=[(0, 8, "He told him that Alice said she agreed.", [1.0, 0.0, 0.0, 0.0])],
        entities=[
            {"id": "p1", "start": 0, "end": 1, "content": "He", "value": person_path},
            {"id": "p2", "start": 2, "end": 3, "content": "him", "value": person_path, "metadata": {"coref": "p1"}},
            {"id": "e1", "start": 4, "end": 5, "content": "Alice", "value": person_path},
            {"id": "e2", "start": 6, "end": 7, "content": "she", "value": person_path, "metadata": {"coref": "e1"}},
        ],
    )

    profiles = kb.extract_doc_entity_profiles(doc, ontology)
    assert len(profiles) == 1
    assert profiles[0].canonical_name == "Alice"
    assert set(profiles[0].mention_ids) == {"e1", "e2"}


def test_story_166_extract_profiles_reads_gender_metadata_and_falls_back_to_lexicon_and_title():
    kb = _kb()
    ontology = json_ontology_provider()
    person_path = "ALL.Entity.Physical.Animate.Person"

    doc = _make_doc(
        "doc-gender",
        "Alex met Mrs. Carter and David.",
        sentences=[(0, 6, "Alex met Mrs. Carter and David.", [1.0, 0.0, 0.0, 0.0])],
        entities=[
            {
                "id": "e1",
                "start": 0,
                "end": 1,
                "content": "Alex",
                "value": person_path,
                "metadata": {"gender": ["Fem"]},
            },
            {
                "id": "e2",
                "start": 2,
                "end": 4,
                "content": "Mrs. Carter",
                "value": person_path,
            },
            {
                "id": "e3",
                "start": 5,
                "end": 6,
                "content": "David",
                "value": person_path,
            },
        ],
    )

    profiles = kb.extract_doc_entity_profiles(doc, ontology)
    by_name = {p.canonical_name: p for p in profiles}
    assert by_name["Alex"].genders == ["Fem"]
    assert by_name["Mrs. Carter"].genders == ["Fem"]
    assert by_name["David"].genders == ["Masc"]


def test_story_166_gender_clash_veto_and_narrowing_on_merge():
    kb = _kb()
    ontology = json_ontology_provider()
    person_path = "ALL.Entity.Physical.Animate.Person"
    resolver = kb.CrossDocResolver(ontology)

    emb = [1.0, 0.0, 0.0, 0.0]
    p_masc = kb.DocEntityProfile(
        document_id="d1",
        canonical_name="Alex Taylor",
        aliases=["Alex Taylor"],
        ontology_path=person_path,
        mention_ids=["m1"],
        embedding=emb,
        genders=["Masc"],
    )
    c_fem = kb.KBCandidate(
        id=1,
        canonical_name="Alex Taylor",
        ontology_path=person_path,
        aliases=["Alex Taylor"],
        type_counts={person_path: 1},
        embedding=emb,
        genders=["Fem"],
    )
    assert resolver.score_pair(p_masc, c_fem) == 0.0

    # Compatible gender narrowing: ["Fem", "Masc"] + ["Fem"] -> ["Fem"]
    c_both = kb.KBCandidate(
        id=2,
        canonical_name="Alex Taylor",
        ontology_path=person_path,
        aliases=["Alex Taylor"],
        type_counts={person_path: 1},
        embedding=emb,
        genders=["Fem", "Masc"],
    )
    p_fem = p_masc.model_copy(update={"document_id": "d2", "mention_ids": ["m2"], "genders": ["Fem"]})
    res = resolver.resolve([p_fem], lookup=lambda _k, _e: [c_both])
    assert len(res.updated) == 1
    assert res.updated[0].genders == ["Fem"]


def test_story_166_person_name_sieve_vetoes_and_compatible_matches():
    kb = _kb()
    ontology = json_ontology_provider()
    person_path = "ALL.Entity.Physical.Animate.Person"
    resolver = kb.CrossDocResolver(ontology)
    same_emb = [1.0, 0.0, 0.0, 0.0]

    # 1. Same surname + different given name, even with shared bare-surname alias "Smith" and identical embedding
    john = kb.DocEntityProfile(
        document_id="d1",
        canonical_name="John Smith",
        aliases=["John Smith", "Smith"],
        ontology_path=person_path,
        mention_ids=["m1"],
        embedding=same_emb,
    )
    jane = kb.KBCandidate(
        id=1,
        canonical_name="Jane Smith",
        ontology_path=person_path,
        aliases=["Jane Smith", "Smith"],
        type_counts={person_path: 1},
        embedding=same_emb,
    )
    assert resolver.score_pair(john, jane) == 0.0

    # 2. Conflicting middle initials: George W. Bush vs George H. W. Bush
    gwb = kb.DocEntityProfile(
        document_id="d1",
        canonical_name="George W. Bush",
        aliases=["George W. Bush", "Bush"],
        ontology_path=person_path,
        mention_ids=["m2"],
        embedding=same_emb,
    )
    ghwb = kb.KBCandidate(
        id=2,
        canonical_name="George H. W. Bush",
        ontology_path=person_path,
        aliases=["George H. W. Bush", "Bush"],
        type_counts={person_path: 1},
        embedding=same_emb,
    )
    assert resolver.score_pair(gwb, ghwb) == 0.0

    # 3. Disjoint multi-token person names: John Smith vs Mary Jones
    mary = kb.KBCandidate(
        id=3,
        canonical_name="Mary Jones",
        ontology_path=person_path,
        aliases=["Mary Jones"],
        type_counts={person_path: 1},
        embedding=same_emb,
    )
    assert resolver.score_pair(john, mary) == 0.0

    # 4. Compatible initial: J. Smith <-> John Smith
    j_smith = kb.DocEntityProfile(
        document_id="d2",
        canonical_name="J. Smith",
        aliases=["J. Smith"],
        ontology_path=person_path,
        mention_ids=["m3"],
        embedding=same_emb,
    )
    john_cand = kb.KBCandidate(
        id=4,
        canonical_name="John Smith",
        ontology_path=person_path,
        aliases=["John Smith"],
        type_counts={person_path: 1},
        embedding=same_emb,
    )
    assert resolver.score_pair(j_smith, john_cand) >= resolver.threshold

    # 5. Compatible sub-name: John Kennedy <-> John F. Kennedy
    jk = kb.DocEntityProfile(
        document_id="d3",
        canonical_name="John Kennedy",
        aliases=["John Kennedy"],
        ontology_path=person_path,
        mention_ids=["m4"],
        embedding=same_emb,
    )
    jfk = kb.KBCandidate(
        id=5,
        canonical_name="John F. Kennedy",
        ontology_path=person_path,
        aliases=["John F. Kennedy"],
        type_counts={person_path: 1},
        embedding=same_emb,
    )
    assert resolver.score_pair(jk, jfk) >= resolver.threshold


# --------------------------------------------------------------------------------------------------------------------
# Story 167: Canonical name selection, generic NP filtering, and snowball merge prevention
# --------------------------------------------------------------------------------------------------------------------


def test_story_167_filters_generic_nps_from_aliases_and_skips_generic_only_clusters():
    kb = _kb()
    ontology = json_ontology_provider()
    org_path = "ALL.Entity.Abstract.Social_And_Collective.Organization"
    person_path = "ALL.Entity.Physical.Animate.Person"
    sentence = "Microsoft announced results. The company grew. How many people know the people?"

    doc = _make_doc(
        "doc-generic",
        sentence,
        sentences=[(0, 14, sentence, [1.0, 0.0, 0.0, 0.0])],
        entities=[
            {"id": "m1", "start": 0, "end": 1, "content": "Microsoft", "value": org_path},
            {
                "id": "m2",
                "start": 3,
                "end": 5,
                "content": "The company",
                "value": org_path,
                "metadata": {"coref": "m1"},
            },
            {"id": "m3", "start": 6, "end": 9, "content": "How many people", "value": person_path},
            {
                "id": "m4",
                "start": 10,
                "end": 12,
                "content": "the people",
                "value": person_path,
                "metadata": {"coref": "m3"},
            },
        ],
    )

    profiles = kb.extract_doc_entity_profiles(doc, ontology)
    assert len(profiles) == 1
    assert profiles[0].canonical_name == "Microsoft"
    assert profiles[0].aliases == ["Microsoft"]
    assert profiles[0].alias_counts == {"Microsoft": 1}
    # Generic coreferent mention stays linked via mention_ids
    assert set(profiles[0].mention_ids) == {"m1", "m2"}


def test_story_167_select_canonical_name_uses_frequency_and_proper_name_quality():
    kb = _kb()

    assert (
        kb.select_canonical_name(
            ["Chancellor Gordon Brown", "Gordon Brown", "Mr Brown", "Brown"],
            counts={"Chancellor Gordon Brown": 5, "Gordon Brown": 50, "Mr Brown": 10, "Brown": 40},
        )
        == "Gordon Brown"
    )
    assert (
        kb.select_canonical_name(
            ["BBC World Service's Assignment programme", "BBC News", "BBC"],
            counts={"BBC World Service's Assignment programme": 1, "BBC News": 10, "BBC": 200},
        )
        == "BBC"
    )
    assert (
        kb.select_canonical_name(
            ["UN", "United Nations"],
            counts={"UN": 1, "United Nations": 1},
        )
        == "United Nations"
    )


def test_story_167_prevents_generic_np_snowball_merges():
    kb = _kb()
    ontology = json_ontology_provider()
    org_path = "ALL.Entity.Abstract.Social_And_Collective.Organization"
    emb_a = [1.0, 0.0, 0.0, 0.0]
    emb_b = [0.0, 1.0, 0.0, 0.0]

    doc1 = _make_doc(
        "doc-msft",
        "Microsoft released software. The company expanded.",
        sentences=[(0, 7, "Microsoft released software. The company expanded.", emb_a)],
        entities=[
            {"id": "ms1", "start": 0, "end": 1, "content": "Microsoft", "value": org_path, "embedding": emb_a},
            {
                "id": "ms2",
                "start": 4,
                "end": 6,
                "content": "The company",
                "value": org_path,
                "metadata": {"coref": "ms1"},
                "embedding": emb_a,
            },
        ],
    )
    doc2 = _make_doc(
        "doc-ebay",
        "eBay grew revenue. The company expanded.",
        sentences=[(0, 7, "eBay grew revenue. The company expanded.", emb_b)],
        entities=[
            {"id": "eb1", "start": 0, "end": 1, "content": "eBay", "value": org_path, "embedding": emb_b},
            {
                "id": "eb2",
                "start": 4,
                "end": 6,
                "content": "The company",
                "value": org_path,
                "metadata": {"coref": "eb1"},
                "embedding": emb_b,
            },
        ],
    )

    profiles = kb.extract_doc_entity_profiles(doc1, ontology) + kb.extract_doc_entity_profiles(doc2, ontology)
    resolver = kb.CrossDocResolver(ontology)
    res = resolver.resolve(profiles, lookup=lambda _k, _e: [])
    assert len(res.created) == 2
    assert {e.canonical_name for e in res.created} == {"Microsoft", "eBay"}
