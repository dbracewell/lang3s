"""Topic modeling data models and aggregated frontend response structures.

Defines schemas for discovered or user-defined topics, topic centroid embeddings,
associated similar sentences, salient entities, and serialization schemas for UI display.
"""

from typing import Optional

import numpy as np
from pydantic import BaseModel, ConfigDict, Field

from lang3s.core import config

from .validator import NumpyArray


class Topic(BaseModel):
    """Core domain model representing a semantic topic cluster.

    Attributes:
        id: Optional unique integer database identifier for the topic.
        name: Human-readable topic label or title.
        is_fixed: Flag indicating whether this topic is permanent / curated.
        embedding: Dense semantic centroid vector representing the topic in embedding space.
        sentence_count: Total number of sentences assigned or mapped to this topic.
        document_count: Number of distinct documents containing content related to this topic.
    """

    model_config = ConfigDict(from_attributes=True, arbitrary_types_allowed=True)
    id: Optional[int] = None
    name: str
    is_fixed: bool = False
    embedding: NumpyArray = Field(default_factory=lambda: np.zeros(config.semantic_embedding_dimension))
    sentence_count: int = 0
    document_count: int = 0

    def __repr__(self) -> str:
        return f"Topic(id={self.id}, name={self.name})"


class TopicSimilarSentence(BaseModel):
    """Sentence associated with a topic along with its cosine similarity score.

    Attributes:
        sentence_id: Unique identifier of the sentence.
        document_id: Identifier of the parent document.
        similarity: Cosine similarity score between the sentence embedding and topic centroid.
        content: Text content of the sentence.
    """

    sentence_id: str
    document_id: str
    similarity: float
    content: str


class TopicEntity(BaseModel):
    """Named entity occurrence associated with a topic.

    Attributes:
        entity: Surface form or canonical text of the entity.
        type: Entity type label (e.g. "PER", "ORG", "LOC").
        count: Weighted or absolute frequency of occurrence within the topic.
    """

    entity: str
    type: str
    count: float


class TopicFrontendResult(BaseModel):
    """Comprehensive topic summary payload serialized for UI rendering.

    Bundles topic statistics, representative sentences, key entities, and keywords.
    """

    model_config = ConfigDict(from_attributes=True)
    id: int
    name: str
    is_fixed: bool
    sentence_count: int
    document_count: int
    sentences: list[TopicSimilarSentence]
    entities: list[TopicEntity]
    keywords: list[str]
