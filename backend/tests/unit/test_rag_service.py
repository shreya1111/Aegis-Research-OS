"""Unit tests for RagService: no-source handling, citation retry, progress events."""

from __future__ import annotations

import uuid
from types import SimpleNamespace
from typing import Any

import pytest

from app.core.llm.provider import LLMResponse, Message
from app.services.rag_service import NO_SOURCES_ANSWER, RagService
from app.services.retrieval.types import RetrievalFilters, RetrievedChunk


def _chunk(index: int, *, page: int = 1, unit: str | None = None) -> RetrievedChunk:
    source_ref: dict[str, object] = {"page_start": page, "page_end": page}
    if unit:
        source_ref["unit"] = unit
    return RetrievedChunk(
        chunk_id=uuid.uuid4(),
        document_id=uuid.uuid4(),
        document_filename=f"paper{index}.pdf",
        content=f"Content of source number {index}.",
        source_ref=source_ref,
        rank=index,
    )


class FakeRetrieval:
    def __init__(self, chunks: list[RetrievedChunk]) -> None:
        self._chunks = chunks
        self.filters_seen: list[RetrievalFilters | None] = []

    async def hybrid_search(
        self,
        *,
        project_id: uuid.UUID,
        query: str,
        filters: RetrievalFilters | None = None,
        top_n: int | None = None,
    ) -> list[RetrievedChunk]:
        self.filters_seen.append(filters)
        return self._chunks


class ScriptedLLM:
    def __init__(self, *replies: str) -> None:
        self._replies = list(replies)
        self.calls: list[list[Message]] = []
        self._last = ""

    async def complete(
        self,
        messages: list[Message],
        model_tier: str,
        max_tokens: int,
        tools: list[dict[str, object]] | None = None,
    ) -> LLMResponse:
        self.calls.append(list(messages))
        text = self._replies.pop(0) if self._replies else self._last
        self._last = text
        return LLMResponse(
            text=text, tokens_in=1, tokens_out=1, model_used="m", estimated_cost_usd=0.0
        )


class FakeConversations:
    def __init__(self) -> None:
        self.conversation = SimpleNamespace(id=uuid.uuid4(), title=None)

    async def get_or_create_default(self, *, project_id: uuid.UUID) -> Any:
        return self.conversation

    async def get_by_id_for_project(
        self, conversation_id: uuid.UUID, *, project_id: uuid.UUID
    ) -> Any:
        return self.conversation

    async def set_title_if_unset(self, conversation: Any, title: str) -> None:
        conversation.title = title


class FakeMessages:
    def __init__(self) -> None:
        self.created: list[dict[str, Any]] = []

    async def create(self, **kwargs: Any) -> Any:
        self.created.append(kwargs)
        return SimpleNamespace(id=uuid.uuid4())


class FakeTraces:
    def __init__(self) -> None:
        self.rows: list[dict[str, Any]] = []

    async def create(self, **kwargs: Any) -> None:
        self.rows.append(kwargs)

    async def attach_message(
        self, run_id: uuid.UUID, message_id: uuid.UUID, *, project_id: Any
    ) -> None:
        return None


def _service(
    chunks: list[RetrievedChunk], llm: ScriptedLLM, *, attempts: int = 2
) -> tuple[RagService, FakeMessages, FakeRetrieval]:
    messages, retrieval = FakeMessages(), FakeRetrieval(chunks)
    service = RagService(
        retrieval_service=retrieval,  # type: ignore[arg-type]
        llm_provider=llm,
        conversation_repository=FakeConversations(),  # type: ignore[arg-type]
        message_repository=messages,  # type: ignore[arg-type]
        trace_repository=FakeTraces(),  # type: ignore[arg-type]
        max_regeneration_attempts=attempts,
    )
    return service, messages, retrieval


PROJECT = uuid.uuid4()


@pytest.mark.unit
class TestNoSources:
    async def test_the_model_is_not_called_when_nothing_was_retrieved(self) -> None:
        llm = ScriptedLLM("this would be a guess")
        service, messages, _ = _service([], llm)

        answer = await service.answer_question(project_id=PROJECT, question="What is X?")

        assert llm.calls == []
        assert answer.answer == NO_SOURCES_ANSWER
        assert answer.citations == []
        assert answer.citation_warning is False
        assert [m["role"].value for m in messages.created] == ["user", "assistant"]


