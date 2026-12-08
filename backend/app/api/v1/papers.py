"""``/projects/{id}/papers``, ``/papers/{id}``, ``/jobs/{id}`` routers (Phase 12).

Authorisation follows the rest of the API (design §9.3): a paper is reached
through its project. Any member may read; creating, editing, generating,
cancelling and deleting require the editor role. A paper outside the caller's
access is a 404, never a 403.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query, status
from fastapi.responses import FileResponse

from app.api.deps import (
    CurrentUserDep,
    DbSessionDep,
    MembershipServiceDep,
    ProjectServiceDep,
)
from app.api.v1.deps import (
    ProjectContext,
    ProjectEditorDep,
    ProjectInScopeDep,
    resolve_project_access,
)
from app.core.config import get_settings
from app.core.envelope import ok
from app.core.errors import NotFoundError, PermissionDeniedError
from app.db.models.paper import Paper, PaperJob
from app.db.models.project_member import ProjectRole
from app.db.repositories.document_repository import DocumentRepository
from app.db.repositories.paper_repository import PaperRepository
from app.schemas.common import ApiResponse
from app.schemas.paper import (
    PaperArtifactRead,
    PaperCreate,
    PaperInputSourceCreate,
    PaperInputSourceRead,
    PaperJobCreate,
    PaperJobRead,
    PaperRead,
    PaperReferenceRead,
    PaperUpdate,
    PaperVersionRead,
    PaperWithRelations,
)
from app.services.paper_studio.adapter import PaperOrchestraAdapter
from app.services.paper_studio.input_builder import PaperInputBuilder
from app.services.paper_studio.service import PaperStudioService

router = APIRouter(tags=["papers"])

Limit = Annotated[int, Query(ge=1, le=200)]
Offset = Annotated[int, Query(ge=0)]


def _get_paper_service(session: DbSessionDep) -> PaperStudioService:
    settings = get_settings()
    return PaperStudioService(
        paper_repository=PaperRepository(session),
        document_repository=DocumentRepository(session),
        adapter=PaperOrchestraAdapter(
            paper_orchestra_path=Path(settings.paper_orchestra_path),
            templates_base_path=Path(settings.paper_templates_path),
            timeout_seconds=settings.paper_generation_timeout_seconds,
            python_executable=settings.paper_orchestra_python,
        ),
        input_builder=PaperInputBuilder(document_repository=DocumentRepository(session)),
        storage_base_path=Path(settings.paper_storage_path),
    )


def _resolve_stored_file(storage_root: str, storage_key: str) -> Path | None:
    """Resolve a stored key to a file, refusing anything outside the storage root."""
    root = Path(storage_root).resolve()
    path = (root / storage_key).resolve()
    # The key comes from our own database, but it must still never be able to
    # point outside the storage root.
    return path if path.is_relative_to(root) and path.is_file() else None


def _require_editor(context: ProjectContext) -> None:
    if not context.role.at_least(ProjectRole.EDITOR):
        raise PermissionDeniedError("This action requires the editor role on this project.")


async def _paper_for_caller(
    paper_id: UUID,
    *,
    current_user: CurrentUserDep,
    session: DbSessionDep,
    project_service: ProjectServiceDep,
    membership_service: MembershipServiceDep,
    editor: bool = False,
) -> Paper:
    """Load a paper and authorise the caller against its project (404 on miss)."""
    paper = await PaperRepository(session).get_by_id(paper_id)
    if paper is None:
        raise NotFoundError("Paper not found.")
    try:
        context = await resolve_project_access(
            paper.project_id,
            user_id=current_user.id,
            project_service=project_service,
            membership_service=membership_service,
        )
    except NotFoundError:
        # Same message as a paper that does not exist, so an id from another
        # tenant cannot be told apart from one that was never issued.
        raise NotFoundError("Paper not found.") from None
    if editor:
        _require_editor(context)
    return paper


async def _job_for_caller(
    job_id: UUID,
    *,
    current_user: CurrentUserDep,
    session: DbSessionDep,
    project_service: ProjectServiceDep,
    membership_service: MembershipServiceDep,
    editor: bool = False,
) -> tuple[PaperJob, Paper]:
    job = await PaperRepository(session).get_job_unscoped(job_id)
    if job is None:
        raise NotFoundError("Job not found.")
    try:
        paper = await _paper_for_caller(
            job.paper_id,
            current_user=current_user,
            session=session,
            project_service=project_service,
            membership_service=membership_service,
            editor=editor,
        )
    except NotFoundError:
        raise NotFoundError("Job not found.") from None
    return job, paper


# ============================================================================
# Paper CRUD
# ============================================================================


@router.post(
    "/projects/{project_id}/papers",
    response_model=ApiResponse[PaperRead],
    status_code=status.HTTP_201_CREATED,
    summary="Create a paper draft",
)
async def create_paper(
    project: ProjectEditorDep,
    payload: PaperCreate,
    current_user: CurrentUserDep,
    session: DbSessionDep,
) -> ApiResponse[PaperRead]:
    paper = await _get_paper_service(session).create_paper(
        project_id=project.id,
        creator_id=current_user.id,
        title=payload.title,
        manuscript_type=payload.manuscript_type,
        template_id=payload.template_id,
        abstract=payload.abstract,
        research_objective=payload.research_objective,
        methodology_summary=payload.methodology_summary,
        metadata=payload.metadata,
    )
    await session.commit()
    return ok(PaperRead.model_validate(paper))


@router.get(
    "/projects/{project_id}/papers",
    response_model=ApiResponse[list[PaperRead]],
    summary="List papers for a project",
)
async def list_papers(
    project: ProjectInScopeDep,
    session: DbSessionDep,
    status_filter: Annotated[str | None, Query(alias="status", max_length=50)] = None,
    limit: Limit = 100,
    offset: Offset = 0,
) -> ApiResponse[list[PaperRead]]:
    papers = await _get_paper_service(session).list_papers(
        project_id=project.id, status=status_filter, limit=limit, offset=offset
    )
    return ok([PaperRead.model_validate(p) for p in papers])


@router.get(
    "/papers/{paper_id}",
    response_model=ApiResponse[PaperRead],
    summary="Get paper details",
)
async def get_paper(
    paper_id: UUID,
    current_user: CurrentUserDep,
    session: DbSessionDep,
    project_service: ProjectServiceDep,
    membership_service: MembershipServiceDep,
) -> ApiResponse[PaperRead]:
    paper = await _paper_for_caller(
        paper_id,
        current_user=current_user,
        session=session,
        project_service=project_service,
        membership_service=membership_service,
    )
    return ok(PaperRead.model_validate(paper))


@router.get(
    "/papers/{paper_id}/full",
    response_model=ApiResponse[PaperWithRelations],
    summary="Get a paper with jobs, versions, artifacts, references and inputs",
)
async def get_paper_full(
    paper_id: UUID,
    current_user: CurrentUserDep,
    session: DbSessionDep,
    project_service: ProjectServiceDep,
    membership_service: MembershipServiceDep,
) -> ApiResponse[PaperWithRelations]:
    paper = await _paper_for_caller(
        paper_id,
        current_user=current_user,
        session=session,
        project_service=project_service,
        membership_service=membership_service,
    )
    full = await _get_paper_service(session).get_paper_with_relations(
        paper.id, project_id=paper.project_id
    )
    if full is None:
        raise NotFoundError("Paper not found.")
    return ok(PaperWithRelations.model_validate(full))


@router.patch(
    "/papers/{paper_id}",
    response_model=ApiResponse[PaperRead],
    summary="Update paper metadata",
)
async def update_paper(
    paper_id: UUID,
    payload: PaperUpdate,
    current_user: CurrentUserDep,
    session: DbSessionDep,
    project_service: ProjectServiceDep,
    membership_service: MembershipServiceDep,
) -> ApiResponse[PaperRead]:
    paper = await _paper_for_caller(
        paper_id,
        current_user=current_user,
        session=session,
        project_service=project_service,
        membership_service=membership_service,
        editor=True,
    )
    updates = payload.model_dump(exclude_unset=True)
    updated = await _get_paper_service(session).update_paper(paper, **updates)
    await session.commit()
    return ok(PaperRead.model_validate(updated))


@router.delete(
    "/papers/{paper_id}",
    response_model=ApiResponse[None],
    summary="Delete a paper",
)
async def delete_paper(
    paper_id: UUID,
    current_user: CurrentUserDep,
    session: DbSessionDep,
    project_service: ProjectServiceDep,
    membership_service: MembershipServiceDep,
) -> ApiResponse[None]:
    paper = await _paper_for_caller(
        paper_id,
        current_user=current_user,
        session=session,
        project_service=project_service,
        membership_service=membership_service,
        editor=True,
    )
    service = _get_paper_service(session)
    await service.delete_paper(paper)
    await session.commit()
    # Files are removed only after the rows are gone, so a failed commit never
    # leaves rows pointing at deleted artifacts.
    service.purge_storage(paper_id)
    return ok(None)


# ============================================================================
# Input sources
# ============================================================================


@router.post(
    "/papers/{paper_id}/input-sources",
    response_model=ApiResponse[PaperInputSourceRead],
    status_code=status.HTTP_201_CREATED,
    summary="Add an input source to a paper",
)
async def add_input_source(
    paper_id: UUID,
    payload: PaperInputSourceCreate,
    current_user: CurrentUserDep,
    session: DbSessionDep,
    project_service: ProjectServiceDep,
    membership_service: MembershipServiceDep,
) -> ApiResponse[PaperInputSourceRead]:
    paper = await _paper_for_caller(
        paper_id,
        current_user=current_user,
        session=session,
        project_service=project_service,
        membership_service=membership_service,
        editor=True,
    )
    source = await _get_paper_service(session).add_input_source(
        paper=paper,
        source_type=payload.source_type,
        source_id=payload.source_id,
        source_name=payload.source_name,
        source_metadata=payload.source_metadata,
    )
    await session.commit()
    return ok(PaperInputSourceRead.model_validate(source))


@router.get(
    "/papers/{paper_id}/input-sources",
    response_model=ApiResponse[list[PaperInputSourceRead]],
    summary="List input sources for a paper",
)
async def list_input_sources(
    paper_id: UUID,
    current_user: CurrentUserDep,
    session: DbSessionDep,
    project_service: ProjectServiceDep,
    membership_service: MembershipServiceDep,
    source_type: Annotated[str | None, Query(max_length=50)] = None,
) -> ApiResponse[list[PaperInputSourceRead]]:
    paper = await _paper_for_caller(
        paper_id,
        current_user=current_user,
        session=session,
        project_service=project_service,
        membership_service=membership_service,
    )
    sources = await _get_paper_service(session).list_input_sources(
        paper.id, source_type=source_type
    )
    return ok([PaperInputSourceRead.model_validate(s) for s in sources])


# ============================================================================
# Generation
# ============================================================================


@router.post(
    "/papers/{paper_id}/generate",
    response_model=ApiResponse[PaperJobRead],
    status_code=status.HTTP_202_ACCEPTED,
    summary="Queue paper generation",
)
async def generate_paper(
    paper_id: UUID,
    current_user: CurrentUserDep,
    session: DbSessionDep,
    project_service: ProjectServiceDep,
    membership_service: MembershipServiceDep,
    payload: PaperJobCreate | None = None,
) -> ApiResponse[PaperJobRead]:
    """Queue a job. The paper worker process runs it; nothing executes in-request."""
    paper = await _paper_for_caller(
        paper_id,
        current_user=current_user,
        session=session,
        project_service=project_service,
        membership_service=membership_service,
        editor=True,
    )
    job = await _get_paper_service(session).initiate_generation(
        paper=paper,
        model_config=payload.generation_config if payload else None,
    )
    await session.commit()
    return ok(PaperJobRead.model_validate(job))


@router.get(
    "/papers/{paper_id}/jobs",
    response_model=ApiResponse[list[PaperJobRead]],
    summary="List generation jobs for a paper",
)
async def list_jobs(
    paper_id: UUID,
    current_user: CurrentUserDep,
    session: DbSessionDep,
    project_service: ProjectServiceDep,
    membership_service: MembershipServiceDep,
    limit: Limit = 50,
) -> ApiResponse[list[PaperJobRead]]:
    paper = await _paper_for_caller(
        paper_id,
        current_user=current_user,
        session=session,
        project_service=project_service,
        membership_service=membership_service,
    )
    jobs = await _get_paper_service(session).list_jobs(paper.id, limit=limit)
    return ok([PaperJobRead.model_validate(j) for j in jobs])


@router.get(
    "/jobs/{job_id}",
    response_model=ApiResponse[PaperJobRead],
    summary="Get job status",
)
async def get_job(
    job_id: UUID,
    current_user: CurrentUserDep,
    session: DbSessionDep,
    project_service: ProjectServiceDep,
    membership_service: MembershipServiceDep,
) -> ApiResponse[PaperJobRead]:
    job, _ = await _job_for_caller(
        job_id,
        current_user=current_user,
        session=session,
        project_service=project_service,
        membership_service=membership_service,
    )
    return ok(PaperJobRead.model_validate(job))


@router.post(
    "/jobs/{job_id}/cancel",
    response_model=ApiResponse[PaperJobRead],
    summary="Cancel a job",
)
async def cancel_job(
    job_id: UUID,
    current_user: CurrentUserDep,
    session: DbSessionDep,
    project_service: ProjectServiceDep,
    membership_service: MembershipServiceDep,
) -> ApiResponse[PaperJobRead]:
    job, paper = await _job_for_caller(
        job_id,
        current_user=current_user,
        session=session,
        project_service=project_service,
        membership_service=membership_service,
        editor=True,
    )
    updated = await _get_paper_service(session).cancel_job(
        job, paper=paper, cancelled_by=current_user.id
    )
    await session.commit()
    return ok(PaperJobRead.model_validate(updated))


# ============================================================================
# Versions, artifacts, references
# ============================================================================


@router.get(
    "/papers/{paper_id}/versions",
    response_model=ApiResponse[list[PaperVersionRead]],
    summary="List versions for a paper",
)
async def list_versions(
    paper_id: UUID,
    current_user: CurrentUserDep,
    session: DbSessionDep,
    project_service: ProjectServiceDep,
    membership_service: MembershipServiceDep,
) -> ApiResponse[list[PaperVersionRead]]:
    paper = await _paper_for_caller(
        paper_id,
        current_user=current_user,
        session=session,
        project_service=project_service,
        membership_service=membership_service,
    )
    versions = await PaperRepository(session).list_versions_for_paper(paper.id)
    return ok([PaperVersionRead.model_validate(v) for v in versions])


@router.get(
    "/papers/{paper_id}/artifacts",
    response_model=ApiResponse[list[PaperArtifactRead]],
    summary="List artifacts for a paper",
)
async def list_artifacts(
    paper_id: UUID,
    current_user: CurrentUserDep,
    session: DbSessionDep,
    project_service: ProjectServiceDep,
    membership_service: MembershipServiceDep,
    artifact_type: Annotated[str | None, Query(max_length=50)] = None,
) -> ApiResponse[list[PaperArtifactRead]]:
    paper = await _paper_for_caller(
        paper_id,
        current_user=current_user,
        session=session,
        project_service=project_service,
        membership_service=membership_service,
    )
    artifacts = await PaperRepository(session).list_artifacts_for_paper(
        paper.id, artifact_type=artifact_type
    )
    return ok([PaperArtifactRead.model_validate(a) for a in artifacts])


@router.get(
    "/artifacts/{artifact_id}/download",
    summary="Download an artifact file",
    response_class=FileResponse,
)
async def download_artifact(
    artifact_id: UUID,
    current_user: CurrentUserDep,
    session: DbSessionDep,
    project_service: ProjectServiceDep,
    membership_service: MembershipServiceDep,
) -> FileResponse:
    artifact = await PaperRepository(session).get_artifact_unscoped(artifact_id)
    if artifact is None:
        raise NotFoundError("Artifact not found.")
    try:
        await _paper_for_caller(
            artifact.paper_id,
            current_user=current_user,
            session=session,
            project_service=project_service,
            membership_service=membership_service,
        )
    except NotFoundError:
        raise NotFoundError("Artifact not found.") from None

    file_path = await asyncio.to_thread(
        _resolve_stored_file, get_settings().paper_storage_path, artifact.storage_key
    )
    if file_path is None:
        raise NotFoundError("Artifact file not found.")

    return FileResponse(
        path=str(file_path),
        filename=artifact.filename,
        media_type=artifact.mime_type,
    )


@router.get(
    "/papers/{paper_id}/references",
    response_model=ApiResponse[list[PaperReferenceRead]],
    summary="List references for a paper",
)
async def list_references(
    paper_id: UUID,
    current_user: CurrentUserDep,
    session: DbSessionDep,
    project_service: ProjectServiceDep,
    membership_service: MembershipServiceDep,
) -> ApiResponse[list[PaperReferenceRead]]:
    paper = await _paper_for_caller(
        paper_id,
        current_user=current_user,
        session=session,
        project_service=project_service,
        membership_service=membership_service,
    )
    references = await PaperRepository(session).list_references_for_paper(paper.id)
    return ok([PaperReferenceRead.model_validate(r) for r in references])
