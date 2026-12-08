"""Run the gold-standard evaluation against the real application stack.

    python -m evaluation.run_eval                 # retrieval metrics, no LLM spend
    python -m evaluation.run_eval --llm live      # also answers, using the configured LLM

The application runs in-process, exactly as the integration tests run it, but
against a throwaway ``aegis_eval`` database that is created before and dropped
after, so development data is never touched. Embeddings use the real model, so
the retrieval numbers are those of the real pipeline.

``--llm fake`` (the default) answers with a stub that cites the top source. It
costs nothing and measures retrieval and the citation plumbing, but says nothing
about answer quality, so keyword recall is reported only for ``--llm live``.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import tempfile
import time
import uuid
from collections.abc import AsyncIterator, Sequence
from contextlib import ExitStack
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any
from unittest.mock import patch

from fakeredis.aioredis import FakeRedis
from httpx import ASGITransport, AsyncClient, Response
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.api.deps import get_llm_provider_dep
from app.core.cache import RateLimiter, TokenDenylist, get_rate_limiter, get_token_denylist
from app.core.config import Settings, get_settings
from app.core.llm.provider import LLMResponse, Message, ModelTier
from app.core.llm.registry import reset_llm_provider_cache
from app.db.models import Base
from app.db.session import get_db_session
from app.main import create_app
from evaluation.fixtures import GoldQuestion, build_documents, load_gold_set, load_questions
from evaluation.metrics import (
    check_citations,
    contains_evidence,
    hit_at_k,
    keyword_recall,
    mean,
    percentile,
    precision_at_k,
    reciprocal_rank,
)

EVAL_DATABASE = "aegis_eval"
API = "/api/v1"
PASSWORD = "evaluation-password-1"  # noqa: S105 - throwaway account in a throwaway database


class CitingStubLLM:
    """Answers with the first source's citation marker and nothing else.

    Lets the whole query path run, citation checks included, without a model.
    """

    async def complete(
        self,
        messages: list[Message],
        model_tier: ModelTier,
        max_tokens: int,
        tools: list[dict[str, object]] | None = None,
    ) -> LLMResponse:
        context = messages[1].content if len(messages) > 1 else ""
        start = context.find("[Doc")
        marker = context[start : context.find("]", start) + 1] if start >= 0 else ""
        return LLMResponse(
            text=f"The documents address this {marker}.",
            tokens_in=0,
            tokens_out=0,
            model_used="stub",
            estimated_cost_usd=0.0,
        )


@dataclass
class QuestionResult:
    id: str
    question: str
    expected_document: str
    error: str | None = None
    latency_seconds: float | None = None
    retrieved_documents: list[str] = field(default_factory=list)
    chunk_relevant: list[bool] = field(default_factory=list)
    document_relevant: list[bool] = field(default_factory=list)
    precision_at_k: float = 0.0
    document_precision_at_k: float = 0.0
    hit_at_k: float = 0.0
    reciprocal_rank: float = 0.0
    answer: str = ""
    keyword_recall: float | None = None
    citations_emitted: int = 0
    citations_resolved: int = 0
    citation_warning: bool = False


def build_settings(args: argparse.Namespace, data_dir: str) -> Settings:
    """The environment's settings, pointed at the throwaway database.

    Chunking is deliberately small. The gold documents are short, so at the
    production chunk size each would be a single chunk and precision@k would
    have nothing to rank.
    """
    base = get_settings()
    database_url = make_url(str(base.postgres_url)).set(database=EVAL_DATABASE)
    overrides: dict[str, Any] = {
        "environment": "development",
        "log_level": "WARNING",
        "postgres_url": database_url.render_as_string(hide_password=False),
        "jwt_secret": "evaluation-secret-of-sufficient-length-32bytes",
        "rate_limit_login_per_minute": 10_000,
        "rate_limit_register_per_minute": 10_000,
        "rate_limit_query_per_minute": 10_000,
        "data_dir": data_dir,
        "chunk_tokens": args.chunk_tokens,
        "chunk_overlap_tokens": min(args.chunk_overlap_tokens, args.chunk_tokens - 1),
        "retrieval_rerank_enabled": args.rerank,
    }
    # Validated like any other configuration, rather than copied past validation.
    return Settings(**{**base.model_dump(), **overrides})


async def recreate_database(admin_url: str) -> None:
    engine = create_async_engine(admin_url, isolation_level="AUTOCOMMIT")
    try:
        async with engine.connect() as connection:
            await connection.execute(
                text(f'DROP DATABASE IF EXISTS "{EVAL_DATABASE}" WITH (FORCE)')
            )
            await connection.execute(text(f'CREATE DATABASE "{EVAL_DATABASE}"'))
    finally:
        await engine.dispose()


async def drop_database(admin_url: str) -> None:
    engine = create_async_engine(admin_url, isolation_level="AUTOCOMMIT")
    try:
        async with engine.connect() as connection:
            await connection.execute(
                text(f'DROP DATABASE IF EXISTS "{EVAL_DATABASE}" WITH (FORCE)')
            )
    finally:
        await engine.dispose()


def _data(response: Response) -> Any:
    body = response.json()
    if not body.get("success"):
        raise RuntimeError(f"{response.request.method} {response.request.url.path}: {body}")
    return body["data"]


async def wait_until_ready(
    client: AsyncClient,
    headers: dict[str, str],
    project_id: str,
    expected: int,
    give_up_after: float,
) -> list[dict[str, Any]]:
    deadline = time.monotonic() + give_up_after
    while True:
        response = await client.get(f"{API}/projects/{project_id}/documents", headers=headers)
        documents: list[dict[str, Any]] = _data(response)
        if len(documents) == expected and all(
            d["status"] in {"ready", "failed"} for d in documents
        ):
            return documents
        if time.monotonic() > deadline:
            raise TimeoutError("Documents did not finish processing in time.")
        await asyncio.sleep(1.0)


def score_question(
    question: GoldQuestion,
    sources: Sequence[dict[str, Any]],
    expected_filename: str,
    k: int,
) -> QuestionResult:
    ordered = sorted(sources, key=lambda source: source["rank"])
    chunk_flags = [contains_evidence(source["content"], question.evidence) for source in ordered]
    document_flags = [source["document_filename"] == expected_filename for source in ordered]
    return QuestionResult(
        id=question.id,
        question=question.question,
        expected_document=expected_filename,
        retrieved_documents=[source["document_filename"] for source in ordered],
        chunk_relevant=chunk_flags,
        document_relevant=document_flags,
        precision_at_k=precision_at_k(chunk_flags, k),
        document_precision_at_k=precision_at_k(document_flags, k),
        hit_at_k=hit_at_k(chunk_flags, k),
        reciprocal_rank=reciprocal_rank(chunk_flags),
    )


def summarise(
    results: Sequence[QuestionResult], *, live: bool, cost: float | None
) -> dict[str, Any]:
    answered = [r for r in results if r.error is None]
    latencies = [r.latency_seconds for r in answered if r.latency_seconds is not None]
    with_citations = [r for r in answered if r.citations_emitted > 0]

    summary: dict[str, Any] = {
        "questions": len(results),
        "answered": len(answered),
        "failed": len(results) - len(answered),
        "precision_at_k": mean([r.precision_at_k for r in answered]),
        "document_precision_at_k": mean([r.document_precision_at_k for r in answered]),
        "hit_rate_at_k": mean([r.hit_at_k for r in answered]),
        "mrr": mean([r.reciprocal_rank for r in answered]),
        "citation_validity": mean(
            [r.citations_resolved / r.citations_emitted for r in with_citations]
        ),
        "answers_with_a_citation": (len(with_citations) / len(answered)) if answered else None,
        "citation_warning_rate": (
            sum(r.citation_warning for r in answered) / len(answered) if answered else None
        ),
        "latency_mean_seconds": mean(latencies),
        "latency_p95_seconds": percentile(latencies, 0.95),
        "cost_per_query_usd": (cost / len(answered)) if cost is not None and answered else None,
    }
    summary["keyword_recall"] = (
        mean([r.keyword_recall for r in answered if r.keyword_recall is not None]) if live else None
    )
    return summary


def _fmt(value: float | None, digits: int = 3) -> str:
    return "n/a" if value is None else f"{value:.{digits}f}"


def render_report(summary: dict[str, Any], results: Sequence[QuestionResult], k: int) -> str:
    lines = [
        f"# Gold-standard evaluation ({summary['answered']}/{summary['questions']} answered)",
        "",
        "| Metric | Value |",
        "|---|---|",
        f"| Chunk precision@{k} | {_fmt(summary['precision_at_k'])} |",
        f"| Document precision@{k} | {_fmt(summary['document_precision_at_k'])} |",
        f"| Hit rate@{k} | {_fmt(summary['hit_rate_at_k'])} |",
        f"| MRR | {_fmt(summary['mrr'])} |",
        f"| Citation validity | {_fmt(summary['citation_validity'])} |",
        f"| Answers with a citation | {_fmt(summary['answers_with_a_citation'])} |",
        f"| Citation warning rate | {_fmt(summary['citation_warning_rate'])} |",
        f"| Keyword recall | {_fmt(summary['keyword_recall'])} |",
        f"| Latency mean / p95 (s) | {_fmt(summary['latency_mean_seconds'], 2)}"
        f" / {_fmt(summary['latency_p95_seconds'], 2)} |",
        f"| Cost per query (USD) | {_fmt(summary['cost_per_query_usd'], 5)} |",
        "",
        f"| Question | P@{k} | Hit | RR | Latency (s) | Note |",
        "|---|---|---|---|---|---|",
    ]
    for result in results:
        note = result.error or ("citation warning" if result.citation_warning else "")
        lines.append(
            f"| {result.id} | {_fmt(result.precision_at_k, 2)} | {_fmt(result.hit_at_k, 0)} "
            f"| {_fmt(result.reciprocal_rank, 2)} | {_fmt(result.latency_seconds, 2)} | {note} |"
        )
    return "\n".join(lines)


async def evaluate(args: argparse.Namespace) -> tuple[dict[str, Any], list[QuestionResult]]:
    live = args.llm == "live"
    gold = load_gold_set()
    questions = load_questions(gold)
    fixtures = build_documents(gold)
    filename_by_id = {fixture.id: fixture.filename for fixture in fixtures}

    with tempfile.TemporaryDirectory(prefix="aegis-eval-") as data_dir:
        settings = build_settings(args, data_dir)
        database_url = make_url(str(settings.postgres_url))
        admin_url = database_url.set(database="postgres").render_as_string(hide_password=False)

        await recreate_database(admin_url)
        engine = create_async_engine(str(settings.postgres_url), pool_pre_ping=True)
        patches = ExitStack()
        try:
            async with engine.begin() as connection:
                await connection.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
                await connection.run_sync(Base.metadata.create_all)

            session_factory = async_sessionmaker(
                bind=engine, expire_on_commit=False, autoflush=False
            )

            async def get_session() -> AsyncIterator[AsyncSession]:
                async with session_factory() as session:
                    try:
                        yield session
                        await session.commit()
                    except Exception:
                        await session.rollback()
                        raise

            # Background ingestion opens its own session; point it at this database too.
            patches.enter_context(
                patch("app.db.session.get_session_factory", lambda: session_factory)
            )
            # Ingestion runs as a background task, outside request dependencies, so it
            # reads the process-wide settings. Without this it would ignore the chunk
            # size above and store uploads under the real data directory.
            patches.enter_context(
                patch("app.services.ingestion.runner.get_settings", lambda: settings)
            )

            fake_redis = FakeRedis(decode_responses=True)
            application = create_app(settings)
            application.dependency_overrides[get_settings] = lambda: settings
            application.dependency_overrides[get_db_session] = get_session
            application.dependency_overrides[get_token_denylist] = lambda: TokenDenylist(fake_redis)
            application.dependency_overrides[get_rate_limiter] = lambda: RateLimiter(fake_redis)

            if live:
                # A fresh in-memory cache, so every question really calls the model and
                # the latency and cost figures are not flattered by earlier runs.
                patches.enter_context(
                    patch("app.core.llm.registry.get_redis_client", lambda: fake_redis)
                )
                reset_llm_provider_cache()
            else:
                stub = CitingStubLLM()
                application.dependency_overrides[get_llm_provider_dep] = lambda: stub

            transport = ASGITransport(app=application)
            async with AsyncClient(
                transport=transport, base_url="http://evaluation", timeout=300.0
            ) as client:
                email = f"eval-{uuid.uuid4().hex[:8]}@example.com"
                _data(
                    await client.post(
                        f"{API}/auth/register",
                        json={"email": email, "password": PASSWORD, "name": "Evaluation"},
                    )
                )
                token = _data(
                    await client.post(
                        f"{API}/auth/login", json={"email": email, "password": PASSWORD}
                    )
                )["access_token"]
                headers = {"Authorization": f"Bearer {token}"}

                project = _data(
                    await client.post(
                        f"{API}/projects",
                        json={"title": "Gold-standard evaluation"},
                        headers=headers,
                    )
                )
                project_id: str = project["id"]

                for fixture in fixtures:
                    _data(
                        await client.post(
                            f"{API}/projects/{project_id}/documents",
                            files={"file": (fixture.filename, fixture.content, fixture.mime_type)},
                            headers=headers,
                        )
                    )
                documents = await wait_until_ready(
                    client, headers, project_id, len(fixtures), args.ingest_timeout
                )
                failed = [d["filename"] for d in documents if d["status"] == "failed"]
                if failed:
                    raise RuntimeError(f"Fixture documents failed to ingest: {failed}")

                usage_before = _data(
                    await client.get(f"{API}/projects/{project_id}/usage", headers=headers)
                )

                results: list[QuestionResult] = []
                for question in questions:
                    result = QuestionResult(
                        id=question.id,
                        question=question.question,
                        expected_document=filename_by_id[question.document],
                    )
                    started = time.perf_counter()
                    response = await client.post(
                        f"{API}/projects/{project_id}/query",
                        json={"question": question.question},
                        headers=headers,
                    )
                    elapsed = time.perf_counter() - started
                    body = response.json()

                    if not body.get("success"):
                        result.error = body.get("error", {}).get("message", "request failed")
                        results.append(result)
                        continue

                    payload = body["data"]
                    scored = score_question(
                        question, payload["sources"], filename_by_id[question.document], args.k
                    )
                    scored.latency_seconds = elapsed
                    scored.answer = payload["answer"]
                    scored.citation_warning = bool(payload["citation_warning"])
                    check = check_citations(
                        payload["answer"], [c["marker"] for c in payload["citations"]]
                    )
                    scored.citations_emitted = check.emitted
                    scored.citations_resolved = check.resolved
                    if live:
                        scored.keyword_recall = keyword_recall(payload["answer"], question.keywords)
                    results.append(scored)

                usage_after = _data(
                    await client.get(f"{API}/projects/{project_id}/usage", headers=headers)
                )
                cost = float(usage_after["estimated_cost"]) - float(usage_before["estimated_cost"])
        finally:
            patches.close()
            await engine.dispose()
            if not args.keep_database:
                await drop_database(admin_url)

    return summarise(results, live=live, cost=cost if live else None), results


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0] if __doc__ else None)
    parser.add_argument(
        "--llm",
        choices=["fake", "live"],
        default="fake",
        help="fake: stub that cites the top source (no spend); live: the configured provider",
    )
    parser.add_argument("--k", type=int, default=5, help="cut-off for precision and hit rate")
    parser.add_argument("--chunk-tokens", type=int, default=250)
    parser.add_argument("--chunk-overlap-tokens", type=int, default=40)
    parser.add_argument("--rerank", action="store_true", help="enable the cross-encoder reranker")
    parser.add_argument("--ingest-timeout", type=float, default=300.0)
    parser.add_argument("--output", type=Path, help="also write the full results here as JSON")
    parser.add_argument("--keep-database", action="store_true", help="do not drop aegis_eval")
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)
    summary, results = asyncio.run(evaluate(args))
    print(render_report(summary, results, args.k))

    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(
            json.dumps(
                {
                    "llm": args.llm,
                    "k": args.k,
                    "chunk_tokens": args.chunk_tokens,
                    "rerank": args.rerank,
                    "summary": summary,
                    "questions": [asdict(result) for result in results],
                },
                indent=2,
            ),
            encoding="utf-8",
        )
    return 0 if summary["failed"] == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
