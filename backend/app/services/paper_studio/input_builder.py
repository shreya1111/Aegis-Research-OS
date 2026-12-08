"""Input preparation for PaperOrchestra CLI (Phase 12).

Transforms Aegis research artifacts into PaperOrchestra's expected
raw_materials directory structure.
"""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path
from typing import Any

from app.db.models.paper import Paper, PaperInputSource
from app.db.repositories.document_repository import DocumentRepository

logger = logging.getLogger(__name__)


class PaperInputBuilder:
    """Prepares research materials for PaperOrchestra generation."""

    def __init__(
        self,
        *,
        document_repository: DocumentRepository,
    ) -> None:
        self._documents = document_repository

    async def build_raw_materials(
        self,
        *,
        paper: Paper,
        input_sources: list[PaperInputSource],
        output_dir: Path,
    ) -> dict[str, Any]:
        """Build raw_materials directory structure for PaperOrchestra.

        Creates:
        - raw_materials/idea_sparse.md (research objective + methodology)
        - raw_materials/experimental_log.md (findings from input sources)
        - raw_materials/figures/ (extracted figures if available)

        Returns:
            dict with paths and metadata about prepared materials
        """
        raw_materials_dir = output_dir / "raw_materials"
        raw_materials_dir.mkdir(parents=True, exist_ok=True)

        # Build idea_sparse.md
        idea_path = raw_materials_dir / "idea_sparse.md"
        await self._build_idea_sparse(paper, idea_path)

        # Build experimental_log.md
        log_path = raw_materials_dir / "experimental_log.md"
        await self._build_experimental_log(paper, input_sources, log_path)

        # Create figures directory (populated later if needed)
        figures_dir = raw_materials_dir / "figures"
        figures_dir.mkdir(exist_ok=True)

        return {
            "raw_materials_dir": str(raw_materials_dir),
            "idea_sparse_path": str(idea_path),
            "experimental_log_path": str(log_path),
            "figures_dir": str(figures_dir),
            "source_count": len(input_sources),
        }

    async def _build_idea_sparse(
        self,
        paper: Paper,
        output_path: Path,
    ) -> None:
        """Build the idea_sparse.md file from paper metadata.

        Format matches PaperOrchestra's expectations:
        - Title
        - Research objective
        - Methodology summary
        """
        content_parts = [
            f"# {paper.title}",
            "",
            "## Research Objective",
            "",
            paper.research_objective or "No research objective provided.",
            "",
            "## Methodology",
            "",
            paper.methodology_summary or "No methodology summary provided.",
            "",
        ]

        if paper.abstract:
            content_parts.extend(
                [
                    "## Abstract Draft",
                    "",
                    paper.abstract,
                    "",
                ]
            )

        content = "\n".join(content_parts)
        await asyncio.to_thread(output_path.write_text, content, encoding="utf-8")
        logger.info(f"Created idea_sparse.md at {output_path}")

    async def _build_experimental_log(
        self,
        paper: Paper,
        input_sources: list[PaperInputSource],
        output_path: Path,
    ) -> None:
        """Build the experimental_log.md from input sources.

        Aggregates content from project documents, datasets, and other sources
        into a single log file for PaperOrchestra to reference.
        """
        content_parts = [
            "# Experimental Log",
            "",
            f"Research materials for: {paper.title}",
            "",
            "---",
            "",
        ]

        # Group sources by type
        documents_sources = [s for s in input_sources if s.source_type == "document"]
        other_sources = [s for s in input_sources if s.source_type != "document"]

        # Process document sources
        if documents_sources:
            content_parts.extend(
                [
                    "## Project Documents",
                    "",
                ]
            )

            for source in documents_sources:
                content_parts.extend(
                    [
                        f"### {source.source_name}",
                        "",
                    ]
                )

                # Try to load document content
                if source.source_id:
                    try:
                        text = await self._documents.get_text_for_project(
                            source.source_id, project_id=paper.project_id
                        )
                        if text:
                            content_parts.extend(
                                [
                                    text,
                                    "",
                                    "---",
                                    "",
                                ]
                            )
                        else:
                            content_parts.extend(
                                [
                                    f"*Document content not available (ID: {source.source_id})*",
                                    "",
                                ]
                            )
                    except Exception as e:
                        logger.warning(f"Failed to load document {source.source_id}: {e}")
                        content_parts.extend(
                            [
                                "*Document could not be loaded.*",
                                "",
                            ]
                        )
                else:
                    # No source_id, include metadata if available
                    if source.source_metadata:
                        content_parts.extend(
                            [
                                f"**Metadata:** {source.source_metadata}",
                                "",
                            ]
                        )

        # Process other sources
        if other_sources:
            content_parts.extend(
                [
                    "## Additional Research Materials",
                    "",
                ]
            )

            for source in other_sources:
                content_parts.extend(
                    [
                        f"### {source.source_name} ({source.source_type})",
                        "",
                    ]
                )

                metadata = source.source_metadata or {}
                note = metadata.get("text") if source.source_type == "user_input" else None
                if isinstance(note, str) and note.strip():
                    # Researcher-written notes go in verbatim, not as a dict repr.
                    content_parts.extend([note.strip(), ""])
                elif metadata:
                    content_parts.extend([f"**Metadata:** {metadata}", ""])

                content_parts.append("")

        # Add footer
        content_parts.extend(
            [
                "---",
                "",
                f"*Generated from {len(input_sources)} source(s) in Aegis Research OS*",
            ]
        )

        content = "\n".join(content_parts)
        await asyncio.to_thread(output_path.write_text, content, encoding="utf-8")
        logger.info(
            f"Created experimental_log.md at {output_path} with {len(input_sources)} sources"
        )

    async def extract_figures(
        self,
        *,
        input_sources: list[PaperInputSource],
        figures_dir: Path,
    ) -> list[Path]:
        """Extract figures from input sources to figures directory.

        Currently a stub - would integrate with document artifact storage
        to copy figure files. Returns list of extracted figure paths.
        """
        # TODO: Implement figure extraction from document artifacts
        # For now, return empty list
        logger.info(f"Figure extraction not yet implemented (target: {figures_dir})")
        return []

    def validate_raw_materials(self, raw_materials_dir: Path) -> dict[str, Any]:
        """Validate that raw_materials directory is ready for PaperOrchestra.

        Checks:
        - idea_sparse.md exists and is non-empty
        - experimental_log.md exists and is non-empty
        - figures/ directory exists (can be empty)

        Returns:
            dict with validation results and any warnings
        """
        issues = []
        warnings = []

        idea_sparse = raw_materials_dir / "idea_sparse.md"
        if not idea_sparse.exists():
            issues.append("idea_sparse.md is missing")
        elif idea_sparse.stat().st_size == 0:
            warnings.append("idea_sparse.md is empty")

        experimental_log = raw_materials_dir / "experimental_log.md"
        if not experimental_log.exists():
            issues.append("experimental_log.md is missing")
        elif experimental_log.stat().st_size == 0:
            warnings.append("experimental_log.md is empty")

        figures_dir = raw_materials_dir / "figures"
        if not figures_dir.exists():
            issues.append("figures/ directory is missing")
        elif not any(figures_dir.iterdir()):
            warnings.append("figures/ directory is empty (no figures included)")

        is_valid = len(issues) == 0

        return {
            "valid": is_valid,
            "issues": issues,
            "warnings": warnings,
            "raw_materials_dir": str(raw_materials_dir),
        }
