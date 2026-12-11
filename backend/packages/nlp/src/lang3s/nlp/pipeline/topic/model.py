import os
import tempfile
import time
from collections.abc import Iterable
from pathlib import Path

import numpy as np

from lang3s.core import config, get_logger
from lang3s.core.formatters import format_duration
from lang3s.ml.decomposition.online import OnlineReducer
from lang3s.ml.extra.math import cosine, normalize
from lang3s.nlp.schema import AnnotationTypes, Document, Metadata
from lang3s.nlp.schema.search import AnnotationSearch
from lang3s.nlp.schema.topic import Topic

from ._constants import REDUCER_FILE_NAME
from .naming import generate_topic_names
from .typedefs import TopicCollection, TopicInfo, TopicReader, TopicWriter

logger = get_logger("TOPIC_MODEL")


def _working_copy(topic: TopicInfo) -> TopicInfo:
    """Copy a topic so merging can mutate it freely; the shared reducer is not copied."""
    return topic.model_copy(
        update={
            "embedding": np.array(topic.embedding, copy=True),
            "reduced_centroid": np.array(topic.reduced_centroid, copy=True),
            "doc_ids": set(topic.doc_ids),
            "keyword_counts": dict(topic.keyword_counts),
        }
    )


class Lang3sTopicModel:
    def __init__(self) -> None:
        self._clear_state()

        reducer_path = config.models_dir / REDUCER_FILE_NAME
        legacy_path = config.models_dir / "topic_reducer.pkl"
        if reducer_path.exists():
            self._reducer = OnlineReducer.load(reducer_path)
        else:
            if legacy_path.exists():
                logger.warning(
                    f"Ignoring old pickled topic reducer {legacy_path}: it is no longer loaded for safety, "
                    "so the topic reducer starts unfitted."
                )
            self._reducer = OnlineReducer(config.topic_model_reduced_dimension)

    def _clear_state(self) -> None:
        """Set the topics, pending removals and batch state to empty."""
        self._batch: list[np.ndarray] = []
        self._merge_docs: int = 0
        self._batch_docs: int = 0
        self._next_doc_id: int = 0
        self._batch_ids: list[int] = []
        self._batch_keyphrases: dict[int, list[str] | None] = {}
        self._topics: TopicCollection = TopicCollection()
        self._to_remove: list[TopicInfo] = []

    def reset(self) -> None:
        """Drop every topic, pending removal and batched document, and start over with a fresh, unfitted reducer.

        The saved reducer file is not read.
        """
        self._clear_state()
        self._reducer = OnlineReducer(config.topic_model_reduced_dimension)

    def save_reducer(self) -> None:
        """Save the fitted reducer under ``config.models_dir`` so a restart can transform stored topics.

        An unfitted reducer is not saved, so an earlier saved reducer is kept.
        """
        if not self._reducer.fitted:
            return
        config.models_dir.mkdir(parents=True, exist_ok=True)
        # Save to a temporary file first so a failed save never damages the previous reducer.
        fd, tmp_name = tempfile.mkstemp(dir=config.models_dir, prefix=".topic_reducer.", suffix=".npz.tmp")
        os.close(fd)
        try:
            self._reducer.save(tmp_name)
            os.replace(tmp_name, config.models_dir / REDUCER_FILE_NAME)
        except BaseException:
            Path(tmp_name).unlink(missing_ok=True)
            raise

    async def read_topics(self, reader: TopicReader) -> None:
        self._topics.clear()
        for stored in await reader():
            self._topics.add_topic(self._loaded_topic(stored))

    def _loaded_topic(self, stored: Topic) -> TopicInfo:
        """Build a TopicInfo from a stored topic, filling in the fields the database does not keep."""
        embedding = np.asarray(stored.embedding, dtype=np.float32)
        return TopicInfo(
            id=stored.id,
            name=stored.name,
            is_fixed=stored.is_fixed,
            embedding=embedding,
            sentence_count=stored.sentence_count,
            document_count=stored.document_count,
            reduced_centroid=normalize(self._reducer.transform(embedding.reshape(1, -1))[0]),
            reducer=self._reducer,
            min_sim_threshold=config.topic_model_similarity_threshold,
            is_existing=True,
        )

    def _update_next_doc_id(self, topic: TopicInfo) -> None:
        if topic.doc_ids:
            self._next_doc_id = max(self._next_doc_id, max(topic.doc_ids) + 1)

    async def write_topics(self, writer: TopicWriter, search: AnnotationSearch) -> None:
        """Recount, prune, name, and write the topics. Works on copies so a failure leaves the model unchanged."""
        working = TopicCollection()
        pruned: list[TopicInfo] = []
        for topic in [_working_copy(topic) for topic in self._topics]:
            topic.doc_ids.clear()
            total_sentences = await search.embedding_search(
                embedding=topic.embedding,
                limit=1000,
                min_similarity=topic.min_sim_threshold,
                annotation_type=AnnotationTypes.SENTENCE.value,
            )
            total_documents = await search.embedding_document_search(
                embedding=topic.embedding,
                limit=1000,
                min_similarity=topic.min_sim_threshold,
                annotation_type=AnnotationTypes.SENTENCE.value,
            )
            topic.sentence_count = len(total_sentences)
            topic.document_count = len(total_documents)
            if not topic.is_fixed and not self._has_enough_support(topic):
                pruned.append(topic)
            else:
                working.add_topic(topic)

        await generate_topic_names(working, search=search)

        updated_topics = await writer(working, [*self._to_remove, *pruned])

        self._topics.clear()
        self._topics.rebuild(updated_topics)
        for topic in self._topics:
            self._update_next_doc_id(topic)
        self._to_remove = []

    def partial_fit(self, docs: Iterable[Document]) -> None:
        for doc in docs:
            if not doc.text.sentences:
                continue
            embeddings = [s.embedding for s in doc.text.sentences if s.embedding is not None and s.embedding.any()]
            if embeddings:
                self.partial_fit_document_sentences(embeddings, doc[Metadata.KEYWORDS])

    def partial_fit_document_sentences(
        self,
        embeddings: list[list[float]] | list[np.ndarray] | np.ndarray,
        document_keyphrases: list[str] | None = None,
    ):
        if len(embeddings) == 0:
            return
        if isinstance(embeddings, list):
            if isinstance(embeddings[0], list):
                self._batch.extend([normalize(np.array(e)) for e in embeddings])
            else:
                self._batch.extend([normalize(e) for e in embeddings])  # type: ignore
        else:
            self._batch.extend([normalize(e) for e in embeddings])

        doc_id = self._next_doc_id
        self._batch_ids.extend([doc_id for _ in embeddings])
        self._batch_keyphrases[doc_id] = document_keyphrases
        self._next_doc_id += 1
        self._merge_docs += 1
        self._batch_docs += 1

        if self._batch_docs >= config.topic_model_batch_size:
            self._partial_fit_batch()

    def _partial_fit_batch(self) -> None:
        """Perform a partial fit on the topic model using the accumulated batch of sentence embeddings."""
        if not self._batch:
            return

        start = time.perf_counter()

        embeddings = np.array(self._batch)
        if len(embeddings) == 0:
            return

        if len(embeddings) > config.topic_model_reduced_dimension:
            self._reducer.fit_batch(embeddings)
            self._topics.renormalize_topic_embeddings(reducer=self._reducer)

        reduced = normalize(self._reducer.transform(embeddings))

        for remb, emb, doc_id in zip(reduced, embeddings, self._batch_ids):
            doc_keyphrases = self._batch_keyphrases.get(doc_id)
            neighbor = self._topics.find_best(remb)

            if neighbor:
                current_threshold = (
                    config.topic_model_similarity_threshold
                    if not neighbor.topic.is_fixed
                    else config.topic_model_fixed_similarity_threshold
                )
                if neighbor.score > current_threshold:
                    neighbor.topic.add_sentence(
                        doc_id=doc_id,
                        embedding=emb,
                        reduced_embedding=remb,
                        keyphrases=doc_keyphrases,
                    )
                    self._topics.update_topic(neighbor.topic)
                    continue

            self._topics.create_topic(
                embedding=emb,
                pca_centroid=remb,
                reducer=self._reducer,
                min_sim_threshold=config.topic_model_similarity_threshold,
                document_id=doc_id,
                keyphrases=doc_keyphrases,
            )

        self._batch = []
        self._batch_ids = []
        self._batch_keyphrases = {}

        logger.info(
            f"Processed a batch of {self._batch_docs} documents, "
            f"Total Topics: {len(self._topics)}, "
            f"Time: {format_duration(start, time.perf_counter())}",
        )
        self._batch_docs = 0

        if self._merge_docs >= config.topic_model_merge_frequency:
            self._merge_topics()

    def _merge_topics(self):
        """Merge near-duplicate topics. Works on copies so a failure leaves the model unchanged and propagates."""
        start = time.perf_counter()
        old_topic_count = len(self._topics)
        topics: list[TopicInfo] = [_working_copy(topic) for topic in self._topics]
        updated_topics: list[TopicInfo] = []
        to_remove: list[TopicInfo] = []
        merged = set()

        for i in range(len(topics)):
            if i in merged:
                continue

            topic_i = topics[i]

            for j in range(i + 1, len(topics)):
                topic_j = topics[j]

                if j in merged or topic_j.is_fixed:
                    continue

                sim = cosine(topic_i.reduced_centroid, topic_j.reduced_centroid)

                can_merge = sim > config.topic_model_merge_similarity_threshold
                if topic_i.is_fixed:
                    can_merge = sim > config.topic_model_merge_fixed_similarity_threshold

                if can_merge:
                    topic_i.merge(topic_j)
                    if topic_j.is_existing:
                        to_remove.append(topic_j)
                    merged.add(j)

            if topic_i.is_fixed or self._has_enough_support(topic_i):
                updated_topics.append(topic_i)
            elif topic_i.is_existing:
                to_remove.append(topic_i)

        working = TopicCollection()
        working.rebuild(updated_topics)
        self._topics = working
        self._to_remove.extend(to_remove)
        self._merge_docs = 0
        end = time.perf_counter()
        logger.info(f"Merged {old_topic_count} topics down to {len(self._topics)} topics in {end - start:.2f} seconds")

    def _has_enough_support(self, topic: TopicInfo) -> bool:
        return (
            topic.sentence_count >= config.topic_model_min_support
            and topic.updated_document_count() >= config.topic_model_min_document_count
        )

    def flush(self) -> None:
        """Flush any remaining accumulated sentence embeddings to the topic model."""
        if self._batch:
            self._partial_fit_batch()
        self._merge_topics()
        for topic in self._topics:
            topic.document_count += len(topic.doc_ids)
            topic.doc_ids.clear()

    def transform(
        self,
        docs: Iterable[Document],
        similarity_threshold: float = config.topic_model_similarity_threshold,
    ) -> list[list[Topic]]:
        return [
            self.transform_one(
                doc,
                similarity_threshold,
            )
            for doc in docs
        ]

    def transform_one(
        self,
        doc: Document,
        similarity_threshold: float,
    ) -> list[Topic]:
        # Topics are unhashable pydantic models, so de-duplicate them by object identity.
        matched: dict[int, Topic] = {}
        for sentence in doc.text.sentences:
            if sentence.embedding is None or not sentence.embedding.any():
                continue
            reduced = normalize(self._reducer.transform(sentence.embedding.reshape(1, -1)))
            neighbors = self._topics.find_n_best(
                reduced,
                similarity_threshold=similarity_threshold,
                k=20,
            )
            for neighbor in neighbors:
                matched.setdefault(id(neighbor.topic), neighbor.topic)
        return list(matched.values())

    @property
    def topics(self) -> list[Topic]:
        return list(self._topics)

    def __len__(self) -> int:
        return len(self.topics)
