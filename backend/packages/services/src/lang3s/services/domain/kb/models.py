from __future__ import annotations

import datetime
from typing import Any

from pgvector import HalfVector
from pgvector.sqlalchemy import HALFVEC
from sqlalchemy import DateTime, Float, ForeignKey, Index, Integer, String, Text, UniqueConstraint, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.mutable import MutableDict
from sqlalchemy.orm import Mapped, mapped_column

from lang3s.core import config
from lang3s.core.schema import MAX_DOC_ID_LENGTH
from lang3s.services.common.base_model import Base


class KBEntityModel(Base):
    """Canonical cross-document Knowledge Base entity."""

    __tablename__ = "kb_entities"

    id: Mapped[int] = mapped_column(
        "id",
        Integer,
        primary_key=True,
        autoincrement=True,
    )
    canonical_name: Mapped[str] = mapped_column(
        "canonical_name",
        Text,
        nullable=False,
    )
    normalized_name: Mapped[str] = mapped_column(
        "normalized_name",
        Text,
        nullable=False,
        index=True,
    )
    ontology_id: Mapped[int | None] = mapped_column(
        "ontology_id",
        Integer,
        ForeignKey("ontology.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    ontology_path: Mapped[str] = mapped_column(
        "ontology_path",
        String,
        nullable=False,
        index=True,
    )
    type_counts: Mapped[dict[str, int]] = mapped_column(
        "type_counts",
        MutableDict.as_mutable(JSONB),
        nullable=False,
        server_default="{}",
    )
    aliases: Mapped[list[Any]] = mapped_column(
        "aliases",
        JSONB,
        nullable=False,
        server_default="[]",
    )
    alias_counts: Mapped[dict[str, int]] = mapped_column(
        "alias_counts",
        MutableDict.as_mutable(JSONB),
        nullable=False,
        server_default="{}",
    )
    genders: Mapped[list[str]] = mapped_column(
        "genders",
        JSONB,
        nullable=False,
        server_default="[]",
    )
    embedding: Mapped[HalfVector] = mapped_column(
        "embedding",
        HALFVEC(config.semantic_embedding_dimension),
        nullable=False,
    )
    cluster_count: Mapped[int] = mapped_column(
        "cluster_count",
        Integer,
        nullable=False,
        server_default="0",
    )
    mention_count: Mapped[int] = mapped_column(
        "mention_count",
        Integer,
        nullable=False,
        server_default="0",
    )
    document_count: Mapped[int] = mapped_column(
        "document_count",
        Integer,
        nullable=False,
        server_default="0",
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
            "idx_kb_entities_canonical_name_fts",
            "canonical_name",
            postgresql_using="pgroonga",
            postgresql_with={"tokenizer": "'TokenBigramSplitSymbolAlphaDigit'"},
        ),
        Index(
            "idx_kb_entities_embedding_hnsw",
            "embedding",
            postgresql_using="hnsw",
            postgresql_ops={"embedding": "halfvec_cosine_ops"},
        ),
    )

    def __repr__(self) -> str:
        return f"<{self.__class__.__name__} id={self.id}>"


class KBEntityAliasModel(Base):
    """Normalized alias and blocking key indexed for fast candidate lookup."""

    __tablename__ = "kb_entity_aliases"

    id: Mapped[int] = mapped_column(
        "id",
        Integer,
        primary_key=True,
        autoincrement=True,
    )
    kb_entity_id: Mapped[int] = mapped_column(
        "kb_entity_id",
        Integer,
        ForeignKey("kb_entities.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    normalized_alias: Mapped[str] = mapped_column(
        "normalized_alias",
        Text,
        nullable=False,
    )
    blocking_key: Mapped[str] = mapped_column(
        "blocking_key",
        Text,
        nullable=False,
        index=True,
    )

    __table_args__ = (
        UniqueConstraint(
            "kb_entity_id",
            "blocking_key",
            name="uq_kb_entity_aliases_entity_blocking_key",
        ),
    )

    def __repr__(self) -> str:
        return f"<{self.__class__.__name__} id={self.id} kb_entity_id={self.kb_entity_id}>"


class KBEntityMentionModel(Base):
    """Link from an individual document annotation to its resolved KB entity."""

    __tablename__ = "kb_entity_mentions"

    annotation_id: Mapped[str] = mapped_column(
        "annotation_id",
        String(22),
        ForeignKey("text_annotations.id", ondelete="CASCADE"),
        primary_key=True,
        nullable=False,
    )
    document_id: Mapped[str] = mapped_column(
        "document_id",
        String(MAX_DOC_ID_LENGTH),
        ForeignKey("documents.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    kb_entity_id: Mapped[int] = mapped_column(
        "kb_entity_id",
        Integer,
        ForeignKey("kb_entities.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    confidence: Mapped[float] = mapped_column(
        "confidence",
        Float,
        nullable=False,
    )

    def __repr__(self) -> str:
        return f"<{self.__class__.__name__} annotation_id={self.annotation_id} kb_entity_id={self.kb_entity_id}>"
