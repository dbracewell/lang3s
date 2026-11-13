from collections.abc import Iterable

import numpy as np
from sklearn.metrics.pairwise import cosine_similarity

from lang3s.core import config
from lang3s.nlp.schema import Metadata, Text

from .typedefs import PipelineDocument


def mmr_rank(
    doc_embedding: np.ndarray,
    candidate_embeddings: np.ndarray,
    candidates: list[str],
    top_n: int,
    diversity: float,
) -> list[tuple[str, np.ndarray]]:
    """
    Selects keywords using Maximal Marginal Relevance.

    Args:
        doc_embedding (np.array): The embedding of the full document (1, dim).
        candidate_embeddings (np.array): Embeddings of all candidate keywords (N, dim).
        candidates (list): List of candidate strings.
        top_n (int): Number of keywords to extract.
        diversity (float): 0.0 (minimal diversity) to 1.0 (max diversity).

    Returns:
        list[tuple[str, np.ndarray]]: A list of tuples containing the selected keywords
        and their corresponding embeddings.
    """

    if top_n <= 0 or not candidates:
        return []

    candidate_similarity = cosine_similarity(candidate_embeddings, doc_embedding).reshape(-1, 1)
    weighting = np.linspace(0, 0.2, 5)  # weight longer keywords a little more
    weights = np.array([weighting[min(len(c.split()), 4)] for c in candidates]).reshape(-1, 1)
    candidate_similarity += weights
    pairwise_similarity = cosine_similarity(candidate_embeddings)

    keywords_idx = [np.argmax(candidate_similarity).item()]
    candidates_idx = [i for i in range(len(candidates)) if i != keywords_idx[0]]

    for _ in range(top_n - 1):
        if not candidates_idx:
            break

        # 1. Get relevance of remaining candidates to the document
        candidate_similarities = candidate_similarity[candidates_idx, :]

        # 2. Get similarity of remaining candidates to ALREADY selected keywords
        # Result shape: (remaining_candidates, selected_keywords)
        target_similarities = pairwise_similarity[np.ix_(candidates_idx, keywords_idx)]

        # 3. Calculate MMR score
        # We take the max similarity to any selected keyword (redundancy penalty)
        mmr_score = (1 - diversity) * candidate_similarities - diversity * target_similarities.max(axis=1).reshape(
            -1, 1
        )

        # 4. Pick the candidate with the highest MMR score
        mmr_idx = candidates_idx[np.argmax(mmr_score)]

        keywords_idx.append(mmr_idx)
        candidates_idx.remove(mmr_idx)

    return [(candidates[idx], candidate_embeddings[idx]) for idx in keywords_idx]


def extract_keywords(
    text: Text,
    top_n,
    diversity,
) -> list[tuple[str, np.ndarray]]:
    """
    Extracts keywords from a Text object using MMR-based selection.

    Args:
        text (Text): The Text object containing sentences and tokens.
        top_n (int): Number of keywords to extract.
        diversity (float): Diversity parameter for MMR; 0.0 (minimal diversity) to 1.0 (max diversity).

    Returns:
        list[tuple[str, np.ndarray]]: A list of tuples containing the extracted keywords
        and their corresponding embeddings.
    """
    candidates = []
    candidate_embeddings = []
    for sentence in text.sentences:
        buffer_text = []
        buffer_embedding = []
        buffer_pos = []
        for token in sentence.tokens:
            if (token.value == "NOUN" or token.value == "ADJ") and len(token.entities) == 0 and not token.is_stopword:
                buffer_pos.append(token.value)
                buffer_text.append(token.lemma.lower())
                buffer_embedding.append(token.embedding)
            elif len(buffer_text) > 0:
                if "NOUN" in buffer_pos:
                    candidates.append(" ".join(buffer_text))
                    candidate_embeddings.append(np.sum(buffer_embedding, axis=0) / len(buffer_embedding))
                buffer_text = []
                buffer_embedding = []
                buffer_pos = []
        if len(buffer_text) > 0 and "NOUN" in buffer_pos:
            candidates.append(" ".join(buffer_text))
            candidate_embeddings.append(np.sum(buffer_embedding, axis=0) / len(buffer_embedding))

    candidate_tokens = [c.split() for c in candidates]
    multi_word_tokens: set[str] = {word for tokens in candidate_tokens if len(tokens) > 1 for word in tokens}

    final_candidates = []
    final_candidate_embeddings = []
    for c, e, tokens in zip(candidates, candidate_embeddings, candidate_tokens):
        if len(tokens) > 1 or c not in multi_word_tokens:
            final_candidates.append(c)
            final_candidate_embeddings.append(e)

    if top_n <= 0 or not final_candidates:
        return []

    if len(final_candidates) <= top_n:
        return [(keyword, embedding) for keyword, embedding in zip(final_candidates, final_candidate_embeddings)]

    keywords = mmr_rank(
        text.embedding.reshape(1, -1),
        np.stack(final_candidate_embeddings),
        final_candidates,
        top_n=top_n,
        diversity=diversity,
    )
    return keywords


def keyphrase_extraction_step(documents: list[PipelineDocument], tasks: Iterable[str] | None = None):
    for doc in documents:
        if doc.document.text.embedding is None:
            continue
        keywords = extract_keywords(
            doc.document.text,
            top_n=config.keyword_extraction_keyword_count,
            diversity=config.keyword_extraction_diversity,
        )
        doc.document[Metadata.KEYWORDS.value] = [k[0] for k in keywords]
