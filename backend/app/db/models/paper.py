"""SQLAlchemy models for Paper Studio (Phase 12).

Models for academic manuscript generation, job tracking, versioning,
artifact storage, and citation management.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    ForeignKey,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.sql import func

from app.db.models.base import Base

if TYPE_CHECKING:
    from app.db.models.document import Document
    from app.db.models.project import Project
    from app.db.models.user import User


class Paper(Base):
    """Academic manuscript metadata and state."""

    __tablename__ = "papers"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    project_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("projects.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    creator_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )

    title: Mapped[str] = mapped_column(String(500), nullable=False)
    abstract: Mapped[str | None] = mapped_column(Text, nullable=True)
    manuscript_type: Mapped[str] = mapped_column(
        String(50),
        nullable=False,
        comment="conference_paper, journal_article, technical_report, workshop_paper",
    )
    template_id: Mapped[str] = mapped_column(
        String(100),
        nullable=False,
        comment="Template identifier (cvpr2025, iclr2025, etc.)",
    )
    status: Mapped[str] = mapped_column(
        String(50),
        nullable=False,
        default="draft",
        comment="draft, queued, generating, completed, failed, approved",
    )
    current_version: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=1,
        comment="Latest version number",
    )

    research_objective: Mapped[str | None] = mapped_column(Text, nullable=True)
    methodology_summary: Mapped[str | None] = mapped_column(Text, nullable=True)

    validation_status: Mapped[str | None] = mapped_column(
        String(50),
        nullable=True,
        comment="unvalidated, validated, partially_validated, failed",
    )
    validation_report: Mapped[dict[str, Any] | None] = mapped_column(
        JSONB,
        nullable=True,
        comment="Structured validation results",
    )

    is_approved: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        comment="Human approval before submission",
    )
    approved_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    approved_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    # ``metadata`` is reserved by SQLAlchemy's declarative base; the column name
    # stays ``metadata`` (same convention as ``Document.metadata_``).
    metadata_: Mapped[dict[str, Any] | None] = mapped_column(
        "metadata",
        JSONB,
        nullable=True,
        comment="Additional metadata (keywords, target venue, etc.)",
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )
    completed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    # Relationships
    project: Mapped[Project] = relationship("Project", back_populates="papers")
    creator: Mapped[User | None] = relationship("User", foreign_keys=[creator_id])
    approver: Mapped[User | None] = relationship("User", foreign_keys=[approved_by])

    jobs: Mapped[list[PaperJob]] = relationship(
        "PaperJob",
        back_populates="paper",
        cascade="all, delete-orphan",
        order_by="PaperJob.created_at.desc()",
    )
    versions: Mapped[list[PaperVersion]] = relationship(
        "PaperVersion",
        back_populates="paper",
        cascade="all, delete-orphan",
        order_by="PaperVersion.version_number",
    )
    artifacts: Mapped[list[PaperArtifact]] = relationship(
        "PaperArtifact",
        back_populates="paper",
        cascade="all, delete-orphan",
    )
    references: Mapped[list[PaperReference]] = relationship(
        "PaperReference",
        back_populates="paper",
        cascade="all, delete-orphan",
    )
    input_sources: Mapped[list[PaperInputSource]] = relationship(
        "PaperInputSource",
        back_populates="paper",
        cascade="all, delete-orphan",
    )

    def __repr__(self) -> str:
        return f"<Paper(id={self.id}, title={self.title!r}, status={self.status})>"


class PaperJob(Base):
    """Generation job state and execution tracking."""

    __tablename__ = "paper_jobs"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    paper_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("papers.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )

    status: Mapped[str] = mapped_column(
        String(50),
        nullable=False,
        comment=(
            "queued, preparing, generating, validating, compiling, "
            "completed, failed, cancelling, cancelled"
        ),
    )
    current_stage: Mapped[str | None] = mapped_column(
        String(100),
        nullable=True,
        comment="Observable execution stage",
    )
    attempt_count: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
    )

    # Worker management
    worker_id: Mapped[str | None] = mapped_column(
        String(255),
        nullable=True,
        index=True,
    )
    worker_lease_expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
        index=True,
    )
    last_heartbeat_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    # Cancellation
    cancellation_requested: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
    )
    cancellation_requested_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    cancellation_requested_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )

    # Error tracking
    error_type: Mapped[str | None] = mapped_column(
        String(100),
        nullable=True,
        comment="timeout, validation_failed, upstream_error, etc.",
    )
    error_message: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
        comment="Sanitized error for user display",
    )
    error_details: Mapped[dict[str, Any] | None] = mapped_column(
        JSONB,
        nullable=True,
        comment="Structured error context",
    )

    # Timing
    started_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    completed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    execution_time_seconds: Mapped[int | None] = mapped_column(
        Integer,
        nullable=True,
    )

    # Model configuration and usage
    # Attribute renamed: ``model_config`` collides with Pydantic's reserved name
    # when this row is serialised. The DB column keeps its migrated name.
    generation_config: Mapped[dict[str, Any] | None] = mapped_column(
        "model_config",
        JSONB,
        nullable=True,
        comment="Model configuration (writer_model, reflection_model, etc.)",
    )
    token_usage: Mapped[dict[str, Any] | None] = mapped_column(
        JSONB,
        nullable=True,
        comment="Token usage if available",
    )
    estimated_cost_usd: Mapped[Decimal | None] = mapped_column(
        Numeric(10, 4),
        nullable=True,
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

    # Relationships
    paper: Mapped[Paper] = relationship("Paper", back_populates="jobs")
    canceller: Mapped[User | None] = relationship("User", foreign_keys=[cancellation_requested_by])

    def __repr__(self) -> str:
        return f"<PaperJob(id={self.id}, paper_id={self.paper_id}, status={self.status})>"


class PaperVersion(Base):
    """Version history for manuscript editing."""

    __tablename__ = "paper_versions"
    __table_args__ = (
        UniqueConstraint("paper_id", "version_number", name="uq_paper_versions_paper_version"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    paper_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("papers.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    version_number: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        index=True,
    )
    parent_version_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("paper_versions.id", ondelete="SET NULL"),
        nullable=True,
    )

    manuscript_content: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
        comment="Full LaTeX source",
    )
    manuscript_storage_key: Mapped[str | None] = mapped_column(
        String(500),
        nullable=True,
        comment="Storage reference if external",
    )

    revision_description: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
    )
    revision_author_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    is_ai_generated: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
    )

    validation_status: Mapped[str | None] = mapped_column(
        String(50),
        nullable=True,
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

    # Relationships
    paper: Mapped[Paper] = relationship("Paper", back_populates="versions")
    parent_version: Mapped[PaperVersion | None] = relationship(
        "PaperVersion",
        remote_side=[id],
        back_populates="child_versions",
    )
    child_versions: Mapped[list[PaperVersion]] = relationship(
        "PaperVersion",
        back_populates="parent_version",
        cascade="all, delete-orphan",
    )
    revision_author: Mapped[User | None] = relationship("User")
    artifacts: Mapped[list[PaperArtifact]] = relationship(
        "PaperArtifact",
        back_populates="version",
    )
    references: Mapped[list[PaperReference]] = relationship(
        "PaperReference",
        back_populates="version",
    )

    def __repr__(self) -> str:
        return f"<PaperVersion(id={self.id}, paper={self.paper_id}, v={self.version_number})>"


class PaperArtifact(Base):
    """File storage references for manuscripts and related files."""

    __tablename__ = "paper_artifacts"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    paper_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("papers.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    version_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("paper_versions.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
    )

    artifact_type: Mapped[str] = mapped_column(
        String(50),
        nullable=False,
        index=True,
        comment=(
            "compiled_pdf, latex_source, latex_project_zip, bibtex, figure, "
            "validation_report, provenance_manifest"
        ),
    )
    storage_key: Mapped[str] = mapped_column(
        String(500),
        nullable=False,
        unique=True,
        index=True,
    )
    filename: Mapped[str] = mapped_column(
        String(255),
        nullable=False,
    )
    mime_type: Mapped[str] = mapped_column(
        String(100),
        nullable=False,
    )
    file_size_bytes: Mapped[int] = mapped_column(
        BigInteger,
        nullable=False,
    )
    sha256_checksum: Mapped[str | None] = mapped_column(
        String(64),
        nullable=True,
    )

    metadata_: Mapped[dict[str, Any] | None] = mapped_column(
        "metadata",
        JSONB,
        nullable=True,
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

    # Relationships
    paper: Mapped[Paper] = relationship("Paper", back_populates="artifacts")
    version: Mapped[PaperVersion | None] = relationship("PaperVersion", back_populates="artifacts")

    def __repr__(self) -> str:
        return f"<PaperArtifact(id={self.id}, type={self.artifact_type}, file={self.filename!r})>"


class PaperReference(Base):
    """Citation tracking and verification."""

    __tablename__ = "paper_references"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    paper_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("papers.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    version_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("paper_versions.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
    )

    citation_key: Mapped[str] = mapped_column(
        String(255),
        nullable=False,
        index=True,
    )
    title: Mapped[str | None] = mapped_column(
        String(1000),
        nullable=True,
    )
    authors: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
    )
    publication_year: Mapped[int | None] = mapped_column(
        Integer,
        nullable=True,
    )
    venue: Mapped[str | None] = mapped_column(
        String(500),
        nullable=True,
    )
    doi: Mapped[str | None] = mapped_column(
        String(255),
        nullable=True,
        index=True,
    )
    url: Mapped[str | None] = mapped_column(
        String(1000),
        nullable=True,
    )
    bibtex_entry: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
    )

    verification_status: Mapped[str] = mapped_column(
        String(50),
        nullable=False,
        default="unverified",
        index=True,
        comment="verified, partially_verified, unverified, invalid",
    )
    verification_details: Mapped[dict[str, Any] | None] = mapped_column(
        JSONB,
        nullable=True,
    )

    source_provenance: Mapped[str | None] = mapped_column(
        String(100),
        nullable=True,
        comment="project_document, semantic_scholar, arxiv, user_provided",
    )
    source_document_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("documents.id", ondelete="SET NULL"),
        nullable=True,
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
    verified_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    # Relationships
    paper: Mapped[Paper] = relationship("Paper", back_populates="references")
    version: Mapped[PaperVersion | None] = relationship("PaperVersion", back_populates="references")
    source_document: Mapped[Document | None] = relationship("Document")

    def __repr__(self) -> str:
        return f"<PaperReference(id={self.id}, key={self.citation_key!r})>"


class PaperInputSource(Base):
    """Track which research materials were used for manuscript generation."""

    __tablename__ = "paper_input_sources"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    paper_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("papers.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )

    source_type: Mapped[str] = mapped_column(
        String(50),
        nullable=False,
        index=True,
        comment="document, dataset, figure, knowledge_graph_node, external_literature, user_input",
    )
    source_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        nullable=True,
        comment="ID of source entity",
    )
    source_name: Mapped[str] = mapped_column(
        String(500),
        nullable=False,
    )
    source_metadata: Mapped[dict[str, Any] | None] = mapped_column(
        JSONB,
        nullable=True,
    )

    included_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

    # Relationships
    paper: Mapped[Paper] = relationship("Paper", back_populates="input_sources")

    def __repr__(self) -> str:
        return f"<PaperInputSource(id={self.id}, type={self.source_type})>"
