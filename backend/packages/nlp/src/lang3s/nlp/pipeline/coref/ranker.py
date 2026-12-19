"""Neural pairwise ranking model for in-document coreference resolution.

``create_coref_mention`` extracts a feature dictionary from a mention annotation: the span embedding (``emb``) and the
head token's embedding (``head_emb``), the head's POS index, the NER class (an entity's ontology type, or for a
non-entity common-noun head its ``nominal_classes.txt`` class), gender/animacy, the determiner class (``det_idx``,
English rules) and the grammatical number (``number_idx``).

``FastCorefRanker`` scores mention-candidate pairs with hard agreement constraints. ``feature_version=1`` is the legacy
model (span embeddings, POS, NER, gender and distance, with one constant ``dummy_score`` as the no-antecedent score) so
checkpoints without ``feature_version`` load unchanged. ``feature_version=2`` (the default) also embeds the determiner
class and number of both sides, adds the head-to-head embedding similarity to the scorer input, and computes each
anaphor's own no-antecedent score with a small scorer over its features (``no_antecedent_scores``).

``build_candidate_pairs`` flattens each mention's antecedent window (``candidate_start``) into ``CandidatePairs`` over
the ``RANKER_FEATURE_KEYS``, and ``is_ranker_mention`` picks the entity mentions a ranker scores. ``load_ranker`` is
the one reader of a ranker checkpoint (the keys ``lang3s.training.coref.train_coref_ranker`` writes).
"""

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
import torch
import torch.nn as nn

from lang3s.core import config
from lang3s.core.logger import get_logger
from lang3s.nlp.language import get_language
from lang3s.nlp.ontology import Ontology, get_ontology
from lang3s.nlp.schema import AnnotationTypes, Metadata, TextAnnotation

from .helper import should_perform_coref
from .hobbs import PRONOUN_FEATURES
from .mention_gender import lexicon_gender, title_gender
from .nominal_classes import nominal_class

logger = get_logger(__name__)

# Mapping of coarse Universal POS tags to dense feature indices.
POS_MAP = {
    "ADJ": 1,
    "ADP": 2,
    "ADV": 3,
    "AUX": 4,
    "CCONJ": 5,
    "DET": 6,
    "INTJ": 7,
    "NOUN": 8,
    "NUM": 9,
    "PART": 10,
    "PRON": 11,
    "PROPN": 12,
    "PUNCT": 13,
    "SCONJ": 14,
    "SYM": 15,
    "VERB": 16,
    "X": 17,
}

# Mapping of high-level NER category labels to dense feature indices.
NER_MAP = {
    "person": 1,
    "organization": 2,
    "geo_political_entity": 3,
    "location": 4,
    "facility": 5,
    "product": 6,
}

# Determiner class of a mention, read from its head (0 is unknown: pronouns and non-English documents).
DETERMINER_MAP = {
    "proper": 1,
    "definite": 2,
    "demonstrative": 3,
    "possessive": 4,
    "indefinite": 5,
    "bare": 6,
}

# Grammatical number of a mention's head (``Metadata.NUMBER``); 0 is unknown.
NUMBER_MAP = {
    "Sing": 1,
    "Plur": 2,
}

# Ranker feature versions: 1 is the legacy model, 2 adds determiner, number, head embedding and the per-anaphor
# no-antecedent scorer.
FEATURE_VERSIONS = (1, 2)

_POSSESSIVE_RELATIONS = frozenset({"poss", "nmod:poss"})
_DETERMINER_RELATIONS = frozenset({"det", "predet"})
_DEMONSTRATIVES = frozenset({"this", "that", "these", "those"})
_DEFINITES = frozenset({"the"})
_INDEFINITES = frozenset({"a", "an", "another", "some", "any"})

# Score given to hard-masked (agreement-violating) candidate pairs. Low enough that softmax gives them ~0 probability,
# yet finite so a row of masked scores never produces NaN.
MASK_SCORE = -1e4

# Gender and animacy category indices used for agreement masking.
GENDER_ANIMACY_MAP = {
    "Masc": 1,  # Male (Animate)
    "Fem": 2,  # Female (Animate)
    "Neut": 3,  # Inanimate (It, Orgs, Locations)
    "Plur": 4,  # Plural (They, Them)
}

