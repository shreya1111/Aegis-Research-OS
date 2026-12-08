"""Integration tests for the Phase 1-4 audit fixes.

Real database, real ingestion (including the embedding model); only the LLM is a
scripted fake. Each test pins a behaviour the audit found missing or broken:
project update, document dedupe/signature/retry, failure recording, the chunk
viewer, section filtering, citation integrity, chat history and streaming.
"""

from __future__ import annotations

import io
import json
import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path

import fitz
import pytest
from docx import Document as DocxDocument
from fastapi import FastAPI
from httpx import AsyncClient, Response
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker

from app.api.deps import get_llm_provider_dep
from app.core.config import Settings
from app.core.errors import LLMProviderError
from app.core.llm.provider import LLMResponse, Message, ModelTier
from app.db.models.document import Document, DocumentStatus
from app.services.ingestion import runner
from app.services.ingestion.runner import mark_document_failed, recover_interrupted_documents
from app.services.rag_service import NO_SOURCES_ANSWER

pytestmark = pytest.mark.integration

PASSWORD = "correct-horse-battery"


# --------------------------------------------------------------------------- helpers


async def _user(client: AsyncClient, email: str) -> dict[str, str]:
    await client.post(
        "/api/v1/auth/register", json={"email": email, "password": PASSWORD, "name": email}
    )
    response = await client.post("/api/v1/auth/login", json={"email": email, "password": PASSWORD})
    return {"Authorization": f"Bearer {response.json()['data']['access_token']}"}


async def _project(client: AsyncClient, headers: dict[str, str], title: str = "P") -> str:
    response = await client.post(
        "/api/v1/projects", json={"title": title, "description": "d"}, headers=headers
    )
    return str(response.json()["data"]["id"])


async def _invite(
    client: AsyncClient, owner: dict[str, str], project_id: str, email: str, role: str
) -> None:
    response = await client.post(
        f"/api/v1/projects/{project_id}/members",
        json={"email": email, "role": role},
        headers=owner,
    )
    assert response.status_code == 201, response.text


def _pdf(text: str) -> bytes:
    doc = fitz.open()
    page = doc.new_page()
    page.insert_text((72, 72), text, fontsize=12)
    data = bytes(doc.tobytes())
    doc.close()
    return data


def _docx() -> bytes:
    document = DocxDocument()
    document.add_heading("Introduction", level=1)
    document.add_paragraph("Cats are small carnivorous mammals often kept as household pets. " * 3)
    document.add_heading("Methods", level=1)
    document.add_paragraph(
        "We trained the network with stochastic gradient descent and a cosine learning rate "
        "schedule on eight accelerators for ninety epochs. " * 3
    )
    buffer = io.BytesIO()
    document.save(buffer)
    return buffer.getvalue()


PDF_MIME = "application/pdf"
DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


async def _upload(
    client: AsyncClient,
    headers: dict[str, str],
    project_id: str,
    *,
    name: str,
    content: bytes,
    mime: str = PDF_MIME,
) -> Response:
    return await client.post(
        f"/api/v1/projects/{project_id}/documents",
        files={"file": (name, content, mime)},
        headers=headers,
    )


async def _get_document(client: AsyncClient, headers: dict[str, str], document_id: str) -> dict:  # type: ignore[type-arg]
    response = await client.get(f"/api/v1/documents/{document_id}", headers=headers)
    assert response.status_code == 200
    return response.json()["data"]  # type: ignore[no-any-return]


class ScriptedLLM:
    """Replies with a function of the prompt, recording every call."""

    def __init__(self, reply: Callable[[list[Message]], str | Exception] | None = None) -> None:
        self.calls: list[list[Message]] = []
        self._reply = reply or self._cite_first_source

    @staticmethod
    def _cite_first_source(messages: list[Message]) -> str:
        context = messages[1].content if len(messages) > 1 else ""
        start = context.find("[Doc")
        marker = context[start : context.find("]", start) + 1] if start >= 0 else ""
        return f"The documents describe this {marker}."

    async def complete(
        self,
        messages: list[Message],
        model_tier: ModelTier,
        max_tokens: int,
        tools: list[dict[str, object]] | None = None,
    ) -> LLMResponse:
        self.calls.append(list(messages))
        text = self._reply(messages)
        if isinstance(text, Exception):
            raise text
        return LLMResponse(
            text=text, tokens_in=5, tokens_out=5, model_used="fake", estimated_cost_usd=0.0
        )


def _use_llm(app: FastAPI, llm: ScriptedLLM) -> ScriptedLLM:
    app.dependency_overrides[get_llm_provider_dep] = lambda: llm
    return llm


# --------------------------------------------------------------------------- Phase 1


