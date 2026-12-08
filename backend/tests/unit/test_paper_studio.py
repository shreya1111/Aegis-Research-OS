"""Unit tests for Paper Studio (Phase 12): schemas, config sanitising, adapter safety.

Database- and worker-level behaviour is exercised by the integration suite; these
tests need no services.
"""

from __future__ import annotations

import asyncio
import os
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from uuid import UUID, uuid4

import pytest
from pydantic import ValidationError as PydanticValidationError

from app.api.v1.papers import _resolve_stored_file
from app.core.errors import ValidationError
from app.db.models.paper import Paper, PaperArtifact, PaperJob
from app.schemas.paper import (
    PaperArtifactRead,
    PaperCreate,
    PaperInputSourceCreate,
    PaperJobCreate,
    PaperJobRead,
    PaperRead,
    PaperUpdate,
    PaperVersionRead,
)
from app.services.paper_studio.adapter import (
    PaperOrchestraAdapter,
    PaperOrchestraExecutionError,
    PaperOrchestraNotConfiguredError,
    has_llm_credentials,
    locate_outputs,
)
from app.services.paper_studio.input_builder import PaperInputBuilder
from app.services.paper_studio.service import (
    GenerationCancelledError,
    PaperStudioService,
    _copy_outputs,
    classify_generation_error,
    sanitize_generation_config,
)

VALID_PAPER = {
    "title": "A paper",
    "manuscript_type": "conference_paper",
    "template_id": "cvpr2025",
}


class TestPaperSchemas:
    def test_create_accepts_valid_payload(self) -> None:
        paper = PaperCreate(**VALID_PAPER, metadata={"keywords": ["a"]})
        assert paper.template_id == "cvpr2025"
        assert paper.metadata == {"keywords": ["a"]}

    @pytest.mark.parametrize("template_id", ["../etc", "a/b", "CVPR", "", "x" * 65, "-lead", "a b"])
    def test_create_rejects_unsafe_template_id(self, template_id: str) -> None:
        with pytest.raises(PydanticValidationError):
            PaperCreate(**{**VALID_PAPER, "template_id": template_id})

    def test_create_rejects_unknown_manuscript_type(self) -> None:
        with pytest.raises(PydanticValidationError):
            PaperCreate(**{**VALID_PAPER, "manuscript_type": "blog_post"})

    def test_create_requires_core_fields(self) -> None:
        with pytest.raises(PydanticValidationError) as exc:
            PaperCreate()  # type: ignore[call-arg]
        missing = {e["loc"][0] for e in exc.value.errors()}
        assert {"title", "manuscript_type", "template_id"} <= missing

    def test_update_cannot_set_approval_or_validation_fields(self) -> None:
        # Approval and validation state are server-controlled.
        fields = set(PaperUpdate.model_fields)
        assert not fields & {"is_approved", "approved_by", "validation_status", "validation_report"}

    def test_job_create_uses_generation_config(self) -> None:
        job = PaperJobCreate(generation_config={"writer_model_name": "m"})
        assert job.generation_config == {"writer_model_name": "m"}


class TestOrmSerialisation:
    """``metadata`` / ``model_config`` are reserved names; the ORM renames them."""

    def test_paper_read_uses_metadata_attribute(self) -> None:
        now = datetime.now(UTC)
        paper = Paper(
            id=uuid4(),
            project_id=uuid4(),
            creator_id=None,
            title="t",
            manuscript_type="conference_paper",
            template_id="cvpr2025",
            status="draft",
            current_version=1,
            is_approved=False,
            metadata_={"k": 1},
            created_at=now,
            updated_at=now,
        )
        read = PaperRead.model_validate(paper)
        assert read.metadata == {"k": 1}
        assert read.model_dump()["metadata"] == {"k": 1}

    def test_artifact_read_uses_metadata_attribute(self) -> None:
        artifact = PaperArtifact(
            id=uuid4(),
            paper_id=uuid4(),
            version_id=None,
            artifact_type="compiled_pdf",
            storage_key="k",
            filename="f.pdf",
            mime_type="application/pdf",
            file_size_bytes=1,
            metadata_={"caption": "x"},
            created_at=datetime.now(UTC),
        )
        assert PaperArtifactRead.model_validate(artifact).metadata == {"caption": "x"}

    def test_job_read_serialises_from_the_orm_without_internals(self) -> None:
        job = PaperJob(
            id=uuid4(),
            paper_id=uuid4(),
            status="failed",
            current_stage=None,
            attempt_count=1,
            cancellation_requested=False,
            error_type="upstream_error",
            error_message="The paper generation engine failed. Check server logs.",
            worker_id="worker-1",
            error_details={"exception_type": "PaperOrchestraExecutionError"},
            generation_config={"writer_model_name": "m"},
            created_at=datetime.now(UTC),
        )
        payload = PaperJobRead.model_validate(job).model_dump()
        assert payload["error_type"] == "upstream_error"
        assert payload["status"] == "failed"
        # Present on the ORM row, absent from the response.
        assert not {"worker_id", "error_details", "generation_config"} & set(payload)


