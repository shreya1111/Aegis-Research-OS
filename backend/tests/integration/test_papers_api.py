"""Paper Studio API against a real database (Phase 12, Session 5).

Covers what unit tests cannot: that the HTTP boundary enforces the role matrix,
that one project's papers are invisible to another's members, that the download
route cannot be steered outside the storage root, and that the generate / cancel
lifecycle behaves under real transactions.

Authorisation is asserted per endpoint rather than per role, so adding a route
without a matching row here is a visible omission.
"""

from __future__ import annotations

import asyncio
import os
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import fitz
import pytest
from httpx import AsyncClient
from paper_support import (
    NOTE_BODY,
    PAPER_BODY,
    add_note,
    auth,
    create_paper,
    create_project,
    get_json,
    invite,
    queue_generation,
    ready_paper,
    register,
    seed_artifact,
    sessions,
    write_file,
)
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.config import Settings
from app.db.models.paper import Paper, PaperInputSource, PaperJob

pytestmark = pytest.mark.integration
pytest_plugins = ["paper_fixtures"]


def _pdf(text: str) -> bytes:
    document = fitz.open()
    document.new_page().insert_text((72, 72), text, fontsize=12)
    data = bytes(document.tobytes())
    document.close()
    return data


@dataclass
class World:
    """Two tenants. Project ``project_id`` has four kinds of caller; the
    "other" project belongs to someone who is not a member of the first."""

    tokens: dict[str, str | None]
    project_id: str
    paper_id: str
    job_id: str
    artifact_id: str
    other_project_id: str
    other_paper_id: str
    other_job_id: str
    other_artifact_id: str
    storage_root: Path

    def token(self, role: str) -> str:
        """A signed-in caller's token (not for `anonymous`, which has none)."""
        token = self.tokens[role]
        assert token is not None, role
        return token


@pytest.fixture
async def world(client: AsyncClient, db_engine: AsyncEngine, paper_settings: Settings) -> World:
    owner = await register(client, "owner@example.com", "Owner")
    editor = await register(client, "editor@example.com", "Editor")
    viewer = await register(client, "viewer@example.com", "Viewer")
    outsider = await register(client, "outsider@example.com", "Outsider")

    project_id = await create_project(client, owner, "Shared")
    await invite(client, owner, project_id, "editor@example.com", "editor")
    await invite(client, owner, project_id, "viewer@example.com", "viewer")
    paper_id, job_id = await ready_paper(client, owner, project_id)

    other_project_id = await create_project(client, outsider, "Private")
    other_paper_id, other_job_id = await ready_paper(client, outsider, other_project_id)

    root = Path(paper_settings.paper_storage_path)
    write_file(root, f"{paper_id}/run/final_paper.pdf", b"%PDF mine")
    write_file(root, f"{other_paper_id}/run/final_paper.pdf", b"%PDF theirs")
    artifact_id = await seed_artifact(
        db_engine, paper_id=paper_id, storage_key=f"{paper_id}/run/final_paper.pdf"
    )
    other_artifact_id = await seed_artifact(
        db_engine, paper_id=other_paper_id, storage_key=f"{other_paper_id}/run/final_paper.pdf"
    )

    return World(
        tokens={
            "owner": owner,
            "editor": editor,
            "viewer": viewer,
            "outsider": outsider,
            "anonymous": None,
        },
        project_id=project_id,
        paper_id=paper_id,
        job_id=job_id,
        artifact_id=artifact_id,
        other_project_id=other_project_id,
        other_paper_id=other_paper_id,
        other_job_id=other_job_id,
        other_artifact_id=other_artifact_id,
        storage_root=root,
    )


# ---------------------------------------------------------------------------
# Role matrix
# ---------------------------------------------------------------------------

#: Every read endpoint. Any project member may call these.
READ_ENDPOINTS = [
    "/projects/{project}/papers",
    "/papers/{paper}",
    "/papers/{paper}/full",
    "/papers/{paper}/input-sources",
    "/papers/{paper}/jobs",
    "/papers/{paper}/versions",
    "/papers/{paper}/artifacts",
    "/papers/{paper}/references",
    "/jobs/{job}",
    "/artifacts/{artifact}/download",
]


