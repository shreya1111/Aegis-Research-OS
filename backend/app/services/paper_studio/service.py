"""Paper Studio orchestration service (Phase 12).

Main service layer for academic manuscript generation.
Coordinates repository, input building, CLI execution, and artifact storage.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import shutil
import tempfile
from collections.abc import Awaitable, Callable
from contextlib import suppress
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import UUID

from app.core.errors import ConflictError, NotFoundError, ValidationError
from app.db.models.paper import Paper, PaperInputSource, PaperJob
from app.db.repositories.document_repository import DocumentRepository
from app.db.repositories.paper_repository import PaperRepository
from app.services.paper_studio.adapter import (
    PaperOrchestraAdapter,
    PaperOrchestraExecutionError,
    PaperOrchestraNotConfiguredError,
    locate_outputs,
)
from app.services.paper_studio.input_builder import PaperInputBuilder

logger = logging.getLogger(__name__)

#: Awaited periodically during a run. Renews the worker lease and returns True
#: when the user has requested cancellation.
Heartbeat = Callable[[], Awaitable[bool]]

#: Only these keys may be supplied by a caller. Plotting stays off until the
#: sandboxing work lands (Phase 12 decision); model names are free text but
#: length-bounded and passed as a single argv element, never through a shell.
_ALLOWED_CONFIG_KEYS = {"writer_model_name", "reflection_model_name", "research_cutoff"}
_MAX_CONFIG_VALUE_LEN = 100

#: Input source types the input builder can consume today.
SUPPORTED_SOURCE_TYPES = {"document", "user_input"}

ACTIVE_JOB_STATUSES = {"queued", "preparing", "generating", "validating", "compiling"}


class GenerationCancelledError(Exception):
    """Raised inside a run when the user cancelled the job."""


def sanitize_generation_config(config: dict[str, Any] | None) -> dict[str, Any]:
    """Keep only whitelisted, bounded string settings; force plotting off."""
    clean: dict[str, Any] = {}
    for key, value in (config or {}).items():
        if key not in _ALLOWED_CONFIG_KEYS:
            raise ValidationError(f"Unsupported generation setting: {key}")
        if not isinstance(value, str) or not value or len(value) > _MAX_CONFIG_VALUE_LEN:
            raise ValidationError(f"Invalid value for generation setting: {key}")
        if value.startswith("-"):
            raise ValidationError(f"Invalid value for generation setting: {key}")
        clean[key] = value
    clean["use_plotting"] = False
    return clean


def classify_generation_error(exc: Exception) -> tuple[str, str]:
    """Map an exception to (error_type, user-safe message)."""
    if isinstance(exc, TimeoutError):
        return "timeout", "Paper generation timed out."
    if isinstance(exc, PaperOrchestraNotConfiguredError):
        return "not_configured", "Paper generation is not configured on this server."
    if isinstance(exc, PaperOrchestraExecutionError):
        return "upstream_error", "The paper generation engine failed. Check server logs."
    if isinstance(exc, ValueError):
        return "invalid_input", "The research materials were not usable for generation."
    return "internal_error", "Paper generation failed unexpectedly."


def purge_paper_storage(storage_base: Path, paper_id: UUID) -> None:
    """Remove one paper's stored artifact files. Safe when none exist."""
    shutil.rmtree(storage_base / str(paper_id), ignore_errors=True)


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for block in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _copy_outputs(output_dir: Path, dest_dir: Path, storage_root: Path) -> list[dict[str, Any]]:
    """Blocking: copy known outputs plus a zip of the whole run. Run in a thread."""
    dest_dir.mkdir(parents=True, exist_ok=True)
    stored: list[dict[str, Any]] = []

    def record(path: Path, artifact_type: str, mime_type: str) -> None:
        stored.append(
            {
                "artifact_type": artifact_type,
                "storage_key": path.relative_to(storage_root).as_posix(),
                "filename": path.name,
                "mime_type": mime_type,
                "size": path.stat().st_size,
                "sha256": _sha256(path),
            }
        )

    located = locate_outputs(output_dir)
    for source, filename, artifact_type, mime_type in (
        (located.pdf, "final_paper.pdf", "compiled_pdf", "application/pdf"),
        (located.tex, "final_paper.tex", "latex_source", "application/x-tex"),
        (located.bib, "references.bib", "bibtex", "application/x-bibtex"),
    ):
        if source is not None:
            dest = dest_dir / filename
            shutil.copy2(source, dest)
            record(dest, artifact_type, mime_type)

    archive = Path(shutil.make_archive(str(dest_dir / "full_output"), "zip", output_dir))
    record(archive, "latex_project_zip", "application/zip")
    return stored


