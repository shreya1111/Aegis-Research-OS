"""Helpers shared by the Paper Studio integration tests (not a test module)."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, TypeVar
from uuid import UUID

from httpx import AsyncClient, Response
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.db.repositories.paper_repository import PaperRepository

T = TypeVar("T")

PASSWORD = "correct-horse-battery"

PAPER_BODY: dict[str, Any] = {
    "title": "A study of tandem cells",
    "manuscript_type": "conference_paper",
    "template_id": "cvpr2025",
    "research_objective": "Find out whether stacking helps.",
    "methodology_summary": "We stacked two cells.",
}

NOTE_BODY: dict[str, Any] = {
    "source_type": "user_input",
    "source_name": "Lab notes",
    "source_metadata": {"text": "The tandem device reached 31.4% efficiency."},
}


def auth(token: str | None) -> dict[str, str]:
    return {} if token is None else {"Authorization": f"Bearer {token}"}


async def register(client: AsyncClient, email: str, name: str) -> str:
    """Create a user and return an access token."""
    await client.post(
        "/api/v1/auth/register", json={"email": email, "password": PASSWORD, "name": name}
    )
    response = await client.post("/api/v1/auth/login", json={"email": email, "password": PASSWORD})
    return str(response.json()["data"]["access_token"])


async def create_project(client: AsyncClient, token: str, title: str = "Project") -> str:
    response = await client.post("/api/v1/projects", json={"title": title}, headers=auth(token))
    assert response.status_code == 201, response.text
    return str(response.json()["data"]["id"])


async def invite(client: AsyncClient, owner: str, project_id: str, email: str, role: str) -> None:
    response = await client.post(
        f"/api/v1/projects/{project_id}/members",
        json={"email": email, "role": role},
        headers=auth(owner),
    )
    assert response.status_code == 201, response.text


async def create_paper(client: AsyncClient, token: str, project_id: str, **overrides: Any) -> str:
    response = await client.post(
        f"/api/v1/projects/{project_id}/papers",
        json={**PAPER_BODY, **overrides},
        headers=auth(token),
    )
    assert response.status_code == 201, response.text
    return str(response.json()["data"]["id"])


async def add_note(client: AsyncClient, token: str, paper_id: str) -> str:
    response = await client.post(
        f"/api/v1/papers/{paper_id}/input-sources", json=NOTE_BODY, headers=auth(token)
    )
    assert response.status_code == 201, response.text
    return str(response.json()["data"]["id"])


async def queue_generation(client: AsyncClient, token: str, paper_id: str) -> str:
    """Queue a job on a paper that already has a source; returns the job id."""
    response = await client.post(f"/api/v1/papers/{paper_id}/generate", headers=auth(token))
    assert response.status_code == 202, response.text
    return str(response.json()["data"]["id"])


async def ready_paper(client: AsyncClient, token: str, project_id: str) -> tuple[str, str]:
    """A paper with one note source and one queued job: ``(paper_id, job_id)``."""
    paper_id = await create_paper(client, token, project_id)
    await add_note(client, token, paper_id)
    return paper_id, await queue_generation(client, token, paper_id)


async def get_json(client: AsyncClient, path: str, token: str | None) -> Response:
    return await client.get(f"/api/v1{path}", headers=auth(token))


def sessions(db_engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(bind=db_engine, expire_on_commit=False, autoflush=False)


async def seed_artifact(
    db_engine: AsyncEngine,
    *,
    paper_id: str,
    storage_key: str,
    filename: str = "final_paper.pdf",
    mime_type: str = "application/pdf",
) -> str:
    """Insert an artifact row pointing at ``storage_key``; returns its id."""
    async with sessions(db_engine)() as session:
        artifact = await PaperRepository(session).create_artifact(
            paper_id=UUID(paper_id),
            version_id=None,
            artifact_type="compiled_pdf",
            storage_key=storage_key,
            filename=filename,
            mime_type=mime_type,
            file_size_bytes=1,
        )
        await session.commit()
        return str(artifact.id)


async def with_repo(db_engine: AsyncEngine, action: Callable[[PaperRepository], Awaitable[T]]) -> T:
    """Run ``action`` against the repository in its own committed session."""
    async with sessions(db_engine)() as session:
        result = await action(PaperRepository(session))
        await session.commit()
        return result


def write_file(root: Path, key: str, content: bytes) -> Path:
    path = root / key
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    return path


@dataclass(frozen=True)
class FakeUpstream:
    """The stand-in upstream CLI and its working directory."""

    path: Path
    set_mode: Callable[[str], None]

    def read(self, name: str) -> str:
        return (self.path / name).read_text()

    def exists(self, name: str) -> bool:
        return (self.path / name).exists()
