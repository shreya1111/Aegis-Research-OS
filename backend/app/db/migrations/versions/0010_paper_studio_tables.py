"""paper studio tables

Revision ID: 0010
Revises: 0009
Create Date: 2024-11-30

Phase 12 — AI Paper Studio & PaperOrchestra Integration

This migration adds tables for manuscript generation, job tracking,
versioning, artifact storage, and citation management.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "0010"
down_revision: str | None = "0009"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # -------------------------------------------------------------------------
    # papers table - Main manuscript metadata
    # -------------------------------------------------------------------------
    op.create_table(
        "papers",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "project_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("projects.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "creator_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("title", sa.String(500), nullable=False),
        sa.Column("abstract", sa.Text, nullable=True),
        sa.Column(
            "manuscript_type",
            sa.String(50),
            nullable=False,
            comment="conference_paper, journal_article, technical_report, workshop_paper",
        ),
        sa.Column(
            "template_id",
            sa.String(100),
            nullable=False,
            comment="Template identifier (e.g., cvpr2025, iclr2025)",
        ),
        sa.Column(
            "status",
            sa.String(50),
            nullable=False,
            server_default="draft",
            comment="draft, queued, generating, completed, failed, approved",
        ),
        sa.Column(
            "current_version",
            sa.Integer,
            nullable=False,
            server_default="1",
            comment="Latest version number",
        ),
        sa.Column(
            "research_objective",
            sa.Text,
            nullable=True,
            comment="User-provided research objective/question",
        ),
        sa.Column(
            "methodology_summary",
            sa.Text,
            nullable=True,
            comment="Summary of methodology from research materials",
        ),
        sa.Column(
            "validation_status",
            sa.String(50),
            nullable=True,
            comment="unvalidated, validated, partially_validated, failed",
        ),
        sa.Column(
            "validation_report",
            postgresql.JSONB,
            nullable=True,
            comment="Structured validation results (citations, claims, etc.)",
        ),
        sa.Column(
            "is_approved",
            sa.Boolean,
            nullable=False,
            server_default=sa.text("FALSE"),
            comment="Human approval before marking as submission-ready",
        ),
        sa.Column(
            "approved_by",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "metadata",
            postgresql.JSONB,
            nullable=True,
            comment="Additional metadata (keywords, target venue, etc.)",
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("NOW()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("NOW()"),
            nullable=False,
        ),
        sa.Column(
            "completed_at",
            sa.DateTime(timezone=True),
            nullable=True,
            comment="Timestamp when generation completed successfully",
        ),
    )
    op.create_index("ix_papers_project_id", "papers", ["project_id"])
    op.create_index("ix_papers_creator_id", "papers", ["creator_id"])
    op.create_index("ix_papers_status", "papers", ["status"])
    op.create_index("ix_papers_created_at", "papers", ["created_at"])

    # -------------------------------------------------------------------------
    # paper_jobs table - Generation job state and execution tracking
    # -------------------------------------------------------------------------
    op.create_table(
        "paper_jobs",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "paper_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("papers.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "status",
            sa.String(50),
            nullable=False,
            comment="queued, preparing, generating, validating, compiling, completed, failed, cancelling, cancelled",
        ),
        sa.Column(
            "current_stage",
            sa.String(100),
            nullable=True,
            comment="Observable execution stage (outline, literature_review, sections, refinement, compilation)",
        ),
        sa.Column(
            "attempt_count",
            sa.Integer,
            nullable=False,
            server_default="0",
            comment="Number of execution attempts",
        ),
        sa.Column(
            "worker_id",
            sa.String(255),
            nullable=True,
            comment="Worker process identifier for job claiming",
        ),
        sa.Column(
            "worker_lease_expires_at",
            sa.DateTime(timezone=True),
            nullable=True,
            comment="Lease expiry for crash recovery",
        ),
        sa.Column(
            "last_heartbeat_at",
            sa.DateTime(timezone=True),
            nullable=True,
            comment="Last worker heartbeat for liveness detection",
        ),
        sa.Column(
            "cancellation_requested",
            sa.Boolean,
            nullable=False,
            server_default=sa.text("FALSE"),
        ),
        sa.Column(
            "cancellation_requested_at",
            sa.DateTime(timezone=True),
            nullable=True,
        ),
        sa.Column(
            "cancellation_requested_by",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "error_type",
            sa.String(100),
            nullable=True,
            comment="Classification of failure (timeout, validation_failed, upstream_error, etc.)",
        ),
        sa.Column(
            "error_message",
            sa.Text,
            nullable=True,
            comment="Sanitized error description for user display",
        ),
        sa.Column(
            "error_details",
            postgresql.JSONB,
            nullable=True,
            comment="Structured error context for debugging",
        ),
        sa.Column(
            "started_at",
            sa.DateTime(timezone=True),
            nullable=True,
            comment="Actual execution start time",
        ),
        sa.Column(
            "completed_at",
            sa.DateTime(timezone=True),
            nullable=True,
            comment="Actual execution completion time",
        ),
        sa.Column(
            "model_config",
            postgresql.JSONB,
            nullable=True,
            comment="Model configuration used (writer_model, reflection_model, etc.)",
        ),
        sa.Column(
            "token_usage",
            postgresql.JSONB,
            nullable=True,
            comment="Token usage if available from provider",
        ),
        sa.Column(
            "estimated_cost_usd",
            sa.Numeric(10, 4),
            nullable=True,
            comment="Estimated cost in USD",
        ),
        sa.Column(
            "execution_time_seconds",
            sa.Integer,
            nullable=True,
            comment="Total execution time in seconds",
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("NOW()"),
            nullable=False,
        ),
    )
    op.create_index("ix_paper_jobs_paper_id", "paper_jobs", ["paper_id"])
    op.create_index("ix_paper_jobs_status", "paper_jobs", ["status"])
    op.create_index("ix_paper_jobs_worker_id", "paper_jobs", ["worker_id"])
    op.create_index("ix_paper_jobs_lease_expires", "paper_jobs", ["worker_lease_expires_at"])

    # -------------------------------------------------------------------------
    # paper_versions table - Version history for manuscript editing
    # -------------------------------------------------------------------------
    op.create_table(
        "paper_versions",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "paper_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("papers.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "version_number",
            sa.Integer,
            nullable=False,
            comment="Sequential version number",
        ),
        sa.Column(
            "parent_version_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("paper_versions.id", ondelete="SET NULL"),
            nullable=True,
            comment="Parent version for branching support",
        ),
        sa.Column(
            "manuscript_content",
            sa.Text,
            nullable=True,
            comment="Full LaTeX source for this version",
        ),
        sa.Column(
            "manuscript_storage_key",
            sa.String(500),
            nullable=True,
            comment="Storage reference if manuscript is stored externally",
        ),
        sa.Column(
            "revision_description",
            sa.Text,
            nullable=True,
            comment="Human or AI description of changes",
        ),
        sa.Column(
            "revision_author_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
            comment="User who created this version (null for initial AI generation)",
        ),
        sa.Column(
            "is_ai_generated",
            sa.Boolean,
            nullable=False,
            server_default=sa.text("FALSE"),
            comment="True if this version was generated by AI, false if human edit",
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("NOW()"),
            nullable=False,
        ),
        sa.Column(
            "validation_status",
            sa.String(50),
            nullable=True,
            comment="Validation status at time of version creation",
        ),
    )
    op.create_index("ix_paper_versions_paper_id", "paper_versions", ["paper_id"])
    op.create_index("ix_paper_versions_version_number", "paper_versions", ["version_number"])
    op.create_unique_constraint(
        "uq_paper_versions_paper_version",
        "paper_versions",
        ["paper_id", "version_number"],
    )

    # -------------------------------------------------------------------------
    # paper_artifacts table - File storage references (PDF, LaTeX, figures)
    # -------------------------------------------------------------------------
    op.create_table(
        "paper_artifacts",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "paper_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("papers.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "version_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("paper_versions.id", ondelete="CASCADE"),
            nullable=True,
            comment="Version this artifact belongs to (null for version-independent artifacts)",
        ),
        sa.Column(
            "artifact_type",
            sa.String(50),
            nullable=False,
            comment="compiled_pdf, latex_source, latex_project_zip, bibtex, figure, validation_report, provenance_manifest",
        ),
        sa.Column(
            "storage_key",
            sa.String(500),
            nullable=False,
            comment="Controlled storage path or object key",
        ),
        sa.Column(
            "filename",
            sa.String(255),
            nullable=False,
            comment="Original or generated filename",
        ),
        sa.Column(
            "mime_type",
            sa.String(100),
            nullable=False,
            comment="MIME type for download headers",
        ),
        sa.Column(
            "file_size_bytes",
            sa.BigInteger,
            nullable=False,
            comment="File size for quota enforcement",
        ),
        sa.Column(
            "sha256_checksum",
            sa.String(64),
            nullable=True,
            comment="SHA-256 hash for integrity verification",
        ),
        sa.Column(
            "metadata",
            postgresql.JSONB,
            nullable=True,
            comment="Additional artifact metadata (figure caption, etc.)",
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("NOW()"),
            nullable=False,
        ),
    )
    op.create_index("ix_paper_artifacts_paper_id", "paper_artifacts", ["paper_id"])
    op.create_index("ix_paper_artifacts_version_id", "paper_artifacts", ["version_id"])
    op.create_index("ix_paper_artifacts_type", "paper_artifacts", ["artifact_type"])
    op.create_index(
        "ix_paper_artifacts_storage_key", "paper_artifacts", ["storage_key"], unique=True
    )

    # -------------------------------------------------------------------------
    # paper_references table - Citation tracking and verification
    # -------------------------------------------------------------------------
    op.create_table(
        "paper_references",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "paper_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("papers.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "version_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("paper_versions.id", ondelete="CASCADE"),
            nullable=True,
            comment="Version this reference appears in",
        ),
        sa.Column(
            "citation_key",
            sa.String(255),
            nullable=False,
            comment="BibTeX citation key",
        ),
        sa.Column(
            "title",
            sa.String(1000),
            nullable=True,
            comment="Reference title",
        ),
        sa.Column(
            "authors",
            sa.Text,
            nullable=True,
            comment="Comma-separated or JSON array of authors",
        ),
        sa.Column(
            "publication_year",
            sa.Integer,
            nullable=True,
            comment="Year of publication",
        ),
        sa.Column(
            "venue",
            sa.String(500),
            nullable=True,
            comment="Journal, conference, or publisher",
        ),
        sa.Column(
            "doi",
            sa.String(255),
            nullable=True,
            comment="Digital Object Identifier",
        ),
        sa.Column(
            "url",
            sa.String(1000),
            nullable=True,
            comment="Source URL (arXiv, Semantic Scholar, etc.)",
        ),
        sa.Column(
            "bibtex_entry",
            sa.Text,
            nullable=True,
            comment="Complete BibTeX entry",
        ),
        sa.Column(
            "verification_status",
            sa.String(50),
            nullable=False,
            server_default="unverified",
            comment="verified, partially_verified, unverified, invalid",
        ),
        sa.Column(
            "verification_details",
            postgresql.JSONB,
            nullable=True,
            comment="Structured verification results (DOI resolved, metadata matched, etc.)",
        ),
        sa.Column(
            "source_provenance",
            sa.String(100),
            nullable=True,
            comment="Where this reference came from (project_document, semantic_scholar, arxiv, user_provided)",
        ),
        sa.Column(
            "source_document_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("documents.id", ondelete="SET NULL"),
            nullable=True,
            comment="Link to project document if reference came from corpus",
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("NOW()"),
            nullable=False,
        ),
        sa.Column(
            "verified_at",
            sa.DateTime(timezone=True),
            nullable=True,
            comment="Timestamp of last verification attempt",
        ),
    )
    op.create_index("ix_paper_references_paper_id", "paper_references", ["paper_id"])
    op.create_index("ix_paper_references_version_id", "paper_references", ["version_id"])
    op.create_index("ix_paper_references_citation_key", "paper_references", ["citation_key"])
    op.create_index("ix_paper_references_doi", "paper_references", ["doi"])
    op.create_index(
        "ix_paper_references_verification_status",
        "paper_references",
        ["verification_status"],
    )

    # -------------------------------------------------------------------------
    # paper_input_sources table - Track which research materials were used
    # -------------------------------------------------------------------------
    op.create_table(
        "paper_input_sources",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "paper_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("papers.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "source_type",
            sa.String(50),
            nullable=False,
            comment="document, dataset, figure, knowledge_graph_node, external_literature, user_input",
        ),
        sa.Column(
            "source_id",
            postgresql.UUID(as_uuid=True),
            nullable=True,
            comment="ID of the source entity (document_id, dataset_id, etc.)",
        ),
        sa.Column(
            "source_name",
            sa.String(500),
            nullable=False,
            comment="Human-readable source name",
        ),
        sa.Column(
            "source_metadata",
            postgresql.JSONB,
            nullable=True,
            comment="Additional source context (page ranges, section, etc.)",
        ),
        sa.Column(
            "included_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("NOW()"),
            nullable=False,
        ),
    )
    op.create_index("ix_paper_input_sources_paper_id", "paper_input_sources", ["paper_id"])
    op.create_index("ix_paper_input_sources_source_type", "paper_input_sources", ["source_type"])


def downgrade() -> None:
    # Drop tables in reverse order due to foreign keys
    op.drop_table("paper_input_sources")
    op.drop_table("paper_references")
    op.drop_table("paper_artifacts")
    op.drop_table("paper_versions")
    op.drop_table("paper_jobs")
    op.drop_table("papers")
