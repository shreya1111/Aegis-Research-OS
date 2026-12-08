"""Repository for Paper Studio entities (Phase 12).

CRUD operations for papers, jobs, versions, artifacts, references,
and input sources. Scoped to project/owner for multi-tenancy.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.db.models.paper import (
    Paper,
    PaperArtifact,
    PaperInputSource,
    PaperJob,
    PaperReference,
    PaperVersion,
)
from app.db.models.project import Project


class PaperRepository:
    """Persistence for Paper aggregate, scoped to project/owner."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def checkpoint(self) -> None:
        "Commit progress so other sessions (API, cancel) can see it."
        await self._session.commit()

    # ========================================================================
    # Paper CRUD
    # ========================================================================

    async def create_paper(
        self,
        *,
        project_id: UUID,
        creator_id: UUID,
        title: str,
        manuscript_type: str,
        template_id: str,
        abstract: str | None = None,
        research_objective: str | None = None,
        methodology_summary: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> Paper:
        """Create a new paper."""
        paper = Paper(
            project_id=project_id,
            creator_id=creator_id,
            title=title,
            abstract=abstract,
            manuscript_type=manuscript_type,
            template_id=template_id,
            status="draft",
            current_version=1,
            research_objective=research_objective,
            methodology_summary=methodology_summary,
            metadata_=metadata,
        )
        self._session.add(paper)
        await self._session.flush()
        return paper

    async def get_paper_by_id(self, paper_id: UUID, *, project_id: UUID) -> Paper | None:
        """Fetch a paper only if it belongs to project_id."""
        statement = select(Paper).where(
            Paper.id == paper_id,
            Paper.project_id == project_id,
        )
        result = await self._session.execute(statement)
        return result.scalar_one_or_none()

    async def get_by_id(self, paper_id: UUID) -> Paper | None:
        """Fetch a paper by id alone.

        Only for callers that authorise the paper's project *after* loading it
        (``/papers/{id}`` routes) or that run with system privileges (the
        worker). Same contract as ``DocumentRepository.get_by_id``.
        """
        result = await self._session.execute(select(Paper).where(Paper.id == paper_id))
        return result.scalar_one_or_none()

    async def get_job_unscoped(self, job_id: UUID) -> PaperJob | None:
        """Fetch a job by id; the caller must authorise via ``job.paper_id``."""
        result = await self._session.execute(select(PaperJob).where(PaperJob.id == job_id))
        return result.scalar_one_or_none()

    async def get_artifact_unscoped(self, artifact_id: UUID) -> PaperArtifact | None:
        """Fetch an artifact by id; the caller must authorise via ``artifact.paper_id``."""
        result = await self._session.execute(
            select(PaperArtifact).where(PaperArtifact.id == artifact_id)
        )
        return result.scalar_one_or_none()

    async def lock_paper(self, paper_id: UUID) -> None:
        """Take a row lock on the paper until the transaction ends.

        Serialises requests that check-then-insert per paper (queueing a job), so two
        concurrent requests cannot both see "no active job". Other papers are unaffected.
        """
        await self._session.execute(select(Paper.id).where(Paper.id == paper_id).with_for_update())

    async def has_active_job(self, paper_id: UUID) -> bool:
        """True when a non-terminal job exists for the paper."""
        statement = (
            select(PaperJob.id)
            .where(
                PaperJob.paper_id == paper_id,
                PaperJob.status.in_(
                    ["queued", "preparing", "generating", "validating", "compiling", "cancelling"]
                ),
            )
            .limit(1)
        )
        return (await self._session.execute(statement)).first() is not None

    async def get_paper_by_id_for_owner(self, paper_id: UUID, *, owner_id: UUID) -> Paper | None:
        """Fetch a paper by ID, ensuring ownership through project."""
        statement = (
            select(Paper)
            .join(Project, Paper.project_id == Project.id)
            .where(Paper.id == paper_id, Project.owner_id == owner_id)
        )
        result = await self._session.execute(statement)
        return result.scalar_one_or_none()

    async def get_paper_with_relations(self, paper_id: UUID, *, project_id: UUID) -> Paper | None:
        """Fetch a paper with all relationships eagerly loaded."""
        statement = (
            select(Paper)
            .where(Paper.id == paper_id, Paper.project_id == project_id)
            .options(
                selectinload(Paper.jobs),
                selectinload(Paper.versions),
                selectinload(Paper.artifacts),
                selectinload(Paper.references),
                selectinload(Paper.input_sources),
            )
        )
        result = await self._session.execute(statement)
        return result.scalar_one_or_none()

    async def list_papers_for_project(
        self,
        *,
        project_id: UUID,
        status: str | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> list[Paper]:
        """List papers for a project, ordered by most recent first."""
        statement = select(Paper).where(Paper.project_id == project_id)

        if status:
            statement = statement.where(Paper.status == status)

        statement = statement.order_by(Paper.created_at.desc()).limit(limit).offset(offset)

        result = await self._session.execute(statement)
        return list(result.scalars().all())

    async def list_ids_for_project(self, project_id: UUID) -> list[UUID]:
        """Ids of every paper in a project, for cleaning up their stored files."""
        result = await self._session.execute(select(Paper.id).where(Paper.project_id == project_id))
        return list(result.scalars().all())

    async def update_paper(
        self,
        paper: Paper,
        **updates: Any,
    ) -> Paper:
        """Update paper fields."""
        for key, value in updates.items():
            # `metadata` is reserved on the declarative base; the ORM attribute
            # is `metadata_`. Also keeps `hasattr` from matching MetaData.
            key = "metadata_" if key == "metadata" else key
            if value is not None and key in Paper.__mapper__.attrs:
                setattr(paper, key, value)
        await self._session.flush()
        # `updated_at` is refreshed server-side on UPDATE; reload it so callers
        # can serialise the row without a lazy load outside the async context.
        await self._session.refresh(paper)
        return paper

    async def delete_paper(self, paper: Paper) -> None:
        """Delete a paper (cascade deletes related entities)."""
        await self._session.delete(paper)
        await self._session.flush()

    # ========================================================================
    # PaperJob CRUD
    # ========================================================================

    async def create_job(
        self,
        *,
        paper_id: UUID,
        model_config: dict[str, Any] | None = None,
    ) -> PaperJob:
        """Create a new generation job."""
        job = PaperJob(
            paper_id=paper_id,
            status="queued",
            attempt_count=0,
            generation_config=model_config,
        )
        self._session.add(job)
        await self._session.flush()
        return job

    async def get_job_by_id(self, job_id: UUID, *, paper_id: UUID) -> PaperJob | None:
        """Fetch a job by ID, scoped to paper."""
        statement = select(PaperJob).where(
            PaperJob.id == job_id,
            PaperJob.paper_id == paper_id,
        )
        result = await self._session.execute(statement)
        return result.scalar_one_or_none()

    async def get_latest_job_for_paper(self, paper_id: UUID) -> PaperJob | None:
        """Get the most recent job for a paper."""
        statement = (
            select(PaperJob)
            .where(PaperJob.paper_id == paper_id)
            .order_by(PaperJob.created_at.desc())
            .limit(1)
        )
        result = await self._session.execute(statement)
        return result.scalar_one_or_none()

    async def list_jobs_for_paper(self, paper_id: UUID, *, limit: int = 50) -> list[PaperJob]:
        """List jobs for a paper, ordered by most recent first."""
        statement = (
            select(PaperJob)
            .where(PaperJob.paper_id == paper_id)
            .order_by(PaperJob.created_at.desc())
            .limit(limit)
        )
        result = await self._session.execute(statement)
        return list(result.scalars().all())

    async def get_queued_jobs(self, *, limit: int = 10) -> list[PaperJob]:
        """Get queued jobs ready for processing."""
        # SKIP LOCKED lets several workers poll concurrently without two of them
        # claiming the same row; the lock is held until the claiming commit.
        statement = (
            select(PaperJob)
            .where(PaperJob.status == "queued")
            .order_by(PaperJob.created_at.asc())
            .limit(limit)
            .with_for_update(skip_locked=True)
        )
        result = await self._session.execute(statement)
        return list(result.scalars().all())

    async def get_stale_jobs(self) -> list[PaperJob]:
        """Find running jobs whose worker lease has expired (crash recovery).

        A live worker renews its lease on every heartbeat, so an expired lease
        means the worker died or stopped heartbeating.
        """
        now = datetime.now(UTC)
        statement = (
            select(PaperJob)
            .where(
                and_(
                    PaperJob.status.in_(["preparing", "generating", "validating", "compiling"]),
                    or_(
                        PaperJob.worker_lease_expires_at.is_(None),
                        PaperJob.worker_lease_expires_at < now,
                    ),
                )
            )
            .with_for_update(skip_locked=True)
        )
        result = await self._session.execute(statement)
        return list(result.scalars().all())

    async def update_job(
        self,
        job: PaperJob,
        **updates: Any,
    ) -> PaperJob:
        """Update job fields."""
        for key, value in updates.items():
            if hasattr(job, key):
                setattr(job, key, value)
        await self._session.flush()
        return job

    async def acquire_job_lease(
        self,
        job: PaperJob,
        *,
        worker_id: str,
        lease_duration_minutes: int = 60,
    ) -> PaperJob:
        """Acquire a worker lease for a job."""
        now = datetime.now(UTC)
        job.worker_id = worker_id
        job.worker_lease_expires_at = now + timedelta(minutes=lease_duration_minutes)
        job.last_heartbeat_at = now
        job.attempt_count += 1
        await self._session.flush()
        return job

    async def renew_job_lease(
        self,
        job: PaperJob,
        *,
        lease_duration_minutes: int = 60,
    ) -> PaperJob:
        """Renew a worker lease (heartbeat)."""
        now = datetime.now(UTC)
        job.worker_lease_expires_at = now + timedelta(minutes=lease_duration_minutes)
        job.last_heartbeat_at = now
        await self._session.flush()
        return job

    async def release_job_lease(self, job: PaperJob) -> PaperJob:
        """Release a worker lease."""
        job.worker_id = None
        job.worker_lease_expires_at = None
        await self._session.flush()
        return job

    # ========================================================================
    # PaperVersion CRUD
    # ========================================================================

    async def create_version(
        self,
        *,
        paper_id: UUID,
        version_number: int,
        parent_version_id: UUID | None = None,
        manuscript_content: str | None = None,
        manuscript_storage_key: str | None = None,
        revision_description: str | None = None,
        revision_author_id: UUID | None = None,
        is_ai_generated: bool = False,
    ) -> PaperVersion:
        """Create a new paper version."""
        version = PaperVersion(
            paper_id=paper_id,
            version_number=version_number,
            parent_version_id=parent_version_id,
            manuscript_content=manuscript_content,
            manuscript_storage_key=manuscript_storage_key,
            revision_description=revision_description,
            revision_author_id=revision_author_id,
            is_ai_generated=is_ai_generated,
        )
        self._session.add(version)
        await self._session.flush()
        return version

    async def get_version_by_number(
        self, paper_id: UUID, version_number: int
    ) -> PaperVersion | None:
        """Get a specific version by number."""
        statement = select(PaperVersion).where(
            PaperVersion.paper_id == paper_id,
            PaperVersion.version_number == version_number,
        )
        result = await self._session.execute(statement)
        return result.scalar_one_or_none()

    async def get_latest_version(self, paper_id: UUID) -> PaperVersion | None:
        """Get the latest version for a paper."""
        statement = (
            select(PaperVersion)
            .where(PaperVersion.paper_id == paper_id)
            .order_by(PaperVersion.version_number.desc())
            .limit(1)
        )
        result = await self._session.execute(statement)
        return result.scalar_one_or_none()

    async def list_versions_for_paper(self, paper_id: UUID) -> list[PaperVersion]:
        """List all versions for a paper, ordered by version number."""
        statement = (
            select(PaperVersion)
            .where(PaperVersion.paper_id == paper_id)
            .order_by(PaperVersion.version_number.asc())
        )
        result = await self._session.execute(statement)
        return list(result.scalars().all())

    async def update_version(
        self,
        version: PaperVersion,
        **updates: Any,
    ) -> PaperVersion:
        """Update version fields."""
        for key, value in updates.items():
            if hasattr(version, key):
                setattr(version, key, value)
        await self._session.flush()
        return version

    # ========================================================================
    # PaperArtifact CRUD
    # ========================================================================

    async def create_artifact(
        self,
        *,
        paper_id: UUID,
        version_id: UUID | None,
        artifact_type: str,
        storage_key: str,
        filename: str,
        mime_type: str,
        file_size_bytes: int,
        sha256_checksum: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> PaperArtifact:
        """Create a new artifact."""
        artifact = PaperArtifact(
            paper_id=paper_id,
            version_id=version_id,
            artifact_type=artifact_type,
            storage_key=storage_key,
            filename=filename,
            mime_type=mime_type,
            file_size_bytes=file_size_bytes,
            sha256_checksum=sha256_checksum,
            metadata_=metadata,
        )
        self._session.add(artifact)
        await self._session.flush()
        return artifact

    async def get_artifact_by_id(
        self, artifact_id: UUID, *, paper_id: UUID
    ) -> PaperArtifact | None:
        """Get an artifact by ID, scoped to paper."""
        statement = select(PaperArtifact).where(
            PaperArtifact.id == artifact_id,
            PaperArtifact.paper_id == paper_id,
        )
        result = await self._session.execute(statement)
        return result.scalar_one_or_none()

    async def list_artifacts_for_paper(
        self,
        paper_id: UUID,
        *,
        artifact_type: str | None = None,
        version_id: UUID | None = None,
    ) -> list[PaperArtifact]:
        """List artifacts for a paper."""
        statement = select(PaperArtifact).where(PaperArtifact.paper_id == paper_id)

        if artifact_type:
            statement = statement.where(PaperArtifact.artifact_type == artifact_type)
        if version_id:
            statement = statement.where(PaperArtifact.version_id == version_id)

        statement = statement.order_by(PaperArtifact.created_at.desc())

        result = await self._session.execute(statement)
        return list(result.scalars().all())

    async def delete_artifact(self, artifact: PaperArtifact) -> None:
        """Delete an artifact."""
        await self._session.delete(artifact)
        await self._session.flush()

    # ========================================================================
    # PaperReference CRUD
    # ========================================================================

    async def create_reference(
        self,
        *,
        paper_id: UUID,
        version_id: UUID | None,
        citation_key: str,
        title: str | None = None,
        authors: str | None = None,
        publication_year: int | None = None,
        venue: str | None = None,
        doi: str | None = None,
        url: str | None = None,
        bibtex_entry: str | None = None,
        verification_status: str = "unverified",
        verification_details: dict[str, Any] | None = None,
        source_provenance: str | None = None,
        source_document_id: UUID | None = None,
    ) -> PaperReference:
        """Create a new reference."""
        reference = PaperReference(
            paper_id=paper_id,
            version_id=version_id,
            citation_key=citation_key,
            title=title,
            authors=authors,
            publication_year=publication_year,
            venue=venue,
            doi=doi,
            url=url,
            bibtex_entry=bibtex_entry,
            verification_status=verification_status,
            verification_details=verification_details,
            source_provenance=source_provenance,
            source_document_id=source_document_id,
        )
        self._session.add(reference)
        await self._session.flush()
        return reference

    async def list_references_for_paper(
        self,
        paper_id: UUID,
        *,
        version_id: UUID | None = None,
        verification_status: str | None = None,
    ) -> list[PaperReference]:
        """List references for a paper."""
        statement = select(PaperReference).where(PaperReference.paper_id == paper_id)

        if version_id:
            statement = statement.where(PaperReference.version_id == version_id)
        if verification_status:
            statement = statement.where(PaperReference.verification_status == verification_status)

        statement = statement.order_by(PaperReference.created_at.asc())

        result = await self._session.execute(statement)
        return list(result.scalars().all())

    async def update_reference(
        self,
        reference: PaperReference,
        **updates: Any,
    ) -> PaperReference:
        """Update reference fields."""
        for key, value in updates.items():
            if hasattr(reference, key):
                setattr(reference, key, value)
        await self._session.flush()
        return reference

    async def delete_reference(self, reference: PaperReference) -> None:
        """Delete a reference."""
        await self._session.delete(reference)
        await self._session.flush()

    # ========================================================================
    # PaperInputSource CRUD
    # ========================================================================

    async def create_input_source(
        self,
        *,
        paper_id: UUID,
        source_type: str,
        source_id: UUID | None,
        source_name: str,
        source_metadata: dict[str, Any] | None = None,
    ) -> PaperInputSource:
        """Create a new input source tracking entry."""
        input_source = PaperInputSource(
            paper_id=paper_id,
            source_type=source_type,
            source_id=source_id,
            source_name=source_name,
            source_metadata=source_metadata,
        )
        self._session.add(input_source)
        await self._session.flush()
        return input_source

    async def list_input_sources_for_paper(
        self,
        paper_id: UUID,
        *,
        source_type: str | None = None,
    ) -> list[PaperInputSource]:
        """List input sources for a paper."""
        statement = select(PaperInputSource).where(PaperInputSource.paper_id == paper_id)

        if source_type:
            statement = statement.where(PaperInputSource.source_type == source_type)

        statement = statement.order_by(PaperInputSource.included_at.asc())

        result = await self._session.execute(statement)
        return list(result.scalars().all())

    async def delete_input_source(self, input_source: PaperInputSource) -> None:
        """Delete an input source."""
        await self._session.delete(input_source)
        await self._session.flush()
