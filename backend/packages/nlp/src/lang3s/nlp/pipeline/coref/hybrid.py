"""Hybrid coreference pipeline: Stanford sieves, the neural semantic ranker and Cluster-Aware Hobbs on one state.

``HybridCorefPipeline.run`` extracts the document's mentions into one ``CorefState`` and runs the passes in precision
order: the speaker/discourse pass and the deterministic nominal sieves (stage ``sieve``, run by ``run_sieve_stage``,
which the ``FastCorefRanker`` trainer shares), the neural semantic pass (stage ``neural``, only with a ranker) and the
cluster-aware Hobbs pronoun pass (stage ``hobbs``). ``load`` defaults to ``biu-nlp/f-coref`` via ``FastCorefBackend``
when ``"neural"`` is in ``stages`` and no explicit ``path`` is passed, or loads the ranker checkpoint from ``path``
with ``ranker.load_ranker``, which builds the ranker version the checkpoint records (``"feature_version"``, 1 when
absent, with its ``"meta_dim"``, 16 when absent) and warns when the checkpoint lacks ``"example_format"`` (a legacy
ranker trained on entity-only examples). One
finalization then writes every multi-mention cluster to the document: the cluster's name span (``cluster_name``: a full
proper name without padding or role titles, else the earliest nominal, else the earliest mention) gets an ``ENTITY``
annotation (reused when one has exactly that span, created otherwise), and every other member's entity annotation
(created when missing) and every pronoun member's tokens get ``Metadata.COREF`` and ``Metadata.COREF_TEXT`` of that name
entity. Non-referring members (one-word relative or demonstrative pronouns and ``what``) stay in clustering but are
never written: no entity is created, retyped or stamped over them and their tokens are not stamped. A cluster with no
other member writes nothing.
"""

from __future__ import annotations

import threading
from collections import Counter
from collections.abc import Collection
from pathlib import Path

from lang3s.core.logger import get_logger
from lang3s.nlp.schema import (
    AnnotationTypes,
    Document,
    Metadata,
    Text,
    TextAnnotation,
    format_source,
    mean_token_embedding,
)

from ..versioning import package_version
from .cluster_naming import ClusterName, cluster_name
from .neural_examples import run_sieve_stage
from .ranker import FastCorefRanker, load_ranker
from .sieve_fastcoref import FCOREF_MODEL, FastCorefBackend, fastcoref_neural_pass
from .sieve_head_match import language_person_titles
from .sieve_mentions import extract_sieve_mentions
from .sieve_neural import neural_semantic_pass
from .sieve_pronouns import hobbs_pronoun_pass
from .sieve_state import CorefState, MentionCluster

__all__ = ["HybridCorefPipeline", "get_hybrid_coref_pipeline"]

logger = get_logger(__name__)

# Every stage in the order the pipeline runs them
STAGES = ("sieve", "neural", "hobbs")
# Type of a created canonical entity when no cluster member is an entity
DEFAULT_ENTITY_TYPE = "MISC"