class TestGenerationConfig:
    def test_none_gives_plotting_off(self) -> None:
        assert sanitize_generation_config(None) == {"use_plotting": False}

    def test_keeps_whitelisted_values(self) -> None:
        cfg = sanitize_generation_config({"writer_model_name": "gemini-x"})
        assert cfg == {"writer_model_name": "gemini-x", "use_plotting": False}

    def test_plotting_cannot_be_enabled(self) -> None:
        with pytest.raises(ValidationError):
            sanitize_generation_config({"use_plotting": True})

    @pytest.mark.parametrize(
        "config",
        [
            {"unknown": "x"},
            {"writer_model_name": "--output_dir"},
            {"writer_model_name": ""},
            {"writer_model_name": 5},
            {"writer_model_name": "x" * 101},
        ],
    )
    def test_rejects_unsafe_config(self, config: dict[str, Any]) -> None:
        with pytest.raises(ValidationError):
            sanitize_generation_config(config)


class TestErrorClassification:
    def test_messages_never_include_exception_text(self) -> None:
        secret = "sk-secret /srv/internal"
        for exc in (
            PaperOrchestraExecutionError(secret),
            ValueError(secret),
            RuntimeError(secret),
            TimeoutError(secret),
        ):
            _, message = classify_generation_error(exc)
            assert secret not in message

    def test_error_types(self) -> None:
        assert classify_generation_error(TimeoutError())[0] == "timeout"
        assert classify_generation_error(PaperOrchestraExecutionError("x"))[0] == "upstream_error"
        assert classify_generation_error(ValueError("x"))[0] == "invalid_input"
        assert classify_generation_error(RuntimeError("x"))[0] == "internal_error"


def _adapter(tmp_path: Path) -> PaperOrchestraAdapter:
    (tmp_path / "templates" / "cvpr2025").mkdir(parents=True)
    return PaperOrchestraAdapter(
        paper_orchestra_path=tmp_path / "upstream",
        templates_base_path=tmp_path / "templates",
        timeout_seconds=5,
    )


