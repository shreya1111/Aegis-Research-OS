"""Paper Studio repository and service behaviour that only a real database can show.

Row locking, ``SKIP LOCKED`` claiming, uniqueness, cascades and tenant scoping are
properties of Postgres, not of Python, so a mock cannot test them.
"""

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from paper_support import sessions
from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from app.core.errors import ConflictError
from app.db.models.paper import (
    Paper,
    PaperArtifact,
    PaperInputSource,
    PaperJob,
    PaperReference,
    PaperVersion,
)
from app.db.models.project import Project
from app.db.models.user import User
from app.db.repositories.document_repository import DocumentRepository
from app.db.repositories.paper_repository import PaperRepository
from app.services.paper_studio.adapter import PaperOrchestraAdapter
from app.services.paper_studio.input_builder import PaperInputBuilder
from app.services.paper_studio.service import PaperStudioService

pytestmark = pytest.mark.integration


async def _user_and_project(session: AsyncSession, tag: str) -> tuple[User, Project]:
    user = User(email=f"{tag}@example.com", hashed_password="x", name=tag)
    session.add(user)
    await session.flush()
    project = Project(owner_id=user.id, title=f"Project {tag}")
    session.add(project)
    await session.flush()
    return user, project


async def _paper(repo: PaperRepository, project: Project, user: User, title: str = "P") -> Paper:
    return await repo.create_paper(
        project_id=project.id,
        creator_id=user.id,
        title=title,
        manuscript_type="conference_paper",
        template_id="cvpr2025",
    )


def _service(session: AsyncSession, tmp_path: Path) -> PaperStudioService:
    return PaperStudioService(
        paper_repository=PaperRepository(session),
        document_repository=DocumentRepository(session),
        adapter=PaperOrchestraAdapter(
            paper_orchestra_path=tmp_path / "upstream",
            templates_base_path=tmp_path / "templates",
        ),
        input_builder=PaperInputBuilder(document_repository=DocumentRepository(session)),
        storage_base_path=tmp_path / "papers",
    )


@pytest.fixture
async def seeded(db_engine: AsyncEngine) -> dict[str, Any]:
    """Two projects, each with one paper that has a note source."""
    async with sessions(db_engine)() as session:
        repo = PaperRepository(session)
        owner_a, project_a = await _user_and_project(session, "a")
        owner_b, project_b = await _user_and_project(session, "b")
        paper_a = await _paper(repo, project_a, owner_a, "A")
        paper_b = await _paper(repo, project_b, owner_b, "B")
        for paper in (paper_a, paper_b):
            await repo.create_input_source(
                paper_id=paper.id,
                source_type="user_input",
                source_id=None,
                source_name="note",
                source_metadata={"text": "x"},
            )
        await session.commit()
        return {
            "project_a": project_a.id,
            "project_b": project_b.id,
            "paper_a": paper_a.id,
            "paper_b": paper_b.id,
        }


# ---------------------------------------------------------------------------
# Tenant scoping
# ---------------------------------------------------------------------------


async def test_scoped_lookups_do_not_cross_projects(
    db_engine: AsyncEngine, seeded: dict[str, Any]
) -> None:
    async with sessions(db_engine)() as session:
        repo = PaperRepository(session)

        own = await repo.get_paper_by_id(seeded["paper_a"], project_id=seeded["project_a"])
        crossed = await repo.get_paper_by_id(seeded["paper_a"], project_id=seeded["project_b"])
        crossed_full = await repo.get_paper_with_relations(
            seeded["paper_a"], project_id=seeded["project_b"]
        )
        listed = await repo.list_papers_for_project(project_id=seeded["project_a"])

    assert own is not None
    assert crossed is None
    assert crossed_full is None
    assert [p.id for p in listed] == [seeded["paper_a"]]


# ---------------------------------------------------------------------------
# One active job per paper
# ---------------------------------------------------------------------------