def _fill(template: str, world: World) -> str:
    return template.format(
        project=world.project_id,
        paper=world.paper_id,
        job=world.job_id,
        artifact=world.artifact_id,
    )


@pytest.mark.parametrize("template", READ_ENDPOINTS)
async def test_reads_are_open_to_members_and_closed_to_everyone_else(
    client: AsyncClient, world: World, template: str
) -> None:
    path = _fill(template, world)

    expected = {"anonymous": 401, "outsider": 404, "viewer": 200, "editor": 200, "owner": 200}
    actual = {
        actor: (await get_json(client, path, token)).status_code
        for actor, token in world.tokens.items()
    }

    assert actual == expected


@dataclass(frozen=True)
class WriteCase:
    name: str
    method: str
    path: str
    body: dict[str, Any] | None
    #: What an editor may get: success, or a business conflict, but never a denial.
    editor_allowed: frozenset[int]


WRITE_CASES = [
    WriteCase("create paper", "POST", "/projects/{project}/papers", PAPER_BODY, frozenset({201})),
    WriteCase("update paper", "PATCH", "/papers/{paper}", {"title": "New"}, frozenset({200})),
    WriteCase(
        "add input source",
        "POST",
        "/papers/{paper}/input-sources",
        NOTE_BODY,
        frozenset({201}),
    ),
    # The paper already has a queued job, so the editor's request is a conflict, not a denial.
    WriteCase("generate", "POST", "/papers/{paper}/generate", None, frozenset({202, 409})),
    WriteCase("cancel job", "POST", "/jobs/{job}/cancel", None, frozenset({200})),
    WriteCase("delete paper", "DELETE", "/papers/{paper}", None, frozenset({200})),
]


@pytest.mark.parametrize("case", WRITE_CASES, ids=lambda case: case.name)
async def test_writes_need_the_editor_role(
    client: AsyncClient, world: World, case: WriteCase
) -> None:
    path = f"/api/v1{_fill(case.path, world)}"

    async def call(token: str | None) -> int:
        response = await client.request(case.method, path, json=case.body, headers=auth(token))
        return response.status_code

    # Denied callers first: a refused request must leave the paper intact for the next.
    assert await call(world.tokens["anonymous"]) == 401
    assert await call(world.token("outsider")) == 404, "a non-member must not learn it exists"
    assert await call(world.token("viewer")) == 403

    assert await call(world.token("editor")) in case.editor_allowed


async def test_a_refused_write_changes_nothing(client: AsyncClient, world: World) -> None:
    before = (await get_json(client, f"/papers/{world.paper_id}", world.token("owner"))).json()
    viewer = world.token("viewer")

    await client.patch(
        f"/api/v1/papers/{world.paper_id}", json={"title": "Hijacked"}, headers=auth(viewer)
    )
    await client.delete(f"/api/v1/papers/{world.paper_id}", headers=auth(viewer))
    await client.post(f"/api/v1/jobs/{world.job_id}/cancel", headers=auth(viewer))

    after = (await get_json(client, f"/papers/{world.paper_id}", world.token("owner"))).json()
    job = (await get_json(client, f"/jobs/{world.job_id}", world.token("owner"))).json()
    assert after == before
    assert job["data"]["status"] == "queued"


async def test_an_invalid_token_is_rejected_like_a_missing_one(
    client: AsyncClient, world: World
) -> None:
    response = await client.get(
        f"/api/v1/papers/{world.paper_id}", headers=auth("not.a.real.token")
    )

    assert response.status_code == 401


async def test_removing_a_member_ends_their_access_at_once(
    client: AsyncClient, world: World
) -> None:
    owner, viewer = world.token("owner"), world.token("viewer")
    assert (await get_json(client, f"/papers/{world.paper_id}", viewer)).status_code == 200

    members = (await get_json(client, f"/projects/{world.project_id}/members", owner)).json()
    membership = next(m for m in members["data"] if m["email"] == "viewer@example.com")
    removed = await client.delete(
        f"/api/v1/projects/{world.project_id}/members/{membership['id']}", headers=auth(owner)
    )
    assert removed.status_code in {200, 204}

    assert (await get_json(client, f"/papers/{world.paper_id}", viewer)).status_code == 404
    download = await get_json(client, f"/artifacts/{world.artifact_id}/download", viewer)
    assert download.status_code == 404


