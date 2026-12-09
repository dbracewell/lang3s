"""Named Entity Recognition (NER) pipeline component using GLiNER.

Extracts typed entity spans from text using a zero-shot/open-vocabulary GLiNER
model seeded with leaf entity concepts from the Lang3s ontology. Handles document
chunking for long sequences, deduplication, span overlap resolution, and
computes pooled subtoken embeddings for extracted entity annotations.
"""

import threading
from collections import Counter, defaultdict
from collections.abc import Iterable
from typing import Any

import numpy as np
from gliner import GLiNER

from lang3s.core import config
from lang3s.core.extra.typing import SingletonMeta
from lang3s.core.logger import get_logger
from lang3s.nlp.language import get_language
from lang3s.nlp.ontology import OntologyEntry, get_ontology
from lang3s.nlp.schema import Document, TextAnnotation, format_source

from .typedefs import PipelineDocument

logger = get_logger("NER")

__all__ = ["ner_pipeline_step"]


def _is_valid_label(entry: OntologyEntry) -> bool:
    """Check whether an ontology entry is eligible to serve as an NER label.

    Only leaf concepts marked with `ml_tagged=True` (or lacking the property)
    are eligible for zero-shot GLiNER extraction.

    Args:
        entry: An ontology concept entry.

    Returns:
        True if the entry is an eligible leaf label, False otherwise.
    """
    if not entry.is_leaf:
        return False
    ml_tagged = entry.properties.get("ml_tagged", None)
    if ml_tagged:
        return bool(ml_tagged.value)
    else:
        return True