class TestAdapter:
    def test_construct_without_upstream_checkout(self, tmp_path: Path) -> None:
        # CRUD requests build the adapter on every call; it must not need the CLI.
        _adapter(tmp_path)

    async def test_generate_without_upstream_raises_execution_error(self, tmp_path: Path) -> None:
        adapter = _adapter(tmp_path)
        with pytest.raises(PaperOrchestraExecutionError):
            await adapter.generate_paper(
                raw_materials_dir=tmp_path,
                output_dir=tmp_path,
                template_id="cvpr2025",
                model_config={},
            )

    @pytest.mark.parametrize("template_id", ["../templates", "..", "a/b", "nope", "CVPR2025"])
    async def test_rejects_bad_or_unknown_template(self, tmp_path: Path, template_id: str) -> None:
        adapter = _adapter(tmp_path)
        (tmp_path / "upstream").mkdir()
        (tmp_path / "upstream" / "paper_writing_cli.py").write_text("")
        raw = tmp_path / "raw"
        (raw / "figures").mkdir(parents=True)
        (raw / "idea_sparse.md").write_text("x")
        (raw / "experimental_log.md").write_text("x")
        with pytest.raises(ValueError, match="emplate"):
            await adapter.generate_paper(
                raw_materials_dir=raw,
                output_dir=tmp_path / "out",
                template_id=template_id,
                model_config={},
            )

    def test_command_is_argv_list_with_plotting_off(self, tmp_path: Path) -> None:
        adapter = _adapter(tmp_path)
        cmd = adapter._build_command(
            raw_materials_dir=tmp_path / "raw",
            template_dir=tmp_path / "templates" / "cvpr2025",
            output_dir=tmp_path / "out",
            model_config={"writer_model_name": "m; rm -rf /"},
        )
        assert isinstance(cmd, list)
        # The value stays a single argv element, never interpreted by a shell.
        assert "m; rm -rf /" in cmd
        assert cmd[cmd.index("--use_plotting") + 1] == "false"

    async def test_child_process_gets_scrubbed_environment(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("JWT_SECRET", "must-not-leak")
        monkeypatch.setenv("POSTGRES_URL", "postgresql://u:p@h/db")
        monkeypatch.setenv("GEMINI_API_KEY", "allowed-key")
        adapter = _adapter(tmp_path)
        (tmp_path / "upstream").mkdir()
        result = await adapter._execute_subprocess(
            [
                os.environ.get("PYTHON", "python"),
                "-c",
                "import os; print(os.environ.get('JWT_SECRET'), os.environ.get('POSTGRES_URL'),"
                " os.environ.get('GEMINI_API_KEY'))",
            ]
        )
        assert result["stdout"].split() == ["None", "None", "allowed-key"]

    async def test_failure_message_excludes_stderr(self, tmp_path: Path) -> None:
        adapter = _adapter(tmp_path)
        (tmp_path / "upstream").mkdir()
        with pytest.raises(PaperOrchestraExecutionError) as exc:
            await adapter._execute_subprocess(
                [
                    os.environ.get("PYTHON", "python"),
                    "-c",
                    "import sys; sys.stderr.write('sk-leak /srv/path'); sys.exit(3)",
                ]
            )
        assert "sk-leak" not in str(exc.value)


class TestInputBuilder:
    async def test_builds_valid_raw_materials(self, tmp_path: Path) -> None:
        builder = PaperInputBuilder(document_repository=SimpleNamespace())  # type: ignore[arg-type]
        paper = SimpleNamespace(
            id=uuid4(),
            project_id=uuid4(),
            title="My title",
            research_objective="Objective",
            methodology_summary=None,
            abstract=None,
        )
        source = SimpleNamespace(
            source_type="user_input", source_id=None, source_name="notes", source_metadata=None
        )
        info = await builder.build_raw_materials(
            paper=paper,  # type: ignore[arg-type]
            input_sources=[source],  # type: ignore[list-item]
            output_dir=tmp_path,
        )
        raw = Path(info["raw_materials_dir"])
        assert "Objective" in (raw / "idea_sparse.md").read_text()
        assert builder.validate_raw_materials(raw)["valid"] is True

    async def test_document_text_is_read_scoped_to_the_papers_project(self, tmp_path: Path) -> None:
        calls: list[tuple[UUID, UUID]] = []

        class Docs:
            async def get_text_for_project(self, document_id: UUID, *, project_id: UUID) -> str:
                calls.append((document_id, project_id))
                return "document body"

        builder = PaperInputBuilder(document_repository=Docs())  # type: ignore[arg-type]
        project_id, doc_id = uuid4(), uuid4()
        paper = SimpleNamespace(
            id=uuid4(),
            project_id=project_id,
            title="t",
            research_objective=None,
            methodology_summary=None,
            abstract=None,
        )
        source = SimpleNamespace(
            source_type="document", source_id=doc_id, source_name="d.pdf", source_metadata=None
        )
        info = await builder.build_raw_materials(
            paper=paper,  # type: ignore[arg-type]
            input_sources=[source],  # type: ignore[list-item]
            output_dir=tmp_path,
        )
        assert calls == [(doc_id, project_id)]
        log_text = await asyncio.to_thread(Path(info["experimental_log_path"]).read_text)
        assert "document body" in log_text


def _make_upstream_output(
    out: Path, *, pdf: bool = True, tex: bool = True, bib: bool = True
) -> None:
    """Create the directory layout the pinned upstream commit produces."""
    out.mkdir(parents=True, exist_ok=True)
    if pdf:
        (out / "final_paper.pdf").write_bytes(b"%PDF-1.4")
    if tex:
        (out / "content_refinement_workdir").mkdir()
        (out / "content_refinement_workdir" / "final_refined_paper.tex").write_text("refined tex")
    if bib:
        (out / "latex_writeup").mkdir()
        (out / "latex_writeup" / "references.bib").write_text("@a{}")


class TestLocateOutputs:
    def test_finds_files_in_upstream_layout(self, tmp_path: Path) -> None:
        _make_upstream_output(tmp_path / "out")
        found = locate_outputs(tmp_path / "out")
        assert found.pdf is not None and found.pdf.name == "final_paper.pdf"
        assert found.tex is not None and found.tex.name == "final_refined_paper.tex"
        assert found.bib is not None and found.bib.name == "references.bib"

    def test_falls_back_to_raw_draft_when_no_refined_tex(self, tmp_path: Path) -> None:
        out = tmp_path / "out"
        _make_upstream_output(out, tex=False)
        (out / "latex_writeup").mkdir(exist_ok=True)
        (out / "latex_writeup" / "raw_draft_paper.tex").write_text("draft")
        found = locate_outputs(out)
        assert found.tex is not None and found.tex.name == "raw_draft_paper.tex"

    def test_missing_files_are_none(self, tmp_path: Path) -> None:
        (tmp_path / "out").mkdir()
        found = locate_outputs(tmp_path / "out")
        assert (found.pdf, found.tex, found.bib) == (None, None, None)

    def test_run_without_pdf_is_a_failure(self, tmp_path: Path) -> None:
        out = tmp_path / "out"
        _make_upstream_output(out, pdf=False)
        with pytest.raises(PaperOrchestraExecutionError):
            _adapter(tmp_path)._parse_outputs(out)

    def test_run_with_pdf_reports_what_exists(self, tmp_path: Path) -> None:
        out = tmp_path / "out"
        _make_upstream_output(out, tex=False, bib=False)
        assert _adapter(tmp_path)._parse_outputs(out) == {
            "has_pdf": True,
            "has_latex": False,
            "has_bibtex": False,
        }


class TestArtifactStorage:
    def test_copies_known_outputs_and_archive_with_relative_keys(self, tmp_path: Path) -> None:
        out = tmp_path / "out"
        _make_upstream_output(out)
        root = tmp_path / "store"

        stored = _copy_outputs(out, root / "paper" / "job", root)

        by_type = {item["artifact_type"]: item for item in stored}
        assert set(by_type) == {"compiled_pdf", "latex_source", "bibtex", "latex_project_zip"}
        for item in stored:
            assert not Path(item["storage_key"]).is_absolute()
            assert (root / item["storage_key"]).is_file()
            assert len(item["sha256"]) == 64
        assert by_type["compiled_pdf"]["size"] == len(b"%PDF-1.4")
        # Normalised names regardless of where the upstream put them.
        assert by_type["latex_source"]["filename"] == "final_paper.tex"
        assert by_type["bibtex"]["filename"] == "references.bib"

    def test_missing_outputs_are_skipped_not_fatal(self, tmp_path: Path) -> None:
        out = tmp_path / "out"
        out.mkdir()
        stored = _copy_outputs(out, tmp_path / "s" / "p" / "j", tmp_path / "s")
        assert [item["artifact_type"] for item in stored] == ["latex_project_zip"]


class TestDownloadPathGuard:
    def test_resolves_file_inside_root(self, tmp_path: Path) -> None:
        (tmp_path / "a").mkdir()
        (tmp_path / "a" / "f.pdf").write_bytes(b"x")
        assert (
            _resolve_stored_file(str(tmp_path), "a/f.pdf") == (tmp_path / "a" / "f.pdf").resolve()
        )

    @pytest.mark.parametrize(
        "key", ["../outside.txt", "a/../../outside.txt", "/etc/passwd", "missing"]
    )
    def test_refuses_keys_outside_root_or_missing(self, tmp_path: Path, key: str) -> None:
        root = tmp_path / "root"
        root.mkdir()
        (tmp_path / "outside.txt").write_text("secret")
        assert _resolve_stored_file(str(root), key) is None


class TestHeartbeatLoop:
    async def test_returns_result_without_heartbeat(self) -> None:
        async def work() -> dict[str, Any]:
            return {"ok": True}

        result = await PaperStudioService._run_with_heartbeat(work(), heartbeat=None, interval=0.01)
        assert result == {"ok": True}

    async def test_heartbeat_is_called_while_work_runs(self) -> None:
        beats = 0

        async def work() -> dict[str, Any]:
            await asyncio.sleep(0.12)
            return {"ok": True}

        async def heartbeat() -> bool:
            nonlocal beats
            beats += 1
            return False

        result = await PaperStudioService._run_with_heartbeat(
            work(), heartbeat=heartbeat, interval=0.02
        )
        assert result == {"ok": True}
        assert beats >= 2

    async def test_cancel_request_stops_work_and_raises(self) -> None:
        finished = False
        cancelled = False

        async def work() -> dict[str, Any]:
            nonlocal finished, cancelled
            try:
                await asyncio.sleep(5)
                finished = True
            except asyncio.CancelledError:
                cancelled = True
                raise
            return {}

        async def heartbeat() -> bool:
            return True

        with pytest.raises(GenerationCancelledError):
            await PaperStudioService._run_with_heartbeat(work(), heartbeat=heartbeat, interval=0.01)
        assert cancelled and not finished

    async def test_work_error_propagates(self) -> None:
        async def work() -> dict[str, Any]:
            raise PaperOrchestraExecutionError("boom")

        async def heartbeat() -> bool:
            return False

        with pytest.raises(PaperOrchestraExecutionError):
            await PaperStudioService._run_with_heartbeat(work(), heartbeat=heartbeat, interval=0.01)


class TestCredentials:
    @pytest.mark.parametrize(
        ("env", "expected"),
        [
            ({}, False),
            ({"GEMINI_API_KEY": "k"}, True),
            ({"GEMINI_API_KEY": ""}, False),
            ({"VERTEX_AI_PROJECT": "p"}, False),
            ({"VERTEX_AI_LOCATION": "l"}, False),
            ({"VERTEX_AI_PROJECT": "p", "VERTEX_AI_LOCATION": "l"}, True),
            # OpenAI alone is not enough: the outline agent requires Gemini/Vertex.
            ({"OPENAI_API_KEY": "k"}, False),
        ],
    )
    def test_has_llm_credentials(self, env: dict[str, str], expected: bool) -> None:
        assert has_llm_credentials(env) is expected

    async def test_generation_fails_fast_without_credentials(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        for name in ("GEMINI_API_KEY", "VERTEX_AI_PROJECT", "VERTEX_AI_LOCATION"):
            monkeypatch.delenv(name, raising=False)
        adapter = _adapter(tmp_path)
        (tmp_path / "upstream").mkdir()
        (tmp_path / "upstream" / "paper_writing_cli.py").write_text("raise SystemExit(99)")
        raw = tmp_path / "raw"
        (raw / "figures").mkdir(parents=True)
        (raw / "idea_sparse.md").write_text("x")
        (raw / "experimental_log.md").write_text("x")
        with pytest.raises(PaperOrchestraNotConfiguredError):
            await adapter.generate_paper(
                raw_materials_dir=raw,
                output_dir=tmp_path / "out",
                template_id="cvpr2025",
                model_config={},
            )

    def test_not_configured_is_classified_without_leaking_detail(self) -> None:
        error_type, message = classify_generation_error(
            PaperOrchestraNotConfiguredError("GEMINI_API_KEY missing")
        )
        assert error_type == "not_configured"
        assert "GEMINI" not in message


class TestValidateEnvironment:
    def test_reports_every_gap_without_secrets(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        for name in ("GEMINI_API_KEY", "VERTEX_AI_PROJECT", "VERTEX_AI_LOCATION"):
            monkeypatch.delenv(name, raising=False)
        monkeypatch.setenv("PATH", str(tmp_path))  # no pdflatex / bibtex on PATH
        adapter = PaperOrchestraAdapter(
            paper_orchestra_path=tmp_path / "missing",
            templates_base_path=tmp_path / "also-missing",
            python_executable=str(tmp_path / "no-python"),
        )
        report = adapter.validate_environment()
        assert report["valid"] is False
        text = " ".join(report["issues"])
        for fragment in ("CLI", "interpreter", "templates", "pdflatex", "bibtex", "credentials"):
            assert fragment in text

    def test_valid_when_everything_is_present(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        bin_dir = tmp_path / "bin"
        bin_dir.mkdir()
        for tool in ("pdflatex", "bibtex"):
            (bin_dir / tool).write_text("#!/bin/sh\n")
            (bin_dir / tool).chmod(0o755)
        monkeypatch.setenv("PATH", str(bin_dir))
        monkeypatch.setenv("GEMINI_API_KEY", "k")
        upstream = tmp_path / "upstream"
        upstream.mkdir()
        (upstream / "paper_writing_cli.py").write_text("")
        (tmp_path / "templates" / "cvpr2025").mkdir(parents=True)
        interpreter = tmp_path / "py"
        interpreter.write_text("")
        adapter = PaperOrchestraAdapter(
            paper_orchestra_path=upstream,
            templates_base_path=tmp_path / "templates",
            python_executable=str(interpreter),
        )
        report = adapter.validate_environment()
        assert report == {"valid": True, "issues": [], "templates": ["cvpr2025"]}


class TestUserInputNotes:
    async def test_note_text_is_written_verbatim(self, tmp_path: Path) -> None:
        builder = PaperInputBuilder(document_repository=SimpleNamespace())  # type: ignore[arg-type]
        paper = SimpleNamespace(
            id=uuid4(),
            project_id=uuid4(),
            title="t",
            research_objective=None,
            methodology_summary=None,
            abstract=None,
        )
        note = SimpleNamespace(
            source_type="user_input",
            source_id=None,
            source_name="Results",
            source_metadata={"text": "Accuracy rose from 71% to 78%."},
        )
        info = await builder.build_raw_materials(
            paper=paper,  # type: ignore[arg-type]
            input_sources=[note],  # type: ignore[list-item]
            output_dir=tmp_path,
        )
        log = await asyncio.to_thread(Path(info["experimental_log_path"]).read_text)
        assert "Accuracy rose from 71% to 78%." in log
        assert "'text'" not in log  # written as prose, not as a dict repr


class TestInputSourceSchema:
    def test_accepts_a_note(self) -> None:
        source = PaperInputSourceCreate(
            source_type="user_input", source_name="n", source_metadata={"text": "hello"}
        )
        assert source.source_metadata == {"text": "hello"}

    def test_rejects_oversized_metadata(self) -> None:
        with pytest.raises(PydanticValidationError):
            PaperInputSourceCreate(
                source_type="user_input", source_name="n", source_metadata={"text": "x" * 60_000}
            )


class TestResponsesHideInternals:
    """Fields that are only meaningful inside the server must not reach clients."""

    @pytest.mark.parametrize(
        ("schema", "forbidden"),
        [
            (
                PaperJobRead,
                {
                    "worker_id",
                    "worker_lease_expires_at",
                    "last_heartbeat_at",
                    "cancellation_requested_by",
                    "error_details",
                    "generation_config",
                    "token_usage",
                    "estimated_cost_usd",
                },
            ),
            (PaperArtifactRead, {"storage_key"}),
            (PaperVersionRead, {"manuscript_storage_key"}),
        ],
    )
    def test_internal_fields_are_not_serialised(
        self, schema: type[Any], forbidden: set[str]
    ) -> None:
        assert not forbidden & set(schema.model_fields)
