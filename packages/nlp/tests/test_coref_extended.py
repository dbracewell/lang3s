import numpy as np
import torch

from lang3s.nlp.pipeline.coref._coref_ranker import FastCorefRanker, create_coref_mention
from lang3s.nlp.pipeline.coref._indoc_coref import _apply_nominal_sieve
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
    m_dict = {
        "emb": torch.stack([m2["emb"]]),
        "pos_idx": torch.tensor([m2["pos_idx"]]),
        "ner_idx": torch.tensor([m2["ner_idx"]]),
        "gender_idx": torch.tensor([m2["gender_idx"]]),
    }
    c_dict = {
        "emb": torch.stack([m1["emb"]]),
        "pos_idx": torch.tensor([m1["pos_idx"]]),
        "ner_idx": torch.tensor([m1["ner_idx"]]),
        "gender_idx": torch.tensor([m1["gender_idx"]]),
    }
    scores = ranker.batch_predict(m_dict, c_dict, torch.tensor([1]))
    assert scores.shape == (1,)
    assert scores.dtype == torch.float32