class PaperStudioService:
    """Orchestrates paper generation workflow."""

    def __init__(
        self,
        *,
        paper_repository: PaperRepository,
        document_repository: DocumentRepository,
        adapter: PaperOrchestraAdapter,
        input_builder: PaperInputBuilder,
        storage_base_path: Path,
    ) -> None:
        """Initialize service.

        Args:
            paper_repository: Repository for paper entities
            document_repository: Repository for document entities
            adapter: PaperOrchestra CLI adapter
            input_builder: Input materials builder
            storage_base_path: Base path for paper artifact storage
        """
        self._papers = paper_repository
        self._documents = document_repository
        self._adapter = adapter
        self._input_builder = input_builder
        self._storage_base = storage_base_path

    # ========================================================================
    # Paper Management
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
        return await self._papers.create_paper(
            project_id=project_id,
            creator_id=creator_id,
            title=title,
            manuscript_type=manuscript_type,
            template_id=template_id,
            abstract=abstract,
            research_objective=research_objective,
            methodology_summary=methodology_summary,
            metadata=metadata,
        )

    async def get_paper(self, paper_id: UUID, *, project_id: UUID) -> Paper | None:
        """Get paper by ID, scoped to project."""
        return await self._papers.get_paper_by_id(paper_id, project_id=project_id)

    async def get_paper_with_relations(self, paper_id: UUID, *, project_id: UUID) -> Paper | None:
        """Get paper with all relationships loaded."""
        return await self._papers.get_paper_with_relations(paper_id, project_id=project_id)

    async def list_papers(
        self,
        *,
        project_id: UUID,
        status: str | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> list[Paper]:
        """List papers for a project."""
        return await self._papers.list_papers_for_project(
            project_id=project_id,
            status=status,
            limit=limit,
            offset=offset,
        )

    async def update_paper(
        self,
        paper: Paper,
        **updates: Any,
    ) -> Paper:
        """Update paper fields."""
        return await self._papers.update_paper(paper, **updates)

    async def delete_paper(self, paper: Paper) -> None:
        """Delete a paper's rows (cascades). Call :meth:`purge_storage` after commit."""
        await self._papers.delete_paper(paper)

    def purge_storage(self, paper_id: UUID) -> None:
        """Remove a paper's stored artifact files. Safe to call when none exist."""
        purge_paper_storage(self._storage_base, paper_id)

    # ========================================================================
    # Input Source Management
    # ========================================================================

    async def add_input_source(
        self,
        *,
        paper: Paper,
        source_type: str,
        source_id: UUID | None,
        source_name: str,
        source_metadata: dict[str, Any] | None = None,
    ) -> PaperInputSource:
        """Attach a research input to a paper.

        A ``document`` source must be a document of the paper's own project;
        anything else would let a manuscript pull in another tenant's text.
        Only source types the input builder can actually use are accepted.
        """
        if source_type not in SUPPORTED_SOURCE_TYPES:
            raise ValidationError(f"Unsupported input source type: {source_type}")

        if source_type == "document":
            if source_id is None:
                raise ValidationError("A document input source requires source_id.")
            document = await self._documents.get_by_id_for_project(
                source_id, project_id=paper.project_id
            )
            if document is None:
                raise NotFoundError("Document not found.")
            source_name = document.filename
        elif source_id is not None:
            raise ValidationError("source_id is only valid for document sources.")

        return await self._papers.create_input_source(
            paper_id=paper.id,
            source_type=source_type,
            source_id=source_id,
            source_name=source_name,
            source_metadata=source_metadata,
        )

    async def list_input_sources(
        self,
        paper_id: UUID,
        *,
        source_type: str | None = None,
    ) -> list[PaperInputSource]:
        """List input sources for a paper."""
        return await self._papers.list_input_sources_for_paper(paper_id, source_type=source_type)

    # ========================================================================
    # Generation Workflow
    # ========================================================================

    async def initiate_generation(
        self,
        *,
        paper: Paper,
        model_config: dict[str, Any] | None = None,
    ) -> PaperJob:
        """Queue a generation job for a paper the caller is already authorised on.

        Rejects a second concurrent job and a paper with nothing to write from.
        The worker picks the job up; nothing runs inside the request.
        """
        # Lock first: without it, two requests can both pass the check below and
        # queue two paid runs. The lock is released when the request commits.
        await self._papers.lock_paper(paper.id)
        if await self._papers.has_active_job(paper.id):
            raise ConflictError("Paper generation is already in progress.")

        sources = await self._papers.list_input_sources_for_paper(paper.id)
        if not sources:
            raise ValidationError("Add at least one input source before generating.")

        job = await self._papers.create_job(
            paper_id=paper.id,
            model_config=sanitize_generation_config(model_config),
        )
        await self._papers.update_paper(paper, status="queued")

        logger.info("paper.generation.queued", extra={"job_id": str(job.id)})
        return job

    async def execute_generation(
        self,
        *,
        job: PaperJob,
        paper: Paper,
        heartbeat: Heartbeat | None = None,
        heartbeat_interval_seconds: float = 30.0,
    ) -> dict[str, Any]:
        """Run one generation job end to end. Called by the worker.

        ``heartbeat`` is awaited periodically while the upstream CLI runs. It must
        renew the worker lease and return ``True`` when cancellation was
        requested, in which case the CLI is killed and the job ends ``cancelled``.

        Progress is committed at stage boundaries so the API can show it and so a
        cancel request is never blocked behind a long-held row lock.
        """
        try:
            await self._papers.update_job(job, status="preparing", current_stage="Preparing")
            await self._papers.update_paper(paper, status="generating")
            await self._papers.checkpoint()

            input_sources = await self._papers.list_input_sources_for_paper(paper.id)
            if not input_sources:
                raise ValueError("no input sources")

            with tempfile.TemporaryDirectory() as temp_dir:
                temp_path = Path(temp_dir)

                await self._papers.update_job(job, current_stage="Building research materials")
                raw_materials_info = await self._input_builder.build_raw_materials(
                    paper=paper,
                    input_sources=input_sources,
                    output_dir=temp_path,
                )
                validation = self._input_builder.validate_raw_materials(
                    Path(raw_materials_info["raw_materials_dir"])
                )
                if not validation["valid"]:
                    raise ValueError(f"invalid raw materials: {validation['issues']}")

                await self._papers.update_job(
                    job, status="generating", current_stage="Running PaperOrchestra"
                )
                await self._papers.checkpoint()

                output_dir = temp_path / "output"
                output_dir.mkdir(exist_ok=True)

                result = await self._run_with_heartbeat(
                    self._adapter.generate_paper(
                        raw_materials_dir=Path(raw_materials_info["raw_materials_dir"]),
                        output_dir=output_dir,
                        template_id=paper.template_id,
                        model_config=job.generation_config or {},
                    ),
                    heartbeat=heartbeat,
                    interval=heartbeat_interval_seconds,
                )

                await self._papers.update_job(
                    job, status="compiling", current_stage="Storing artifacts"
                )

                final_tex = locate_outputs(output_dir).tex
                latest = await self._papers.get_latest_version(paper.id)
                version_number = (latest.version_number if latest else 0) + 1
                version = await self._papers.create_version(
                    paper_id=paper.id,
                    version_number=version_number,
                    parent_version_id=latest.id if latest else None,
                    manuscript_content=(
                        await asyncio.to_thread(final_tex.read_text, encoding="utf-8")
                        if final_tex
                        else None
                    ),
                    revision_description="AI-generated manuscript",
                    is_ai_generated=True,
                )

                storage_info = await self._store_artifacts(
                    paper=paper,
                    job=job,
                    version_id=version.id,
                    output_dir=output_dir,
                )

                now = datetime.now(UTC)
                execution_time = (
                    int((now - job.started_at).total_seconds()) if job.started_at else None
                )
                await self._papers.update_job(
                    job,
                    status="completed",
                    current_stage="Generation complete",
                    completed_at=now,
                    execution_time_seconds=execution_time,
                    worker_id=None,
                    worker_lease_expires_at=None,
                )
                await self._papers.update_paper(
                    paper,
                    status="completed",
                    current_version=version_number,
                    completed_at=now,
                )
                await self._papers.checkpoint()

                logger.info("paper.generation.completed", extra={"job_id": str(job.id)})
                return {
                    "success": True,
                    "job_id": str(job.id),
                    "paper_id": str(paper.id),
                    "version_number": version_number,
                    "execution_time_seconds": execution_time,
                    "storage_info": storage_info,
                    "upstream": {k: result[k] for k in ("exit_code", "execution_time_seconds")},
                }

        except GenerationCancelledError:
            logger.info("paper.generation.cancelled", extra={"job_id": str(job.id)})
            latest = await self._papers.get_latest_version(paper.id)
            await self._papers.update_job(
                job,
                status="cancelled",
                current_stage="Cancelled",
                completed_at=datetime.now(UTC),
                worker_id=None,
                worker_lease_expires_at=None,
            )
            await self._papers.update_paper(paper, status="completed" if latest else "draft")
            await self._papers.checkpoint()
            return {"success": False, "cancelled": True, "job_id": str(job.id)}

        except Exception as exc:
            # Full detail (including upstream stderr) goes to the log only. The
            # job row is returned by the API, so it carries a generic message.
            logger.error("paper.generation.failed", exc_info=True, extra={"job_id": str(job.id)})
            error_type, message = classify_generation_error(exc)
            latest = await self._papers.get_latest_version(paper.id)
            await self._papers.update_job(
                job,
                status="failed",
                error_type=error_type,
                error_message=message,
                error_details={"exception_type": type(exc).__name__},
                completed_at=datetime.now(UTC),
                worker_id=None,
                worker_lease_expires_at=None,
            )
            await self._papers.update_paper(paper, status="failed" if not latest else "completed")
            await self._papers.checkpoint()
            raise

    @staticmethod
    async def _run_with_heartbeat(
        coro: Awaitable[dict[str, Any]],
        *,
        heartbeat: Heartbeat | None,
        interval: float,
    ) -> dict[str, Any]:
        """Await ``coro`` while periodically calling ``heartbeat``.

        The coroutine runs as a task so that a cancellation request can stop it;
        the adapter kills the child process when its task is cancelled.
        """
        task = asyncio.ensure_future(coro)
        if heartbeat is None:
            return await task
        try:
            while True:
                done, _ = await asyncio.wait({task}, timeout=interval)
                if done:
                    return task.result()
                if await heartbeat():
                    task.cancel()
                    with suppress(asyncio.CancelledError):
                        await task
                    raise GenerationCancelledError
        finally:
            if not task.done():
                task.cancel()
                with suppress(asyncio.CancelledError):
                    await task

    async def _store_artifacts(
        self,
        *,
        paper: Paper,
        job: PaperJob,
        version_id: UUID,
        output_dir: Path,
    ) -> dict[str, Any]:
        """Copy generated files into storage and record one row per artifact.

        Local filesystem for now; ``storage_key`` is relative to the storage root
        so a move to object storage only changes this method and the download
        route.
        """
        dest_dir = self._storage_base / str(paper.id) / str(job.id)
        stored = await asyncio.to_thread(_copy_outputs, output_dir, dest_dir, self._storage_base)

        artifact_ids = []
        for item in stored:
            artifact = await self._papers.create_artifact(
                paper_id=paper.id,
                version_id=version_id,
                artifact_type=item["artifact_type"],
                storage_key=item["storage_key"],
                filename=item["filename"],
                mime_type=item["mime_type"],
                file_size_bytes=item["size"],
                sha256_checksum=item["sha256"],
            )
            artifact_ids.append(str(artifact.id))

        logger.info(
            "paper.artifacts.stored",
            extra={"job_id": str(job.id), "count": len(artifact_ids)},
        )
        return {"artifact_ids": artifact_ids, "artifact_count": len(artifact_ids)}

    # ========================================================================
    # Job Management
    # ========================================================================

    async def get_job(self, job_id: UUID, *, paper_id: UUID) -> PaperJob | None:
        """Get job by ID."""
        return await self._papers.get_job_by_id(job_id, paper_id=paper_id)

    async def list_jobs(self, paper_id: UUID, *, limit: int = 50) -> list[PaperJob]:
        """List jobs for a paper."""
        return await self._papers.list_jobs_for_paper(paper_id, limit=limit)

    async def cancel_job(
        self,
        job: PaperJob,
        *,
        paper: Paper,
        cancelled_by: UUID,
    ) -> PaperJob:
        """Cancel a job.

        A queued job has no worker, so it is cancelled on the spot. A running job
        is flagged; its worker sees the flag on the next heartbeat and kills the
        CLI.
        """
        if job.status not in ACTIVE_JOB_STATUSES:
            raise ConflictError("Job cannot be cancelled in its current state.")
        now = datetime.now(UTC)
        if job.status == "queued":
            await self._papers.update_job(
                job,
                status="cancelled",
                current_stage="Cancelled",
                cancellation_requested=True,
                cancellation_requested_at=now,
                cancellation_requested_by=cancelled_by,
                completed_at=now,
            )
            latest = await self._papers.get_latest_version(paper.id)
            await self._papers.update_paper(paper, status="completed" if latest else "draft")
        else:
            await self._papers.update_job(
                job,
                cancellation_requested=True,
                cancellation_requested_at=now,
                cancellation_requested_by=cancelled_by,
            )
        logger.info("paper.job.cancel_requested", extra={"job_id": str(job.id)})
        return job
