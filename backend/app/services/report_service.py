"""Report generation service for Phase 6 research artifacts."""

from __future__ import annotations

from typing import Protocol
from uuid import UUID

from app.core.errors import ValidationError
from app.core.llm.provider import LLMProvider, Message
from app.db.models.document import DocumentStatus
from app.db.models.report import Report, ReportStatus, ReportType
from app.db.repositories.document_repository import DocumentRepository
from app.db.repositories.report_repository import ReportRepository
from app.services.agent_service import AgentRunResult

#: Shown on a report when the pipeline had to drop a citation it could not verify.
_UNVERIFIED_NOTE = (
    "> **Note:** some citations in the first draft pointed at sources that were not "
    "retrieved and were removed. Check the claims they supported."
)

_SUMMARY_PROMPT = (
    "You write executive summaries. Summarise the report you are given in about 300 to "
    "500 words of clear, professional prose: the main research question, three to five key "
    "findings, the most important conclusions, and any critical limitations or gaps. Use "
    "only what the report says. Keep any citation markers such as [Doc 1, p.2] exactly as "
    "they appear in the report."
)


class ResearchAgent(Protocol):
    """The slice of the agent pipeline this service depends on.

    Declared as a protocol so a test double is accepted without importing the real
    pipeline, and so a call site cannot reach past the one method reports use.
    """

    async def run(
        self,
        *,
        project_id: UUID,
        request: str,
        conversation_id: UUID | None = None,
        persist: bool = True,
    ) -> AgentRunResult: ...


def format_references(citations: list[dict[str, object]]) -> str:
    """A "References" section for the sources an answer actually cited.

    The agent answer carries inline markers such as ``[Doc 1, p.2]``; without a list that
    says what ``Doc 1`` is, they are unusable in an exported document.
    """
    seen: dict[str, str] = {}
    for citation in citations:
        marker = str(citation.get("marker", "")).strip()
        if not marker or marker in seen:
            continue
        external = citation.get("external_source")
        if isinstance(external, dict):
            label = str(external.get("title") or "External source")
            url = external.get("url")
            seen[marker] = f"{label} ({url})" if url else label
        else:
            seen[marker] = str(citation.get("document_filename") or "Project document")
    if not seen:
        return ""
    lines = [f"- **[{marker}]** {label}" for marker, label in seen.items()]
    return "\n\n## References\n\n" + "\n".join(lines)