async def test_concurrent_generation_requests_cannot_both_queue_a_job(
    db_engine: AsyncEngine,
    seeded: dict[str, Any],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Forces the bad interleaving: the first request pauses between checking for an
    active job and inserting one, while the second runs its own check. Without a lock
    both see "no active job" and a second paid run is queued."""
    original = PaperRepository.create_job
    first_is_inside = asyncio.Event()

    async def slow_create_job(self: PaperRepository, **kwargs: Any) -> PaperJob:
        if not first_is_inside.is_set():
            first_is_inside.set()
            await asyncio.sleep(0.4)
        return await original(self, **kwargs)

    monkeypatch.setattr(PaperRepository, "create_job", slow_create_job)

    async def request() -> str:
        async with sessions(db_engine)() as session:
            paper = await PaperRepository(session).get_by_id(seeded["paper_a"])
            assert paper is not None
            try:
                await _service(session, tmp_path).initiate_generation(paper=paper)
            except ConflictError:
                await session.rollback()
                return "conflict"
            await session.commit()
            return "queued"

    first = asyncio.create_task(request())
    await first_is_inside.wait()
    second = asyncio.create_task(request())
    outcomes = sorted([await first, await second])

    assert outcomes == ["conflict", "queued"]
    async with sessions(db_engine)() as session:
        jobs = await session.scalar(
            select(func.count()).select_from(PaperJob).where(PaperJob.paper_id == seeded["paper_a"])
        )
    assert jobs == 1


async def test_different_papers_can_queue_at_the_same_time(
    db_engine: AsyncEngine, seeded: dict[str, Any], tmp_path: Path
) -> None:
    """The lock is per paper: one paper's request must not wait on another's."""

    async def request(paper_id: uuid.UUID) -> str:
        async with sessions(db_engine)() as session:
            paper = await PaperRepository(session).get_by_id(paper_id)
            assert paper is not None
            await _service(session, tmp_path).initiate_generation(paper=paper)
            await session.commit()
            return "queued"

    results = list(
        await asyncio.wait_for(
            asyncio.gather(request(seeded["paper_a"]), request(seeded["paper_b"])), timeout=10
        )
    )

    assert results == ["queued", "queued"]


# ---------------------------------------------------------------------------
# The work queue
# ---------------------------------------------------------------------------


async def _queue(db_engine: AsyncEngine, paper_id: uuid.UUID, count: int = 1) -> list[uuid.UUID]:
    ids = []
    async with sessions(db_engine)() as session:
        repo = PaperRepository(session)
        for _ in range(count):
            ids.append((await repo.create_job(paper_id=paper_id)).id)
            await asyncio.sleep(0.01)  # distinct created_at, so ordering is defined
        await session.commit()
    return ids


async def test_queued_jobs_come_out_oldest_first(
    db_engine: AsyncEngine, seeded: dict[str, Any]
) -> None:
    ids = await _queue(db_engine, seeded["paper_a"], count=3)

    async with sessions(db_engine)() as session:
        jobs = await PaperRepository(session).get_queued_jobs(limit=10)

    assert [j.id for j in jobs] == ids


async def test_a_job_another_worker_is_claiming_is_skipped_not_waited_on(
    db_engine: AsyncEngine, seeded: dict[str, Any]
) -> None:
    ids = await _queue(db_engine, seeded["paper_a"], count=2)

    async with sessions(db_engine)() as first, sessions(db_engine)() as second:
        claimed_by_first = await PaperRepository(first).get_queued_jobs(limit=1)
        # The first transaction is still open, holding its row lock.
        claimed_by_second = await asyncio.wait_for(
            PaperRepository(second).get_queued_jobs(limit=1), timeout=5
        )

    assert [j.id for j in claimed_by_first] == [ids[0]]
    assert [j.id for j in claimed_by_second] == [ids[1]], "must take the next job, not block"


async def test_stale_jobs_are_running_jobs_with_an_expired_or_missing_lease(
    db_engine: AsyncEngine, seeded: dict[str, Any]
) -> None:
    now = datetime.now(UTC)
    async with sessions(db_engine)() as session:
        repo = PaperRepository(session)
        paper = seeded["paper_a"]

        def job(status: str, lease: datetime | None) -> PaperJob:
            return PaperJob(
                paper_id=paper, status=status, attempt_count=1, worker_lease_expires_at=lease
            )

        cases = {
            "expired": job("generating", now - timedelta(minutes=1)),
            "no-lease": job("preparing", None),
            "live": job("generating", now + timedelta(minutes=30)),
            "queued": job("queued", None),
            "done": job("completed", now - timedelta(hours=1)),
            "failed": job("failed", None),
        }
        for entry in cases.values():
            session.add(entry)
        await session.flush()

        stale = {j.id for j in await repo.get_stale_jobs()}

    assert stale == {cases["expired"].id, cases["no-lease"].id}


async def test_active_job_detection_covers_every_running_state(
    db_engine: AsyncEngine, seeded: dict[str, Any]
) -> None:
    async with sessions(db_engine)() as session:
        repo = PaperRepository(session)
        verdicts = {}
        for status in (
            "queued",
            "preparing",
            "generating",
            "validating",
            "compiling",
            "cancelling",
            "completed",
            "failed",
            "cancelled",
        ):
            job = await repo.create_job(paper_id=seeded["paper_a"])
            await repo.update_job(job, status=status)
            verdicts[status] = await repo.has_active_job(seeded["paper_a"])
            await repo.update_job(job, status="cancelled")

    assert verdicts == {
        "queued": True,
        "preparing": True,
        "generating": True,
        "validating": True,
        "compiling": True,
        "cancelling": True,
        "completed": False,
        "failed": False,
        "cancelled": False,
    }


# ---------------------------------------------------------------------------
# Constraints and cascades
# ---------------------------------------------------------------------------


async def test_two_versions_cannot_share_a_number(
    db_engine: AsyncEngine, seeded: dict[str, Any]
) -> None:
    async with sessions(db_engine)() as session:
        repo = PaperRepository(session)
        await repo.create_version(paper_id=seeded["paper_a"], version_number=1)
        with pytest.raises(IntegrityError):
            await repo.create_version(paper_id=seeded["paper_a"], version_number=1)


async def test_the_same_version_number_is_fine_on_another_paper(
    db_engine: AsyncEngine, seeded: dict[str, Any]
) -> None:
    async with sessions(db_engine)() as session:
        repo = PaperRepository(session)
        await repo.create_version(paper_id=seeded["paper_a"], version_number=1)
        other = await repo.create_version(paper_id=seeded["paper_b"], version_number=1)

    assert other.version_number == 1


async def test_deleting_a_project_removes_every_paper_table_row(
    db_engine: AsyncEngine, seeded: dict[str, Any]
) -> None:
    async with sessions(db_engine)() as session:
        repo = PaperRepository(session)
        paper = seeded["paper_a"]
        version = await repo.create_version(paper_id=paper, version_number=1)
        await repo.create_job(paper_id=paper)
        await repo.create_artifact(
            paper_id=paper,
            version_id=version.id,
            artifact_type="compiled_pdf",
            storage_key=f"{paper}/x.pdf",
            filename="x.pdf",
            mime_type="application/pdf",
            file_size_bytes=1,
        )
        await repo.create_reference(
            paper_id=paper,
            version_id=version.id,
            citation_key="k",
            title="T",
        )
        await session.commit()

    async with sessions(db_engine)() as session:
        project = await session.get(Project, seeded["project_a"])
        assert project is not None
        await session.delete(project)
        await session.commit()

    async with sessions(db_engine)() as session:
        for model in (PaperJob, PaperVersion, PaperArtifact, PaperReference, PaperInputSource):
            remaining = await session.scalar(
                select(func.count()).select_from(model).where(model.paper_id == seeded["paper_a"])
            )
            assert remaining == 0, model.__name__
        assert await session.get(Paper, seeded["paper_a"]) is None
        assert await session.get(Paper, seeded["paper_b"]) is not None, "other tenant untouched"


async def test_deleting_the_creator_keeps_the_paper(
    db_engine: AsyncEngine, seeded: dict[str, Any]
) -> None:
    """A collaborator who wrote a paper and then left must not take it with them."""
    async with sessions(db_engine)() as session:
        collaborator = User(email="creator@example.com", hashed_password="x", name="C")
        session.add(collaborator)
        await session.flush()
        paper = await PaperRepository(session).create_paper(
            project_id=seeded["project_a"],
            creator_id=collaborator.id,
            title="Written by a collaborator",
            manuscript_type="journal_article",
            template_id="cvpr2025",
        )
        paper_id, collaborator_id = paper.id, collaborator.id
        await session.commit()

    async with sessions(db_engine)() as session:
        await session.execute(text("DELETE FROM users WHERE id = :id"), {"id": collaborator_id})
        await session.commit()

    async with sessions(db_engine)() as session:
        kept = await session.get(Paper, paper_id)
        assert kept is not None
        assert kept.creator_id is None