async def test_a_demoted_editor_loses_write_access_at_once(
    client: AsyncClient, world: World
) -> None:
    owner, editor = world.token("owner"), world.token("editor")
    body = {"title": "Edit"}
    first = await client.patch(f"/api/v1/papers/{world.paper_id}", json=body, headers=auth(editor))
    assert first.status_code == 200

    members = (await get_json(client, f"/projects/{world.project_id}/members", owner)).json()
    membership = next(m for m in members["data"] if m["email"] == "editor@example.com")
    demoted = await client.patch(
        f"/api/v1/projects/{world.project_id}/members/{membership['id']}",
        json={"role": "viewer"},
        headers=auth(owner),
    )
    assert demoted.status_code == 200

    again = await client.patch(f"/api/v1/papers/{world.paper_id}", json=body, headers=auth(editor))
    assert again.status_code == 403


# ---------------------------------------------------------------------------
# Tenant isolation
# ---------------------------------------------------------------------------


async def test_another_tenants_resources_look_exactly_like_missing_ones(
    client: AsyncClient, world: World
) -> None:
    """A foreign id must not be distinguishable from one that never existed,
    otherwise the API tells an attacker which ids are real."""
    owner = world.token("owner")
    nowhere = str(uuid.uuid4())
    pairs = [
        (f"/papers/{world.other_paper_id}", f"/papers/{nowhere}"),
        (f"/papers/{world.other_paper_id}/full", f"/papers/{nowhere}/full"),
        (f"/papers/{world.other_paper_id}/jobs", f"/papers/{nowhere}/jobs"),
        (f"/papers/{world.other_paper_id}/artifacts", f"/papers/{nowhere}/artifacts"),
        (f"/papers/{world.other_paper_id}/references", f"/papers/{nowhere}/references"),
        (f"/jobs/{world.other_job_id}", f"/jobs/{nowhere}"),
        (f"/artifacts/{world.other_artifact_id}/download", f"/artifacts/{nowhere}/download"),
        (f"/projects/{world.other_project_id}/papers", f"/projects/{nowhere}/papers"),
    ]

    for foreign, missing in pairs:
        real = await get_json(client, foreign, owner)
        fake = await get_json(client, missing, owner)
        assert real.status_code == fake.status_code == 404, foreign
        assert real.json() == fake.json(), foreign


async def test_writes_to_another_tenants_paper_are_refused_as_not_found(
    client: AsyncClient, world: World
) -> None:
    editor = auth(world.token("editor"))
    other = world.other_paper_id

    responses = [
        await client.patch(f"/api/v1/papers/{other}", json={"title": "x"}, headers=editor),
        await client.post(f"/api/v1/papers/{other}/input-sources", json=NOTE_BODY, headers=editor),
        await client.post(f"/api/v1/papers/{other}/generate", headers=editor),
        await client.post(f"/api/v1/jobs/{world.other_job_id}/cancel", headers=editor),
        await client.delete(f"/api/v1/papers/{other}", headers=editor),
        await client.post(
            f"/api/v1/projects/{world.other_project_id}/papers", json=PAPER_BODY, headers=editor
        ),
    ]

    assert [r.status_code for r in responses] == [404] * len(responses)
    outsider = world.token("outsider")
    job = (await get_json(client, f"/jobs/{world.other_job_id}", outsider)).json()
    assert job["data"]["status"] == "queued", "the other tenant's job must be untouched"
    assert (await get_json(client, f"/papers/{other}", outsider)).status_code == 200


async def test_each_project_lists_only_its_own_papers(client: AsyncClient, world: World) -> None:
    mine = await get_json(client, f"/projects/{world.project_id}/papers", world.token("owner"))
    theirs = await get_json(
        client, f"/projects/{world.other_project_id}/papers", world.token("outsider")
    )

    assert [p["id"] for p in mine.json()["data"]] == [world.paper_id]
    assert [p["id"] for p in theirs.json()["data"]] == [world.other_paper_id]


