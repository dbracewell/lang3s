from datetime import datetime
from unittest.mock import MagicMock

from lang3s.nlp.pipeline.topic.naming import generate_topic_keyphrase_names


def test_generate_topic_keyphrase_names():
    # Mock topics
    topic1 = MagicMock()
    topic1.is_fixed = False
    topic1.last_updated = datetime.now()
    topic1.keyword_counts = {"ai": 10, "deep learning": 8, "neural networks": 5}
    topic1.name = ""

    topic2 = MagicMock()
    topic2.is_fixed = False
    topic2.last_updated = datetime.now()
    topic2.keyword_counts = {"cooking": 12, "recipe": 7, "baking": 4}
    topic2.name = ""

    # Fixed topic should not be renamed
    topic_fixed = MagicMock()
    topic_fixed.is_fixed = True
    topic_fixed.last_updated = datetime.now()
    topic_fixed.keyword_counts = {"quantum": 20}
    topic_fixed.name = "Fixed Name"

    topics = [topic1, topic2, topic_fixed]
    generate_topic_keyphrase_names(topics)

    assert "ai" in topic1.name
    assert "cooking" in topic2.name
    assert topic_fixed.name == "Fixed Name"
