import numpy as np

from lang3s.nlp.ontology.core import OntologyEntry
from lang3s.nlp.pipeline.keyword import mmr_rank
from lang3s.nlp.pipeline.langdetect import detect_language
from lang3s.nlp.pipeline.ner import _is_valid_label


def test_detect_language():
    assert detect_language("This is a simple English sentence.") == "en"
    assert detect_language("C'est une phrase en français.") == "fr"
    assert detect_language("Esta es una frase en español.") == "es"
    assert detect_language("Dies ist ein deutscher Satz.") == "de"


def test_mmr_rank():
    # 3 candidates:
    # candidate 0 matches doc closely
    # candidate 1 matches doc moderately
    # candidate 2 is orthogonal to doc
    doc_emb = np.array([[1.0, 0.0, 0.0]])
    cand_embs = np.array(
        [
            [0.9, 0.1, 0.0],
            [0.8, 0.2, 0.0],
            [0.0, 1.0, 0.0],
        ]
    )
    candidates = ["machine learning", "deep learning", "cooking recipes"]

    ranked = mmr_rank(
        doc_embedding=doc_emb,
        candidate_embeddings=cand_embs,
        candidates=candidates,
        top_n=2,
        diversity=0.5,
    )
    assert len(ranked) == 2
    # The first selected candidate should be the most relevant
    assert ranked[0][0] in ["machine learning", "deep learning"]


def test_ner_is_valid_label():
    child = OntologyEntry(id=2, name="Child", description="desc", path="ALL.Parent.Child")
    parent = OntologyEntry(id=1, name="Parent", description="desc", path="ALL.Parent", children=[child])
    # Parent has children, so is_leaf is False -> not a valid NER label
    assert parent.is_leaf is False
    assert _is_valid_label(parent) is False

    # Leaf without ml_tagged property defaults to True
    assert child.is_leaf is True
    assert _is_valid_label(child) is True

    # Leaf with ml_tagged=False
    from lang3s.nlp.ontology.core import OntologyProperty

    leaf_untagged = OntologyEntry(
        id=3,
        name="Leaf2",
        description="desc",
        path="ALL.Leaf2",
        properties={"ml_tagged": OntologyProperty(value=False, dataType="boolean")},
    )
    assert _is_valid_label(leaf_untagged) is False