async def test_a_document_from_another_project_cannot_be_used_as_a_source(
    client: AsyncClient, world: World
) -> None:
    owner, outsider = world.token("owner"), world.token("outsider")
    secret = await client.post(
        f"/api/v1/projects/{world.other_project_id}/documents",
        files={"file": ("secret.pdf", _pdf("the other tenant's secret"), "application/pdf")},
        headers=auth(outsider),
    )
    assert secret.status_code == 201, secret.text
    foreign_document = secret.json()["data"]["id"]

    response = await client.post(
        f"/api/v1/papers/{world.paper_id}/input-sources",
        json={"source_type": "document", "source_id": foreign_document, "source_name": "x"},
        headers=auth(owner),
    )

    assert response.status_code == 404
    sources = (await get_json(client, f"/papers/{world.paper_id}/input-sources", owner)).json()
    assert all(s["source_id"] != foreign_document for s in sources["data"])


async def test_a_document_source_takes_its_name_from_the_document_not_the_caller(
    client: AsyncClient, world: World
) -> None:
    owner = world.token("owner")
    uploaded = await client.post(
        f"/api/v1/projects/{world.project_id}/documents",
        files={"file": ("real-name.pdf", _pdf("my own document"), "application/pdf")},
        headers=auth(owner),
    )
    document_id = uploaded.json()["data"]["id"]

    response = await client.post(
        f"/api/v1/papers/{world.paper_id}/input-sources",
        json={"source_type": "document", "source_id": document_id, "source_name": "spoofed"},
        headers=auth(owner),
    )

    assert response.status_code == 201
    assert response.json()["data"]["source_name"] == "real-name.pdf"


@pytest.mark.parametrize(
    "body",
    [
        {"source_type": "document", "source_name": "no id"},
        {"source_type": "dataset", "source_name": "unsupported"},
        {"source_type": "figure", "source_name": "unsupported"},
        {"source_type": "user_input", "source_name": "n", "source_id": str(uuid.uuid4())},
        {"source_type": "document", "source_id": "not-a-uuid", "source_name": "x"},
    ],
    ids=["document-without-id", "dataset", "figure", "note-with-id", "malformed-id"],
)
async def test_invalid_input_sources_are_rejected(
    client: AsyncClient, world: World, body: dict[str, Any]
) -> None:
    response = await client.post(
        f"/api/v1/papers/{world.paper_id}/input-sources",
        json=body,
        headers=auth(world.token("owner")),
    )

    assert response.status_code == 422, response.text


async def test_an_oversized_note_is_rejected(client: AsyncClient, world: World) -> None:
    response = await client.post(
        f"/api/v1/papers/{world.paper_id}/input-sources",
        json={
            "source_type": "user_input",
            "source_name": "huge",
            "source_metadata": {"text": "x" * 60_000},
        },
        headers=auth(world.token("owner")),
    )

    assert response.status_code == 422


# ---------------------------------------------------------------------------
# Path traversal and untrusted input
# ---------------------------------------------------------------------------


async def test_a_stored_file_downloads_with_its_exact_bytes(
    client: AsyncClient, world: World
) -> None:
    response = await get_json(
        client, f"/artifacts/{world.artifact_id}/download", world.token("viewer")
    )

    assert response.status_code == 200
    assert response.content == b"%PDF mine"
    assert response.headers["content-type"] == "application/pdf"
    assert "final_paper.pdf" in response.headers["content-disposition"]


@pytest.mark.parametrize(
    "key",
    [
        "../outside.txt",
        "../../outside.txt",
        "a/../../outside.txt",
        "/etc/passwd",
        "..",
        "",
        "missing/file.pdf",
    ],
)
async def test_a_storage_key_cannot_point_outside_the_storage_root(
    client: AsyncClient,
    db_engine: AsyncEngine,
    world: World,
    paper_settings: Settings,
    key: str,
) -> None:
    """The key is written by our own code, but a corrupted row or a future bug
    must still not turn the download route into an arbitrary file read."""
    outside = world.storage_root.parent / "outside.txt"
    outside.write_text("SECRET OUTSIDE THE ROOT")
    artifact_id = await seed_artifact(db_engine, paper_id=world.paper_id, storage_key=key)

    response = await get_json(client, f"/artifacts/{artifact_id}/download", world.token("owner"))

    assert response.status_code == 404
    assert b"SECRET" not in response.content