class TestProjectUpdate:
    async def test_owner_can_rename_and_describe(self, client: AsyncClient) -> None:
        owner = await _user(client, "owner@example.com")
        project_id = await _project(client, owner)

        response = await client.patch(
            f"/api/v1/projects/{project_id}",
            json={"title": "Renamed", "description": "New text"},
            headers=owner,
        )

        assert response.status_code == 200
        data = response.json()["data"]
        assert (data["title"], data["description"], data["role"]) == (
            "Renamed",
            "New text",
            "owner",
        )
        fetched = await client.get(f"/api/v1/projects/{project_id}", headers=owner)
        assert fetched.json()["data"]["title"] == "Renamed"

    async def test_explicit_null_clears_the_description_but_omission_keeps_it(
        self, client: AsyncClient
    ) -> None:
        owner = await _user(client, "owner@example.com")
        project_id = await _project(client, owner)

        kept = await client.patch(
            f"/api/v1/projects/{project_id}", json={"title": "Only title"}, headers=owner
        )
        cleared = await client.patch(
            f"/api/v1/projects/{project_id}", json={"description": None}, headers=owner
        )

        assert kept.json()["data"]["description"] == "d"
        assert cleared.json()["data"]["description"] is None
        assert cleared.json()["data"]["title"] == "Only title"

    @pytest.mark.parametrize("payload", [{}, {"title": ""}, {"title": None}, {"title": "x" * 201}])
    async def test_invalid_payloads_are_rejected(
        self, client: AsyncClient, payload: dict[str, object]
    ) -> None:
        owner = await _user(client, "owner@example.com")
        project_id = await _project(client, owner)

        response = await client.patch(f"/api/v1/projects/{project_id}", json=payload, headers=owner)

        assert response.status_code == 422

    async def test_only_the_owner_may_update(self, client: AsyncClient) -> None:
        owner = await _user(client, "owner@example.com")
        editor = await _user(client, "editor@example.com")
        outsider = await _user(client, "outsider@example.com")
        project_id = await _project(client, owner)
        await _invite(client, owner, project_id, "editor@example.com", "editor")

        as_editor = await client.patch(
            f"/api/v1/projects/{project_id}", json={"title": "Nope"}, headers=editor
        )
        as_outsider = await client.patch(
            f"/api/v1/projects/{project_id}", json={"title": "Nope"}, headers=outsider
        )

        assert as_editor.status_code == 403
        assert as_outsider.status_code == 404
        fetched = await client.get(f"/api/v1/projects/{project_id}", headers=owner)
        assert fetched.json()["data"]["title"] == "P"

    async def test_unauthenticated_update_is_refused(self, client: AsyncClient) -> None:
        response = await client.patch(f"/api/v1/projects/{uuid.uuid4()}", json={"title": "x"})

        assert response.status_code == 401


# --------------------------------------------------------------------------- Phase 3


class TestUploadValidation:
    async def test_a_file_that_is_not_what_it_claims_is_rejected(self, client: AsyncClient) -> None:
        owner = await _user(client, "owner@example.com")
        project_id = await _project(client, owner)

        response = await _upload(
            client, owner, project_id, name="report.pdf", content=b"just some plain text"
        )

        assert response.status_code == 400
        assert "do not match" in response.json()["error"]["message"]

    async def test_an_identical_file_cannot_be_uploaded_twice(self, client: AsyncClient) -> None:
        owner = await _user(client, "owner@example.com")
        project_id = await _project(client, owner)
        content = _pdf("The same document, uploaded twice by mistake.")

        first = await _upload(client, owner, project_id, name="a.pdf", content=content)
        second = await _upload(client, owner, project_id, name="renamed.pdf", content=content)

        assert first.status_code == 201
        assert second.status_code == 409
        assert "a.pdf" in second.json()["error"]["message"]
        listing = await client.get(f"/api/v1/projects/{project_id}/documents", headers=owner)
        assert len(listing.json()["data"]) == 1

    async def test_the_same_file_is_allowed_in_another_project_and_after_deleting(
        self, client: AsyncClient
    ) -> None:
        owner = await _user(client, "owner@example.com")
        first_project = await _project(client, owner, "one")
        second_project = await _project(client, owner, "two")
        content = _pdf("A document that two projects both legitimately hold.")

        first = await _upload(client, owner, first_project, name="a.pdf", content=content)
        elsewhere = await _upload(client, owner, second_project, name="a.pdf", content=content)
        await client.delete(f"/api/v1/documents/{first.json()['data']['id']}", headers=owner)
        again = await _upload(client, owner, first_project, name="a.pdf", content=content)

        assert (first.status_code, elsewhere.status_code, again.status_code) == (201, 201, 201)

    async def test_a_windows_path_is_reduced_to_the_file_name(self, client: AsyncClient) -> None:
        owner = await _user(client, "owner@example.com")
        project_id = await _project(client, owner)

        response = await _upload(
            client,
            owner,
            project_id,
            name="C:\\Users\\a\\..\\..\\secret.pdf",
            content=_pdf("Some text to extract."),
        )

        assert response.json()["data"]["filename"] == "secret.pdf"

    async def test_a_viewer_cannot_upload(self, client: AsyncClient) -> None:
        owner = await _user(client, "owner@example.com")
        viewer = await _user(client, "viewer@example.com")
        project_id = await _project(client, owner)
        await _invite(client, owner, project_id, "viewer@example.com", "viewer")

        response = await _upload(client, viewer, project_id, name="a.pdf", content=_pdf("x text"))

        assert response.status_code == 403


