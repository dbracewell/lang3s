from __future__ import annotations

from typing import Any, Optional

from sqlalchemy import ForeignKey, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.mutable import MutableDict
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy_utils import Ltree, LtreeType

from .base import Base


class AnnotationOntologyMappingModel(Base):
    __tablename__ = "annotation_ontology_mappings"

    id: Mapped[int] = mapped_column(
        "id",
        Integer,
        primary_key=True,
        autoincrement=True,
        index=True,
    )
    mapping: Mapped[str] = mapped_column(
        "mapping",
        String,
        nullable=False,
        index=True,
    )
    ontology_id: Mapped[int] = mapped_column(
        "ontology_id",
        ForeignKey("ontology.id", ondelete="CASCADE"),
        index=True,
    )

    ontology_item: Mapped[OntologyModel] = relationship(
        "OntologyModel",
        back_populates="mappings",
    )

    __table_args__ = (
        UniqueConstraint(
            "mapping",
            "ontology_id",
            name="uniq_annotation_ontology_mapping_ontology_id",
        ),
    )

    def __repr__(self) -> str:
        return f"<%s id={self.id}>" % self.__class__.__name__


class OntologyModel(Base):
    __tablename__ = "ontology"

    id: Mapped[int] = mapped_column(
        "id",
        Integer,
        primary_key=True,
        autoincrement=True,
        index=True,
    )
    name: Mapped[str] = mapped_column(
        "name",
        String,
        nullable=False,
        unique=True,
    )
    parent_id: Mapped[Optional[int]] = mapped_column(
        "parent_id",
        ForeignKey("ontology.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
    )
    description: Mapped[Optional[str]] = mapped_column(
        "description",
        Text,
        nullable=True,
    )
    color: Mapped[str] = mapped_column(
        "color",
        String,
        nullable=False,
    )
    path: Mapped[Ltree] = mapped_column(
        "path",
        LtreeType,
        nullable=False,
    )
    properties: Mapped[dict[str, Any]] = mapped_column(
        "properties",
        MutableDict.as_mutable(JSONB),
        nullable=False,
        server_default="{}",
    )

    mappings: Mapped[list[AnnotationOntologyMappingModel]] = relationship(
        "AnnotationOntologyMappingModel",
        back_populates="ontology_item",
        lazy="selectin",
        cascade="all, delete-orphan",
    )

    parent: Mapped[Optional[OntologyModel]] = relationship(
        "OntologyModel",
        remote_side="OntologyModel.id",
        back_populates="children",
    )

    children: Mapped[list[OntologyModel]] = relationship(
        "OntologyModel",
        back_populates="parent",
        cascade="all, delete-orphan",
        lazy="selectin",
    )

    __table_args__ = (
        Index(
            "idx_ontology_properties",
            "properties",
            postgresql_using="GIN",
            postgresql_ops={"metadata": "jsonb_path_ops"},
        ),
        Index(
            "idx_ontology_path",
            "path",
            postgresql_using="GIST",
            postgresql_ops={"metadata": "jsonb_path_ops"},
        ),
    )

    def __repr__(self) -> str:
        return f"<%s id={self.id}>" % self.__class__.__name__