class ReportService:
    """Orchestrates report generation using the agent pipeline.

    ``agent_service``, ``llm_provider`` and ``document_repository`` are optional because
    most operations (create, list, get, delete) need none of them; the operations that
    do raise a clear error if they were not supplied.
    """

    def __init__(
        self,
        *,
        report_repository: ReportRepository,
        agent_service: ResearchAgent | None = None,
        llm_provider: LLMProvider | None = None,
        document_repository: DocumentRepository | None = None,
    ) -> None:
        self._reports = report_repository
        self._agent_service = agent_service
        self._llm = llm_provider
        self._documents = document_repository

    async def create_report(
        self,
        *,
        project_id: UUID,
        type: ReportType,
        title: str,
    ) -> Report:
        """Create a new report and return it in PENDING status."""
        return await self._reports.create(
            project_id=project_id,
            type=type,
            title=title,
        )

    async def generate_report(self, report: Report) -> None:
        """Generate a report from the project's own documents, or record why it cannot.

        A report is only worth having if it is grounded, so the run is refused when the
        project has nothing processed to ground it in, and a run that degrades is marked
        failed rather than saved as if it were finished.
        """
        if self._agent_service is None or self._documents is None:
            raise RuntimeError("ReportService needs an agent service and a document repository.")
        try:
            await self._reports.update_status(report, ReportStatus.GENERATING)

            documents = await self._documents.list_for_project(project_id=report.project_id)
            if not any(document.status == DocumentStatus.READY for document in documents):
                raise ValidationError(
                    "This project has no processed documents to base the report on. "
                    "Upload documents and wait until they are ready."
                )

            result = await self._agent_service.run(
                project_id=report.project_id,
                request=self._build_research_request(report.type, report.title),
                # A report is not a chat turn: keep it out of the user's conversation.
                persist=False,
            )
            if result.degraded:
                raise RuntimeError(
                    f"The research pipeline could not finish: {result.degraded_reason or 'unknown'}"
                )

            content = result.answer.strip()
            if result.citation_warning:
                content = f"{_UNVERIFIED_NOTE}\n\n{content}"
            content += format_references(result.citations)
            await self._reports.update_content(report, content)
        except Exception as e:
            # Mark the report as failed, with a message the user can act on.
            message = e.message if isinstance(e, ValidationError) else f"{e!s}"
            await self._reports.update_error(report, f"Report generation failed: {message}")
            raise

    def _build_research_request(self, report_type: ReportType, title: str) -> str:
        """Build an appropriate research request for the agent pipeline."""
        if report_type == ReportType.LITERATURE_REVIEW:
            return (
                f"Generate a comprehensive literature review on '{title}'. "
                "Provide a structured review with: 1) Introduction explaining the research area, "
                "2) Thematic sections organizing the literature by key themes or approaches, "
                "3) Synthesis highlighting relationships and patterns across sources, "
                "4) Research gaps and limitations identified in the literature, "
                "5) References section with all cited sources. "
                "Ensure all claims are properly cited with inline citations."
            )
        if report_type == ReportType.GAP_ANALYSIS:
            return (
                f"Conduct a research gap analysis on '{title}'. "
                "Identify and analyze: 1) Areas where current research is insufficient "
                "or incomplete, 2) Contradictions or disagreements between different sources, "
                "3) Methodological limitations in existing studies, "
                "4) Unexplored research questions or approaches, "
                "5) Future research directions. "
                "Support each gap identified with specific citations and evidence."
            )
        if report_type == ReportType.SOURCE_COMPARISON:
            return (
                f"Compare and contrast the key sources on '{title}'. "
                "Provide a structured comparison including: "
                "1) Methodology comparison across sources, "
                "2) Key findings and how they align or differ, "
                "3) Limitations and scope of each source, "
                "4) Strengths and weaknesses of different approaches, "
                "5) Summary table highlighting the main differences. "
                "Cite specific sources for each comparison point."
            )
        if report_type == ReportType.SURVEY:
            return (
                f"Create a comprehensive research survey on '{title}'. "
                "Provide an extensive overview including: 1) Background and context, "
                "2) Literature review of key works and developments, "
                "3) Comparative analysis of different approaches and methodologies, "
                "4) Current state of research and recent advances, "
                "5) Research gaps and future directions, "
                "6) Conclusion summarizing the field. "
                "This should be a thorough, well-structured survey suitable for "
                "researchers entering the field."
            )

        # Default case for unknown report types
        return f"Conduct comprehensive research on '{title}' and provide a structured analysis."  # type: ignore[unreachable]

    async def get_report(self, report_id: UUID, project_id: UUID) -> Report | None:
        """Get a report by ID, scoped to a project."""
        return await self._reports.get_by_id_for_project(report_id, project_id)

    async def list_reports(self, project_id: UUID) -> list[Report]:
        """List all reports for a project."""
        return await self._reports.list_for_project(project_id)

    async def delete_report(self, report: Report) -> None:
        """Delete a report."""
        await self._reports.delete(report)

    async def generate_executive_summary(self, report: Report) -> str:
        """A one-page summary of a finished report, written directly by the model.

        The report text is the input: running the research pipeline on it would treat the
        whole report as a search query and summarise whatever that happened to retrieve.
        """
        if self._llm is None:
            raise RuntimeError("ReportService needs an LLM provider to write a summary.")
        if not report.content_markdown:
            raise ValueError("Report has no content to summarize")

        response = await self._llm.complete(
            [
                Message(role="system", content=_SUMMARY_PROMPT),
                Message(
                    role="user",
                    # Truncated to keep the prompt inside the model's context window.
                    content=f"Report title: {report.title}\n\n{report.content_markdown[:10000]}",
                ),
            ],
            "fast",
            900,
        )
        return response.text.strip()