@pytest.mark.unit
class TestCitationValidation:
    async def test_a_clean_answer_is_returned_untouched(self) -> None:
        chunks = [_chunk(1, page=4)]
        llm = ScriptedLLM("The result is positive [Doc 1, p.4].")
        service, _, _ = _service(chunks, llm)

        answer = await service.answer_question(project_id=PROJECT, question="Result?")

        assert answer.answer == "The result is positive [Doc 1, p.4]."
        assert answer.citation_warning is False
        assert [c["marker"] for c in answer.citations] == ["Doc 1, p.4"]
        assert len(llm.calls) == 1

    async def test_an_invented_citation_triggers_a_retry_that_says_what_was_wrong(self) -> None:
        chunks = [_chunk(1, page=4)]
        llm = ScriptedLLM(
            "It works [Doc 9, p.2].",  # Doc 9 was never supplied
            "It works [Doc 1, p.4].",
        )
        service, _, _ = _service(chunks, llm)

        answer = await service.answer_question(project_id=PROJECT, question="Does it work?")

        assert answer.answer == "It works [Doc 1, p.4]."
        assert answer.citation_warning is False
        assert len(llm.calls) == 2
        # The retry is a different prompt (so a response cache cannot replay the
        # bad answer) and names both the invented marker and the valid ones.
        feedback = llm.calls[1][-1].content
        assert "[Doc 9, p.2]" in feedback
        assert "[Doc 1, p.4]" in feedback
        assert llm.calls[1] != llm.calls[0]

    async def test_after_the_cap_invented_citations_are_removed_and_flagged(self) -> None:
        chunks = [_chunk(1, page=4)]
        llm = ScriptedLLM("It works [Doc 9, p.2] and holds [Doc 1, p.4].")
        service, messages, _ = _service(chunks, llm, attempts=1)

        answer = await service.answer_question(project_id=PROJECT, question="Does it work?")

        assert answer.citation_warning is True
        assert "Doc 9" not in answer.answer
        assert "[Doc 1, p.4]" in answer.answer
        assert len(llm.calls) == 2  # first try plus one retry, then give up
        # The stored message must not contain the invented reference either.
        saved = next(m for m in messages.created if m["role"].value == "assistant")
        assert "Doc 9" not in saved["content"]
        assert [c["marker"] for c in saved["citations"]] == ["Doc 1, p.4"]

    async def test_ordinary_brackets_are_not_treated_as_citations(self) -> None:
        chunks = [_chunk(1, page=4)]
        llm = ScriptedLLM("Accuracy [1] improved [see Figure 3] [Doc 1, p.4].")
        service, _, _ = _service(chunks, llm)

        answer = await service.answer_question(project_id=PROJECT, question="Result?")

        assert answer.citation_warning is False
        assert len(llm.calls) == 1  # no wasted retry on harmless brackets

    async def test_docx_sources_are_cited_as_sections(self) -> None:
        chunks = [_chunk(1, page=2, unit="section")]
        llm = ScriptedLLM("See the methods [Doc 1, sec.2].")
        service, _, _ = _service(chunks, llm)

        answer = await service.answer_question(project_id=PROJECT, question="Methods?")

        assert answer.citation_warning is False
        assert answer.citations[0]["unit"] == "section"
        assert "sec.2" in llm.calls[0][1].content  # the model is told the section marker


@pytest.mark.unit
class TestFiltersAndEvents:
    async def test_filters_reach_retrieval(self) -> None:
        llm = ScriptedLLM("Answer [Doc 1, p.1].")
        service, _, retrieval = _service([_chunk(1)], llm)
        filters = RetrievalFilters(section_contains="Methods")

        await service.answer_question(project_id=PROJECT, question="Q?", filters=filters)

        assert retrieval.filters_seen == [filters]

    async def test_progress_events_are_emitted_in_order(self) -> None:
        events: list[tuple[str, dict[str, Any]]] = []

        async def on_event(name: str, data: dict[str, Any]) -> None:
            events.append((name, data))

        llm = ScriptedLLM("Answer [Doc 1, p.1].")
        service, _, _ = _service([_chunk(1), _chunk(2)], llm)

        await service.answer_question(project_id=PROJECT, question="Q?", on_event=on_event)

        names = [name for name, _ in events]
        assert names[0] == "status" and events[0][1]["stage"] == "retrieving"
        assert ("sources", {"count": 2}) in events
        stages = [data["stage"] for name, data in events if name == "status"]
        assert stages == ["retrieving", "generating", "checking_citations"]

    async def test_a_retry_is_announced(self) -> None:
        events: list[tuple[str, dict[str, Any]]] = []

        async def on_event(name: str, data: dict[str, Any]) -> None:
            events.append((name, data))

        llm = ScriptedLLM("Bad [Doc 7].", "Good [Doc 1, p.1].")
        service, _, _ = _service([_chunk(1)], llm)

        await service.answer_question(project_id=PROJECT, question="Q?", on_event=on_event)

        assert ("status", {"stage": "regenerating", "attempt": 1}) in events
