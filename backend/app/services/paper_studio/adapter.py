"""PaperOrchestra CLI adapter (Phase 12).

Manages subprocess execution of PaperOrchestra CLI and parses outputs.
Isolates upstream integration point for easier maintenance.
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
import shutil
import time
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

_TEMPLATE_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")

#: Environment variables the upstream CLI may receive. Everything else (JWT
#: secret, database and Redis URLs, ...) is withheld from the child process.
_CHILD_ENV_ALLOWLIST = (
    "PATH",
    "HOME",
    "LANG",
    "LC_ALL",
    "TMPDIR",
    "SYSTEMROOT",
    "PYTHONPATH",
    "GOOGLE_API_KEY",
    "GEMINI_API_KEY",
    "OPENAI_API_KEY",
    "VERTEX_AI_PROJECT",
    "VERTEX_AI_LOCATION",
    "GOOGLE_APPLICATION_CREDENTIALS",
    "SEMANTIC_SCHOLAR_API_KEY",
)


def has_llm_credentials(environ: Mapping[str, str] | None = None) -> bool:
    """True when the upstream's Gemini client can be built.

    Mirrors ``utils/gemini_utils.py::get_genai_client``: Vertex AI needs both a
    project and a location, otherwise ``GEMINI_API_KEY``.
    """
    env = os.environ if environ is None else environ
    vertex = bool(env.get("VERTEX_AI_PROJECT") and env.get("VERTEX_AI_LOCATION"))
    return vertex or bool(env.get("GEMINI_API_KEY"))


@dataclass(frozen=True, slots=True)
class LocatedOutputs:
    """Paths of the files a run produced, resolved from the upstream layout."""

    pdf: Path | None
    tex: Path | None
    bib: Path | None


def locate_outputs(output_dir: Path) -> LocatedOutputs:
    """Find the run's deliverables in PaperOrchestra's output directory.

    Layout as of the pinned commit (``methods/paper_writer.py`` and
    ``content_refinement_agent.py``): the PDF is ``final_paper.pdf`` at the root;
    the refined LaTeX is ``content_refinement_workdir/final_refined_paper.tex``;
    the bibliography is ``latex_writeup/references.bib``.
    """

    def first(*candidates: str) -> Path | None:
        for relative in candidates:
            path = output_dir / relative
            if path.is_file():
                return path
        return None

    return LocatedOutputs(
        pdf=first("final_paper.pdf"),
        tex=first(
            "content_refinement_workdir/final_refined_paper.tex",
            "latex_writeup/raw_draft_paper.tex",
        ),
        bib=first("latex_writeup/references.bib"),
    )


class PaperOrchestraAdapter:
    """Adapter for executing PaperOrchestra CLI as subprocess."""

    def __init__(
        self,
        *,
        paper_orchestra_path: Path,
        templates_base_path: Path,
        timeout_seconds: int = 3600,
        python_executable: str = "python",
    ) -> None:
        """Initialize adapter.

        Args:
            paper_orchestra_path: Path to paper-orchestra repository
            templates_base_path: Path to latex_templates directory
            timeout_seconds: Maximum execution time (default 1 hour)
        """
        self.paper_orchestra_path = paper_orchestra_path
        self.templates_base_path = templates_base_path
        self.timeout_seconds = timeout_seconds
        #: The upstream's dependencies (OpenCV, Matplotlib, ...) are installed in
        #: their own environment, not the backend's.
        self.python_executable = python_executable

        # Existence is checked lazily (generation time / health check) so that
        # plain CRUD requests work where the upstream checkout is not installed.
        self.cli_script = paper_orchestra_path / "paper_writing_cli.py"

    async def generate_paper(
        self,
        *,
        raw_materials_dir: Path,
        output_dir: Path,
        template_id: str,
        model_config: dict[str, Any],
    ) -> dict[str, Any]:
        """Execute PaperOrchestra CLI to generate a paper.

        Args:
            raw_materials_dir: Directory with idea_sparse.md, experimental_log.md, figures/
            output_dir: Output directory for generated paper
            template_id: Template identifier (cvpr2025, iclr2025, etc.)
            model_config: Model configuration dict

        Returns:
            dict with execution results, paths, and metadata

        Raises:
            PaperOrchestraExecutionError: If CLI execution fails
            TimeoutError: If execution exceeds timeout
        """
        if not self.cli_script.exists():
            raise PaperOrchestraExecutionError(f"PaperOrchestra CLI not found at {self.cli_script}")

        # Validate inputs
        self._validate_inputs(raw_materials_dir)

        # Build template path
        if not _TEMPLATE_ID_RE.fullmatch(template_id):
            raise ValueError(f"Invalid template id: {template_id!r}")
        base = self.templates_base_path.resolve()
        template_dir = (base / template_id).resolve()
        if template_dir.parent != base or not template_dir.is_dir():
            raise ValueError(f"Template not found: {template_id}")

        if not has_llm_credentials():
            raise PaperOrchestraNotConfiguredError(
                "No LLM credentials: set GEMINI_API_KEY or VERTEX_AI_PROJECT and VERTEX_AI_LOCATION"
            )

        # Build CLI command
        cmd = self._build_command(
            raw_materials_dir=raw_materials_dir,
            template_dir=template_dir,
            output_dir=output_dir,
            model_config=model_config,
        )

        logger.info(f"Executing PaperOrchestra CLI: {' '.join(cmd)}")

        try:
            # Execute subprocess
            result = await self._execute_subprocess(cmd)

            # Parse outputs. The upstream catches its own errors and can exit 0
            # without a PDF, so its stdout is the only place the cause appears.
            try:
                outputs = self._parse_outputs(output_dir)
            except PaperOrchestraExecutionError:
                logger.error(
                    "paper_orchestra.no_pdf", extra={"stdout_tail": result["stdout"][-2000:]}
                )
                raise

            return {
                "success": True,
                "stdout": result["stdout"],
                "stderr": result["stderr"],
                "exit_code": result["exit_code"],
                "execution_time_seconds": result["execution_time_seconds"],
                "outputs": outputs,
            }

        except TimeoutError as e:
            logger.error(f"PaperOrchestra execution timed out after {self.timeout_seconds}s")
            raise TimeoutError(
                f"Paper generation exceeded timeout of {self.timeout_seconds}s"
            ) from e

        except PaperOrchestraExecutionError:
            raise
        except Exception as e:
            logger.error("paper_orchestra.execution_failed", exc_info=True)
            raise PaperOrchestraExecutionError("Paper generation failed") from e

    def _validate_inputs(self, raw_materials_dir: Path) -> None:
        """Validate that raw_materials directory has required files."""
        idea_sparse = raw_materials_dir / "idea_sparse.md"
        experimental_log = raw_materials_dir / "experimental_log.md"
        figures_dir = raw_materials_dir / "figures"

        if not idea_sparse.exists():
            raise ValueError(f"Required file missing: {idea_sparse}")
        if not experimental_log.exists():
            raise ValueError(f"Required file missing: {experimental_log}")
        if not figures_dir.exists():
            raise ValueError(f"Required directory missing: {figures_dir}")

    def _build_command(
        self,
        *,
        raw_materials_dir: Path,
        template_dir: Path,
        output_dir: Path,
        model_config: dict[str, Any],
    ) -> list[str]:
        """Build PaperOrchestra CLI command."""
        # Extract model config with defaults
        writer_model = model_config.get("writer_model_name", "gemini-3.1-pro-preview")
        reflection_model = model_config.get("reflection_model_name", "gemini-3.1-pro-preview")
        research_cutoff = model_config.get("research_cutoff", "2024-11")
        use_plotting = model_config.get("use_plotting", False)

        # Base command
        cmd = [
            self.python_executable,
            str(self.cli_script),
            "--raw_materials_dir",
            str(raw_materials_dir),
            "--latex_template_dir",
            str(template_dir),
            "--output_dir",
            str(output_dir),
            "--idea_filename",
            "idea_sparse.md",
            "--experimental_log_filename",
            "experimental_log.md",
            "--writer_model_name",
            writer_model,
            "--reflection_model_name",
            reflection_model,
            "--research_cutoff",
            research_cutoff,
            "--use_plotting",
            str(use_plotting).lower(),
        ]

        # Add plotting config if enabled
        if use_plotting:
            plotting_model = model_config.get("plotting_model_name", "gemini-3.1-pro-preview")
            image_model = model_config.get("image_model_name", "gemini-3-pro-image-preview")
            max_critic_rounds = model_config.get("plotting_max_critic_rounds", 3)

            cmd.extend(
                [
                    "--plotting_model_name",
                    plotting_model,
                    "--image_model_name",
                    image_model,
                    "--plotting_max_critic_rounds",
                    str(max_critic_rounds),
                ]
            )

        return cmd

    async def _execute_subprocess(self, cmd: list[str]) -> dict[str, Any]:
        """Run the CLI, capture output, and always reap the child.

        The child is killed on timeout *and* on task cancellation (user cancel or
        worker shutdown); otherwise it would keep running and spending API credit.
        """
        start_time = time.monotonic()
        env = {k: v for k, v in os.environ.items() if k in _CHILD_ENV_ALLOWLIST}

        process = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            cwd=str(self.paper_orchestra_path),
            env=env,
        )

        try:
            stdout_bytes, stderr_bytes = await asyncio.wait_for(
                process.communicate(),
                timeout=self.timeout_seconds,
            )
        except (TimeoutError, asyncio.CancelledError):
            process.kill()
            await process.wait()
            raise

        stdout = stdout_bytes.decode("utf-8", errors="replace")
        stderr = stderr_bytes.decode("utf-8", errors="replace")

        if process.returncode != 0:
            # stderr can contain paths and key fragments: log it, do not raise it.
            logger.error(
                "paper_orchestra.cli_failed",
                extra={"exit_code": process.returncode, "stderr_tail": stderr[-2000:]},
            )
            raise PaperOrchestraExecutionError(f"CLI exited with code {process.returncode}")

        return {
            "stdout": stdout,
            "stderr": stderr,
            "exit_code": process.returncode,
            "execution_time_seconds": int(time.monotonic() - start_time),
        }

    def _parse_outputs(self, output_dir: Path) -> dict[str, Any]:
        """Describe what the run produced; fail if there is no final PDF."""
        found = locate_outputs(output_dir)
        if found.pdf is None:
            raise PaperOrchestraExecutionError("CLI finished without producing final_paper.pdf")
        return {
            "has_pdf": True,
            "has_latex": found.tex is not None,
            "has_bibtex": found.bib is not None,
        }

    def validate_environment(self) -> dict[str, Any]:
        """Report what is missing for generation to run in *this* process.

        Used by the worker at startup so a misconfigured deployment is visible in
        its log before the first job fails. Secrets are never included.
        """
        issues: list[str] = []
        if not self.cli_script.is_file():
            issues.append(f"upstream CLI not found at {self.cli_script}")
        if (
            shutil.which(self.python_executable) is None
            and not Path(self.python_executable).is_file()
        ):
            issues.append(f"interpreter not found: {self.python_executable}")
        templates = (
            sorted(p.name for p in self.templates_base_path.iterdir() if p.is_dir())
            if self.templates_base_path.is_dir()
            else []
        )
        if not templates:
            issues.append(f"no templates in {self.templates_base_path}")
        for tool in ("pdflatex", "bibtex"):
            if shutil.which(tool) is None:
                issues.append(f"{tool} not installed")
        if not has_llm_credentials():
            issues.append("no LLM credentials (GEMINI_API_KEY or VERTEX_AI_PROJECT/LOCATION)")
        return {"valid": not issues, "issues": issues, "templates": templates}


class PaperOrchestraExecutionError(Exception):
    """Raised when PaperOrchestra CLI execution fails."""

    pass


class PaperOrchestraNotConfiguredError(PaperOrchestraExecutionError):
    """Raised before launching the CLI when the server has no LLM credentials."""
