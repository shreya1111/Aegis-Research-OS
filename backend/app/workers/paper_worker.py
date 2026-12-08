"""Background worker for paper generation jobs (Phase 12).

Polls for queued jobs, runs them through :class:`PaperStudioService`, renews its
lease while a job runs, and requeues jobs whose worker stopped heartbeating.

Run with ``python -m app.workers.paper_worker`` (or ``run_paper_worker.py``).
"""

from __future__ import annotations

import asyncio
import logging
import signal
import sys
import uuid
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

import app.db.models  # noqa: F401  - registers every mapper (Project references several by name)
from app.core.config import get_settings
from app.core.logging import configure_logging
from app.db.models.paper import PaperJob
from app.db.repositories.document_repository import DocumentRepository
from app.db.repositories.paper_repository import PaperRepository
from app.services.paper_studio.adapter import PaperOrchestraAdapter
from app.services.paper_studio.input_builder import PaperInputBuilder
from app.services.paper_studio.service import Heartbeat, PaperStudioService

logger = logging.getLogger(__name__)

#: A job whose lease expired this many times is failed instead of requeued, so a
#: job that crashes its worker cannot loop forever.
MAX_ATTEMPTS = 3


class PaperWorker:
    """Claims and runs paper generation jobs, one at a time."""

    def __init__(
        self,
        *,
        worker_id: str | None = None,
        poll_interval_seconds: int = 10,
        lease_duration_minutes: int | None = None,
        heartbeat_interval_seconds: float = 30.0,
    ) -> None:
        self.settings = get_settings()
        self.worker_id = worker_id or f"worker-{uuid.uuid4().hex[:8]}"
        self.poll_interval = poll_interval_seconds
        # The lease must outlive the longest legitimate gap between heartbeats.
        self.lease_minutes = lease_duration_minutes or self.settings.paper_worker_lease_minutes
        self.heartbeat_interval = heartbeat_interval_seconds
        self.running = False

        self.engine = create_async_engine(
            str(self.settings.postgres_url), echo=False, pool_pre_ping=True
        )
        self.session_factory = async_sessionmaker(
            self.engine, class_=AsyncSession, expire_on_commit=False
        )

    async def start(self) -> None:
        self.running = True
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGINT, signal.SIGTERM):
            try:
                loop.add_signal_handler(sig, self._request_stop)
            except NotImplementedError:  # Windows event loops
                signal.signal(sig, lambda *_: self._request_stop())

        report = self._build_adapter().validate_environment()
        if report["valid"]:
            logger.info("paper_worker.environment_ok", extra={"templates": report["templates"]})
        else:
            # Not fatal: jobs will fail with a clear status until this is fixed.
            # Issues go in the message: the log formatter does not render ``extra``.
            logger.warning(
                "paper_worker.environment_incomplete", extra={"issues": report["issues"]}
            )

        logger.info("paper_worker.started", extra={"worker_id": self.worker_id})
        try:
            while self.running:
                worked = False
                try:
                    await self._recover_stale_jobs()
                    worked = await self._run_one()
                except Exception:
                    logger.error("paper_worker.cycle_failed", exc_info=True)
                if not worked:
                    await asyncio.sleep(self.poll_interval)
        finally:
            await self.engine.dispose()
            logger.info("paper_worker.stopped", extra={"worker_id": self.worker_id})

    async def stop(self) -> None:
        self._request_stop()

    def _request_stop(self) -> None:
        # The running job finishes (or is killed on process exit); we just stop polling.
        self.running = False

    # ------------------------------------------------------------------
    # Recovery
    # ------------------------------------------------------------------

    async def _recover_stale_jobs(self) -> None:
        """Requeue jobs whose lease expired, or fail them after too many attempts."""
        async with self.session_factory() as session:
            repo = PaperRepository(session)
            for job in await repo.get_stale_jobs():
                paper = await repo.get_by_id(job.paper_id)
                exhausted = job.attempt_count >= MAX_ATTEMPTS
                logger.warning(
                    "paper_worker.stale_job",
                    extra={
                        "job_id": str(job.id),
                        "attempts": job.attempt_count,
                        "exhausted": exhausted,
                    },
                )
                await repo.update_job(
                    job,
                    status="failed" if exhausted else "queued",
                    current_stage=None,
                    worker_id=None,
                    worker_lease_expires_at=None,
                    started_at=None if not exhausted else job.started_at,
                    completed_at=datetime.now(UTC) if exhausted else None,
                    error_type="worker_timeout",
                    error_message=(
                        "Generation was interrupted too many times."
                        if exhausted
                        else "Generation was interrupted and has been requeued."
                    ),
                )
                if paper is not None:
                    await repo.update_paper(paper, status="failed" if exhausted else "queued")
            await session.commit()

    # ------------------------------------------------------------------
    # Claim + run
    # ------------------------------------------------------------------

    async def _claim_next_job(self, session: AsyncSession) -> PaperJob | None:
        repo = PaperRepository(session)
        queued = await repo.get_queued_jobs(limit=1)  # FOR UPDATE SKIP LOCKED
        if not queued:
            return None
        job = queued[0]
        if job.cancellation_requested:
            await repo.update_job(
                job, status="cancelled", completed_at=datetime.now(UTC), current_stage="Cancelled"
            )
            paper = await repo.get_by_id(job.paper_id)
            if paper is not None:
                await repo.update_paper(paper, status="draft")
            await session.commit()
            return None
        await repo.acquire_job_lease(
            job, worker_id=self.worker_id, lease_duration_minutes=self.lease_minutes
        )
        await repo.update_job(job, status="preparing", started_at=datetime.now(UTC))
        await session.commit()
        return job

    async def _run_one(self) -> bool:
        """Claim and run at most one job. Returns True if a job was claimed."""
        async with self.session_factory() as session:
            job = await self._claim_next_job(session)
            if job is None:
                return False

            repo = PaperRepository(session)
            paper = await repo.get_by_id(job.paper_id)
            logger.info(
                "paper_worker.job_claimed",
                extra={"worker_id": self.worker_id, "job_id": str(job.id)},
            )

            try:
                if paper is None:
                    raise ValueError("paper missing")
                service = self._build_service(session)
                await service.execute_generation(
                    job=job,
                    paper=paper,
                    heartbeat=self._make_heartbeat(job.id),
                    heartbeat_interval_seconds=self.heartbeat_interval,
                )
            except asyncio.CancelledError:
                # Process is shutting down: hand the job back for another worker.
                await session.rollback()
                await repo.update_job(
                    job,
                    status="queued",
                    worker_id=None,
                    worker_lease_expires_at=None,
                    started_at=None,
                )
                if paper is not None:
                    await repo.update_paper(paper, status="queued")
                await session.commit()
                raise
            except Exception:
                # execute_generation already recorded the failure on the job.
                await session.rollback()
                logger.error(
                    "paper_worker.job_failed", exc_info=True, extra={"job_id": str(job.id)}
                )
            return True

    def _make_heartbeat(self, job_id: uuid.UUID) -> Heartbeat:
        """Heartbeat on its own session: the job session is busy during the run."""

        async def heartbeat() -> bool:
            async with self.session_factory() as session:
                repo = PaperRepository(session)
                job = await repo.get_job_unscoped(job_id)
                if job is None or job.worker_id != self.worker_id:
                    return True  # lease lost or job deleted: stop working on it
                await repo.renew_job_lease(job, lease_duration_minutes=self.lease_minutes)
                await session.commit()
                return job.cancellation_requested

        return heartbeat

    def _build_adapter(self) -> PaperOrchestraAdapter:
        settings = self.settings
        return PaperOrchestraAdapter(
            paper_orchestra_path=Path(settings.paper_orchestra_path),
            templates_base_path=Path(settings.paper_templates_path),
            timeout_seconds=settings.paper_generation_timeout_seconds,
            python_executable=settings.paper_orchestra_python,
        )

    def _build_service(self, session: AsyncSession) -> PaperStudioService:
        settings = self.settings
        return PaperStudioService(
            paper_repository=PaperRepository(session),
            document_repository=DocumentRepository(session),
            adapter=self._build_adapter(),
            input_builder=PaperInputBuilder(document_repository=DocumentRepository(session)),
            storage_base_path=Path(settings.paper_storage_path),
        )


async def main() -> None:
    worker = PaperWorker()
    configure_logging(worker.settings.log_level)
    try:
        await worker.start()
    except Exception:
        logger.error("paper_worker.fatal", exc_info=True)
        sys.exit(1)


if __name__ == "__main__":
    asyncio.run(main())
