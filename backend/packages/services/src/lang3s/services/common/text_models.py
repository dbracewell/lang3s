from __future__ import annotations

import datetime
from typing import Any, Optional

from pgvector import HalfVector
from pgvector.sqlalchemy import HALFVEC
from sqlalchemy import (
    Boolean,
    Computed,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    and_,
    func,
)
from sqlalchemy import (
    Text as SqlAlchemyText,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.mutable import MutableDict
from sqlalchemy.orm import Mapped, mapped_column, relationship

from lang3s.core import config
from lang3s.core.schema import MAX_DOC_ID_LENGTH

from .base_model import Base, LowerCaseString

ANNOTATION_HNSW_INDEXES: tuple[str, ...] = (
    "idx_text_annotations_embedding_hnsw",
    "ix_text_annotations_sentence_non_stopword_hnsw",
)


class TextAnnotationModel(Base):
    __tablename__ = "text_annotations"
    id: Mapped[str] = mapped_column(
        "id",
        String(22),
        primary_key=True,
        index=True,
    )
    content: Mapped[str] = mapped_column(
        "content",
        SqlAlchemyText,
        nullable=False,
    )
    cleaned: Mapped[str] = mapped_column(
        "cleaned",
        SqlAlchemyText,
        nullable=False,
    )
    normalized: Mapped[str] = mapped_column(
        "normalized",
        SqlAlchemyText,
        nullable=False,
        index=True,
    )
    start: Mapped[int] = mapped_column(
        "start",
        Integer,
        nullable=False,
    )
    end: Mapped[int] = mapped_column(
        "end",
        Integer,
        nullable=False,
    )
    type_: Mapped[str] = mapped_column(
        "type",
        String,
        nullable=False,
        index=True,
    )
    value: Mapped[str] = mapped_column(
        "value",
        String,
        nullable=False,
    )
    source: Mapped[str] = mapped_column(
        "source",
        String,
        nullable=False,
    )
    mapping: Mapped[str] = mapped_column(
        "mapping",
        LowerCaseString(),
        nullable=False,
        index=True,
    )
    sentence_index: Mapped[int] = mapped_column(
        "sentence_index",
        Integer,
        nullable=False,
    )
    sentence_id: Mapped[str] = mapped_column(
        "sentence_id",
        ForeignKey(
            "text_annotations.id",
            ondelete="CASCADE",
            name="fk_text_annotations_sentence_id",
        ),
        index=True,
    )
    is_stopword: Mapped[bool] = mapped_column(
        "is_stopword",
        Boolean,
        nullable=False,
        index=True,
    )
    embedding: Mapped[HalfVector] = mapped_column(
        "embedding",
        HALFVEC(config.semantic_embedding_dimension),
        nullable=False,
    )
    # This field allows arbitrary properties to be store on the annotation.
    # This could include things like confidence scores, links to other annotations, etc.
    metadata_json: Mapped[dict[str, Any]] = mapped_column(
        "metadata",
        MutableDict.as_mutable(JSONB),
        nullable=False,
        server_default="{}",
    )

    agent_text: Mapped[Optional[str]] = mapped_column(
        String,
        Computed(
            "metadata->>'agent_text'",
            persisted=True,
        ),
        nullable=True,
        index=True,
    )
    agent_coref_text: Mapped[Optional[str]] = mapped_column(
        String,
        Computed(
            "metadata->>'agent_coref_text'",
            persisted=True,
        ),
        nullable=True,
        index=True,
    )
    patient_text: Mapped[Optional[str]] = mapped_column(
        String,
        Computed(
            "metadata->>'patient_text'",
            persisted=True,
        ),
        nullable=True,
        index=True,
    )
    patient_coref_text: Mapped[Optional[str]] = mapped_column(
        String,
        Computed(
            "metadata->>'patient_coref_text'",
            persisted=True,
        ),
        nullable=True,
        index=True,
    )
    complement_text: Mapped[Optional[str]] = mapped_column(
        String,
        Computed(
            "metadata->>'complement_text'",
            persisted=True,
        ),
        nullable=True,
        index=True,
    )
    complement_coref_text: Mapped[Optional[str]] = mapped_column(
        String,
        Computed(
            "metadata->>'complement_coref_text'",
            persisted=True,
        ),
        nullable=True,
        index=True,
    )
    # This field is used to pull out the normalized textual representation of the time
    # role for events
    time_text: Mapped[Optional[str]] = mapped_column(
        String,
        Computed(
            "metadata->>'time_text'",
            persisted=True,
        ),
        nullable=True,
        index=True,
    )
    # This field is used to pull out the normalized textual representation of the
    # location role for events
    location_text: Mapped[Optional[str]] = mapped_column(
        String,
        Computed(
            "metadata->>'location_text'",
            persisted=True,
        ),
        nullable=True,
        index=True,
    )
    # This field is used to pull out the text_annotation id of the agent role for events
    agent_id: Mapped[Optional[str]] = mapped_column(
        String,
        Computed("(metadata->>'agent')", persisted=True),
        nullable=True,
    )
    # This field is used to pull out the text_annotation id of the patient role for events
    patient_id: Mapped[Optional[str]] = mapped_column(
        String,
        Computed("(metadata->>'patient')", persisted=True),
        nullable=True,
    )
    # This field is used to pull out the text_annotation id of the complement role for events
    complement_id: Mapped[Optional[str]] = mapped_column(
        String,
        Computed("(metadata->>'complement')", persisted=True),
        nullable=True,
    )
    # This field is used to pull out the text_annotation id of the time role for events
    time_id: Mapped[Optional[str]] = mapped_column(
        String,
        Computed("(metadata->>'time')", persisted=True),
        nullable=True,
    )
    # This field is used to pull out the text_annotation id of the location role for
    # events
    location_id: Mapped[Optional[str]] = mapped_column(
        String,
        Computed("(metadata->>'location')", persisted=True),
        nullable=True,
    )
    created_at: Mapped[datetime.datetime] = mapped_column(
        "created_at",
        DateTime(timezone=True),
        server_default=func.now(),
    )
    updated_at: Mapped[datetime.datetime] = mapped_column(
        "updated_at",
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
    )
    document_id: Mapped[str] = mapped_column(
        "document_id",
        ForeignKey(
            "documents.id",
            ondelete="CASCADE",
            name="fk_text_document_id",
        ),
        index=True,
    )
    owner_id: Mapped[str] = mapped_column(
        "owner_id",
        ForeignKey(
            "texts.id",
            ondelete="CASCADE",
            name="fk_text_annotations_owner_id",
        ),
        index=True,
    )
    owner: Mapped["TextModel"] = relationship(
        "TextModel",
        back_populates="annotations",
    )

    __table_args__ = (
        Index(
            "idx_text_annotations_content_fts",
            "content",
            postgresql_using="pgroonga",
            # Keeps runs of letters and of digits whole, so that "art" does not find "party".
            postgresql_with={"tokenizer": "'TokenBigram'"},
        ),
        Index(
            "idx_text_annotations_normalized_fts",
            "normalized",
            postgresql_using="pgroonga",
            postgresql_with={"tokenizer": "'TokenBigramSplitSymbolAlphaDigit'"},
        ),
        Index(
            "idx_text_annotations_embedding_hnsw",
            "embedding",
            postgresql_using="hnsw",
            postgresql_ops={"embedding": "halfvec_cosine_ops"},
        ),
        Index(
            "idx_text_annotations_metadata_gin_idx",
            "metadata",
            postgresql_using="GIN",
            postgresql_ops={"metadata": "jsonb_path_ops"},
        ),
        Index(
            "ix_text_annotations_sentence_non_stopword_hnsw",
            "embedding",
            postgresql_using="hnsw",
            postgresql_with={
                "m": 16,
                "ef_construction": 64,
            },
            postgresql_ops={"embedding": "halfvec_cosine_ops"},
            postgresql_where=and_(type_ == "sentence", is_stopword.is_(False)),
        ),
        {"postgresql_partition_by": "HASH (id)"},
    )

    def __repr__(self) -> str:
        return f"<%s id={self.id}>" % self.__class__.__name__


class DocumentModel(Base):
    __tablename__ = "documents"
    id: Mapped[str] = mapped_column(
        "id",
        String(MAX_DOC_ID_LENGTH),
        primary_key=True,
        index=True,
    )
    title: Mapped[str] = mapped_column(
        "title",
        String,
    )
    created_at: Mapped[datetime.datetime] = mapped_column(
        "created_at",
        DateTime(timezone=True),
        server_default=func.now(),
    )
    metadata_json: Mapped[dict[str, Any]] = mapped_column(
        "metadata",
        MutableDict.as_mutable(JSONB),
        nullable=False,
        server_default="{}",
    )
    updated_at: Mapped[datetime.datetime] = mapped_column(
        "updated_at",
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
    )

    text: Mapped[TextModel] = relationship(
        "TextModel",
        back_populates="document",
        lazy="selectin",
        cascade="all, delete-orphan",
    )

    __table_args__ = (
        Index(
            "idx_documents_metadata_gin_idx",
            "metadata",
            postgresql_using="GIN",
            postgresql_ops={"metadata": "jsonb_path_ops"},
        ),
    )

    def __repr__(self) -> str:
        return f"<%s id={self.id}>" % self.__class__.__name__


class TextModel(Base):
    __tablename__ = "texts"
    id: Mapped[str] = mapped_column(
        "id",
        String(22),
        primary_key=True,
        index=True,
    )
    content: Mapped[str] = mapped_column(
        "content",
        SqlAlchemyText,
        nullable=False,
    )
    embedding: Mapped[HalfVector] = mapped_column(
        "embedding",
        HALFVEC(config.semantic_embedding_dimension),
        nullable=False,
    )
    # This field allows arbitrary properties to be store on the text.
    metadata_json: Mapped[dict[str, Any]] = mapped_column(
        "metadata",
        MutableDict.as_mutable(JSONB),
        nullable=False,
        server_default="{}",
    )
    created_at: Mapped[datetime.datetime] = mapped_column(
        "created_at",
        DateTime(timezone=True),
        server_default=func.now(),
    )
    updated_at: Mapped[datetime.datetime] = mapped_column(
        "updated_at",
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
    )
    document_id: Mapped[str] = mapped_column(
        "document_id",
        ForeignKey(
            "documents.id",
            ondelete="CASCADE",
            name="fk_text_document_id",
        ),
        index=True,
    )

    document: Mapped[DocumentModel] = relationship(
        "DocumentModel",
        back_populates="text",
    )

    annotations: Mapped[list[TextAnnotationModel]] = relationship(
        "TextAnnotationModel",
        back_populates="owner",
        lazy="selectin",
        cascade="all, delete-orphan",
    )

    __table_args__ = (
        Index(
            "idx_texts_content_fts",
            "content",
            postgresql_using="pgroonga",
            postgresql_with={"tokenizer": "'TokenBigramSplitSymbolAlphaDigit'"},
        ),
        Index(
            "idx_texts_embedding_hnsw",
            "embedding",
            postgresql_using="hnsw",
            postgresql_ops={"embedding": "halfvec_cosine_ops"},
        ),
        Index(
            "idx_texts_metadata_gin_idx",
            "metadata",
            postgresql_using="GIN",
            postgresql_ops={"metadata": "jsonb_path_ops"},
        ),
    )

    def __repr__(self) -> str:
        return f"<%s id={self.id}>" % self.__class__.__name__