# Feature keys every ranker version batches besides the span embedding (version 2 adds ``det_idx`` and ``number_idx``).
RANKER_FEATURE_KEYS = ("pos_idx", "ner_idx", "gender_idx")

# Metadata embedding width of a checkpoint that does not record ``meta_dim``
DEFAULT_META_DIM = 16


def _core_tokens(annotation: TextAnnotation, head: TextAnnotation) -> list[TextAnnotation]:
    """Return the mention tokens after a pre-nominal possessor ("Mr. Smith's dog"), or ``[head]`` if none remain."""
    tokens = annotation.tokens
    poss_idx = next((t.start for t in tokens if t.get(Metadata.RELATION) == "poss"), -1)
    return [t for t in tokens if t.get(Metadata.RELATION) != "poss" and t.start > poss_idx] or [head]


def _is_group_noun(annotation: TextAnnotation, head: TextAnnotation) -> bool:
    """Return whether a common-noun head names a group of people (``band``, ``team``) in the ``GenderLexicon``."""
    if head.value != "NOUN":
        return False
    info = lexicon_gender(_core_tokens(annotation, head), head, proper=False, doc_text=annotation.owner)
    return info is not None and info.collective


def _lexical_gender(annotation: TextAnnotation, head: TextAnnotation, ner_idx: int) -> str | None:
    """Return ``"Masc"`` or ``"Fem"`` from an honorific title or an unambiguous ``GenderLexicon`` entry."""
    # Skip a pre-nominal possessor ("Mr. Smith's dog") so its title or name does not gender the head.
    core_tokens = _core_tokens(annotation, head)

    if ner_idx not in (0, 1):
        return None
    title = title_gender(core_tokens)
    if title is not None:
        return title

    if ner_idx == 1 or (ner_idx == 0 and head.value == "PROPN"):
        proper = True
    elif head.value == "NOUN":
        proper = False
    else:
        return None
    info = lexicon_gender(core_tokens, head, proper=proper, doc_text=annotation.owner)
    if info is not None and info.animate and info.gender in (frozenset({"Masc"}), frozenset({"Fem"})):
        return next(iter(info.gender))
    return None


def _language(annotation: TextAnnotation) -> str:
    """The base language code of the annotation's document (``"en"`` when it has no live document)."""
    try:
        language = annotation.document.language
    except AttributeError:
        return "en"
    return str(language or "en").replace("_", "-").split("-")[0].lower()


def _dependents(head: TextAnnotation) -> list[TextAnnotation]:
    """The tokens whose ``Metadata.HEAD`` is ``head``'s start, other than ``head`` itself."""
    try:
        tokens = head.sentence.tokens
    except RuntimeError:
        tokens = head.owner.tokens
    return [t for t in tokens if t.get(Metadata.HEAD) == head.start and t.start != head.start]


def _determiner_class(head: TextAnnotation, language: str) -> int:
    """``DETERMINER_MAP`` index of a mention from its head and the head's own dependents (English only, else 0)."""
    if language != "en":
        return 0
    if head.value == "PROPN":
        return DETERMINER_MAP["proper"]
    if head.value == "PRON":
        return 0
    dependents = _dependents(head)
    if any(t.get(Metadata.RELATION) in _POSSESSIVE_RELATIONS or t.get(Metadata.TAG) == "PRP$" for t in dependents):
        return DETERMINER_MAP["possessive"]
    words = {
        t.content.lower() for t in dependents if t.value == "DET" or t.get(Metadata.RELATION) in _DETERMINER_RELATIONS
    }
    if words & _DEMONSTRATIVES:
        return DETERMINER_MAP["demonstrative"]
    if words & _DEFINITES:
        return DETERMINER_MAP["definite"]
    if words & _INDEFINITES:
        return DETERMINER_MAP["indefinite"]
    return DETERMINER_MAP["bare"]