class NamedEntityRecognition(metaclass=SingletonMeta):
    """Predict entity spans using GLiNER and ontology-derived labels.

    Pre-computes label embeddings from leaf ontology concepts under `ALL.Entity`
    and scores text spans in batched chunks. Enriches extracted entities with
    heuristic title detection and pooled token embeddings.
    """

    _source: str
    """The annotation source of every entity, ``ner@<model>``, set by ``__init__`` from the model id it loads."""

    def __init__(self) -> None:
        """Initialize the GLiNER model, encode ontology labels, and load person titles."""
        model_name = config.ner_model
        self._source = format_source("ner", model_name)
        try:
            self._ner_model = GLiNER.from_pretrained(
                model_name,
                map_location=config.ner_inference_device,
                compile_torch_model=False,
                local_files_only=True,
            )
        except Exception:
            logger.info("Local files for NER model '%s' not found. Attempting download...", model_name)
            try:
                self._ner_model = GLiNER.from_pretrained(
                    model_name,
                    map_location=config.ner_inference_device,
                    compile_torch_model=False,
                    local_files_only=False,
                )
            except Exception as e:
                raise RuntimeError(
                    f"NER model '{model_name}' could not be loaded. "
                    "Run 'python -m lang3s.nlp download' to download it beforehand."
                ) from e
        self._label_lock = threading.Lock()
        self._labels: list[str] = []
        self._label_embeddings = []
        self._prepare_labels()
        self._person_titles = get_language("en").common_person_titles

    def _prepare_labels(self) -> None:
        """Query the ontology for leaf entity labels and compute their GLiNER embeddings."""
        with self._label_lock:
            ontology = get_ontology()
            self._labels = [o.name for o in ontology["ALL.Entity"].ancestors if _is_valid_label(o)]
            self._label_embeddings = self._ner_model.encode_labels(  # type: ignore
                self._labels,
                batch_size=len(self._labels),
            )

    def refresh(self) -> None:
        """Rebuild label embeddings from the current ontology."""
        self._prepare_labels()

    def _chunk_documents(
        self,
        docs: list[str],
        chunk_size: int = 1000,
        overlap: int = 200,
    ) -> tuple[list[str], list[tuple[int, int]]]:
        """Split a batch of documents into overlapping text chunks for GLiNER.

        Args:
            docs: List of raw document text strings.
            chunk_size: Maximum character length per chunk.
            overlap: Character overlap between consecutive chunks.

        Returns:
            A tuple of (all_chunks, chunk_map) where each element in chunk_map
            is a (doc_index, start_offset) mapping.
        """
        all_chunks = []
        chunk_map = []  # Stores (original_doc_index, character_offset)

        for doc_idx, text in enumerate(docs):
            text_len = len(text)
            start = 0

            # Handle empty docs
            if text_len == 0:
                continue

            while start < text_len:
                end = min(start + chunk_size, text_len)
                chunk_text = text[start:end]

                all_chunks.append(chunk_text)
                chunk_map.append((doc_idx, start))

                if end == text_len:
                    break

                start += chunk_size - overlap

        return all_chunks, chunk_map

    def _process_batch(self, docs: list[str]) -> list[list[dict[str, Any]]]:
        """Run batched GLiNER inference over chunked documents and resolve span overlaps.

        Args:
            docs: List of document strings to process.

        Returns:
            List of detected entity dictionaries per document, each with keys
            'id', 'text', 'label', 'start', 'end', and 'score'.
        """
        if not docs:
            return []

        chunks, chunk_map = self._chunk_documents(docs)

        raw_ner_results = []
        with self._label_lock:
            if self._label_embeddings is None or not self._labels:
                return []

            if chunks:
                CHUNK_BATCH_SIZE = 32

                for i in range(0, len(chunks), CHUNK_BATCH_SIZE):
                    sub_chunks = chunks[i : i + CHUNK_BATCH_SIZE]
                    try:
                        batch_res = self._ner_model.batch_predict_with_embeds(  # type: ignore
                            sub_chunks,
                            self._label_embeddings,
                            self._labels,
                            threshold=config.ner_confidence_threshold,
                        )
                        raw_ner_results.extend(batch_res)
                    except IndexError:
                        # Handle empty label crash if it occurs
                        raw_ner_results.extend([[] for _ in sub_chunks])
                    except Exception as e:
                        print(f"GLiNER Batch Error: {e}")
                        raw_ner_results.extend([[] for _ in sub_chunks])

        doc_entities = defaultdict(list)
        seen_spans = defaultdict(set)  # (doc_idx) -> set of (start, end, label)

        next_entity_id = defaultdict(int)
        for chunk_idx, entities in enumerate(raw_ner_results):
            doc_idx, offset = chunk_map[chunk_idx]
            for ent in entities:
                start = ent["start"]
                end = ent["end"]
                g_start = start + offset
                g_end = end + offset
                label = ent["label"]

                span_sig = (g_start, g_end, label)
                if span_sig not in seen_spans[doc_idx]:
                    seen_spans[doc_idx].add(span_sig)
                    doc_entities[doc_idx].append(
                        {
                            "id": next_entity_id[doc_idx],
                            "text": ent["text"],
                            "label": label,
                            "start": g_start,
                            "end": g_end,
                            "score": ent.get("score", 0.0),
                        }
                    )
                    next_entity_id[doc_idx] += 1

        final_ner_results = []
        for doc_idx in range(len(docs)):
            sorted_entities = sorted(
                doc_entities[doc_idx],
                key=lambda x: (x["start"], -x["end"], -x.get("score", 0.0)),
            )

            deduplicated_entities = []
            for ent in sorted_entities:
                if not deduplicated_entities:
                    deduplicated_entities.append(ent)
                else:
                    last_ent = deduplicated_entities[-1]
                    if ent["start"] >= last_ent["end"]:
                        deduplicated_entities.append(ent)
            final_ner_results.append(deduplicated_entities)

        return final_ner_results

    def _align_clusters(
        self,
        span_clusters: list[list[tuple[int, int]]],
        text_clusters: list[list[str]],
        ner_entities: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        """Align coreference clusters with predicted NER entities to resolve dominant types.

        Args:
            span_clusters: Clustered character spans (start, end).
            text_clusters: Corresponding text strings for each cluster mention.
            ner_entities: Predicted NER entities with start, end, label, and id.

        Returns:
            List of cluster summaries with dominant type, mentions, and linked entity IDs.
        """
        enriched = []

        for cluster_idx, (spans, texts) in enumerate(zip(span_clusters, text_clusters)):
            cluster_types = []
            linked = []
            new_entity_spans = []

            for span, text in zip(spans, texts):
                c_start, c_end = span
                c_len = c_end - c_start

                found = False
                for ent in ner_entities:
                    e_start, e_end = ent["start"], ent["end"]
                    if ent["label"] in (
                        "Date",
                        "Time",
                        "Cardinal",
                        "Money",
                        "Ordinal",
                        "Quantity",
                        "Percent",
                    ):
                        continue

                    # Intersection
                    i_start = max(c_start, e_start)
                    i_end = min(c_end, e_end)

                    if i_start < i_end:
                        overlap = i_end - i_start
                        coverage = overlap / c_len
                        head_match = (e_start >= c_start) and (e_start <= c_start + 2)

                        if coverage > 0.6 or (head_match and coverage > 0.1):
                            cluster_types.append(ent["label"])
                            linked.append(ent["id"])
                            found = True

                if not found and len(text.split()) < 10:
                    new_entity_spans.append((c_start, c_end, text))

            dominant = Counter(cluster_types).most_common(1)[0][0] if cluster_types else "Unknown"

            enriched.append(
                {
                    "id": cluster_idx,
                    "dominant_type": dominant,
                    "mentions": new_entity_spans,
                    "linked_ner_entities": list(set(linked)),
                }
            )
        return enriched

    def process(self, documents: list[Document]) -> None:
        """Add predicted entity annotations to the supplied documents.

        Maps character offsets to token-level annotations, adjusts person entity
        labels when preceded by honorific titles, and computes mean token embeddings.

        Args:
            documents: List of Lang3s Document instances to annotate.
        """
        batch = [d for d in documents if d.text is not None]
        if not batch:
            return

        results = self._process_batch([d.text.content for d in batch])
        entity_id_annotation_map: dict[int, TextAnnotation] = {}

        for entities, document in zip(results, batch):
            for entity in entities:
                if entity["end"] <= entity["start"] or entity["end"] <= 0:
                    continue
                start_token = document.text.get_token_for_char_offset(
                    entity["start"],
                )
                end_token = document.text.get_token_for_char_offset(
                    entity["end"] - 1,
                    snap="backward",
                )
                # Snapping can land on an edge token that the entity never touches (whitespace before the first or
                # after the last token), so skip entities whose resolved tokens do not overlap its char span.
                if (
                    end_token.start < start_token.start
                    or end_token["start_char"] >= entity["end"]
                    or start_token["end_char"] <= entity["start"]
                ):
                    continue
                previous_token = start_token.previous_token()
                if previous_token and previous_token.content.lower() in self._person_titles:
                    entity["label"] = "Person"

                annotation = document.text.add_annotation(
                    content=document.text.content[start_token["start_char"] : end_token["end_char"]],
                    type_="entity",
                    value=entity["label"],
                    start=start_token.start,
                    end=end_token.end,
                    source=self._source,
                    metadata_json={"confidence": entity["score"]},
                    sentence_index=start_token.sentence_index,
                )
                token_embs = [t.embedding for t in annotation.tokens if t.embedding is not None]
                if token_embs:
                    annotation.embedding = np.array(token_embs).mean(axis=0).astype(np.float32)

                entity_id_annotation_map[entity["id"]] = annotation

            document.text.clear_cache()


_ner: NamedEntityRecognition | None = None
_lock = threading.Lock()


def get_ner_model() -> NamedEntityRecognition:
    """Return the shared NER model singleton, loading it on first use.

    Returns:
        The initialized NamedEntityRecognition singleton instance.
    """
    global _ner
    global _lock
    _lock.acquire()
    try:
        if _ner is None:
            _ner = NamedEntityRecognition()
        return _ner  # type: ignore
    finally:
        _lock.release()


def ner_pipeline_step(
    docs: list[PipelineDocument],
    tasks: Iterable[str] | None = None,
) -> None:
    """Run entity recognition on English documents in the batch.

    Pipeline step adhering to the PipelineStep protocol. Filters documents for
    English language and delegates to NamedEntityRecognition.process.

    Args:
        docs: List of PipelineDocument or Document instances in the current batch.
        tasks: Optional filter for specific downstream tasks.
    """
    unwrapped = [doc.document if isinstance(doc, PipelineDocument) else doc for doc in docs]
    filtered_docs = [doc for doc in unwrapped if doc.language == "en" and doc.text is not None]
    if not filtered_docs:
        return

    model = get_ner_model()
    model.process(filtered_docs)

    for doc in filtered_docs:
        language = get_language(doc.language)
        covered_entity_tokens = {idx for ent in doc.text.entities for idx in range(ent.start, ent.end)}
        added_pronoun_entity = False
        for token in doc.text.tokens:
            if language.is_person_pronoun(token) and token.start not in covered_entity_tokens:
                doc.text.add_annotation(
                    content=token.content,
                    type_="entity",
                    value="Person",
                    start=token.start,
                    end=token.end,
                    source="ner@heuristic",
                    sentence_index=token.sentence_index,
                    embedding=token.embedding,
                )
                covered_entity_tokens.add(token.start)
                added_pronoun_entity = True
        if added_pronoun_entity:
            doc.text.clear_cache()


def warmup_ner() -> None:
    """Preload the NER model and ontology labels into memory."""
    get_ner_model()


ner_pipeline_step.warmup = warmup_ner  # type: ignore