class HybridCorefPipeline:
    """Run the configured coreference stages over one shared ``CorefState`` and write the clusters to the document."""

    def __init__(
        self,
        ranker: FastCorefRanker | None = None,
        stages: Collection[str] = STAGES,
        *,
        neural_backend: FastCorefBackend | None = None,
    ) -> None:
        """Validate the stages and keep the ranker or pluggable neural backend.

        Args:
            ranker: The neural pairwise ranker; without one (or ``neural_backend``) the ``neural`` stage is dropped.
            stages: A non-empty subset of ``("sieve", "neural", "hobbs")``; they always run in that order.
            neural_backend: Optional ``FastCorefBackend`` adapter to run in the ``neural`` stage instead of ``ranker``.

        Raises:
            ValueError: If ``stages`` is empty, names an unknown stage, or both ``ranker`` and ``neural_backend`` are
                set.
        """
        requested = set(stages)
        if not requested:
            raise ValueError("At least one coreference stage is required")
        unknown = requested.difference(STAGES)
        if unknown:
            raise ValueError(f"Unknown coreference stages: {sorted(unknown)}")
        if ranker is not None and neural_backend is not None:
            raise ValueError("Pass either ranker or neural_backend, not both")
        self.ranker = ranker
        self.neural_backend = neural_backend
        has_neural = ranker is not None or neural_backend is not None
        self.stages: tuple[str, ...] = tuple(
            s for s in STAGES if s in requested and (s != "neural" or has_neural)
        )

    @classmethod
    def load(
        cls,
        device: str = "cpu",
        stages: Collection[str] = STAGES,
        path: Path | None = None,
        *,
        fastcoref_model: str | None = None,
    ) -> HybridCorefPipeline:
        """Build a pipeline with a ``fastcoref`` backend (default ``biu-nlp/f-coref``) or an explicit ranker checkpoint.

        When ``"neural"`` is omitted from ``stages``, no neural model is loaded. When ``fastcoref_model`` is supplied
        (for example ``"biu-nlp/f-coref"`` or ``"biu-nlp/lingmess-coref"``), it is loaded lazily with
        ``FastCorefBackend.load``. When an explicit ``path`` is supplied, the ranker is read with ``load_ranker``:
        the checkpoint's ``"feature_version"`` (1 when absent: a legacy ranker, loaded unchanged) and ``"meta_dim"``
        (16 when absent) decide the ``FastCorefRanker`` that is built. Otherwise ``biu-nlp/f-coref`` is loaded via
        ``FastCorefBackend.load``.

        Args:
            device: Device for the ranker or ``fastcoref`` model.
            stages: The stages to run (see ``__init__``).
            path: Optional ranker checkpoint; when ``None`` and ``fastcoref_model`` is ``None``, defaults to
                ``biu-nlp/f-coref``.
            fastcoref_model: Optional ``fastcoref`` model name to load instead of the default ``biu-nlp/f-coref``.

        Returns:
            The pipeline; when loading an explicit checkpoint that is missing or has a ``None`` ``merge_threshold``
            (no dev threshold reached the target precision), it logs a warning and drops the ``neural`` stage, keeping
            the other stages.
        """
        if "neural" not in stages:
            return cls(ranker=None, stages=stages)
        if fastcoref_model is not None:
            backend = FastCorefBackend.load(model_name=fastcoref_model, device=device)
            return cls(neural_backend=backend, stages=stages)
        if path is None:
            backend = FastCorefBackend.load(model_name=FCOREF_MODEL, device=device)
            return cls(neural_backend=backend, stages=stages)
        filepath = Path(path)
        ranker = load_ranker(filepath, device)
        if ranker is None:
            logger.warning("Coreference ranker %s not found; running the deterministic coref stages only", filepath)
            return cls(ranker=None, stages=stages)
        if ranker.merge_threshold is None:
            logger.warning(
                "Coreference ranker %s has a null merge_threshold (no dev threshold reached the target precision);"
                " dropping the neural stage",
                filepath,
            )
            return cls(ranker=None, stages=stages)
        return cls(ranker=ranker, stages=stages)

    def run(self, document: Document) -> None:
        """Resolve coreference in ``document`` and annotate its clusters."""
        if document.text is None:
            return
        state = CorefState(extract_sieve_mentions(document), language_code=document.language)
        if "sieve" in self.stages:
            run_sieve_stage(state, document)
        if "neural" in self.stages:
            if self.neural_backend is not None:
                fastcoref_neural_pass(state, document, self.neural_backend)
            elif self.ranker is not None:
                neural_semantic_pass(state, document, self.ranker)
        if "hobbs" in self.stages:
            hobbs_pronoun_pass(state, document)
        _finalize(state, document.text)