async def test_a_symlink_inside_the_root_cannot_escape_it(
    client: AsyncClient, db_engine: AsyncEngine, world: World
) -> None:
    outside = world.storage_root.parent / "outside.txt"
    outside.write_text("SECRET OUTSIDE THE ROOT")
    link = world.storage_root / world.paper_id / "link.pdf"
    try:
        os.symlink(outside, link)
    except OSError:
        pytest.skip("symlinks are not available here")
    artifact_id = await seed_artifact(
        db_engine, paper_id=world.paper_id, storage_key=f"{world.paper_id}/link.pdf"
    )

    response = await get_json(client, f"/artifacts/{artifact_id}/download", world.token("owner"))

    assert response.status_code == 404
    assert b"SECRET" not in response.content


async def test_one_tenants_artifact_cannot_be_fetched_through_another_papers_id(
    client: AsyncClient, world: World
) -> None:
    response = await get_json(
        client, f"/artifacts/{world.other_artifact_id}/download", world.token("owner")
    )

    assert response.status_code == 404
    assert b"theirs" not in response.content


@pytest.mark.parametrize(
    "template_id",
    ["../../etc", "..", "a/b", "CVPR2025", "cvpr 2025", "-x", "x" * 65, "", "cvpr2025\n"],
)
async def test_unsafe_template_ids_are_refused_on_create_and_update(
    client: AsyncClient, world: World, template_id: str
) -> None:
    owner = auth(world.token("owner"))

    created = await client.post(
        f"/api/v1/projects/{world.project_id}/papers",
        json={**PAPER_BODY, "template_id": template_id},
        headers=owner,
    )
    updated = await client.patch(
        f"/api/v1/papers/{world.paper_id}", json={"template_id": template_id}, headers=owner
    )

    assert created.status_code == 422
    assert updated.status_code == 422


@pytest.mark.parametrize(
    "config",
    [
        {"use_plotting": True},
        {"writer_model_name": "--use_plotting"},
        {"writer_model_name": ""},
        {"writer_model_name": "x" * 101},
        {"writer_model_name": 5},
        {"python_executable": "/bin/sh"},
        {"output_dir": "/etc"},
    ],
    ids=["plotting", "flag-value", "empty", "too-long", "not-a-string", "executable", "output-dir"],
)
async def test_generation_settings_outside_the_whitelist_are_refused(
    client: AsyncClient, world: World, config: dict[str, Any]
) -> None:
    owner = auth(world.token("owner"))
    await client.post(f"/api/v1/jobs/{world.job_id}/cancel", headers=owner)

    response = await client.post(
        f"/api/v1/papers/{world.paper_id}/generate",
        json={"generation_config": config},
        headers=owner,
    )

    assert response.status_code == 422, response.text


async def test_an_accepted_config_is_stored_with_plotting_forced_off(
    client: AsyncClient, db_engine: AsyncEngine, world: World
) -> None:
    owner = auth(world.token("owner"))
    await client.post(f"/api/v1/jobs/{world.job_id}/cancel", headers=owner)

    response = await client.post(
        f"/api/v1/papers/{world.paper_id}/generate",
        json={"generation_config": {"writer_model_name": "gemini-x"}},
        headers=owner,
    )

    assert response.status_code == 202
    async with sessions(db_engine)() as session:
        job = await session.get(PaperJob, uuid.UUID(response.json()["data"]["id"]))
        assert job is not None
        assert job.generation_config == {"writer_model_name": "gemini-x", "use_plotting": False}


@pytest.mark.parametrize("path", ["/papers/not-a-uuid", "/jobs/123", "/artifacts/x/download"])
async def test_malformed_ids_are_a_validation_error_not_a_server_error(
    client: AsyncClient, world: World, path: str
) -> None:
    response = await get_json(client, path, world.token("owner"))

    assert response.status_code == 422


