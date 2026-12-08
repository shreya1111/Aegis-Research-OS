"""``POST /projects/{id}/query`` — hybrid RAG or the agent graph (design
§6.5: "Runs RAG (Phase 4) or the agent graph (Phase 5+)").

Two entry points share one execution path:

* ``/query`` returns the finished answer as JSON.
* ``/query/stream`` returns Server-Sent Events: progress stages, how many
  sources were found, then the answer. The model call itself is not
  token-streamed, because the answer's citations are validated as a whole before
  anything is shown as final; what the user sees progressively is the work.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from typing import Any

from fastapi import APIRouter, Request, status
from fastapi.responses import StreamingResponse

from app.api.deps import (
    ActivityServiceDep,
    AgentServiceDep,
    CurrentUserDep,
    DbSessionDep,
    RagServiceDep,
    RateLimiterDep,
    SettingsDep,
)
from app.api.v1.deps import ProjectInScopeDep
from app.core.envelope import ok
from app.core.errors import AppError, RateLimitError
from app.core.logging import get_logger
from app.db.commit_middleware import defer_commit
from app.db.models.activity import ActivityAction
from app.db.models.project import Project
from app.db.models.user import User
from app.schemas.common import ApiResponse
from app.schemas.query import QueryRequest, QueryResponse
from app.services.activity_service import ActivityService
from app.services.agent_service import AgentService
from app.services.query_routing import requires_agent_pipeline
from app.services.rag_service import EventCallback, RagService

logger = get_logger(__name__)

router = APIRouter(tags=["query"])

#: Seconds of silence before a comment line is sent so proxies keep the
#: connection open while a slow model call is in flight.
_KEEPALIVE_SECONDS = 15.0


async def _enforce_rate_limit(
    rate_limiter: RateLimiterDep, settings: SettingsDep, user: User
) -> None:
    # Highest-value rate limit in the system (design §9.6): bounds LLM cost
    # exhaustion, keyed per user rather than per IP since cost is incurred
    # per account.
    allowed = await rate_limiter.check(
        "query:user",
        str(user.id),
        limit=settings.rate_limit_query_per_minute,
        window_seconds=60,
    )
    if not allowed:
        raise RateLimitError("Too many questions. Please wait a moment and try again.")


async def _execute_query(
    *,
    project: Project,
    body: QueryRequest,
    user: User,
    rag_service: RagService,
    agent_service: AgentService,
    activity_service: ActivityService,
    on_event: EventCallback | None = None,
) -> QueryResponse:
    filters = body.filters.to_retrieval_filters() if body.filters is not None else None

    # A multi-part research request needs the Supervisor to decompose it
    # into subtasks; a single factual lookup stays on the Phase 4 fast path
    # rather than paying for a full agent graph (design §4.2).
    if requires_agent_pipeline(body.question):
        if on_event is not None:
            await on_event("status", {"stage": "agents"})
        result = await agent_service.run(
            project_id=project.id,
            request=body.question,
            conversation_id=body.conversation_id,
            filters=filters,
        )
        # The audit trail records that a question was asked and which path
        # answered it — never the question text itself (design §6.9).
        await activity_service.record(
            project_id=project.id,
            user_id=user.id,
            action=ActivityAction.QUERY_EXECUTED,
            entity_type="query",
            context={"mode": "agent"},
        )
        return QueryResponse.from_agent_result(result)

    answer = await rag_service.answer_question(
        project_id=project.id,
        question=body.question,
        filters=filters,
        conversation_id=body.conversation_id,
        on_event=on_event,
    )
    await activity_service.record(
        project_id=project.id,
        user_id=user.id,
        action=ActivityAction.QUERY_EXECUTED,
        entity_type="query",
        context={"mode": "rag"},
    )
    return QueryResponse.from_answer(answer)


@router.post(
    "/projects/{project_id}/query",
    response_model=ApiResponse[QueryResponse],
    status_code=status.HTTP_200_OK,
    summary="Answer a research question, routing to the agent graph for multi-part requests",
)
async def run_query(
    project: ProjectInScopeDep,
    body: QueryRequest,
    rag_service: RagServiceDep,
    agent_service: AgentServiceDep,
    current_user: CurrentUserDep,
    rate_limiter: RateLimiterDep,
    settings: SettingsDep,
    activity_service: ActivityServiceDep,
) -> ApiResponse[QueryResponse]:
    await _enforce_rate_limit(rate_limiter, settings, current_user)
    response = await _execute_query(
        project=project,
        body=body,
        user=current_user,
        rag_service=rag_service,
        agent_service=agent_service,
        activity_service=activity_service,
    )
    return ok(response)


def _sse(event: str, data: dict[str, Any]) -> str:
    # One JSON object per ``data:`` line; JSON never contains a raw newline.
    return f"event: {event}\ndata: {json.dumps(data, default=str)}\n\n"


@router.post(
    "/projects/{project_id}/query/stream",
    summary="Answer a question as Server-Sent Events (progress, sources, then the answer)",
    response_class=StreamingResponse,
)
async def run_query_stream(
    project: ProjectInScopeDep,
    body: QueryRequest,
    rag_service: RagServiceDep,
    agent_service: AgentServiceDep,
    current_user: CurrentUserDep,
    rate_limiter: RateLimiterDep,
    settings: SettingsDep,
    activity_service: ActivityServiceDep,
    session: DbSessionDep,
    request: Request,
) -> StreamingResponse:
    # The work below keeps using this session after the handler returns, so the commit
    # is managed here (just before the nswer event) rather than at response start.
    defer_commit(request)
    # Checked before the stream opens, so a refusal is an ordinary 429 response.
    await _enforce_rate_limit(rate_limiter, settings, current_user)

    queue: asyncio.Queue[tuple[str, dict[str, Any]] | None] = asyncio.Queue()

    async def on_event(name: str, data: dict[str, Any]) -> None:
        await queue.put((name, data))

    async def work() -> None:
        try:
            response = await _execute_query(
                project=project,
                body=body,
                user=current_user,
                rag_service=rag_service,
                agent_service=agent_service,
                activity_service=activity_service,
                on_event=on_event,
            )
            # Commit before announcing the answer: the client will immediately
            # read history and sources, and the request session would otherwise
            # only commit when the stream closes.
            await session.commit()
            await queue.put(("answer", response.model_dump(mode="json")))
        except AppError as error:
            await session.rollback()
            await queue.put(("error", {"code": str(error.code), "message": error.message}))
        except Exception:
            await session.rollback()
            logger.exception("query.stream.failed", extra={"event": "query.stream.failed"})
            await queue.put(
                ("error", {"code": "INTERNAL_ERROR", "message": "An unexpected error occurred."})
            )
        finally:
            await queue.put(None)

    task = asyncio.create_task(work())

    async def events() -> AsyncIterator[str]:
        try:
            while True:
                try:
                    item = await asyncio.wait_for(queue.get(), timeout=_KEEPALIVE_SECONDS)
                except TimeoutError:
                    yield ": keep-alive\n\n"
                    continue
                if item is None:
                    return
                yield _sse(*item)
        finally:
            # Client disconnected (or finished): stop any work still running.
            if not task.done():
                task.cancel()

    return StreamingResponse(
        events(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
