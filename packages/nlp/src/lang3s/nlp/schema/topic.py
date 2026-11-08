from typing import Optional

import numpy as np
from pydantic import BaseModel, ConfigDict, Field

from lang3s.core import config

from .validator import NumpyArray


class Topic(BaseModel):
    """Topic metadata, embedding, and aggregate counts."""
    model_config = ConfigDict(from_attributes=True, arbitrary_types_allowed=True)
    id: Optional[int] = None
    name: str
    is_fixed: bool = False
    embedding: NumpyArray = Field(default_factory=lambda: np.zeros(config.semantic_embedding_dimension))
    sentence_count: int = 0
    document_count: int = 0

    def __repr__(self):
        return f"Topic(id={self.id}, name={self.name})"


class TopicSimilarSentence(BaseModel):
    """A sentence and its similarity to a topic."""
    sentence_id: str
    document_id: str
    similarity: float
    content: str


class TopicEntity(BaseModel):
    """An entity occurrence count associated with a topic."""
    entity: str
    type: str
    count: float


class TopicFrontendResult(BaseModel):
    """Topic details and related sentences, entities, and keywords."""
    model_config = ConfigDict(from_attributes=True)
    id: int
    name: str
    is_fixed: bool
    sentence_count: int
    document_count: int
    sentences: list[TopicSimilarSentence]
    entities: list[TopicEntity]
    keywords: list[str]
