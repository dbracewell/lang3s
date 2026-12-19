import numpy as np
import torch

from lang3s.nlp.pipeline.coref.ranker import FastCorefRanker, create_coref_mention
from lang3s.nlp.schema import AnnotationTypes, Document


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
