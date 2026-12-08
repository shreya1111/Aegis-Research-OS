"""Build the real :class:`AgentService` without a web request.

Request handlers get their collaborators through FastAPI dependencies
(``app/api/deps.py``). Work that runs after the response, such as report generation in a
background task, has no request to hang dependencies on, and used to fall back on a
canned stand-in instead (so reports contained template text and never touched the
project's documents). This assembles the same service from a session and the settings.

Keep it in step with ``get_agent_service`` in ``app/api/deps.py``.
"""

from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.deps import AgentDeps
from app.core.cache import get_redis_client
from app.core.config import Settings
from app.core.llm.registry import get_llm_provider
from app.db.repositories.agent_trace_repository import AgentTraceRepository
from app.db.repositories.conversation_repository import ConversationRepository
from app.db.repositories.document_chunk_repository import DocumentChunkRepository
from app.db.repositories.message_repository import MessageRepository
from app.db.repositories.project_memory_repository import ProjectMemoryRepository
from app.services.agent_run_status import AgentRunStatusCache
from app.services.agent_service import AgentService
from app.services.embedding_service import get_embedding_service
from app.services.external_sources.cache import ExternalSourceCache
from app.services.external_sources.external_source_service import ExternalSourceService
from app.services.memory_service import MemoryService
from app.services.retrieval.reranker import CrossEncoderReranker
from app.services.retrieval.retrieval_service import RetrievalService


def build_agent_service(session: AsyncSession, settings: Settings) -> AgentService:
    """The agent pipeline, wired to ``session`` and ``settings`` like a request's would be."""
    llm = get_llm_provider(settings)
    traces = AgentTraceRepository(session)
    retrieval = RetrievalService(
        chunk_repository=DocumentChunkRepository(session),
        embedding_service=get_embedding_service(settings),
        reranker=(
            CrossEncoderReranker(model_name=settings.retrieval_rerank_model)
            if settings.retrieval_rerank_enabled
            else None
        ),
        top_k=settings.retrieval_top_k,
        top_n=settings.retrieval_top_n,
        rrf_k=settings.retrieval_rrf_k,
        rerank_enabled=settings.retrieval_rerank_enabled,
    )
    external = ExternalSourceService(
        cache=ExternalSourceCache(
            get_redis_client(), ttl_seconds=settings.external_source_cache_ttl_seconds
        ),
        timeout_seconds=settings.external_source_timeout_seconds,
        max_results=settings.external_source_max_results,
        semantic_scholar_api_key=settings.semantic_scholar_api_key,
        core_api_key=settings.core_api_key,
    )
    deps = AgentDeps(
        retrieval_service=retrieval,
        external_source_service=external,
        llm_provider=llm,
        memory_service=MemoryService(
            memory_repository=ProjectMemoryRepository(session), llm_provider=llm
        ),
        trace_repository=traces,
        max_subtasks=settings.agent_max_subtasks,
        max_retries=settings.agent_max_retries,
    )
    return AgentService(
        deps=deps,
        conversation_repository=ConversationRepository(session),
        message_repository=MessageRepository(session),
        trace_repository=traces,
        run_status_cache=AgentRunStatusCache(
            get_redis_client(), ttl_seconds=settings.agent_run_status_ttl_seconds
        ),
    )
