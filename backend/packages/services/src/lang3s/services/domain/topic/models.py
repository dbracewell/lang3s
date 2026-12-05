import datetime

from pgvector import HalfVector
from pgvector.sqlalchemy import HALFVEC
from sqlalchemy import Boolean, DateTime, Index, Integer, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from lang3s.core import config
from lang3s.services.common.base_model import Base


class TopicModel(Base):
    __tablename__ = "topics"
    id: Mapped[int] = mapped_column(
        Integer,
        autoincrement=True,
        primary_key=True,
    )
    name: Mapped[str] = mapped_column(
        "name",
        Text,
        nullable=False,
    )
    is_fixed: Mapped[bool] = mapped_column(
        "is_fixed",
        Boolean,
        nullable=False,
    )
    embedding: Mapped[HalfVector] = mapped_column(
        "embedding",
        HALFVEC(config.semantic_embedding_dimension),
        nullable=False,
    )
    sentence_count: Mapped[int] = mapped_column(
        "sentence_count",
        Integer,
        nullable=False,
    )
    document_count: Mapped[int] = mapped_column(
        "document_count",
        Integer,
        nullable=False,
    )
    created_at: Mapped[datetime.datetime] = mapped_column(
        "created_at",
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )
    updated_at: Mapped[datetime.datetime] = mapped_column(
        "updated_at",
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )

    __table_args__ = (
        Index(
            "idx_topics_embedding_hnsw",
            "embedding",
            postgresql_using="hnsw",
            postgresql_ops={"embedding": "halfvec_cosine_ops"},
        ),
    )

    def __repr__(self) -> str:
        return f"<{self.__class__.__name__} id={self.id}>"
