"""Paper worker integration (Phase 12, Session 5).

The real worker claims real rows in Postgres and runs the real adapter, which
spawns a stand-in for the upstream CLI as a subprocess. That exercises what the
unit tests could only mock: claiming under concurrency, lease recovery, killing a
running child on cancel or shutdown, artifact storage, and what the API shows
afterwards.
"""

from __future__ import annotations

import asyncio
import hashlib
import inspect
import io
import json
import os
import zipfile
from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID

import pytest
from httpx import AsyncClient
from paper_support import (
    NOTE_BODY,
    PAPER_BODY,
    FakeUpstream,
    auth,
    create_paper,
    create_project,
    get_json,
    ready_paper,
    register,
    sessions,
    with_repo,
)
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.config import Settings
from app.db.models.paper import PaperJob
from app.workers.paper_worker import MAX_ATTEMPTS, PaperWorker

pytestmark = pytest.mark.integration
pytest_plugins = ["paper_fixtures"]


@pytest.fixture
async def worker(paper_settings: Settings, db_engine: AsyncEngine) -> AsyncIterator[PaperWorker]:
    instance = PaperWorker(
        worker_id="test-worker", poll_interval_seconds=1, heartbeat_interval_seconds=0.2
    )
    yield instance
    await instance.engine.dispose()


@pytest.fixture
async def owner(client: AsyncClient) -> str:
    return await register(client, "owner@example.com", "Owner")


@pytest.fixture
async def project_id(client: AsyncClient, owner: str) -> str:
    return await create_project(client, owner)


async def _job(client: AsyncClient, owner: str, job_id: str) -> dict[str, object]:
    response = await get_json(client, f"/jobs/{job_id}", owner)
    assert response.status_code == 200, response.text
    data: dict[str, object] = response.json()["data"]
    return data


async def _paper(client: AsyncClient, owner: str, paper_id: str) -> dict[str, object]:
    data: dict[str, object] = (await get_json(client, f"/papers/{paper_id}", owner)).json()["data"]
    return data


async def _wait_for(
    condition: Callable[[], bool | Awaitable[bool]], *, give_up_after: float = 20.0
) -> None:
    """Poll `condition` (plain or async) until it is true."""
    deadline = asyncio.get_running_loop().time() + give_up_after
    while True:
        value = condition()
        if inspect.isawaitable(value):
            value = await value
        if value:
            return
        if asyncio.get_running_loop().time() > deadline:
            raise AssertionError("condition not reached in time")
        await asyncio.sleep(0.1)


# ---------------------------------------------------------------------------
# A successful run
# ---------------------------------------------------------------------------


async def test_a_queued_job_runs_to_completion_and_stores_its_outputs(
    client: AsyncClient,
    worker: PaperWorker,
    owner: str,
    project_id: str,
    paper_settings: Settings,
) -> None:
    paper_id, job_id = await ready_paper(client, owner, project_id)

    claimed = await worker._run_one()

    assert claimed is True
    job = await _job(client, owner, job_id)
    assert job["status"] == "completed"
    assert job["current_stage"] == "Generation complete"
    assert job["attempt_count"] == 1
    assert job["error_message"] is None
    paper = await _paper(client, owner, paper_id)
    assert paper["status"] == "completed"
    assert paper["current_version"] == 1

    versions = (await get_json(client, f"/papers/{paper_id}/versions", owner)).json()["data"]
    assert [v["version_number"] for v in versions] == [1]
    assert "Generated." in versions[0]["manuscript_content"]

    artifacts = (await get_json(client, f"/papers/{paper_id}/artifacts", owner)).json()["data"]
    by_type = {a["artifact_type"]: a for a in artifacts}
    assert set(by_type) == {"compiled_pdf", "latex_source", "bibtex", "latex_project_zip"}

    pdf = await get_json(client, f"/artifacts/{by_type['compiled_pdf']['id']}/download", owner)
    assert pdf.status_code == 200
    assert pdf.content == b"%PDF-1.4 fake pdf"
    assert by_type["compiled_pdf"]["sha256_checksum"] == hashlib.sha256(pdf.content).hexdigest()
    assert by_type["compiled_pdf"]["file_size_bytes"] == len(pdf.content)

    archive = await get_json(
        client, f"/artifacts/{by_type['latex_project_zip']['id']}/download", owner
    )
    names = zipfile.ZipFile(io.BytesIO(archive.content)).namelist()
    assert "final_paper.pdf" in names
    assert not any(Path(name).is_absolute() or ".." in Path(name).parts for name in names)


