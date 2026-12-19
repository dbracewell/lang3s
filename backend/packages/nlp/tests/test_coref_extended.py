import numpy as np
import torch

from lang3s.nlp.language import get_language
from lang3s.nlp.pipeline.coref._coref_ranker import POS_MAP, FastCorefRanker, create_coref_mention
from lang3s.nlp.pipeline.coref._indoc_coref import _apply_nominal_sieve, _extract_entity_clusters
from lang3s.nlp.schema import AnnotationTypes, Document


def test_nominal_sieve_accepts_valid_prediction():
    mention = {
        "text": "Tesla",
        "cleaned": "tesla",
        "pos_idx": 0,  # DEFAULT / NOUN
        "gender_idx": 0,
        "ner_idx": 2,  # ORG
    }
    candidates = [
        {
            "text": "Tesla Motors",
            "cleaned": "tesla motors",
            "pos_idx": 0,
            "gender_idx": 0,
            "ner_idx": 2,
        }
    ]
    # all_scores: [dummy_score, candidate_1_score]
    all_scores = torch.tensor([0.0, 5.0])
    # Top choice is index 1 (candidate 0)
    res = _apply_nominal_sieve("en", mention, candidates, all_scores)
    assert res == 1


def test_nominal_sieve_blocks_it_referring_to_person():
    mention = {
        "text": "it",
        "cleaned": "it",
        "pos_idx": 6,  # PRON
        "gender_idx": 3,  # NEUTER
        "ner_idx": 0,
    }
    candidates = [
        {
            "text": "Alice Smith",
            "cleaned": "alice smith",
            "pos_idx": 0,
            "gender_idx": 2,  # FEMALE
            "ner_idx": 1,  # PERSON
        }
    ]
    all_scores = torch.tensor([0.0, 5.0])
    # 'it' cannot refer to a Person (ner_idx 1)
    res = _apply_nominal_sieve("en", mention, candidates, all_scores)
    # Blocked! Falls back to 0 (unlinked)
    assert res == 0


def test_nominal_sieve_blocks_non_overlapping_persons():
    mention = {
        "text": "John Doe",
        "cleaned": "john doe",
        "pos_idx": 0,  # PROPN / NOUN
        "gender_idx": 1,  # MALE
        "ner_idx": 1,  # PERSON
    }
    candidates = [
        {
            "text": "Alice Smith",
            "cleaned": "alice smith",
            "pos_idx": 0,
            "gender_idx": 2,  # FEMALE
            "ner_idx": 1,  # PERSON
        }
    ]
    all_scores = torch.tensor([0.0, 5.0])
    # Two distinct people with no name overlap
    res = _apply_nominal_sieve("en", mention, candidates, all_scores)
    assert res == 0


def test_nominal_sieve_accepts_overlapping_persons():
    mention = {
        "text": "Smith",
        "cleaned": "smith",
        "pos_idx": 0,
        "gender_idx": 1,
        "ner_idx": 1,
    }
    candidates = [
        {
            "text": "John Smith",
            "cleaned": "john smith",
            "pos_idx": 0,
            "gender_idx": 1,
            "ner_idx": 1,
        }
    ]
    all_scores = torch.tensor([0.0, 5.0])
    res = _apply_nominal_sieve("en", mention, candidates, all_scores)
    assert res == 1


def test_create_coref_mention_and_batch_predict_handles_float64_embeddings():
    doc = Document.create_text_document(
        document_id="doc-coref-dtype",
        document_title="Coref Dtype Test",
        text_content="Alice saw Bob.",
    )
    doc.text.add_annotation(
        start=0,
        end=3,
        type_=AnnotationTypes.SENTENCE,
        value="sentence",
        content="Alice saw Bob.",
        source="core",
        sentence_index=0,
    )
    t1 = doc.text.add_annotation(
        start=0,
        end=1,
        type_=AnnotationTypes.TOKEN,
        value="PROPN",
        content="Alice",
        source="core",
        sentence_index=0,
        embedding=np.zeros(16, dtype=np.float64),
    )
    t2 = doc.text.add_annotation(
        start=2,
        end=3,
        type_=AnnotationTypes.TOKEN,
        value="PROPN",
        content="Bob",
        source="core",
        sentence_index=0,
        embedding=np.ones(16, dtype=np.float64),
    )

    m1 = create_coref_mention(t1)
    m2 = create_coref_mention(t2)
    assert m1["emb"].dtype == torch.float32
    assert m2["emb"].dtype == torch.float32

    ranker = FastCorefRanker(embedding_dim=16, hidden_dim=32, meta_dim=8, max_distance_bins=10, device="cpu")
    # Story 130: the default (version 2) ranker also reads the determiner, number and head embedding.
    assert m1["head_emb"].dtype == torch.float32
    assert m2["head_emb"].dtype == torch.float32
    keys = ("pos_idx", "ner_idx", "gender_idx", "det_idx", "number_idx")
    m_dict = {
        "emb": torch.stack([m2["emb"]]),
        "head_emb": torch.stack([m2["head_emb"]]),
        **{key: torch.tensor([m2[key]]) for key in keys},
    }
    c_dict = {
        "emb": torch.stack([m1["emb"]]),
        "head_emb": torch.stack([m1["head_emb"]]),
        **{key: torch.tensor([m1[key]]) for key in keys},
    }
    scores = ranker.batch_predict(m_dict, c_dict, torch.tensor([1]))
    assert scores.shape == (1,)
    assert scores.dtype == torch.float32
    no_antecedent = ranker.no_antecedent_scores(m_dict)
    assert no_antecedent.shape == (1,)
    assert no_antecedent.dtype == torch.float32


