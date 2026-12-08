"""Pydantic schemas for Paper Studio (Phase 12).

Request/response models for academic manuscript generation,
job tracking, versioning, and artifact management.
"""

from __future__ import annotations

import json
from datetime import datetime
from decimal import Decimal
from typing import Any, Literal
from uuid import UUID

from pydantic import AliasChoices, BaseModel, ConfigDict, Field, field_validator

ManuscriptType = Literal[
    "conference_paper", "journal_article", "technical_report", "workshop_paper"
]

#: Upper bound for the JSON size of one input source's metadata (notes live here).
MAX_SOURCE_METADATA_CHARS = 50_000

#: Lowercase slug. Also re-checked by the adapter before touching the filesystem.
TEMPLATE_ID_PATTERN = r"^[a-z0-9][a-z0-9_-]{0,63}$"

# ============================================================================
# Paper Schemas
# ============================================================================


class PaperBase(BaseModel):
    """Shared paper fields."""

    title: str = Field(..., max_length=500, description="Manuscript title")
    abstract: str | None = Field(None, description="Abstract text")
    manuscript_type: ManuscriptType = Field(
        ...,
        description="conference_paper, journal_article, technical_report, workshop_paper",
    )
    template_id: str = Field(
        ...,
        pattern=TEMPLATE_ID_PATTERN,
        description="Template identifier (cvpr2025, iclr2025, etc.)",
    )
    research_objective: str | None = Field(None, description="Research objective")
    methodology_summary: str | None = Field(None, description="Methodology summary")
    # ORM attribute is ``metadata_`` (``metadata`` is reserved by SQLAlchemy).
    metadata: dict[str, Any] | None = Field(
        None,
        validation_alias=AliasChoices("metadata_", "metadata"),
        description="Additional metadata (keywords, target venue, etc.)",
    )


class PaperCreate(PaperBase):
    """Body for ``POST /projects/{project_id}/papers`` (the project comes from the URL)."""


class PaperUpdate(BaseModel):
    """Schema for updating an existing paper."""

    title: str | None = Field(None, max_length=500)
    abstract: str | None = None
    manuscript_type: ManuscriptType | None = None
    template_id: str | None = Field(None, pattern=TEMPLATE_ID_PATTERN)
    research_objective: str | None = None
    methodology_summary: str | None = None
    metadata: dict[str, Any] | None = None


class PaperRead(PaperBase):
    """Schema for reading paper data."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    project_id: UUID
    creator_id: UUID | None
    status: str = Field(..., description="draft, queued, generating, completed, failed, approved")
    current_version: int
    validation_status: str | None
    validation_report: dict[str, Any] | None
    is_approved: bool
    approved_by: UUID | None
    approved_at: datetime | None
    created_at: datetime
    updated_at: datetime
    completed_at: datetime | None


# ============================================================================
# PaperJob Schemas
# ============================================================================


class PaperJobBase(BaseModel):
    """Shared paper job fields."""

    status: str = Field(
        ...,
        max_length=50,
        description=(
            "queued, preparing, generating, validating, compiling, "
            "completed, failed, cancelling, cancelled"
        ),
    )
    current_stage: str | None = Field(None, max_length=100)


class PaperJobCreate(BaseModel):
    """Schema for creating a new paper job."""

    generation_config: dict[str, Any] | None = Field(
        None, description="Model configuration (writer_model, reflection_model, etc.)"
    )


class PaperJobUpdate(BaseModel):
    """Schema for updating a paper job."""

    status: str | None = Field(None, max_length=50)
    current_stage: str | None = Field(None, max_length=100)
    worker_id: str | None = None
    worker_lease_expires_at: datetime | None = None
    last_heartbeat_at: datetime | None = None
    cancellation_requested: bool | None = None
    error_type: str | None = Field(None, max_length=100)
    error_message: str | None = None
    error_details: dict[str, Any] | None = None
    started_at: datetime | None = None
    completed_at: datetime | None = None
    execution_time_seconds: int | None = None
    token_usage: dict[str, Any] | None = None
    estimated_cost_usd: Decimal | None = None


class PaperJobRead(PaperJobBase):
    """What a client may see of a job.

    Worker identity, lease and heartbeat timestamps, raw error details, the
    generation config and token/cost accounting stay server-side.
    """

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    paper_id: UUID
    attempt_count: int
    cancellation_requested: bool
    cancellation_requested_at: datetime | None
    error_type: str | None
    #: A generic, user-safe sentence. Upstream output is never put here.
    error_message: str | None
    started_at: datetime | None
    completed_at: datetime | None
    execution_time_seconds: int | None
    created_at: datetime


# ============================================================================
# PaperVersion Schemas
# ============================================================================


class PaperVersionBase(BaseModel):
    """Shared paper version fields."""

    version_number: int = Field(..., description="Version number")
    revision_description: str | None = Field(None, description="Revision description")
    is_ai_generated: bool = Field(False, description="AI-generated version")


class PaperVersionCreate(PaperVersionBase):
    """Schema for creating a new paper version."""

    paper_id: UUID = Field(..., description="Paper ID")
    parent_version_id: UUID | None = Field(None, description="Parent version ID")
    manuscript_content: str | None = Field(None, description="Full LaTeX source")
    manuscript_storage_key: str | None = Field(
        None, max_length=500, description="Storage reference if external"
    )


class PaperVersionUpdate(BaseModel):
    """Schema for updating a paper version."""

    manuscript_content: str | None = None
    manuscript_storage_key: str | None = Field(None, max_length=500)
    revision_description: str | None = None
    validation_status: str | None = Field(None, max_length=50)


class PaperVersionRead(PaperVersionBase):
    """Schema for reading paper version data."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    paper_id: UUID
    parent_version_id: UUID | None
    manuscript_content: str | None
    revision_author_id: UUID | None
    validation_status: str | None
    created_at: datetime