@pytest.mark.parametrize("query", ["limit=0", "limit=201", "offset=-1", "limit=abc"])
async def test_list_bounds_are_enforced(client: AsyncClient, world: World, query: str) -> None:
    response = await get_json(
        client, f"/projects/{world.project_id}/papers?{query}", world.token("owner")
    )

    assert response.status_code == 422


async def test_job_responses_do_not_expose_worker_internals(
    client: AsyncClient, world: World
) -> None:
    job = (await get_json(client, f"/jobs/{world.job_id}", world.token("viewer"))).json()["data"]

    for internal in (
        "worker_id",
        "worker_lease_expires_at",
        "last_heartbeat_at",
        "generation_config",
        "error_details",
        "token_usage",
        "estimated_cost_usd",
    ):
        assert internal not in job, internal


async def test_artifact_responses_do_not_expose_server_paths(
    client: AsyncClient, world: World
) -> None:
    artifacts = (
        await get_json(client, f"/papers/{world.paper_id}/artifacts", world.token("viewer"))
    ).json()["data"]

    assert artifacts, "the seeded artifact should be listed"
    assert all("storage_key" not in artifact for artifact in artifacts)
    assert str(world.storage_root) not in str(artifacts)


# ---------------------------------------------------------------------------
# Lifecycle
# ---------------------------------------------------------------------------


async def test_a_new_paper_starts_as_a_draft_owned_by_its_creator(
    client: AsyncClient, world: World
) -> None:
    editor = world.token("editor")

    paper_id = await create_paper(client, editor, world.project_id, title="Mine")
    paper = (await get_json(client, f"/papers/{paper_id}", editor)).json()["data"]

    assert paper["status"] == "draft"
    assert paper["title"] == "Mine"
    assert paper["is_approved"] is False
    assert paper["project_id"] == world.project_id
    versions = (await get_json(client, f"/papers/{paper_id}/versions", editor)).json()["data"]
    assert versions == [], "nothing is generated until a job runs"


async def test_approval_and_status_cannot_be_set_through_update(
    client: AsyncClient, world: World
) -> None:
    owner = auth(world.token("owner"))
    before = (await get_json(client, f"/papers/{world.paper_id}", world.token("owner"))).json()
    version_before = before["data"]["current_version"]

    response = await client.patch(
        f"/api/v1/papers/{world.paper_id}",
        json={"title": "Edited", "is_approved": True, "status": "approved", "current_version": 9},
        headers=owner,
    )

    assert response.status_code == 200
    paper = response.json()["data"]
    assert paper["title"] == "Edited"
    assert paper["is_approved"] is False
    assert paper["status"] == "queued"
    assert paper["current_version"] == version_before


async def test_generating_without_a_source_is_refused(client: AsyncClient, world: World) -> None:
    owner = world.token("owner")
    empty = await create_paper(client, owner, world.project_id)

    response = await client.post(f"/api/v1/papers/{empty}/generate", headers=auth(owner))

    assert response.status_code == 422
    assert (await get_json(client, f"/papers/{empty}/jobs", owner)).json()["data"] == []


async def test_a_second_job_is_refused_while_one_is_active(
    client: AsyncClient, world: World
) -> None:
    response = await client.post(
        f"/api/v1/papers/{world.paper_id}/generate", headers=auth(world.token("owner"))
    )

    assert response.status_code == 409


async def test_cancelling_a_queued_job_returns_the_paper_to_draft_and_allows_a_new_run(
    client: AsyncClient, world: World
) -> None:
    owner = world.token("owner")

    cancelled = await client.post(f"/api/v1/jobs/{world.job_id}/cancel", headers=auth(owner))

    assert cancelled.status_code == 200
    assert cancelled.json()["data"]["status"] == "cancelled"
    paper = (await get_json(client, f"/papers/{world.paper_id}", owner)).json()["data"]
    assert paper["status"] == "draft"

    again = await client.post(f"/api/v1/papers/{world.paper_id}/generate", headers=auth(owner))
    assert again.status_code == 202
    assert again.json()["data"]["id"] != world.job_id


