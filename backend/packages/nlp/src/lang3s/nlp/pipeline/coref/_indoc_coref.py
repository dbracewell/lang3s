"""In-document coreference resolution engine combining neural scoring and sieve rules.

Resolves nominal and proper noun mentions using a neural pairwise antecedent
ranker followed by deterministic rule sieves (string matching, head matching,
acronym resolution). Resolved clusters identify canonical mentions and propagate
canonical entity types throughout the Document before handing off to Hobbs'
algorithm for pronoun resolution. It uses only the legacy version-1 ``FastCorefRanker`` (constant ``dummy_score``);
``load_coref_model`` refuses a version-2 checkpoint, which only ``HybridCorefPipeline`` reads.
"""

import threading
from collections import Counter, defaultdict
from collections.abc import Collection, Sequence
from dataclasses import dataclass
from typing import Any

import torch

from lang3s.core import config
from lang3s.core.logger import get_logger
from lang3s.nlp.language import get_language
from lang3s.nlp.schema import AnnotationTypes, Document, Metadata, TextAnnotation, format_source

from ..versioning import package_version
from ._coref_ranker import (
    REVERSE_POS_MAP,
    FastCorefRanker,
    create_coref_mention,
)
from ._helper import should_perform_coref
from ._hobbs import PRONOUN_FEATURES, get_hobbs_coref_model
from ._person_names import is_incompatible_person_pair

logger = get_logger(__name__)


def is_ranker_mention(entity: TextAnnotation, language_code: str) -> bool:
    """Return whether an annotation is a mention the neural ranker scores.

    Only entities with a coref-eligible ontology type qualify, and single-token pronoun entities (a ``PRON`` head, a
    person pronoun of the language, or a ``PRONOUN_FEATURES`` word) are left to Hobbs' algorithm.

    Args:
        entity: The candidate annotation.
        language_code: ISO language code of the document.
    """
    if entity.type_ != AnnotationTypes.ENTITY:
        return False
    language = get_language(language_code)
    is_pronoun_entity = (entity.end - entity.start == 1) and (
        entity.head.value == "PRON"
        or language.is_person_pronoun(entity.content)
        or entity.content.lower() in PRONOUN_FEATURES
    )
    return not is_pronoun_entity and should_perform_coref(entity)