def _entity_type(
    cluster: MentionCluster, name: ClusterName, entity_by_span: dict[tuple[int, int], TextAnnotation]
) -> str:
    """The name span's entity type, else the canonical entity's, else the most common member type, else ``MISC``.

    Entities over non-referring members never decide the type.
    """
    canonical = cluster.canonical
    spans = [name.span] if canonical.is_non_referring else [name.span, (canonical.start, canonical.end)]
    for span in spans:
        entity = entity_by_span.get(span)
        if entity is not None and entity.value:
            return entity.value
    values = [
        e.value
        for m in cluster.mentions
        if not m.is_non_referring and (e := entity_by_span.get((m.start, m.end))) is not None and e.value
    ]
    return Counter(values).most_common(1)[0][0] if values else DEFAULT_ENTITY_TYPE


def _add_entity(
    text: Text, start: int, end: int, sentence_index: int, value: str, metadata: dict[str, str] | None = None
) -> TextAnnotation:
    """A new coref ``ENTITY`` annotation over the token span ``[start, end)`` with its mean token embedding."""
    tokens = text.tokens[start:end]
    start_char = tokens[0].get(Metadata.START_CHAR, 0)
    end_char = tokens[-1].get(Metadata.END_CHAR, 0)
    content = text.content[start_char:end_char] if end_char > start_char else " ".join(t.content for t in tokens)
    return text.add_annotation(
        content=content,
        start=start,
        end=end,
        sentence_index=sentence_index,
        type_=AnnotationTypes.ENTITY.value,
        value=value,
        source=format_source("coref", package_version()),
        embedding=mean_token_embedding(tokens),
        metadata_json=metadata or {},
    )


def _finalize(state: CorefState, text: Text) -> None:
    """Write every multi-mention cluster's name entity and coref stamps to ``text``, then clear its caches."""
    entity_by_span: dict[tuple[int, int], TextAnnotation] = {}
    for entity in text.entities:
        entity_by_span.setdefault((entity.start, entity.end), entity)
    clusters = [
        cluster
        for cluster in state.clusters()
        if len(cluster.mentions) >= 2 and any(not m.is_non_referring for m in cluster.mentions)
    ]
    clustered_spans = {(m.start, m.end) for cluster in clusters for m in cluster.mentions if not m.is_non_referring}
    titles = language_person_titles(state.language_code)
    tokens = text.tokens

    for cluster in clusters:
        name = cluster_name(cluster, tokens, titles, entity_by_span.keys(), clustered_spans)
        entity_type = _entity_type(cluster, name, entity_by_span)
        canonical = entity_by_span.get(name.span)
        if canonical is None:
            canonical = _add_entity(text, name.start, name.end, name.mention.sentence_index, entity_type)
            entity_by_span[name.span] = canonical
        elif not canonical.value:
            canonical.value = entity_type
        stamps = {Metadata.COREF: canonical.id, Metadata.COREF_TEXT: canonical.normalized}
        for mention in cluster.mentions:
            if (mention.start, mention.end) == name.span:
                continue
            entity = entity_by_span.get((mention.start, mention.end))
            if mention.is_non_referring:
                # An existing entity (e.g. NER) is counted under the cluster's name but never retyped or removed.
                if entity is not None:
                    for key, value in stamps.items():
                        entity[key] = value
                continue
            if entity is None:
                entity_by_span[(mention.start, mention.end)] = _add_entity(
                    text, mention.start, mention.end, mention.sentence_index, entity_type, dict(stamps)
                )
            else:
                entity.value = entity_type
                for key, value in stamps.items():
                    entity[key] = value
            if mention.is_pronoun:
                for token in tokens[mention.start : mention.end]:
                    for key, value in stamps.items():
                        token[key] = value
    text.clear_cache()


_hybrid_pipeline: HybridCorefPipeline | None = None
_hybrid_lock = threading.Lock()


def get_hybrid_coref_pipeline() -> HybridCorefPipeline:
    """Return the shared hybrid coreference pipeline, loading it on first use."""
    global _hybrid_pipeline
    with _hybrid_lock:
        if _hybrid_pipeline is None:
            _hybrid_pipeline = HybridCorefPipeline.load()
        return _hybrid_pipeline
