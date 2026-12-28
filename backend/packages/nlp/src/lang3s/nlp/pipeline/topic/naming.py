import math
import textwrap
from collections import Counter, defaultdict

import numpy as np
from more_itertools import flatten
from sklearn.feature_extraction.text import TfidfVectorizer

from lang3s.core import config, get_logger
from lang3s.core.parallel import async_task_runner
from lang3s.ml.agent import get_agent
from lang3s.nlp.schema import AnnotationTypes
from lang3s.nlp.schema.search import AnnotationSearch

from .typedefs import Topic, TopicCollection

logger = get_logger("TOPIC_MODEL")


def generate_topic_keyphrase_names(
    topics: TopicCollection,
) -> None:
    """Generate names for the given topics using the provided sentence retriever.

    Args:
        topics: Collection of topics to name.
        sentence_retriever: Callable that retrieves sentences for a given topic.
    """
    logger.info(f"Generating keyword names for {len(topics)} topics...")
    class_counts = defaultdict(int)
    for topic in topics:
        for k in topic.keyword_counts:
            class_counts[k] += 1
    for topic in topics:
        if topic.is_fixed or not topic.last_updated:
            continue

        total_count = sum(topic.keyword_counts.values())
        log_probs = {}
        cntr = Counter(topic.keyword_counts)
        for k, count in cntr.items():
            if count > 0 and class_counts[k] > 0:
                log_probs[k] = math.log((count / total_count) / class_counts[k])
        cntr = Counter(log_probs)
        topic.name = ", ".join([k for k, _ in cntr.most_common(5)])


async def _generate_topic_keyword_names(
    topics: TopicCollection,
    search: AnnotationSearch,
) -> None:
    if len(topics) == 0:
        return
    vectorizer = TfidfVectorizer()
    text = [
        [
            sr.content
            for sr in await search.embedding_search(
                topic.embedding,
                limit=500,
                annotation_type=AnnotationTypes.SENTENCE.value,
                min_similarity=0.35,
            )
        ]
        for topic in topics
    ]
    all_sentences = list(flatten(text))
    if not all_sentences:
        return
    try:
        vectorizer.fit(all_sentences)
    except ValueError:
        return
    words = np.array(vectorizer.get_feature_names_out())
    for sentences, topic in zip(text, topics):
        if topic.is_fixed or not topic.last_updated or not sentences:
            continue

        X = vectorizer.transform(sentences)
        tfidf_scores = np.asarray(X.mean(axis=0)).flatten()  # type: ignore
        topic.name = ", ".join(words[np.argsort(tfidf_scores)[-5:]][::-1])


async def _generate_topic_name_from_agent(
    topic: Topic,
    search: AnnotationSearch,
) -> None:
    """Generate names for the given topics using the provided sentence retriever.

    Args:
        topics: Collection of topics to name.
        sentence_retriever: Callable that retrieves sentences for a given topic.
    """
    try:
        r = await search.embedding_search(
            topic.embedding,
            limit=500,
            annotation_type=AnnotationTypes.SENTENCE.value,
            min_similarity=0.35,
        )
        sentences = [t.content for t in r]
        prompt = textwrap.dedent(f"""
                        Given the following sentences and list of keywords generate a short phrase that defines the topic.
                        Make the phrase generic and not specific to ONE keyword or sentence it should be generic enough 
                        to cover the entire set of sentences and keywords.
                        Give no explanation or reasoning for your answer only the answer and in plain text NO MARKUP.

                        Keywords:
                        {topic.name}

                        Sentences:
                        {"\n".join(sentences)}
                    """).strip()  # noqa: E501
    except Exception:
        logger.exception("Failed to collect sentences for the topic name")
        return

    try:
        response = await get_agent().run(prompt)
    except Exception as exc:
        # Log neither the message nor the traceback: the endpoint's error message may echo the API key.
        status_code = getattr(exc, "status_code", None)
        status = f" (status {status_code})" if status_code is not None else ""
        logger.warning(f"LLM topic naming failed, keeping the keyword name: {type(exc).__name__}{status}")
        return

    name = response.output.strip().title()
    if name:
        topic.name = name
        logger.info("GENERATED TOPIC NAME: " + topic.name)


async def generate_topic_names(
    topics: TopicCollection,
    search: AnnotationSearch,
) -> None:
    """Generate names for the given topics using the provided sentence retriever.

    Args:
        topics: Collection of topics to name.
        sentence_retriever: Callable that retrieves sentences for a given topic.
    """
    logger.info(f"Generating keyword names for {len(topics)} topics...")
    await _generate_topic_keyword_names(topics, search)
    if not config.agent_base_url:
        logger.info("LLM naming is off because AGENT_BASE_URL is not set; topics keep their keyword names")
        return
    logger.info(f"Generating agent names for {len(topics)} topics...")

    try:
        jobs = []
        for topic in topics:
            if topic.is_fixed or not topic.last_updated:
                continue
            jobs.append((topic, search))
        async for r in async_task_runner(_generate_topic_name_from_agent, jobs, max_workers=10):
            pass
    except Exception:
        logger.exception("Failed to generate topic names from agent")
