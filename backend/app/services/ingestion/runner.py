"""Background entry points for document ingestion (design §6.7).

``run_ingestion`` is what ``BackgroundTasks`` calls after an upload. It owns the
guarantee the API promises: a document never stays ``pending`` or ``processing``
forever. Whatever goes wrong, including failures *outside* the pipeline (the
embedding model cannot load, the database connection drops mid-run), the row
ends ``failed`` with a reason the user can read.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy import select

from app.core.config import get_settings
from app.core.logging import get_logger
from app.db.models.document import Document, DocumentStatus
from app.db.repositories.document_chunk_repository import DocumentChunkRepository
from app.db.repositories.document_repository import DocumentRepository
from app.db.repositories.graph_repository import GraphRepository
from app.db.session import new_db_session
from app.services.embedding_service import get_embedding_service
from app.services.entity_extraction_service import EntityExtractionService
from app.services.graph_service import GraphService
from app.services.ingestion.metadata import build_failure_metadata
from app.services.ingestion.pipeline import IngestionPipeline

logger = get_logger(__name__)

_EMBEDDING_UNAVAILABLE = (
    "The text-embedding model could not be loaded, so this document could not be "
    "processed. Try again in a moment."
)
_UNEXPECTED = "An unexpected error occurred while processing this document."
_INTERRUPTED = (
    "Processing was interrupted before it finished (for example, the server restarted). "
    "Use Retry to process it again."
)


async def run_ingestion(document_id: UUID, project_id: UUID, content: bytes) -> None:
    """Process one document in a fresh session (design §6.7 background job
    contract: idempotent, isolated per document).

    Never raises. :meth:`IngestionPipeline.run` records its own parse and
    extraction failures; this function covers everything around it.
    """
    settings = get_settings()

    try:
        # Loading the model takes seconds and can fail (offline, bad cache); both
        # belong in a thread and in the failure path, not on the event loop.
        embedding_service = await asyncio.to_thread(get_embedding_service, settings)
    except Exception:
        logger.exception(
            "ingestion.embedding_unavailable",
            extra={"event": "ingestion.embedding_unavailable", "document_id": str(document_id)},
        )
        await mark_document_failed(document_id, project_id, _EMBEDDING_UNAVAILABLE)
        return

    try:
        async with new_db_session() as session:
            graph_service = GraphService(
                graph_repository=GraphRepository(session),
                entity_extraction_service=EntityExtractionService(),
            )
            pipeline = IngestionPipeline(
                document_repository=DocumentRepository(session),
                chunk_repository=DocumentChunkRepository(session),
                embedding_service=embedding_service,
                graph_service=graph_service,
                settings=settings,
                checkpoint=session.commit,
            )
            await pipeline.run(document_id, project_id=project_id, content=content)
    except Exception:
        # Typically a database error that aborted the transaction, which also
        # makes the pipeline's own failure bookkeeping fail. Record the failure
        # in a clean session so the document does not stay stuck.
        logger.exception(
            "ingestion.runner_failed",
            extra={"event": "ingestion.runner_failed", "document_id": str(document_id)},
        )
        await mark_document_failed(document_id, project_id, _UNEXPECTED)


async def mark_document_failed(document_id: UUID, project_id: UUID, reason: str) -> bool:
    """Force a stuck document to ``failed`` in its own session.

    Only touches a document that is still ``pending`` or ``processing``, so it
    can never overwrite a ``ready`` result. Returns whether a row was updated.
    """
    try:
        async with new_db_session() as session:
            documents = DocumentRepository(session)
            document = await documents.get_by_id_for_project(document_id, project_id=project_id)
            if document is None or document.status not in (
                DocumentStatus.PENDING,
                DocumentStatus.PROCESSING,
            ):
                return False
            await DocumentChunkRepository(session).delete_for_document(document_id)
            await documents.update_status(
                document,
                status=DocumentStatus.FAILED,
                metadata=build_failure_metadata(
                    mime_type=str(document.metadata_.get("mime_type", "")),
                    size_bytes=int(document.metadata_.get("size_bytes", 0) or 0),
                    failure_reason=reason,
                    content_sha256=document.metadata_.get("content_sha256"),
                ),
            )
            return True
    except Exception:
        logger.exception(
            "ingestion.mark_failed_error",
            extra={"event": "ingestion.mark_failed_error", "document_id": str(document_id)},
        )
        return False


async def recover_interrupted_documents(*, older_than: timedelta = timedelta(minutes=10)) -> int:
    """Fail documents that were left ``pending``/``processing`` by a crash or restart.

    Ingestion runs inside the API process, so a document still unfinished after a
    restart will never finish by itself. The age threshold keeps this from
    touching a document another worker is processing right now.
    """
    cutoff = datetime.now(UTC) - older_than
    async with new_db_session() as session:
        result = await session.execute(
            select(Document.id, Document.project_id).where(
                Document.status.in_([DocumentStatus.PENDING, DocumentStatus.PROCESSING]),
                Document.uploaded_at < cutoff,
            )
        )
        stale = list(result.all())

    recovered = 0
    for document_id, project_id in stale:
        if await mark_document_failed(document_id, project_id, _INTERRUPTED):
            recovered += 1
    if recovered:
        logger.warning(
            "ingestion.recovered_interrupted",
            extra={"event": "ingestion.recovered_interrupted", "count": recovered},
        )
    return recovered