def create_coref_mention(annotation: TextAnnotation) -> dict[str, Any]:
    """Build the feature dictionary representation of a candidate coreference mention.

    Extracts the span and head token embeddings, cleaned surface text, POS index, the NER class (an entity's ontology
    type, or the ``nominal_classes.txt`` class of a non-entity common-noun head), inferred gender/animacy (from the NER
    class before the nominal class applies), the determiner class and the grammatical number.

    Args:
        annotation: The TextAnnotation representing the mention.

    Returns:
        Dictionary of feature tensors and indices ready for FastCorefRanker.
    """
    embedding = annotation.embedding
    if embedding is None:
        embedding = np.mean([t.embedding for t in annotation.tokens], axis=0)
    head = annotation.head
    # A token without an embedding holds None or the all-zero default; the span embedding stands in for it then.
    head_embedding = head.embedding
    if head_embedding is None or not np.any(head_embedding):
        head_embedding = embedding
    mention: dict[str, Any] = {
        "emb": torch.from_numpy(embedding).float(),
        "head_emb": torch.from_numpy(np.asarray(head_embedding)).float(),
        "text": annotation.content,
        "id": annotation.id,
        "type": annotation.type_,
        "cleaned": annotation.to_string(
            ignore_stopwords=True,
            lemmatize=False,
            lowercase=False,
        ),
        "value": annotation.value if annotation.type_ == "entity" else "",
    }

    mention["pos_idx"] = POS_MAP.get(head.value, 0)
    mention["det_idx"] = _determiner_class(head, _language(annotation))

    ont_type = ""
    if annotation.type_ == "entity":
        ont_type = get_ontology().get_ontology_concept_for_mapping(annotation.mapping)
        if not ont_type:
            ont_type = ""
    ont_type = ont_type.lower()

    mention["ner_idx"] = 0
    for otype, index in NER_MAP.items():
        if Ontology.is_ontology_type(ont_type, otype):
            mention["ner_idx"] = index
            break

    gender = head.get(Metadata.GENDER, None)
    number = head.get(Metadata.NUMBER, None)
    mention["number_idx"] = NUMBER_MAP.get(number, 0) if isinstance(number, str) else 0
    mention["gender_idx"] = 0

    if gender:
        mention["gender_idx"] = GENDER_ANIMACY_MAP.get(gender, 0)  # type:ignore
    elif number and number == "Plur":
        mention["gender_idx"] = GENDER_ANIMACY_MAP["Plur"]
    elif _is_group_noun(annotation, head):
        # Group nouns ("the band", "the team") can be referred to as "they", so the ranker treats them as plural.
        mention["gender_idx"] = GENDER_ANIMACY_MAP["Plur"]
    elif (lexical_gender := _lexical_gender(annotation, head, mention["ner_idx"])) is not None:
        mention["gender_idx"] = GENDER_ANIMACY_MAP[lexical_gender]
    else:
        if mention["ner_idx"] == 1:
            mention["gender_idx"] = 0
        elif mention["ner_idx"] in [2, 3, 4, 5, 6]:
            mention["gender_idx"] = GENDER_ANIMACY_MAP["Neut"]
        elif head.value == "NOUN":
            mention["gender_idx"] = GENDER_ANIMACY_MAP["Neut"]
        else:
            mention["gender_idx"] = 0

    # A non-entity common-noun head ("the company") takes its nominal class; gender above kept the pre-class NER index.
    if annotation.type_ != "entity" and head.value == "NOUN":
        cls = nominal_class(head.lemma)
        if cls is not None:
            mention["ner_idx"] = NER_MAP[cls]

    return mention


