import datetime
import uuid
from typing import Any

from sqlalchemy import UUID, DateTime, ForeignKey, Index, String, Text, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from lang3s.core.schema import MAX_DOC_ID_LENGTH
from lang3s.services.common.base_model import Base


class ProjectModel(Base):
    """A named list of search criteria that belongs to one user."""

    __tablename__ = "projects"
    id: Mapped[uuid.UUID] = mapped_column(
        "id",
        UUID,
        default=uuid.uuid4,
        server_default=func.gen_random_uuid(),
        primary_key=True,
    )
    user_id: Mapped[str] = mapped_column("user_id", String, nullable=False)
    name: Mapped[str] = mapped_column("name", String, nullable=False)
    description: Mapped[str] = mapped_column("description", Text, nullable=False)
    # A list of ``SavedCriterion``.
    criteria: Mapped[list[dict[str, Any]]] = mapped_column("criteria", JSONB, nullable=False)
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

    __table_args__ = (Index("ix_projects_user_id_updated_at_id", "user_id", updated_at.desc(), "id"),)
    # An update must return ``updated_at``, because an async session cannot load it later.
    __mapper_args__ = {"eager_defaults": True}

    def __repr__(self) -> str:
        return f"<{self.__class__.__name__} id={self.id}>"


class ProjectDocumentModel(Base):
    """A document that was selected or rejected for a project. Undecided documents have no row."""

    __tablename__ = "project_documents"
    project_id: Mapped[uuid.UUID] = mapped_column(
        "project_id",
        UUID,
        ForeignKey("projects.id", ondelete="CASCADE"),
        primary_key=True,
    )
    document_id: Mapped[str] = mapped_column(
        "document_id",
        String(MAX_DOC_ID_LENGTH),
        ForeignKey("documents.id", ondelete="CASCADE"),
        primary_key=True,
    )
    # A ``DecidedState``.
    state: Mapped[str] = mapped_column("state", String, nullable=False)
    decided_at: Mapped[datetime.datetime] = mapped_column("decided_at", DateTime(timezone=True), nullable=False)

    # For deleting documents. The primary key starts with the project.
    __table_args__ = (Index("ix_project_documents_document_id", "document_id"),)

    def __repr__(self) -> str:
        return f"<{self.__class__.__name__} project_id={self.project_id} document_id={self.document_id}>"