async def test_the_upstream_receives_the_papers_text_and_a_safe_command_line(
    client: AsyncClient,
    worker: PaperWorker,
    owner: str,
    project_id: str,
    fake_upstream: FakeUpstream,
) -> None:
    await ready_paper(client, owner, project_id)

    await worker._run_one()

    assert PAPER_BODY["title"] in fake_upstream.read("idea.md")
    assert PAPER_BODY["research_objective"] in fake_upstream.read("idea.md")
    assert NOTE_BODY["source_metadata"]["text"] in fake_upstream.read("log.md")
    argv = json.loads(fake_upstream.read("argv.json"))
    assert argv[argv.index("--use_plotting") + 1] == "false"
    assert argv[argv.index("--latex_template_dir") + 1].endswith("cvpr2025")


async def test_the_upstream_process_does_not_inherit_the_servers_secrets(
    client: AsyncClient,
    worker: PaperWorker,
    owner: str,
    project_id: str,
    fake_upstream: FakeUpstream,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("AEGIS_CANARY_SECRET", "must-not-leak")
    monkeypatch.setenv("JWT_SECRET", "must-not-leak-either")
    await ready_paper(client, owner, project_id)

    await worker._run_one()

    seen = set(json.loads(fake_upstream.read("env.json")))
    assert "AEGIS_CANARY_SECRET" not in seen
    assert "JWT_SECRET" not in seen
    assert "POSTGRES_URL" not in seen
    assert "GEMINI_API_KEY" in seen, "the one credential the upstream needs is passed through"


async def test_a_second_generation_adds_a_version_rather_than_replacing_the_first(
    client: AsyncClient, worker: PaperWorker, owner: str, project_id: str
) -> None:
    paper_id, _ = await ready_paper(client, owner, project_id)
    await worker._run_one()

    again = await client.post(f"/api/v1/papers/{paper_id}/generate", headers=auth(owner))
    assert again.status_code == 202
    await worker._run_one()

    versions = (await get_json(client, f"/papers/{paper_id}/versions", owner)).json()["data"]
    assert [v["version_number"] for v in versions] == [1, 2]
    assert versions[1]["parent_version_id"] == versions[0]["id"]
    assert (await _paper(client, owner, paper_id))["current_version"] == 2


async def test_the_worker_has_nothing_to_do_when_the_queue_is_empty(
    worker: PaperWorker,
) -> None:
    assert await worker._run_one() is False


async def test_jobs_run_oldest_first(
    client: AsyncClient, worker: PaperWorker, owner: str, project_id: str
) -> None:
    _, first = await ready_paper(client, owner, project_id)
    _, second = await ready_paper(client, owner, project_id)

    await worker._run_one()

    assert (await _job(client, owner, first))["status"] == "completed"
    assert (await _job(client, owner, second))["status"] == "queued"


# ---------------------------------------------------------------------------
# Failures
# ---------------------------------------------------------------------------


async def test_an_upstream_crash_fails_the_job_without_leaking_its_output(
    client: AsyncClient,
    worker: PaperWorker,
    owner: str,
    project_id: str,
    fake_upstream: FakeUpstream,
) -> None:
    fake_upstream.set_mode("fail")
    paper_id, job_id = await ready_paper(client, owner, project_id)

    await worker._run_one()

    job = await _job(client, owner, job_id)
    assert job["status"] == "failed"
    assert job["error_type"] == "upstream_error"
    assert "sk-secret" not in json.dumps(job)
    assert "/srv/private" not in json.dumps(job)
    assert (await _paper(client, owner, paper_id))["status"] == "failed"
    artifacts = (await get_json(client, f"/papers/{paper_id}/artifacts", owner)).json()["data"]
    assert artifacts == []

    fake_upstream.set_mode("ok")
    retry = await client.post(f"/api/v1/papers/{paper_id}/generate", headers=auth(owner))
    assert retry.status_code == 202, "a failed paper can be generated again"


async def test_an_upstream_that_exits_cleanly_without_a_pdf_is_a_failure(
    client: AsyncClient,
    worker: PaperWorker,
    owner: str,
    project_id: str,
    fake_upstream: FakeUpstream,
) -> None:
    fake_upstream.set_mode("no_pdf")
    paper_id, job_id = await ready_paper(client, owner, project_id)

    await worker._run_one()

    job = await _job(client, owner, job_id)
    assert job["status"] == "failed"
    assert job["error_type"] == "upstream_error"
    assert (await get_json(client, f"/papers/{paper_id}/versions", owner)).json()["data"] == []


async def test_a_failed_rerun_keeps_the_earlier_good_version_available(
    client: AsyncClient,
    worker: PaperWorker,
    owner: str,
    project_id: str,
    fake_upstream: FakeUpstream,
) -> None:
    paper_id, _ = await ready_paper(client, owner, project_id)
    await worker._run_one()
    fake_upstream.set_mode("fail")
    await client.post(f"/api/v1/papers/{paper_id}/generate", headers=auth(owner))

    await worker._run_one()

    paper = await _paper(client, owner, paper_id)
    assert paper["status"] == "completed", "an earlier success is not erased by a later failure"
    assert paper["current_version"] == 1


async def test_missing_credentials_fail_the_job_as_not_configured(
    client: AsyncClient,
    worker: PaperWorker,
    owner: str,
    project_id: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("GEMINI_API_KEY")
    monkeypatch.delenv("VERTEX_AI_PROJECT", raising=False)
    _, job_id = await ready_paper(client, owner, project_id)

    await worker._run_one()

    job = await _job(client, owner, job_id)
    assert job["status"] == "failed"
    assert job["error_type"] == "not_configured"
    assert job["error_message"] == "Paper generation is not configured on this server."


# ---------------------------------------------------------------------------
# Cancellation and shutdown
# ---------------------------------------------------------------------------


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


async def test_cancelling_a_running_job_kills_the_upstream_process(
    client: AsyncClient,
    worker: PaperWorker,
    owner: str,
    project_id: str,
    fake_upstream: FakeUpstream,
) -> None:
    """A cancelled run must stop spending API credit, not merely be hidden."""
    fake_upstream.set_mode("slow")
    paper_id, job_id = await ready_paper(client, owner, project_id)
    run = asyncio.create_task(worker._run_one())

    await _wait_for(lambda: fake_upstream.exists("started"))
    pid = int(fake_upstream.read("pid.txt"))
    assert _alive(pid)
    assert (await _job(client, owner, job_id))["status"] == "generating"

    cancel = await client.post(f"/api/v1/jobs/{job_id}/cancel", headers=auth(owner))
    assert cancel.status_code == 200
    await asyncio.wait_for(run, timeout=20)

    job = await _job(client, owner, job_id)
    assert job["status"] == "cancelled"
    assert job["current_stage"] == "Cancelled"
    assert (await _paper(client, owner, paper_id))["status"] == "draft"
    await _wait_for(lambda: not _alive(pid), give_up_after=5)
    artifacts = (await get_json(client, f"/papers/{paper_id}/artifacts", owner)).json()["data"]
    assert artifacts == []


async def test_shutting_down_mid_run_hands_the_job_back_and_kills_the_child(
    client: AsyncClient,
    worker: PaperWorker,
    owner: str,
    project_id: str,
    fake_upstream: FakeUpstream,
) -> None:
    fake_upstream.set_mode("slow")
    paper_id, job_id = await ready_paper(client, owner, project_id)
    run = asyncio.create_task(worker._run_one())
    await _wait_for(lambda: fake_upstream.exists("started"))
    pid = int(fake_upstream.read("pid.txt"))

    run.cancel()
    with pytest.raises(asyncio.CancelledError):
        await run

    job = await _job(client, owner, job_id)
    assert job["status"] == "queued", "another worker can pick it up"
    assert (await _paper(client, owner, paper_id))["status"] == "queued"
    await _wait_for(lambda: not _alive(pid), give_up_after=5)


async def test_a_job_cancelled_before_it_was_claimed_is_not_run(
    client: AsyncClient,
    db_engine: AsyncEngine,
    worker: PaperWorker,
    owner: str,
    project_id: str,
    fake_upstream: FakeUpstream,
) -> None:
    """Cancellation requested while queued but not yet flagged cancelled (a race
    with the API) must still stop the run before it starts."""
    paper_id, job_id = await ready_paper(client, owner, project_id)

    async def flag(repo):  # type: ignore[no-untyped-def]
        job = await repo.get_job_unscoped(UUID(job_id))
        await repo.update_job(job, cancellation_requested=True)

    await with_repo(db_engine, flag)

    assert await worker._run_one() is False

    assert (await _job(client, owner, job_id))["status"] == "cancelled"
    assert (await _paper(client, owner, paper_id))["status"] == "draft"
    assert not fake_upstream.exists("argv.json"), "the upstream must never have been started"


# ---------------------------------------------------------------------------
# Concurrency and crash recovery
# ---------------------------------------------------------------------------


async def test_two_workers_never_run_the_same_job(
    client: AsyncClient,
    paper_settings: Settings,
    db_engine: AsyncEngine,
    owner: str,
    project_id: str,
    fake_upstream: FakeUpstream,
) -> None:
    await ready_paper(client, owner, project_id)
    first = PaperWorker(worker_id="w1", heartbeat_interval_seconds=0.2)
    second = PaperWorker(worker_id="w2", heartbeat_interval_seconds=0.2)
    try:
        results = await asyncio.gather(first._run_one(), second._run_one())
    finally:
        await first.engine.dispose()
        await second.engine.dispose()

    assert sorted(results) == [False, True]
    assert fake_upstream.exists("argv.json")


async def test_a_job_whose_worker_died_is_requeued_and_then_completed(
    client: AsyncClient,
    db_engine: AsyncEngine,
    worker: PaperWorker,
    owner: str,
    project_id: str,
) -> None:
    paper_id, job_id = await ready_paper(client, owner, project_id)
    await _simulate_dead_worker(db_engine, job_id, attempts=1)

    await worker._recover_stale_jobs()

    job = await _job(client, owner, job_id)
    assert job["status"] == "queued"
    assert job["error_type"] == "worker_timeout"
    assert (await _paper(client, owner, paper_id))["status"] == "queued"

    assert await worker._run_one() is True
    finished = await _job(client, owner, job_id)
    assert finished["status"] == "completed"
    assert finished["attempt_count"] == 2


async def test_a_job_that_keeps_killing_its_worker_is_eventually_failed(
    client: AsyncClient,
    db_engine: AsyncEngine,
    worker: PaperWorker,
    owner: str,
    project_id: str,
) -> None:
    paper_id, job_id = await ready_paper(client, owner, project_id)
    await _simulate_dead_worker(db_engine, job_id, attempts=MAX_ATTEMPTS)

    await worker._recover_stale_jobs()

    job = await _job(client, owner, job_id)
    assert job["status"] == "failed"
    assert job["error_message"] == "Generation was interrupted too many times."
    assert (await _paper(client, owner, paper_id))["status"] == "failed"
    assert await worker._run_one() is False, "a failed job is not retried"


async def test_a_job_with_a_live_lease_is_left_alone(
    client: AsyncClient,
    db_engine: AsyncEngine,
    worker: PaperWorker,
    owner: str,
    project_id: str,
) -> None:
    _, job_id = await ready_paper(client, owner, project_id)
    await _simulate_dead_worker(db_engine, job_id, attempts=1, lease_minutes=+30)

    await worker._recover_stale_jobs()

    assert (await _job(client, owner, job_id))["status"] == "generating"


async def test_running_a_job_extends_its_lease(
    client: AsyncClient,
    db_engine: AsyncEngine,
    worker: PaperWorker,
    owner: str,
    project_id: str,
    fake_upstream: FakeUpstream,
) -> None:
    fake_upstream.set_mode("slow")
    _, job_id = await ready_paper(client, owner, project_id)
    run = asyncio.create_task(worker._run_one())
    await _wait_for(lambda: fake_upstream.exists("started"))

    async def heartbeat_seen() -> bool:
        async with sessions(db_engine)() as session:
            job = await session.get(PaperJob, UUID(job_id))
            assert job is not None
            return job.last_heartbeat_at is not None and job.worker_id == "test-worker"

    await _wait_for(heartbeat_seen)
    await client.post(f"/api/v1/jobs/{job_id}/cancel", headers=auth(owner))
    await asyncio.wait_for(run, timeout=20)


async def _simulate_dead_worker(
    db_engine: AsyncEngine, job_id: str, *, attempts: int, lease_minutes: int = -5
) -> None:
    """Put a job in the state a crashed worker leaves behind."""

    async def apply(repo):  # type: ignore[no-untyped-def]
        job = await repo.get_job_unscoped(UUID(job_id))
        paper = await repo.get_by_id(job.paper_id)
        await repo.update_job(
            job,
            status="generating",
            worker_id="dead-worker",
            worker_lease_expires_at=datetime.now(UTC) + timedelta(minutes=lease_minutes),
            started_at=datetime.now(UTC) - timedelta(minutes=10),
            attempt_count=attempts,
        )
        await repo.update_paper(paper, status="generating")

    await with_repo(db_engine, apply)


async def test_a_paper_other_than_the_workers_own_is_never_touched(
    client: AsyncClient, worker: PaperWorker, owner: str, project_id: str
) -> None:
    """A run updates only the paper its job belongs to."""
    paper_id, job_id = await ready_paper(client, owner, project_id)
    bystander = await create_paper(client, owner, project_id, title="Bystander")

    await worker._run_one()

    assert (await _job(client, owner, job_id))["status"] == "completed"
    assert (await _paper(client, owner, bystander))["status"] == "draft"
    assert (await _paper(client, owner, paper_id))["status"] == "completed"