def candidate_start(mention: TextAnnotation, index: int, max_antecedents: int) -> int:
    """Return the index of the first candidate antecedent for the mention at ``index``.

    Token (pronoun) mentions look back half as far as other mentions.
    """
    if mention.type_ == AnnotationTypes.TOKEN:
        return max(0, index - (max_antecedents // 2))
    return max(0, index - max_antecedents)


_RANKER_FEATURE_KEYS = ("pos_idx", "ner_idx", "gender_idx")


@dataclass(frozen=True)
class CandidatePairs:
    """Flattened mention-candidate pairs for ``FastCorefRanker.batch_predict``.

    Attributes:
        mention_batch: Anaphor features per pair (``emb``, ``pos_idx``, ``ner_idx``, ``gender_idx``; the hybrid neural
            pass's batches also hold ``det_idx``, ``number_idx`` and ``head_emb``).
        candidate_batch: Candidate antecedent features per pair, with the same keys.
        distances: Distance bucket per pair, capped at the last bin.
        routing: Mention index to the pair indices of its candidates, in candidate order.
    """

    mention_batch: dict[str, torch.Tensor]
    candidate_batch: dict[str, torch.Tensor]
    distances: torch.Tensor
    routing: dict[int, list[int]]


def build_candidate_pairs(
    mentions: Sequence[TextAnnotation],
    features: Sequence[dict[str, Any]],
    *,
    max_antecedents: int,
    max_distance_bins: int,
    device: str = "cpu",
) -> CandidatePairs | None:
    """Pair every mention with the candidates in its antecedent window (see ``candidate_start``).

    Args:
        mentions: Mentions sorted by ``(start, -end)``.
        features: ``create_coref_mention`` features aligned with ``mentions``.
        max_antecedents: Size of the antecedent window.
        max_distance_bins: Number of distance buckets of the ranker.
        device: Device for the returned tensors.

    Returns:
        The batched pairs, or ``None`` when there are no pairs.
    """
    m_embs: list[torch.Tensor] = []
    c_embs: list[torch.Tensor] = []
    m_meta: dict[str, list[int]] = {key: [] for key in _RANKER_FEATURE_KEYS}
    c_meta: dict[str, list[int]] = {key: [] for key in _RANKER_FEATURE_KEYS}
    dists: list[int] = []
    routing: dict[int, list[int]] = {}

    for i in range(1, len(mentions)):
        m_feat = features[i]
        for j in range(candidate_start(mentions[i], i, max_antecedents), i):
            c_feat = features[j]
            m_embs.append(m_feat["emb"])
            c_embs.append(c_feat["emb"])
            for key in _RANKER_FEATURE_KEYS:
                m_meta[key].append(m_feat[key])
                c_meta[key].append(c_feat[key])
            dists.append(min(i - j, max_distance_bins - 1))
            routing.setdefault(i, []).append(len(dists) - 1)

    if not dists:
        return None

    return CandidatePairs(
        mention_batch={
            "emb": torch.stack(m_embs).to(device=device, dtype=torch.float32),
            **{key: torch.tensor(values, device=device) for key, values in m_meta.items()},
        },
        candidate_batch={
            "emb": torch.stack(c_embs).to(device=device, dtype=torch.float32),
            **{key: torch.tensor(values, device=device) for key, values in c_meta.items()},
        },
        distances=torch.tensor(dists, device=device),
        routing=routing,
    )


def _clusters_have_incompatible_persons(
    members_a: list[dict[str, Any]],
    members_b: list[dict[str, Any]],
    common_person_titles: Collection[str],
) -> bool:
    """Return True if merging two clusters would combine distinct Person names."""
    for ma in members_a:
        ma_ner = ma.get("ner_idx")
        ma_pos = REVERSE_POS_MAP.get(int(ma.get("pos_idx", 0)), "DEFAULT")
        ma_text = str(ma.get("cleaned") or ma.get("text") or "")
        for mb in members_b:
            mb_ner = mb.get("ner_idx")
            mb_pos = REVERSE_POS_MAP.get(int(mb.get("pos_idx", 0)), "DEFAULT")
            mb_text = str(mb.get("cleaned") or mb.get("text") or "")
            if is_incompatible_person_pair(
                ma_ner,
                ma_pos,
                ma_text,
                mb_ner,
                mb_pos,
                mb_text,
                common_person_titles,
            ):
                return True
    return False


def _apply_nominal_sieve(
    language: str,
    mention: dict[str, Any],
    candidates: list[dict[str, Any]],
    all_scores: torch.Tensor,
    threshold: float = -1.5,
) -> int:
    """Apply deterministic sieve passes when neural confidence is low or unlinked.

    Intercepts neural network scores. If the neural prediction is unlinked (0)
    or blocked by sanity rules (e.g., 'it' referencing a Person), applies multi-pass
    deterministic matching: exact string match, proper noun sub-string/acronym,
    and head noun overlap.

    Args:
        language: Language code for language-specific rules.
        mention: Feature dictionary of the current anaphor mention.
        candidates: List of candidate antecedent feature dictionaries.
        all_scores: 1D tensor of neural scores including dummy score at index 0.
        threshold: Minimum score threshold for accepting neural links.

    Returns:
        Index into candidates (+1, where 0 represents unlinked/no antecedent).
    """
    language_obj = get_language(language)
    # 1. Get the neural network's top choice
    predicted_idx: int = torch.argmax(all_scores).item()  # type: ignore

    m_pos = REVERSE_POS_MAP.get(int(mention.get("pos_idx", 0)), "DEFAULT")
    m_gen = mention.get("gender_idx")
    m_ner = mention.get("ner_idx")
    m_text_raw = str(mention.get("text") or "")
    m_text_clean = str(mention.get("cleaned") or m_text_raw)
    m_text_lower = m_text_raw.lower()

    if predicted_idx > 0:
        predicted_cand = candidates[predicted_idx - 1]
        predicted_type = predicted_cand.get("ner_idx")
        predicted_pos = REVERSE_POS_MAP.get(int(predicted_cand.get("pos_idx", 0)), "DEFAULT")
        predicted_text = str(predicted_cand.get("cleaned") or predicted_cand.get("text") or "")

        # Don't allow "it" to be corefed to Person
        is_it_person = m_text_lower == "it" and predicted_type == 1

        if is_incompatible_person_pair(
            m_ner,
            m_pos,
            m_text_clean,
            predicted_type,
            predicted_pos,
            predicted_text,
            language_obj.common_person_titles,
        ):
            predicted_idx = 0

        if predicted_idx != 0 and not is_it_person:
            return predicted_idx
        predicted_idx = 0

    # 3. Scan candidates backwards (closest mentions first)
    # all_scores is [dummy_score, cand_1_score, cand_2_score, ...]
    for i in range(len(candidates) - 1, -1, -1):
        c = candidates[i]
        score = all_scores[i + 1].item()

        c_pos = REVERSE_POS_MAP.get(int(c.get("pos_idx", 0)), "DEFAULT")
        c_gen = c.get("gender_idx")
        c_ner = c.get("ner_idx")
        c_text_raw = str(c.get("text") or "")
        c_text_clean: str = str(c.get("cleaned") or c_text_raw)
        c_text_lower = c_text_raw.lower()

        if m_text_lower == "it" and c_ner == 1:  # No it => Person
            continue

        if is_incompatible_person_pair(
            m_ner,
            m_pos,
            m_text_clean,
            c_ner,
            c_pos,
            c_text_clean,
            language_obj.common_person_titles,
        ):
            continue

        if m_text_lower == c_text_lower and len(m_text_lower) > 1:
            if m_text_lower in ["us", "it", "who", "may", "am", "pm"]:
                # STRICT mode: They must match casing exactly (e.g., "US" == "US")
                if m_text_raw == c_text_raw:
                    return i + 1
            else:
                # SAFE mode: Case-insensitive is fine, BUT we mathematically block
                # a Pronoun (11) from matching a Non-Pronoun.
                # (Either both are 11, or neither are 11).
                if (m_pos == "PRON") == (c_pos == "PRON"):
                    return i + 1

        # ---------------------------------------------------------
        # PASS 1.5: Sub-String and Acronym Matching
        # ---------------------------------------------------------
        # Rule A: Sub-string overlap for Proper Nouns
        # (e.g., "Eliot Spitzer" -> "Mr Spitzer")
        # If one string is entirely contained within the other,
        # and both are PROPN/Persons.
        if m_pos == "PROPN" and c_pos == "PROPN":
            # Strip titles for cleaner matching
            clean_m = m_text_lower.replace("mr ", "").replace("mrs ", "")
            clean_c = c_text_lower.replace("mr ", "").replace("mrs ", "")

            if clean_m in clean_c or clean_c in clean_m:
                if len(clean_m) > 3 and len(clean_c) > 3:  # Prevent 'US' from matching 'Just'
                    return i + 1

            # Acronyms like BBB => Better Business Bureau (require at least one side to be all-caps acronym)
            m_is_acronym = (
                len(m_text_clean) >= 2 and not any(ch.isspace() for ch in m_text_clean) and m_text_clean.isupper()
            )
            c_is_acronym = (
                len(c_text_clean) >= 2 and not any(ch.isspace() for ch in c_text_clean) and c_text_clean.isupper()
            )
            if m_is_acronym ^ c_is_acronym:
                clean_m = (
                    m_text_clean if m_is_acronym else "".join([c[0] for c in m_text_clean.split() if c[0].isupper()])
                )
                clean_c = (
                    c_text_clean if c_is_acronym else "".join([c[0] for c in c_text_clean.split() if c[0].isupper()])
                )
                if clean_c == clean_m and len(clean_m) >= 2:
                    return i + 1

        acronym_expansions = language_obj.acronym_expansions
        # Rule B: Known Hardcoded Acronyms (The "US" exception)
        # For a production pipeline, a tiny hardcoded dictionary saves massive compute.
        if m_text_lower in acronym_expansions and acronym_expansions[m_text_lower] == c_text_lower:
            return i + 1
        if c_text_lower in acronym_expansions and acronym_expansions[c_text_lower] == m_text_lower:
            return i + 1

        if m_pos == "PROPN" and c_pos == "PROPN":
            if m_ner == c_ner and m_ner != 0 and score > threshold:
                return i + 1

        if m_pos == "NOUN" and c_pos == "PROPN":
            if m_gen == c_gen and m_gen != 0 and score > threshold:
                return i + 1

    # If no candidates pass the sieve, accept the network's decision
    # to leave it unlinked
    return predicted_idx


def _extract_entity_clusters(
    resolved_mentions: list[dict[str, Any]],
    common_person_titles: Collection[str] = (),
):
    """
    Uses Union-Find to group pairwise coreference links into global entity clusters.
    """
    # 1. Initialize every mention as its own cluster parent
    parent = {m["id"]: m["id"] for m in resolved_mentions}
    cluster_members: dict[Any, list[dict[str, Any]]] = {m["id"]: [m] for m in resolved_mentions}

    # Path compression: Flattens the tree so future lookups are O(1)
    def find(i):
        if parent[i] == i:
            return i
        parent[i] = find(parent[i])
        return parent[i]

    # Union: Merges two clusters together
    def union(i, j):
        root_i = find(i)
        root_j = find(j)
        if root_i != root_j:
            if _clusters_have_incompatible_persons(
                cluster_members[root_i],
                cluster_members[root_j],
                common_person_titles,
            ):
                return
            parent[root_i] = root_j
            cluster_members[root_j].extend(cluster_members[root_i])
            del cluster_members[root_i]

    # 2. Apply the coreference links we found via PyTorch + Sieve
    for m in resolved_mentions:
        predicted_antecedent_id = m.get("coref_id")
        if predicted_antecedent_id is not None and predicted_antecedent_id != m["id"]:
            union(m["id"], predicted_antecedent_id)

    # 3. Group mentions by their ultimate root parent
    clusters = defaultdict(list)
    for m in resolved_mentions:
        root = find(m["id"])
        clusters[root].append(m)

    # 4. Format for your database (Identify the "Canonical Name" for the cluster)
    db_ready_entities = []

    for root_id, cluster_mentions in clusters.items():
        # The canonical name is usually the first Proper Noun in the cluster
        # Fallback to the longest string if no Proper Noun exists
        proper_nouns = [m for m in cluster_mentions if m.get("pos_idx") == 12]
        entities = [m for m in cluster_mentions if m.get("ner_idx") != 0]
        if proper_nouns:
            canonical_id = max(proper_nouns, key=lambda m: len(m.get("text")))["id"]
        elif entities:
            canonical_id = max(entities, key=lambda m: len(m.get("text")))["id"]
        else:
            canonical_id = max([m for m in cluster_mentions], key=lambda m: len(m.get("text")))["id"]

        types = [m["value"] for m in cluster_mentions if m["value"]]
        best_type = "MISC"
        if types:
            best_type = Counter(types).most_common()[0][0]

        db_ready_entities.append(
            {
                "canonical_id": canonical_id,
                "canonical_type": best_type,
                "mentions": cluster_mentions,
            }
        )

    return db_ready_entities


class InDocumentCoref:
    """Resolve coreference mentions within a document."""

    def __init__(self, device: str = "cpu", max_antecedents=50):
        # The legacy engine scores only the version-1 features with the constant dummy score.
        self._model = FastCorefRanker(feature_version=1)
        self._model.eval()
        self._device = device
        self._model.to(device)
        self._max_antecedents = max_antecedents

    @classmethod
    def load_coref_model(cls, device="cpu"):
        """
        Loads the model from a saved checkpoint and prepares it for inference.

        Only a legacy (version-1) checkpoint is accepted: one without ``feature_version``, or with ``feature_version``
        1. A newer checkpoint is meant for ``HybridCorefPipeline``.

        Raises:
            ValueError: If the checkpoint's ``feature_version`` is not 1 (a warning is logged first).
        """
        filepath = config.models_dir / "coref.pt"
        checkpoint = torch.load(filepath, map_location=device, weights_only=True)
        feature_version = checkpoint.get("feature_version", 1)
        if feature_version != 1:
            logger.warning(
                "Coreference ranker %s has feature_version %s; InDocumentCoref only supports version 1 checkpoints,"
                " use HybridCorefPipeline instead",
                filepath,
                feature_version,
            )
            raise ValueError(f"InDocumentCoref cannot load a feature_version {feature_version} coreference ranker")
        coref_ranker = cls(device=device)
        coref_ranker._model = FastCorefRanker(
            embedding_dim=checkpoint["embedding_dim"],
            hidden_dim=checkpoint["hidden_dim"],
            max_distance_bins=checkpoint["max_distance_bins"],
            feature_version=1,
        )
        coref_ranker._model.load_state_dict(checkpoint["model_state_dict"])
        coref_ranker._model.to(device)
        coref_ranker._model.eval()
        return coref_ranker

    def process_document_batched(self, language, mentions, features):
        """Score and resolve candidate antecedents for document mentions."""
        pairs = build_candidate_pairs(
            mentions,
            features,
            max_antecedents=self._max_antecedents,
            max_distance_bins=self._model.max_distance_bins,
            device=self._device,
        )
        if pairs is None:
            return  # No valid pairs in this document

        with torch.inference_mode():
            global_scores = self._model.batch_predict(pairs.mention_batch, pairs.candidate_batch, pairs.distances)
            dummy = self._model.dummy_score.view(1)

        for i, indices in pairs.routing.items():
            current_feature = features[i]
            start_idx = candidate_start(mentions[i], i, self._max_antecedents)

            candidates = mentions[start_idx:i]
            candidate_features = features[start_idx:i]

            # Extract the specific scores for this mention and prepend the dummy score
            mention_specific_scores = global_scores[indices]
            all_scores = torch.cat([dummy, mention_specific_scores])

            # Run your deterministic logic
            best_idx = _apply_nominal_sieve(
                language,
                current_feature,
                candidate_features,
                all_scores,
                threshold=-1.5,
            )

            if best_idx > 0:
                best_antecedent = candidates[best_idx - 1]
                current_feature["coref_id"] = best_antecedent.id

    def perform_coref(self, document: Document):
        # ---------------------------------------------------------
        # 1. Resolve Nominal & Proper Noun Entities
        # ---------------------------------------------------------
        """Resolve mentions and attach coreference information to the document."""
        if document.text is None:
            return
        language = get_language(document.language)

        mentions = [entity for entity in document.text.entities if is_ranker_mention(entity, document.language)]
        mentions.sort(key=lambda x: (x.start, -x.end))
        if mentions:
            mention_id_map: dict[str, TextAnnotation] = {entity.id: entity for entity in mentions}
            features = [create_coref_mention(mention) for mention in mentions]
            self.process_document_batched(document.language, mentions, features)
            resolved_mentions = _extract_entity_clusters(
                features,
                common_person_titles=language.common_person_titles,
            )

            for cluster in resolved_mentions:
                canonical_id = cluster["canonical_id"]
                canonical_type = cluster["canonical_type"]
                canonical_mention = mention_id_map[canonical_id]
                if len(cluster["mentions"]) == 1 and canonical_mention.type_ == AnnotationTypes.NOUN_CHUNK:
                    continue

                if canonical_mention.type_ == AnnotationTypes.TOKEN:
                    continue

                if canonical_mention.type_ != AnnotationTypes.ENTITY:
                    canonical_mention = document.text.add_annotation(
                        content=canonical_mention.content,
                        start=canonical_mention.start,
                        end=canonical_mention.end,
                        sentence_index=canonical_mention.sentence_index,
                        type_="entity",
                        value=canonical_type,
                        source=format_source("coref", package_version()),
                        embedding=canonical_mention.embedding,
                    )
                    mention_id_map[canonical_id] = canonical_mention
                else:
                    canonical_mention.value = canonical_type

                for mention in cluster["mentions"]:
                    m_id = mention["id"]
                    if canonical_id == m_id:
                        continue

                    mention = mention_id_map[m_id]
                    if mention.type_ == AnnotationTypes.TOKEN or mention.type_ == AnnotationTypes.NOUN_CHUNK:
                        document.text.add_annotation(
                            content=mention.content,
                            start=mention.start,
                            end=mention.end,
                            sentence_index=mention.sentence_index,
                            type_="entity",
                            value=canonical_type,
                            source=format_source("coref", package_version()),
                            embedding=mention.embedding,
                            metadata_json={
                                Metadata.COREF: canonical_mention.id,
                                Metadata.COREF_TEXT: canonical_mention.normalized,
                            },
                        )
                    else:
                        mention.value = canonical_type
                        mention[Metadata.COREF] = canonical_mention.id
                        mention[Metadata.COREF_TEXT] = canonical_mention.normalized

        # ---------------------------------------------------------
        # 2. Resolve Pronouns via Hobbs' Algorithm
        # ---------------------------------------------------------
        get_hobbs_coref_model().perform_coref(document)
        document.text.clear_cache()


_coref: InDocumentCoref | None = None
_lock = threading.Lock()


def get_in_document_coref_model():
    """Return the shared in-document coreference model."""
    global _coref
    _lock.acquire()
    try:
        if _coref is None:
            _coref = InDocumentCoref.load_coref_model(device="cpu")
        return _coref
    finally:
        _lock.release()
