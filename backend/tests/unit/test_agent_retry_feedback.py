"""The agent pipeline's review loop must actually be able to fix a draft.

Found by acceptance testing against the full stack:

* The Critic could reject a draft, but the regenerated draft was requested with the
  *same prompt*. Responses are cached on the prompt, so the retry returned the very
  draft that had just been rejected and the loop changed nothing.
* After the retry cap, a draft that still cited a source which was never retrieved
  was returned with that citation in the text (only a warning flag was set), where
  the single-shot RAG path strips such markers.
"""

from __future__ import annotations

from typing import Any

import pytest
from test_agent_graph import _base_deps, _initial_state

from app.agents.graph import compile_agent_graph
from app.agents.nodes import _reason
from app.core.llm.provider import LLMResponse, Message

pytestmark = pytest.mark.unit


def _llm(synthesis: Any, critic: Any, prompts: list[str]) -> Any:
    """A scripted model: ``synthesis(n)`` and ``critic(n)`` give the n-th reply (from 0)."""
    seen = {"synthesis": 0, "critic": 0}

    async def complete(
        messages: list[Message], tier: str, max_tokens: int, tools: object = None
    ) -> LLMResponse:
        system = messages[0].content
        if "research supervisor" in system:
            text = "1. Answer the question\nEXTERNAL: no"
        elif "Summarise" in system:
            text = "A summary [Doc 1, p.1]."
        elif "fact-checking" in system:
            text = "ALL SUPPORTED"
        elif "composing the final" in system:
            prompts.append(messages[1].content)
            text = synthesis(seen["synthesis"])
            seen["synthesis"] += 1
        elif "reviewing a synthesised" in system:
            text = critic(seen["critic"])
            seen["critic"] += 1
        else:
            text = "ok"
        return LLMResponse(
            text=text, tokens_in=1, tokens_out=1, model_used="test", estimated_cost_usd=0.0
        )

    return complete


async def _run(complete: Any) -> dict[str, Any]:
    deps = _base_deps(complete=complete)
    return dict(await compile_agent_graph().ainvoke(_initial_state(), context=deps))


async def test_a_rejected_draft_is_regenerated_with_the_critics_reason() -> None:
    prompts: list[str] = []
    llm = _llm(
        synthesis=lambda n: "It cures everything." if n == 0 else "A measured answer [Doc 1, p.1].",
        critic=lambda n: "REVISE: remove the unsupported cure claim" if n == 0 else "APPROVED",
        prompts=prompts,
    )

    result = await _run(llm)

    assert len(prompts) == 2
    assert prompts[0] != prompts[1], "an identical prompt would be answered from the LLM cache"
    assert "remove the unsupported cure claim" in prompts[1]
    assert "It cures everything." in prompts[1], "the model must see what it is being asked to fix"
    assert "rejected" not in prompts[0].lower()
    assert result["final_answer"] == "A measured answer [Doc 1, p.1]."
    assert "cures everything" not in result["final_answer"]


async def test_the_first_draft_carries_no_revision_text() -> None:
    prompts: list[str] = []
    llm = _llm(lambda n: "Fine [Doc 1, p.1].", lambda n: "APPROVED", prompts)

    await _run(llm)

    assert len(prompts) == 1
    assert "Reason:" not in prompts[0]


async def test_an_invented_citation_is_named_to_the_model_on_the_retry() -> None:
    prompts: list[str] = []
    llm = _llm(
        synthesis=lambda n: "Proven [Doc 99, p.1]." if n == 0 else "Supported [Doc 1, p.1].",
        critic=lambda n: "APPROVED",
        prompts=prompts,
    )

    result = await _run(llm)

    assert "[Doc 99, p.1]" in prompts[1], "the bad marker is named"
    assert "[Doc 1, p.1]" in prompts[1], "the valid markers are listed"
    assert result["final_answer"] == "Supported [Doc 1, p.1]."
    assert result["citation_warning"] is False


async def test_a_citation_that_never_resolves_is_removed_from_the_final_answer() -> None:
    llm = _llm(
        synthesis=lambda n: "The effect is proven [Doc 99, p.1] and real [Doc 1, p.1].",
        critic=lambda n: "APPROVED",
        prompts=[],
    )

    result = await _run(llm)

    assert "Doc 99" not in result["final_answer"], "a fabricated source must not reach the user"
    assert "[Doc 1, p.1]" in result["final_answer"], "valid citations are kept"
    assert result["citation_warning"] is True
    assert [c["marker"] for c in result["citations"]] == ["Doc 1, p.1"]


async def test_insufficient_evidence_feedback_reaches_the_next_synthesis() -> None:
    prompts: list[str] = []
    llm = _llm(
        synthesis=lambda n: "Thin answer [Doc 1, p.1].",
        critic=lambda n: (
            "INSUFFICIENT_EVIDENCE: nothing on the second approach" if n == 0 else "APPROVED"
        ),
        prompts=prompts,
    )

    await _run(llm)

    assert len(prompts) == 2
    assert "nothing on the second approach" in prompts[1]


@pytest.mark.parametrize(
    ("verdict", "label", "expected"),
    [
        ("REVISE: too vague", "REVISE", "too vague"),
        ("revise: lower case", "REVISE", "lower case"),
        ("  REVISE:   padded  ", "REVISE", "padded"),
        ("REVISE:", "REVISE", "The draft needs improvement."),
        ("Needs work, no label", "REVISE", "Needs work, no label"),
    ],
)
def test_reason_strips_the_verdict_label(verdict: str, label: str, expected: str) -> None:
    assert _reason(verdict, label) == expected