async def test_a_finished_job_cannot_be_cancelled_again(client: AsyncClient, world: World) -> None:
    owner = auth(world.token("owner"))
    await client.post(f"/api/v1/jobs/{world.job_id}/cancel", headers=owner)

    response = await client.post(f"/api/v1/jobs/{world.job_id}/cancel", headers=owner)

    assert response.status_code == 409


async def test_concurrent_generate_requests_queue_exactly_one_job(
    client: AsyncClient, db_engine: AsyncEngine, world: World
) -> None:
    """Two clicks, or two tabs, must not start two paid generation runs."""
    owner = world.token("owner")
    await client.post(f"/api/v1/jobs/{world.job_id}/cancel", headers=auth(owner))

    responses = await asyncio.gather(
        *[
            client.post(f"/api/v1/papers/{world.paper_id}/generate", headers=auth(owner))
            for _ in range(5)
        ]
    )

    assert sorted(r.status_code for r in responses) == [202, 409, 409, 409, 409]
    async with sessions(db_engine)() as session:
        active = await session.scalar(
            select(func.count())
            .select_from(PaperJob)
            .where(PaperJob.paper_id == uuid.UUID(world.paper_id), PaperJob.status == "queued")
        )
    assert active == 1


async def test_deleting_a_paper_removes_its_rows_and_its_files(
    client: AsyncClient, db_engine: AsyncEngine, world: World
) -> None:
    owner = world.token("owner")
    folder = world.storage_root / world.paper_id
    assert folder.exists()

    deleted = await client.delete(f"/api/v1/papers/{world.paper_id}", headers=auth(owner))

    assert deleted.status_code == 200
    assert (await get_json(client, f"/papers/{world.paper_id}", owner)).status_code == 404
    assert not folder.exists(), "stored artifacts must not outlive the paper"
    paper_uuid = uuid.UUID(world.paper_id)
    async with sessions(db_engine)() as session:
        for model in (PaperJob, PaperInputSource):
            remaining = await session.scalar(
                select(func.count()).select_from(model).where(model.paper_id == paper_uuid)
            )
            assert remaining == 0, model.__name__
        assert await session.get(Paper, paper_uuid) is None
    other = await get_json(client, f"/papers/{world.other_paper_id}", world.token("outsider"))
    assert other.status_code == 200, "another tenant's paper must be unaffected"
    assert (world.storage_root / world.other_paper_id).exists()


async def test_deleting_a_project_removes_its_papers_and_their_files(
    client: AsyncClient, db_engine: AsyncEngine, world: World
) -> None:
    owner = world.token("owner")
    folder = world.storage_root / world.paper_id
    assert folder.exists()

    deleted = await client.delete(f"/api/v1/projects/{world.project_id}", headers=auth(owner))

    assert deleted.status_code == 200
    async with sessions(db_engine)() as session:
        assert await session.get(Paper, uuid.UUID(world.paper_id)) is None
    assert not folder.exists(), "a deleted project must not leave its manuscripts on disk"
    assert (world.storage_root / world.other_paper_id).exists()


async def test_status_filter_narrows_the_list(client: AsyncClient, world: World) -> None:
    owner = world.token("owner")
    await create_paper(client, owner, world.project_id, title="Still a draft")

    queued = await get_json(client, f"/projects/{world.project_id}/papers?status=queued", owner)
    drafts = await get_json(client, f"/projects/{world.project_id}/papers?status=draft", owner)

    assert [p["id"] for p in queued.json()["data"]] == [world.paper_id]
    assert [p["title"] for p in drafts.json()["data"]] == ["Still a draft"]


async def test_note_sources_round_trip_verbatim(client: AsyncClient, world: World) -> None:
    owner = world.token("owner")
    paper_id = await create_paper(client, owner, world.project_id)
    await add_note(client, owner, paper_id)
    await queue_generation(client, owner, paper_id)

    sources = (await get_json(client, f"/papers/{paper_id}/input-sources", owner)).json()["data"]
    filtered = (
        await get_json(client, f"/papers/{paper_id}/input-sources?source_type=document", owner)
    ).json()["data"]

    assert [s["source_metadata"]["text"] for s in sources] == [NOTE_BODY["source_metadata"]["text"]]
    assert filtered == []