class TestIngestionLifecycle:
    async def test_a_valid_upload_becomes_ready_with_a_stored_original(
        self, client: AsyncClient, settings: Settings
    ) -> None:
        owner = await _user(client, "owner@example.com")
        project_id = await _project(client, owner)
        content = _pdf("Neural networks learn representations from data.")

        uploaded = await _upload(client, owner, project_id, name="nn.pdf", content=content)
        document = await _get_document(client, owner, uploaded.json()["data"]["id"])

        assert document["status"] == "ready"
        stored = Path(settings.data_dir) / "documents" / project_id / document["id"]
        assert stored.read_bytes() == content

    async def test_a_corrupt_file_ends_failed_with_a_reason_not_pending(
        self, client: AsyncClient
    ) -> None:
        owner = await _user(client, "owner@example.com")
        project_id = await _project(client, owner)

        uploaded = await _upload(
            client, owner, project_id, name="broken.pdf", content=b"%PDF-1.4\nthis is not a pdf"
        )
        document = await _get_document(client, owner, uploaded.json()["data"]["id"])

        assert document["status"] == "failed"
        assert document["metadata"]["failure_reason"]

    async def test_an_unloadable_embedding_model_fails_the_document(
        self, client: AsyncClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """This used to leave the document ``pending`` forever, with no reason."""

        def offline(*_args: object, **_kwargs: object) -> None:
            raise OSError("cannot reach the model hub")

        monkeypatch.setattr(runner, "get_embedding_service", offline)
        owner = await _user(client, "owner@example.com")
        project_id = await _project(client, owner)

        uploaded = await _upload(
            client, owner, project_id, name="a.pdf", content=_pdf("Plenty of readable text.")
        )
        document = await _get_document(client, owner, uploaded.json()["data"]["id"])

        assert document["status"] == "failed"
        assert "embedding model" in document["metadata"]["failure_reason"]

    async def test_stuck_documents_are_failed_and_finished_ones_are_left_alone(
        self, db_engine: AsyncEngine, client: AsyncClient
    ) -> None:
        owner = await _user(client, "owner@example.com")
        project_id = await _project(client, owner)
        ready = await _upload(
            client, owner, project_id, name="ok.pdf", content=_pdf("A finished document here.")
        )
        ready_id = ready.json()["data"]["id"]
        factory = async_sessionmaker(bind=db_engine, expire_on_commit=False)
        old = datetime.now(UTC) - timedelta(hours=1)
        async with factory() as session:
            for status, name in (
                (DocumentStatus.PENDING, "stuck-pending.pdf"),
                (DocumentStatus.PROCESSING, "stuck-processing.pdf"),
            ):
                session.add(
                    Document(
                        id=uuid.uuid4(),
                        project_id=uuid.UUID(project_id),
                        filename=name,
                        status=status,
                        metadata_={"mime_type": PDF_MIME, "size_bytes": 5},
                        uploaded_at=old,
                    )
                )
            fresh = Document(
                id=uuid.uuid4(),
                project_id=uuid.UUID(project_id),
                filename="just-now.pdf",
                status=DocumentStatus.PROCESSING,
                metadata_={"mime_type": PDF_MIME, "size_bytes": 5},
                uploaded_at=datetime.now(UTC),
            )
            session.add(fresh)
            await session.commit()

        recovered = await recover_interrupted_documents()

        assert recovered == 2
        listing = (
            await client.get(f"/api/v1/projects/{project_id}/documents", headers=owner)
        ).json()["data"]
        by_name = {d["filename"]: d for d in listing}
        assert by_name["stuck-pending.pdf"]["status"] == "failed"
        assert "interrupted" in by_name["stuck-pending.pdf"]["metadata"]["failure_reason"]
        assert by_name["stuck-processing.pdf"]["status"] == "failed"
        assert by_name["just-now.pdf"]["status"] == "processing"  # too recent to be abandoned
        assert by_name["ok.pdf"]["status"] == "ready"
        assert ready_id in {d["id"] for d in listing}

    async def test_marking_failed_never_overwrites_a_ready_document(
        self, client: AsyncClient
    ) -> None:
        owner = await _user(client, "owner@example.com")
        project_id = await _project(client, owner)
        uploaded = await _upload(
            client, owner, project_id, name="ok.pdf", content=_pdf("A finished document here.")
        )
        document_id = uploaded.json()["data"]["id"]

        changed = await mark_document_failed(
            uuid.UUID(document_id), uuid.UUID(project_id), "should not apply"
        )

        assert changed is False
        assert (await _get_document(client, owner, document_id))["status"] == "ready"


class TestRetry:
    async def test_a_failed_document_can_be_retried(self, client: AsyncClient) -> None:
        owner = await _user(client, "owner@example.com")
        project_id = await _project(client, owner)
        uploaded = await _upload(
            client, owner, project_id, name="broken.pdf", content=b"%PDF-1.4\nnot really"
        )
        document_id = uploaded.json()["data"]["id"]
        assert (await _get_document(client, owner, document_id))["status"] == "failed"

        retry = await client.post(f"/api/v1/documents/{document_id}/retry", headers=owner)

        assert retry.status_code == 202
        # Same corrupt bytes, so it fails again, but through a full second run.
        assert (await _get_document(client, owner, document_id))["status"] == "failed"

    async def test_a_ready_document_cannot_be_retried(self, client: AsyncClient) -> None:
        owner = await _user(client, "owner@example.com")
        project_id = await _project(client, owner)
        uploaded = await _upload(
            client, owner, project_id, name="ok.pdf", content=_pdf("A finished document here.")
        )

        retry = await client.post(
            f"/api/v1/documents/{uploaded.json()['data']['id']}/retry", headers=owner
        )

        assert retry.status_code == 409

    async def test_retry_needs_the_stored_original(
        self, client: AsyncClient, settings: Settings
    ) -> None:
        owner = await _user(client, "owner@example.com")
        project_id = await _project(client, owner)
        uploaded = await _upload(
            client, owner, project_id, name="broken.pdf", content=b"%PDF-1.4\nnot really"
        )
        document_id = uploaded.json()["data"]["id"]
        (Path(settings.data_dir) / "documents" / project_id / document_id).unlink()

        retry = await client.post(f"/api/v1/documents/{document_id}/retry", headers=owner)

        assert retry.status_code == 409
        assert "Upload it again" in retry.json()["error"]["message"]

    async def test_viewers_and_strangers_cannot_retry(self, client: AsyncClient) -> None:
        owner = await _user(client, "owner@example.com")
        viewer = await _user(client, "viewer@example.com")
        stranger = await _user(client, "stranger@example.com")
        project_id = await _project(client, owner)
        await _invite(client, owner, project_id, "viewer@example.com", "viewer")
        uploaded = await _upload(
            client, owner, project_id, name="broken.pdf", content=b"%PDF-1.4\nnot really"
        )
        document_id = uploaded.json()["data"]["id"]

        as_viewer = await client.post(f"/api/v1/documents/{document_id}/retry", headers=viewer)
        as_stranger = await client.post(f"/api/v1/documents/{document_id}/retry", headers=stranger)

        assert as_viewer.status_code == 403
        assert as_stranger.status_code == 404


class TestChunkViewer:
    async def _ready_document(
        self, client: AsyncClient, owner: dict[str, str], project_id: str
    ) -> str:
        uploaded = await _upload(
            client,
            owner,
            project_id,
            name="paper.pdf",
            content=_pdf("Gradient descent minimises a loss function iteratively."),
        )
        document_id = str(uploaded.json()["data"]["id"])
        assert (await _get_document(client, owner, document_id))["status"] == "ready"
        return document_id

    async def test_a_member_can_read_the_extracted_text(self, client: AsyncClient) -> None:
        owner = await _user(client, "owner@example.com")
        viewer = await _user(client, "viewer@example.com")
        project_id = await _project(client, owner)
        await _invite(client, owner, project_id, "viewer@example.com", "viewer")
        document_id = await self._ready_document(client, owner, project_id)

        response = await client.get(f"/api/v1/documents/{document_id}/chunks", headers=viewer)

        assert response.status_code == 200
        chunks = response.json()["data"]
        assert chunks and "Gradient descent" in chunks[0]["content"]
        assert chunks[0]["source_ref"]["page_start"] == 1

    async def test_one_chunk_comes_with_its_document_name(self, client: AsyncClient) -> None:
        owner = await _user(client, "owner@example.com")
        project_id = await _project(client, owner)
        document_id = await self._ready_document(client, owner, project_id)
        chunks = (
            await client.get(f"/api/v1/documents/{document_id}/chunks", headers=owner)
        ).json()["data"]

        response = await client.get(f"/api/v1/chunks/{chunks[0]['id']}", headers=owner)

        data = response.json()["data"]
        assert data["document_filename"] == "paper.pdf"
        assert data["document_id"] == document_id

    async def test_another_projects_chunks_are_not_readable(self, client: AsyncClient) -> None:
        owner = await _user(client, "owner@example.com")
        stranger = await _user(client, "stranger@example.com")
        project_id = await _project(client, owner)
        document_id = await self._ready_document(client, owner, project_id)
        chunk_id = (
            await client.get(f"/api/v1/documents/{document_id}/chunks", headers=owner)
        ).json()["data"][0]["id"]

        by_chunk = await client.get(f"/api/v1/chunks/{chunk_id}", headers=stranger)
        by_document = await client.get(f"/api/v1/documents/{document_id}/chunks", headers=stranger)
        missing = await client.get(f"/api/v1/chunks/{uuid.uuid4()}", headers=owner)

        assert by_chunk.status_code == 404
        assert by_document.status_code == 404
        assert missing.status_code == 404

    async def test_chunks_are_paginated(self, client: AsyncClient) -> None:
        owner = await _user(client, "owner@example.com")
        project_id = await _project(client, owner)
        document_id = await self._ready_document(client, owner, project_id)

        beyond = await client.get(
            f"/api/v1/documents/{document_id}/chunks?offset=50&limit=10", headers=owner
        )
        too_big = await client.get(
            f"/api/v1/documents/{document_id}/chunks?limit=500", headers=owner
        )

        assert beyond.json()["data"] == []
        assert too_big.status_code == 422

    async def test_deleting_a_document_removes_its_stored_original(
        self, client: AsyncClient, settings: Settings
    ) -> None:
        owner = await _user(client, "owner@example.com")
        project_id = await _project(client, owner)
        document_id = await self._ready_document(client, owner, project_id)
        stored = Path(settings.data_dir) / "documents" / project_id / document_id
        assert stored.exists()

        await client.delete(f"/api/v1/documents/{document_id}", headers=owner)

        assert not stored.exists()

    async def test_deleting_a_project_removes_all_its_stored_files(
        self, client: AsyncClient, settings: Settings
    ) -> None:
        owner = await _user(client, "owner@example.com")
        project_id = await _project(client, owner)
        await self._ready_document(client, owner, project_id)
        directory = Path(settings.data_dir) / "documents" / project_id
        assert directory.exists()

        await client.delete(f"/api/v1/projects/{project_id}", headers=owner)

        assert not directory.exists()


# --------------------------------------------------------------------------- Phase 4


class TestQueryIntegrity:
    async def test_an_answer_cites_real_chunks_and_the_citation_opens_the_source(
        self, client: AsyncClient, app: FastAPI
    ) -> None:
        _use_llm(app, ScriptedLLM())
        owner = await _user(client, "owner@example.com")
        project_id = await _project(client, owner)
        await _upload(
            client,
            owner,
            project_id,
            name="gd.pdf",
            content=_pdf("Gradient descent minimises a loss function by following the slope."),
        )

        response = await client.post(
            f"/api/v1/projects/{project_id}/query",
            json={"question": "How does gradient descent work?"},
            headers=owner,
        )

        data = response.json()["data"]
        assert data["citation_warning"] is False
        assert data["citations"], "the cited marker should resolve to a retrieved chunk"
        cited = data["citations"][0]
        assert cited["document_filename"] == "gd.pdf"
        opened = await client.get(f"/api/v1/chunks/{cited['chunk_id']}", headers=owner)
        assert "Gradient descent" in opened.json()["data"]["content"]
        retrieved_ids = {source["chunk_id"] for source in data["sources"]}
        assert {c["chunk_id"] for c in data["citations"]} <= retrieved_ids

    async def test_invented_citations_never_reach_the_user(
        self, client: AsyncClient, app: FastAPI
    ) -> None:
        llm = _use_llm(app, ScriptedLLM(lambda _m: "It works [Doc 99, p.7]."))
        owner = await _user(client, "owner@example.com")
        project_id = await _project(client, owner)
        await _upload(
            client, owner, project_id, name="a.pdf", content=_pdf("Some retrievable content here.")
        )

        response = await client.post(
            f"/api/v1/projects/{project_id}/query",
            json={"question": "retrievable content?"},
            headers=owner,
        )

        data = response.json()["data"]
        assert data["citation_warning"] is True
        assert "Doc 99" not in data["answer"]
        assert data["citations"] == []
        assert len(llm.calls) > 1  # it was given the chance to correct itself first

    async def test_with_no_documents_the_model_is_not_asked(
        self, client: AsyncClient, app: FastAPI
    ) -> None:
        llm = _use_llm(app, ScriptedLLM())
        owner = await _user(client, "owner@example.com")
        project_id = await _project(client, owner)

        response = await client.post(
            f"/api/v1/projects/{project_id}/query",
            json={"question": "What is the main finding?"},
            headers=owner,
        )

        assert response.json()["data"]["answer"] == NO_SOURCES_ANSWER
        assert llm.calls == []

    async def test_another_projects_documents_are_never_retrieved(
        self, client: AsyncClient, app: FastAPI
    ) -> None:
        _use_llm(app, ScriptedLLM())
        alice = await _user(client, "alice@example.com")
        bob = await _user(client, "bob@example.com")
        alice_project = await _project(client, alice)
        bob_project = await _project(client, bob)
        await _upload(
            client,
            alice,
            alice_project,
            name="secret.pdf",
            content=_pdf("The launch code is swordfish and must remain confidential."),
        )

        response = await client.post(
            f"/api/v1/projects/{bob_project}/query",
            json={"question": "What is the launch code?"},
            headers=bob,
        )

        data = response.json()["data"]
        assert data["sources"] == []
        assert "swordfish" not in data["answer"]


class TestFilters:
    async def _two_documents(
        self, client: AsyncClient, owner: dict[str, str], project_id: str
    ) -> tuple[str, str]:
        gradient = await _upload(
            client,
            owner,
            project_id,
            name="gradient.pdf",
            content=_pdf("Gradient descent minimises the training loss of the network."),
        )
        cooking = await _upload(
            client,
            owner,
            project_id,
            name="cooking.pdf",
            content=_pdf("Gradient of the sauce thickens as the recipe simmers slowly."),
        )
        return str(gradient.json()["data"]["id"]), str(cooking.json()["data"]["id"])

    async def test_a_document_filter_restricts_the_sources(
        self, client: AsyncClient, app: FastAPI
    ) -> None:
        _use_llm(app, ScriptedLLM())
        owner = await _user(client, "owner@example.com")
        project_id = await _project(client, owner)
        gradient_id, _ = await self._two_documents(client, owner, project_id)

        response = await client.post(
            f"/api/v1/projects/{project_id}/query",
            json={
                "question": "What about the gradient?",
                "filters": {"document_ids": [gradient_id]},
            },
            headers=owner,
        )

        sources = response.json()["data"]["sources"]
        assert sources
        assert {s["document_id"] for s in sources} == {gradient_id}

    async def test_a_date_filter_in_the_past_finds_nothing(
        self, client: AsyncClient, app: FastAPI
    ) -> None:
        _use_llm(app, ScriptedLLM())
        owner = await _user(client, "owner@example.com")
        project_id = await _project(client, owner)
        await self._two_documents(client, owner, project_id)

        response = await client.post(
            f"/api/v1/projects/{project_id}/query",
            json={
                "question": "What about the gradient?",
                "filters": {"uploaded_before": "2000-01-01T00:00:00Z"},
            },
            headers=owner,
        )

        assert response.json()["data"]["sources"] == []

    async def test_a_reversed_date_range_is_rejected(self, client: AsyncClient) -> None:
        owner = await _user(client, "owner@example.com")
        project_id = await _project(client, owner)

        response = await client.post(
            f"/api/v1/projects/{project_id}/query",
            json={
                "question": "anything",
                "filters": {
                    "uploaded_after": "2030-01-01T00:00:00Z",
                    "uploaded_before": "2020-01-01T00:00:00Z",
                },
            },
            headers=owner,
        )

        assert response.status_code == 422

    async def test_a_section_filter_restricts_to_matching_headings(
        self, client: AsyncClient, app: FastAPI
    ) -> None:
        _use_llm(app, ScriptedLLM())
        owner = await _user(client, "owner@example.com")
        project_id = await _project(client, owner)
        await _upload(client, owner, project_id, name="paper.docx", content=_docx(), mime=DOCX_MIME)

        methods = await client.post(
            f"/api/v1/projects/{project_id}/query",
            json={"question": "How was it trained?", "filters": {"section_contains": "method"}},
            headers=owner,
        )
        nothing = await client.post(
            f"/api/v1/projects/{project_id}/query",
            json={"question": "How was it trained?", "filters": {"section_contains": "appendix"}},
            headers=owner,
        )

        method_sources = methods.json()["data"]["sources"]
        assert method_sources
        for source in method_sources:
            headings = [source["source_ref"]["section"], *source["source_ref"].get("sections", [])]
            assert "Methods" in headings
        assert nothing.json()["data"]["sources"] == []

    async def test_a_like_wildcard_in_the_section_term_is_matched_literally(
        self, client: AsyncClient, app: FastAPI
    ) -> None:
        _use_llm(app, ScriptedLLM())
        owner = await _user(client, "owner@example.com")
        project_id = await _project(client, owner)
        await _upload(client, owner, project_id, name="paper.docx", content=_docx(), mime=DOCX_MIME)

        response = await client.post(
            f"/api/v1/projects/{project_id}/query",
            json={"question": "How was it trained?", "filters": {"section_contains": "%"}},
            headers=owner,
        )

        assert response.json()["data"]["sources"] == []  # "%" is not "match everything"

    async def test_docx_answers_cite_sections_not_pages(
        self, client: AsyncClient, app: FastAPI
    ) -> None:
        _use_llm(app, ScriptedLLM())
        owner = await _user(client, "owner@example.com")
        project_id = await _project(client, owner)
        await _upload(client, owner, project_id, name="paper.docx", content=_docx(), mime=DOCX_MIME)

        response = await client.post(
            f"/api/v1/projects/{project_id}/query",
            json={"question": "How was it trained?"},
            headers=owner,
        )

        data = response.json()["data"]
        assert data["citations"][0]["unit"] == "section"
        marker = data["citations"][0]["marker"]
        assert "sec" in marker and "p." not in marker


class TestChatHistory:
    async def test_history_survives_and_is_scoped(self, client: AsyncClient, app: FastAPI) -> None:
        _use_llm(app, ScriptedLLM())
        owner = await _user(client, "owner@example.com")
        stranger = await _user(client, "stranger@example.com")
        project_id = await _project(client, owner)
        await _upload(
            client, owner, project_id, name="a.pdf", content=_pdf("Retrievable text lives here.")
        )

        empty = await client.get(
            f"/api/v1/projects/{project_id}/conversations/current", headers=owner
        )
        await client.post(
            f"/api/v1/projects/{project_id}/query",
            json={"question": "Where does text live?"},
            headers=owner,
        )
        current = await client.get(
            f"/api/v1/projects/{project_id}/conversations/current", headers=owner
        )
        foreign = await client.get(
            f"/api/v1/projects/{project_id}/conversations/current", headers=stranger
        )

        assert empty.json()["data"] == {"conversation": None, "messages": []}
        data = current.json()["data"]
        assert [m["role"] for m in data["messages"]] == ["user", "assistant"]
        assert data["messages"][0]["content"] == "Where does text live?"
        assert data["messages"][1]["citations"]
        assert data["conversation"]["title"] == "Where does text live?"
        assert foreign.status_code == 404

    async def test_opening_the_chat_does_not_create_a_conversation(
        self, client: AsyncClient
    ) -> None:
        owner = await _user(client, "owner@example.com")
        project_id = await _project(client, owner)

        await client.get(f"/api/v1/projects/{project_id}/conversations/current", headers=owner)
        listing = await client.get(f"/api/v1/projects/{project_id}/conversations", headers=owner)

        assert listing.json()["data"] == []

    async def test_a_new_conversation_becomes_the_current_one(
        self, client: AsyncClient, app: FastAPI
    ) -> None:
        _use_llm(app, ScriptedLLM())
        owner = await _user(client, "owner@example.com")
        project_id = await _project(client, owner)
        await _upload(
            client, owner, project_id, name="a.pdf", content=_pdf("Retrievable text lives here.")
        )
        await client.post(
            f"/api/v1/projects/{project_id}/query",
            json={"question": "First question about text?"},
            headers=owner,
        )

        created = await client.post(f"/api/v1/projects/{project_id}/conversations", headers=owner)
        current = await client.get(
            f"/api/v1/projects/{project_id}/conversations/current", headers=owner
        )
        listing = await client.get(f"/api/v1/projects/{project_id}/conversations", headers=owner)

        assert created.status_code == 201
        assert current.json()["data"]["conversation"]["id"] == created.json()["data"]["id"]
        assert current.json()["data"]["messages"] == []
        assert len(listing.json()["data"]) == 2

    async def test_another_projects_conversation_is_not_readable(
        self, client: AsyncClient, app: FastAPI
    ) -> None:
        _use_llm(app, ScriptedLLM())
        alice = await _user(client, "alice@example.com")
        bob = await _user(client, "bob@example.com")
        alice_project = await _project(client, alice)
        bob_project = await _project(client, bob)
        await _upload(
            client, alice, alice_project, name="a.pdf", content=_pdf("Retrievable text lives here.")
        )
        await client.post(
            f"/api/v1/projects/{alice_project}/query",
            json={"question": "Where does text live?"},
            headers=alice,
        )
        alices = (
            await client.get(f"/api/v1/projects/{alice_project}/conversations", headers=alice)
        ).json()["data"][0]["id"]

        # Right id, wrong project in the path: must not leak.
        response = await client.get(
            f"/api/v1/projects/{bob_project}/conversations/{alices}/messages", headers=bob
        )

        assert response.status_code == 404

    async def test_a_viewer_can_read_history(self, client: AsyncClient, app: FastAPI) -> None:
        _use_llm(app, ScriptedLLM())
        owner = await _user(client, "owner@example.com")
        viewer = await _user(client, "viewer@example.com")
        project_id = await _project(client, owner)
        await _invite(client, owner, project_id, "viewer@example.com", "viewer")

        response = await client.get(
            f"/api/v1/projects/{project_id}/conversations/current", headers=viewer
        )

        assert response.status_code == 200


def _parse_sse(body: str) -> list[tuple[str, dict]]:  # type: ignore[type-arg]
    events: list[tuple[str, dict]] = []  # type: ignore[type-arg]
    for block in body.strip().split("\n\n"):
        name, data = "", ""
        for line in block.splitlines():
            if line.startswith("event: "):
                name = line[len("event: ") :]
            elif line.startswith("data: "):
                data = line[len("data: ") :]
        if name:
            events.append((name, json.loads(data)))
    return events


class TestStreaming:
    async def test_progress_then_answer(self, client: AsyncClient, app: FastAPI) -> None:
        _use_llm(app, ScriptedLLM())
        owner = await _user(client, "owner@example.com")
        project_id = await _project(client, owner)
        await _upload(
            client, owner, project_id, name="a.pdf", content=_pdf("Retrievable text lives here.")
        )

        response = await client.post(
            f"/api/v1/projects/{project_id}/query/stream",
            json={"question": "Where does text live?"},
            headers=owner,
        )

        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/event-stream")
        events = _parse_sse(response.text)
        names = [name for name, _ in events]
        assert names[0] == "status" and names[-1] == "answer"
        assert "sources" in names
        assert names.index("sources") < names.index("answer")
        answer = events[-1][1]
        assert answer["answer"] and answer["citation_warning"] is False

    async def test_the_answer_is_committed_before_it_is_announced(
        self, client: AsyncClient, app: FastAPI
    ) -> None:
        _use_llm(app, ScriptedLLM())
        owner = await _user(client, "owner@example.com")
        project_id = await _project(client, owner)
        await _upload(
            client, owner, project_id, name="a.pdf", content=_pdf("Retrievable text lives here.")
        )
        await client.post(
            f"/api/v1/projects/{project_id}/query/stream",
            json={"question": "Where does text live?"},
            headers=owner,
        )

        history = await client.get(
            f"/api/v1/projects/{project_id}/conversations/current", headers=owner
        )

        assert len(history.json()["data"]["messages"]) == 2

    async def test_a_provider_failure_arrives_as_an_error_event(
        self, client: AsyncClient, app: FastAPI
    ) -> None:
        _use_llm(
            app,
            ScriptedLLM(lambda _m: LLMProviderError("The language model has run out of credit.")),
        )
        owner = await _user(client, "owner@example.com")
        project_id = await _project(client, owner)
        await _upload(
            client, owner, project_id, name="a.pdf", content=_pdf("Retrievable text lives here.")
        )

        response = await client.post(
            f"/api/v1/projects/{project_id}/query/stream",
            json={"question": "Where does text live?"},
            headers=owner,
        )

        events = _parse_sse(response.text)
        assert events[-1][0] == "error"
        assert events[-1][1]["code"] == "LLM_PROVIDER_ERROR"
        assert "credit" in events[-1][1]["message"]
        # A failed run leaves no half-written conversation behind.
        history = await client.get(
            f"/api/v1/projects/{project_id}/conversations/current", headers=owner
        )
        assert history.json()["data"]["messages"] == []

    async def test_streaming_needs_authentication_and_membership(self, client: AsyncClient) -> None:
        owner = await _user(client, "owner@example.com")
        stranger = await _user(client, "stranger@example.com")
        project_id = await _project(client, owner)

        anonymous = await client.post(
            f"/api/v1/projects/{project_id}/query/stream", json={"question": "hi"}
        )
        foreign = await client.post(
            f"/api/v1/projects/{project_id}/query/stream",
            json={"question": "hi"},
            headers=stranger,
        )

        assert anonymous.status_code == 401
        assert foreign.status_code == 404


class TestMissingModelConfiguration:
    async def test_an_unconfigured_model_gives_a_clear_error(
        self, client: AsyncClient, app: FastAPI
    ) -> None:
        _use_llm(
            app,
            ScriptedLLM(lambda _m: LLMProviderError("The language model is not configured.")),
        )
        owner = await _user(client, "owner@example.com")
        project_id = await _project(client, owner)
        await _upload(
            client, owner, project_id, name="a.pdf", content=_pdf("Retrievable text lives here.")
        )

        response = await client.post(
            f"/api/v1/projects/{project_id}/query",
            json={"question": "Where does text live?"},
            headers=owner,
        )

        assert response.status_code == 502
        assert response.json()["error"]["code"] == "LLM_PROVIDER_ERROR"
        assert "not configured" in response.json()["error"]["message"]