# ============================================================================
# PaperArtifact Schemas
# ============================================================================


class PaperArtifactBase(BaseModel):
    """Shared paper artifact fields."""

    artifact_type: str = Field(
        ...,
        max_length=50,
        description=(
            "compiled_pdf, latex_source, latex_project_zip, bibtex, figure, "
            "validation_report, provenance_manifest"
        ),
    )
    filename: str = Field(..., max_length=255)
    mime_type: str = Field(..., max_length=100)
    file_size_bytes: int
    metadata: dict[str, Any] | None = Field(
        None, validation_alias=AliasChoices("metadata_", "metadata")
    )


class PaperArtifactCreate(PaperArtifactBase):
    """Schema for creating a new paper artifact."""

    paper_id: UUID = Field(..., description="Paper ID")
    version_id: UUID | None = Field(None, description="Version ID")
    storage_key: str = Field(..., max_length=500, description="Storage key")
    sha256_checksum: str | None = Field(None, max_length=64)


class PaperArtifactUpdate(BaseModel):
    """Schema for updating a paper artifact."""

    metadata: dict[str, Any] | None = None


class PaperArtifactRead(PaperArtifactBase):
    """Schema for reading paper artifact data."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    paper_id: UUID
    version_id: UUID | None
    sha256_checksum: str | None
    created_at: datetime


# ============================================================================
# PaperReference Schemas
# ============================================================================


class PaperReferenceBase(BaseModel):
    """Shared paper reference fields."""

    citation_key: str = Field(..., max_length=255)
    title: str | None = Field(None, max_length=1000)
    authors: str | None = None
    publication_year: int | None = None
    venue: str | None = Field(None, max_length=500)
    doi: str | None = Field(None, max_length=255)
    url: str | None = Field(None, max_length=1000)
    bibtex_entry: str | None = None


class PaperReferenceCreate(PaperReferenceBase):
    """Schema for creating a new paper reference."""

    paper_id: UUID = Field(..., description="Paper ID")
    version_id: UUID | None = Field(None, description="Version ID")
    verification_status: str = Field(
        "unverified",
        max_length=50,
        description="verified, partially_verified, unverified, invalid",
    )
    verification_details: dict[str, Any] | None = None
    source_provenance: str | None = Field(
        None,
        max_length=100,
        description="project_document, semantic_scholar, arxiv, user_provided",
    )
    source_document_id: UUID | None = None


class PaperReferenceUpdate(BaseModel):
    """Schema for updating a paper reference."""

    title: str | None = Field(None, max_length=1000)
    authors: str | None = None
    publication_year: int | None = None
    venue: str | None = Field(None, max_length=500)
    doi: str | None = Field(None, max_length=255)
    url: str | None = Field(None, max_length=1000)
    bibtex_entry: str | None = None
    verification_status: str | None = Field(None, max_length=50)
    verification_details: dict[str, Any] | None = None
    verified_at: datetime | None = None


class PaperReferenceRead(PaperReferenceBase):
    """Schema for reading paper reference data."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    paper_id: UUID
    version_id: UUID | None
    verification_status: str
    verification_details: dict[str, Any] | None
    source_provenance: str | None
    source_document_id: UUID | None
    created_at: datetime
    verified_at: datetime | None


# ============================================================================
# PaperInputSource Schemas
# ============================================================================


class PaperInputSourceBase(BaseModel):
    """Shared paper input source fields."""

    source_type: str = Field(
        ...,
        max_length=50,
        description=(
            "document, dataset, figure, knowledge_graph_node, external_literature, user_input"
        ),
    )
    source_name: str = Field(..., max_length=500)
    source_metadata: dict[str, Any] | None = None


class PaperInputSourceCreate(PaperInputSourceBase):
    """Body for ``POST /papers/{paper_id}/input-sources`` (the paper comes from the URL)."""

    source_id: UUID | None = Field(None, description="ID of source entity")

    @field_validator("source_metadata")
    @classmethod
    def _bound_metadata_size(cls, value: dict[str, Any] | None) -> dict[str, Any] | None:
        # Free-form JSON is stored and later written into the manuscript input;
        # keep it small enough that one request cannot bloat a prompt or a row.
        if value is not None and len(json.dumps(value, default=str)) > MAX_SOURCE_METADATA_CHARS:
            raise ValueError(f"source_metadata exceeds {MAX_SOURCE_METADATA_CHARS} characters")
        return value


class PaperInputSourceRead(PaperInputSourceBase):
    """Schema for reading paper input source data."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    paper_id: UUID
    source_id: UUID | None
    included_at: datetime


# ============================================================================
# Composite Schemas
# ============================================================================


class PaperWithRelations(PaperRead):
    """Paper with related entities."""

    jobs: list[PaperJobRead] = Field(default_factory=list)
    versions: list[PaperVersionRead] = Field(default_factory=list)
    artifacts: list[PaperArtifactRead] = Field(default_factory=list)
    references: list[PaperReferenceRead] = Field(default_factory=list)
    input_sources: list[PaperInputSourceRead] = Field(default_factory=list)