def test_nominal_sieve_blocks_non_overlapping_propn_persons():
    mention = {
        "text": "IMELDA STAUNTON",
        "cleaned": "IMELDA STAUNTON",
        "pos_idx": POS_MAP["PROPN"],
        "gender_idx": 2,
        "ner_idx": 1,
    }
    candidates = [
        {
            "text": "charlize theron",
            "cleaned": "charlize theron",
            "pos_idx": POS_MAP["PROPN"],
            "gender_idx": 2,
            "ner_idx": 1,
        }
    ]
    # Even when neural score beats dummy_score (5.0 > 0.0) or exceeds fallback threshold (-0.5 > -1.5),
    # two non-overlapping Person PROPN mentions must not link.
    assert _apply_nominal_sieve("en", mention, candidates, torch.tensor([0.0, 5.0])) == 0
    assert _apply_nominal_sieve("en", mention, candidates, torch.tensor([0.0, -0.5])) == 0


def test_nominal_sieve_blocks_non_overlapping_noun_propn_persons():
    mention = {
        "text": "staunton",
        "cleaned": "staunton",
        "pos_idx": POS_MAP["NOUN"],
        "gender_idx": 2,
        "ner_idx": 1,
    }
    candidates = [
        {
            "text": "charlize theron",
            "cleaned": "charlize theron",
            "pos_idx": POS_MAP["PROPN"],
            "gender_idx": 2,
            "ner_idx": 1,
        }
    ]
    assert _apply_nominal_sieve("en", mention, candidates, torch.tensor([0.0, -0.5])) == 0


def test_nominal_sieve_ignores_shared_titles_and_honorifics_for_persons():
    honorific_mention = {
        "text": "Mr. Bob Jones",
        "cleaned": "Mr. Bob Jones",
        "pos_idx": POS_MAP["PROPN"],
        "gender_idx": 1,
        "ner_idx": 1,
    }
    honorific_candidates = [
        {
            "text": "Mr. John Smith",
            "cleaned": "Mr. John Smith",
            "pos_idx": POS_MAP["PROPN"],
            "gender_idx": 1,
            "ner_idx": 1,
        }
    ]
    assert _apply_nominal_sieve("en", honorific_mention, honorific_candidates, torch.tensor([0.0, 5.0])) == 0

    title_mention = {
        "text": "President Trump",
        "cleaned": "President Trump",
        "pos_idx": POS_MAP["PROPN"],
        "gender_idx": 1,
        "ner_idx": 1,
    }
    title_candidates = [
        {
            "text": "President Biden",
            "cleaned": "President Biden",
            "pos_idx": POS_MAP["PROPN"],
            "gender_idx": 1,
            "ner_idx": 1,
        }
    ]
    assert _apply_nominal_sieve("en", title_mention, title_candidates, torch.tensor([0.0, 5.0])) == 0


def test_nominal_sieve_accepts_overlapping_propn_persons():
    mention_surname = {
        "text": "Theron",
        "cleaned": "Theron",
        "pos_idx": POS_MAP["PROPN"],
        "gender_idx": 2,
        "ner_idx": 1,
    }
    candidates_theron = [
        {
            "text": "charlize theron",
            "cleaned": "charlize theron",
            "pos_idx": POS_MAP["PROPN"],
            "gender_idx": 2,
            "ner_idx": 1,
        }
    ]
    assert _apply_nominal_sieve("en", mention_surname, candidates_theron, torch.tensor([0.0, -2.0])) == 1

    mention_title = {
        "text": "Mr Spitzer",
        "cleaned": "Mr Spitzer",
        "pos_idx": POS_MAP["PROPN"],
        "gender_idx": 1,
        "ner_idx": 1,
    }
    candidates_spitzer = [
        {
            "text": "Eliot Spitzer",
            "cleaned": "Eliot Spitzer",
            "pos_idx": POS_MAP["PROPN"],
            "gender_idx": 1,
            "ner_idx": 1,
        }
    ]
    assert _apply_nominal_sieve("en", mention_title, candidates_spitzer, torch.tensor([0.0, -2.0])) == 1


def test_extract_entity_clusters_prevents_transitive_merge_of_distinct_persons():
    resolved_mentions = [
        {
            "id": "m1",
            "text": "charlize theron",
            "cleaned": "charlize theron",
            "pos_idx": POS_MAP["PROPN"],
            "ner_idx": 1,
            "value": "Person",
            "coref_id": None,
        },
        {
            "id": "m2",
            "text": "the actress",
            "cleaned": "actress",
            "pos_idx": POS_MAP["NOUN"],
            "ner_idx": 1,
            "value": "Person",
            "coref_id": "m1",
        },
        {
            "id": "m3",
            "text": "IMELDA STAUNTON",
            "cleaned": "IMELDA STAUNTON",
            "pos_idx": POS_MAP["PROPN"],
            "ner_idx": 1,
            "value": "Person",
            "coref_id": "m2",
        },
    ]
    lang = get_language("en")
    clusters = _extract_entity_clusters(resolved_mentions, common_person_titles=lang.common_person_titles)

    cluster_id_sets = [frozenset(m["id"] for m in c["mentions"]) for c in clusters]
    assert frozenset({"m1", "m2"}) in cluster_id_sets
    assert frozenset({"m3"}) in cluster_id_sets
