"""Report generation: the reference list, and the chat-free agent run it relies on."""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest

from app.agents.state import AgentRunState
from app.services.agent_service import AgentService
from app.services.report_service import format_references

pytestmark = pytest.mark.unit


class TestFormatReferences:
    def test_lists_each_cited_document_once(self) -> None:
        citations: list[dict[str, object]] = [
            {"marker": "Doc 1, p.2", "document_filename": "a.pdf"},
            {"marker": "Doc 1, p.2", "document_filename": "a.pdf"},
            {"marker": "Doc 2, sec.3", "document_filename": "b.docx"},
        ]

        text = format_references(citations)

        assert text.startswith("\n\n## References\n\n")
        assert text.count("a.pdf") == 1
        assert "- **[Doc 1, p.2]** a.pdf" in text
        assert "- **[Doc 2, sec.3]** b.docx" in text

    def test_keeps_the_order_in_which_sources_were_first_cited(self) -> None:
        text = format_references(
            [
                {"marker": "Doc 2, p.1", "document_filename": "second.pdf"},
                {"marker": "Doc 1, p.1", "document_filename": "first.pdf"},
            ]
        )

        assert text.index("second.pdf") < text.index("first.pdf")

    def test_names_an_external_source_with_its_link(self) -> None:
        text = format_references(
            [
                {
                    "marker": "arXiv 1",
                    "external_source": {"title": "A Paper", "url": "https://arxiv.org/abs/1"},
                }
            ]
        )

        assert "A Paper (https://arxiv.org/abs/1)" in text

    def test_an_external_source_without_a_link_is_still_named(self) -> None:
        text = format_references(
            [{"marker": "S2 1", "external_source": {"title": "No Link", "url": None}}]
        )

        assert "**[S2 1]** No Link" in text
        assert "None" not in text

    def test_a_citation_without_a_filename_falls_back_to_a_generic_label(self) -> None:
        assert "Project document" in format_references([{"marker": "Doc 1, p.1"}])

    def test_no_citations_means_no_section_at_all(self) -> None:
        assert format_references([]) == ""

    def test_blank_markers_are_ignored(self) -> None:
        assert format_references([{"marker": "  "}, {"document_filename": "x.pdf"}]) == ""


class _Graph:
    """A compiled graph stand-in that finishes with one fixed update."""

    async def astream(self, state: Any, **_kwargs: Any) -> AsyncIterator[dict[str, Any]]:
        yield {"critic": {"final_answer": "Answer [Doc 1, p.1].", "citations": [], "subtasks": []}}


def _service(messages: AsyncMock, conversations: AsyncMock, traces: AsyncMock) -> AgentService:
    deps = MagicMock()
    deps.max_retries = 1
    status = MagicMock()
    status.set_status = AsyncMock()
    return AgentService(
        deps=deps,
        conversation_repository=conversations,
        message_repository=messages,
        trace_repository=traces,
        run_status_cache=status,
        graph=_Graph(),  # type: ignore[arg-type]
    )


def _repos() -> tuple[AsyncMock, AsyncMock, AsyncMock]:
    conversations = AsyncMock()
    conversations.get_or_create_default = AsyncMock(return_value=MagicMock(id=uuid4(), title=None))
    conversations.set_title_if_unset = AsyncMock()
    messages = AsyncMock()
    messages.create = AsyncMock(return_value=MagicMock(id=uuid4()))
    traces = AsyncMock()
    traces.attach_message = AsyncMock()
    return messages, conversations, traces


async def test_a_chat_run_saves_the_exchange_to_the_conversation() -> None:
    messages, conversations, traces = _repos()

    result = await _service(messages, conversations, traces).run(
        project_id=uuid4(), request="What is X?"
    )

    assert messages.create.await_count == 2
    conversations.set_title_if_unset.assert_awaited_once()
    traces.attach_message.assert_awaited_once()
    assert result.answer == "Answer [Doc 1, p.1]."


async def test_a_non_chat_run_leaves_the_conversation_alone() -> None:
    """A report is written on the user's behalf; it is not a message they sent."""
    messages, conversations, traces = _repos()

    result = await _service(messages, conversations, traces).run(
        project_id=uuid4(), request="Write a literature review on Y", persist=False
    )

    conversations.get_or_create_default.assert_not_awaited()
    messages.create.assert_not_awaited()
    conversations.set_title_if_unset.assert_not_awaited()
    traces.attach_message.assert_not_awaited()
    assert result.answer == "Answer [Doc 1, p.1]."
    assert result.message_id is not None


def test_the_run_state_type_still_allows_the_feedback_field() -> None:
    state: AgentRunState = {"revision_feedback": "fix it"}

    assert state["revision_feedback"] == "fix it"