class FastCorefRanker(nn.Module):
    """Neural model for ranking candidate antecedents with hard agreement constraints.

    Embeds POS, NER, and gender/animacy tags alongside semantic embeddings and
    one-hot distance features. Employs hard masking to rule out gender clashes
    and animacy mismatches. Version 2 also embeds the determiner class and number of both sides, feeds the
    head-to-head embedding similarity to the scorer, and scores each anaphor's no-antecedent option with a small
    scorer over its own features instead of the constant ``dummy_score`` of version 1.
    """

    # Version 1 only: the constant no-antecedent score.
    dummy_score: nn.Parameter
    # Version 2 only: determiner and number embeddings and the per-anaphor no-antecedent scorer.
    det_embeddings: nn.Embedding
    number_embeddings: nn.Embedding
    no_antecedent_scorer: nn.Sequential

    def __init__(
        self,
        embedding_dim: int = config.semantic_embedding_dimension,
        hidden_dim: int = 1024,
        meta_dim: int = 16,
        max_distance_bins: int = 10,
        device: str = "cpu",
        feature_version: int = 2,
    ) -> None:
        """Initialize embeddings and the MLP scoring network.

        Args:
            embedding_dim: Dimensionality of semantic text embeddings.
            hidden_dim: Hidden dimension of the MLP scorer.
            meta_dim: Dimension for metadata categorical embeddings (POS, NER, gender, determiner, number).
            max_distance_bins: Number of discrete sentence-distance buckets.
            device: Computation device ('cpu', 'cuda', etc.).
            feature_version: 1 for the legacy features and constant ``dummy_score``, 2 for the determiner, number and
                head-embedding features and the per-anaphor no-antecedent scorer.

        Raises:
            ValueError: If ``feature_version`` is not one of ``FEATURE_VERSIONS``.
        """
        super().__init__()
        if feature_version not in FEATURE_VERSIONS:
            raise ValueError(f"Unknown FastCorefRanker feature_version {feature_version}; expected one of 1 or 2")
        num_pos_tags = len(POS_MAP) + 1
        num_ner_tags = len(NER_MAP) + 1
        num_gender_tags = len(GENDER_ANIMACY_MAP) + 1
        self.device = device
        self.feature_version = feature_version
        # The margin over the no-antecedent score a merge must beat; None means the ranker must never merge.
        self.merge_threshold: float | None = 0.0

        self.embedding_dim = embedding_dim
        self.hidden_dim = hidden_dim
        self.meta_dim = meta_dim
        self.max_distance_bins = max_distance_bins

        self.pos_embeddings = nn.Embedding(num_pos_tags, meta_dim)
        self.ner_embeddings = nn.Embedding(num_ner_tags, meta_dim)
        self.gender_embeddings = nn.Embedding(num_gender_tags, meta_dim)

        input_dim = (embedding_dim * 3) + max_distance_bins + (meta_dim * 6) + 3
        if feature_version == 2:
            self.det_embeddings = nn.Embedding(len(DETERMINER_MAP) + 1, meta_dim)
            self.number_embeddings = nn.Embedding(len(NUMBER_MAP) + 1, meta_dim)
            # Head-to-head similarity, determiner and number embeddings of both sides, and a same-number flag.
            input_dim += embedding_dim + (meta_dim * 4) + 1

        self.scorer = nn.Sequential(
            nn.Linear(input_dim, hidden_dim),
            nn.ReLU(),
            nn.Dropout(0.3),
            nn.Linear(hidden_dim, hidden_dim // 2),
            nn.ReLU(),
            nn.Linear(hidden_dim // 2, 1),
        )

        if feature_version == 1:
            self.dummy_score = nn.Parameter(torch.tensor([0.0]))
        else:
            # The anaphor's span and head embeddings and its POS, NER, gender, determiner and number embeddings.
            no_antecedent_hidden = max(hidden_dim // 4, 1)
            self.no_antecedent_scorer = nn.Sequential(
                nn.Linear((embedding_dim * 2) + (meta_dim * 5), no_antecedent_hidden),
                nn.ReLU(),
                nn.Linear(no_antecedent_hidden, 1),
            )
        self.distance_embeddings = nn.Embedding(max_distance_bins, max_distance_bins)
        self.distance_embeddings.weight.data.copy_(torch.eye(max_distance_bins))
        self.distance_embeddings.weight.requires_grad = False

        self.to(device)

    def _stack(self, rows: list[dict[str, Any]]) -> dict[str, torch.Tensor]:
        """Batch feature dictionaries into the tensors ``batch_predict`` reads for this version."""
        batch = {
            "emb": torch.stack([torch.as_tensor(r["emb"]) for r in rows]).float().to(self.device),
            **{
                key: torch.tensor([int(r[key]) for r in rows], dtype=torch.long, device=self.device)
                for key in RANKER_FEATURE_KEYS
            },
        }
        if self.feature_version == 2:
            batch["head_emb"] = torch.stack([torch.as_tensor(r["head_emb"]) for r in rows]).float().to(self.device)
            for key in ("det_idx", "number_idx"):
                batch[key] = torch.tensor([int(r[key]) for r in rows], dtype=torch.long, device=self.device)
        return batch

    def forward(
        self,
        mention: dict[str, Any],
        candidates: list[dict[str, Any]],
        distances: torch.Tensor,
    ) -> torch.Tensor:
        """Score all candidate antecedents for a single mention.

        Args:
            mention: Feature dictionary for the anaphor mention.
            candidates: List of candidate antecedent feature dictionaries.
            distances: Bucket indices representing sentence distance.

        Returns:
            Tensor of scores prepended with the mention's no-antecedent (unlinked) score at index 0.
        """
        anaphor = self._stack([mention])
        no_antecedent = self.no_antecedent_scores(anaphor)
        if not candidates:
            return no_antecedent
        m_dict = {key: tensor.expand(len(candidates), *tensor.shape[1:]) for key, tensor in anaphor.items()}
        candidate_scores = self.batch_predict(m_dict, self._stack(candidates), distances.to(self.device))
        return torch.cat([no_antecedent, candidate_scores])

    def no_antecedent_scores(self, m_dict: dict[str, torch.Tensor]) -> torch.Tensor:
        """Score each row's anaphor for having no antecedent.

        Args:
            m_dict: Batched anaphor tensors (the ``batch_predict`` mention batch).

        Returns:
            One score per row: the constant ``dummy_score`` for version 1, the anaphor's own score for version 2.
        """
        n = m_dict["emb"].shape[0]
        if self.feature_version == 1:
            return self.dummy_score.expand(n)
        features = torch.cat(
            [
                m_dict["emb"],
                m_dict["head_emb"],
                self.pos_embeddings(m_dict["pos_idx"]),
                self.ner_embeddings(m_dict["ner_idx"]),
                self.gender_embeddings(m_dict["gender_idx"]),
                self.det_embeddings(m_dict["det_idx"]),
                self.number_embeddings(m_dict["number_idx"]),
            ],
            dim=1,
        )
        return self.no_antecedent_scorer(features).squeeze(-1)

    def batch_predict(
        self,
        m_dict: dict[str, torch.Tensor],
        c_dict: dict[str, torch.Tensor],
        distances: torch.Tensor,
    ) -> torch.Tensor:
        """Process flattened tensors of shape [Total_Pairs] across an entire document.

        Args:
            m_dict: Dictionary containing batched mention tensors ('emb', 'pos_idx', 'ner_idx', 'gender_idx', and for
                version 2 'det_idx', 'number_idx' and 'head_emb'). Keys a version does not read are ignored.
            c_dict: Dictionary containing batched candidate tensors with the same keys.
            distances: 1D tensor of distance bucket indices between pairs.

        Returns:
            Tensor of pairwise scores with hard constraint masks applied.
        """
        # 1. Semantic Similarity
        similarity = m_dict["emb"] * c_dict["emb"]
        dist_feats = self.distance_embeddings(distances)

        # 2. Metadata Embeddings
        ment_pos = self.pos_embeddings(m_dict["pos_idx"])
        ment_ner = self.ner_embeddings(m_dict["ner_idx"])
        ment_gen = self.gender_embeddings(m_dict["gender_idx"])

        cand_pos = self.pos_embeddings(c_dict["pos_idx"])
        cand_ner = self.ner_embeddings(c_dict["ner_idx"])
        cand_gen = self.gender_embeddings(c_dict["gender_idx"])

        # 3. Boolean Flags (Shape: [Total_Pairs, 1])
        same_gender = (
            ((c_dict["gender_idx"] == m_dict["gender_idx"]) & (m_dict["gender_idx"] != 0)).float().unsqueeze(1)
        )
        same_ner = ((c_dict["ner_idx"] == m_dict["ner_idx"]) & (m_dict["ner_idx"] != 0)).float().unsqueeze(1)

        m_pos = m_dict["pos_idx"]
        c_pos = c_dict["pos_idx"]
        is_nominal_pair = (((m_pos == 8) & (c_pos == 12)) | ((m_pos == 12) & (c_pos == 8))).float().unsqueeze(1)

        # 4. Concatenate and Score
        parts = [
            m_dict["emb"],
            c_dict["emb"],
            similarity,
            dist_feats,
            ment_pos,
            cand_pos,
            ment_ner,
            cand_ner,
            ment_gen,
            cand_gen,
            same_gender,
            same_ner,
            is_nominal_pair,
        ]
        if self.feature_version == 2:
            same_number = (
                ((c_dict["number_idx"] == m_dict["number_idx"]) & (m_dict["number_idx"] != 0)).float().unsqueeze(1)
            )
            parts += [
                m_dict["head_emb"] * c_dict["head_emb"],
                self.det_embeddings(m_dict["det_idx"]),
                self.det_embeddings(c_dict["det_idx"]),
                self.number_embeddings(m_dict["number_idx"]),
                self.number_embeddings(c_dict["number_idx"]),
                same_number,
            ]
        pair_reps = torch.cat(parts, dim=1)

        candidate_scores = self.scorer(pair_reps).squeeze(-1)

        # 5. The Hard Masks
        m_gen = m_dict["gender_idx"]
        c_gen = c_dict["gender_idx"]

        gender_clash = ((m_gen == 1) & (c_gen == 2)) | ((m_gen == 2) & (c_gen == 1))
        animacy_clash = ((m_gen == 1) | (m_gen == 2)) & (c_gen == 3)
        animacy_clash_rev = (m_gen == 3) & ((c_gen == 1) | (c_gen == 2))

        invalid_pairs = gender_clash | animacy_clash | animacy_clash_rev
        candidate_scores = candidate_scores.masked_fill(invalid_pairs, MASK_SCORE)

        return candidate_scores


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


@dataclass(frozen=True)
class CandidatePairs:
    """Flattened mention-candidate pairs for ``FastCorefRanker.batch_predict``.

    Attributes:
        mention_batch: Anaphor features per pair (``emb`` and the ``RANKER_FEATURE_KEYS``; the hybrid neural pass's
            batches also hold ``det_idx``, ``number_idx`` and ``head_emb``).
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
    m_meta: dict[str, list[int]] = {key: [] for key in RANKER_FEATURE_KEYS}
    c_meta: dict[str, list[int]] = {key: [] for key in RANKER_FEATURE_KEYS}
    dists: list[int] = []
    routing: dict[int, list[int]] = {}

    for i in range(1, len(mentions)):
        m_feat = features[i]
        for j in range(candidate_start(mentions[i], i, max_antecedents), i):
            c_feat = features[j]
            m_embs.append(m_feat["emb"])
            c_embs.append(c_feat["emb"])
            for key in RANKER_FEATURE_KEYS:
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


def load_ranker(path: Path | str, device: str = "cpu") -> FastCorefRanker | None:
    """Load a ``FastCorefRanker`` checkpoint in eval mode.

    The checkpoint's ``"feature_version"`` (1 when absent: a legacy ranker, loaded unchanged) and ``"meta_dim"`` (16
    when absent) decide the ranker that is built from ``"embedding_dim"``, ``"hidden_dim"``, ``"max_distance_bins"`` and
    ``"model_state_dict"``. A checkpoint without ``"example_format"`` (a legacy ranker trained on entity-only examples)
    logs a warning. The ranker's ``merge_threshold`` is the checkpoint's ``"merge_threshold"`` (0.0 when absent,
    ``None`` kept: no dev threshold reached the target precision, so the ranker must not merge).

    Args:
        path: The checkpoint file.
        device: Device for the ranker.

    Returns:
        The ranker, or ``None`` when ``path`` does not exist.
    """
    filepath = Path(path)
    if not filepath.exists():
        return None
    checkpoint = torch.load(filepath, map_location=device, weights_only=True)
    ranker = FastCorefRanker(
        embedding_dim=checkpoint["embedding_dim"],
        hidden_dim=checkpoint["hidden_dim"],
        meta_dim=checkpoint.get("meta_dim", DEFAULT_META_DIM),
        max_distance_bins=checkpoint["max_distance_bins"],
        device=device,
        feature_version=checkpoint.get("feature_version", 1),
    )
    ranker.load_state_dict(checkpoint["model_state_dict"])
    ranker.eval()
    merge_threshold = checkpoint.get("merge_threshold", 0.0)
    ranker.merge_threshold = None if merge_threshold is None else float(merge_threshold)
    if "example_format" not in checkpoint:
        logger.warning(
            "Coreference ranker %s has no example_format: it was trained on legacy entity-only examples, not the"
            " hybrid neural pass's examples; retrain it with lang3s.training.coref.train_coref_ranker",
            filepath,
        )
    return ranker
