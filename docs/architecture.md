# Architecture — Aegis Research OS

Authoritative reference: [`design.md`](../design.md). This document is the Phase 0
deliverable: the high-level architecture at a glance, kept consistent with
[`db-schema.md`](./db-schema.md), [`agents.md`](./agents.md), and
[`api-contract.md`](./api-contract.md).

## Architectural style

A **modular monolith with an agentic core**. Two application services (Next.js
frontend, FastAPI backend) plus two infrastructure services (PostgreSQL with
pgvector, Redis). Inside the backend, boundaries are enforced by module structure
and typed service interfaces rather than network hops.

Four moving parts instead of eight is a deliberate constraint: pgvector replaces a
separate vector store, relational modelling defers a graph database, and FastAPI
`BackgroundTasks` defers a task queue.

## System context

```mermaid
flowchart TB
    U[User Browser] --> FE[Next.js 15 Frontend<br/>App Router · TypeScript · Tailwind]
    FE --> API[FastAPI Backend<br/>Python 3.11+ · Pydantic v2]

    API --> AUTH[Auth Service<br/>JWT · bcrypt]
    API --> DOC[Document Ingestion Service<br/>extract · chunk · embed]
    API --> RAG[Hybrid Retrieval Service<br/>vector + FTS + RRF + re-rank]
    API --> AGENTS[LangGraph Orchestrator<br/>7 core agents]
    API --> REPORT[Report & Export Service<br/>MD → PDF / DOCX / LaTeX]

    AGENTS --> RAG
    AGENTS --> LLM[LLM Provider Abstraction]
    LLM --> OPENAI[OpenAI]
    LLM --> GEMINI[Gemini]
    LLM --> SAMBANOVA[SambaNova]

    AGENTS --> EXT1[arXiv · Semantic Scholar · CORE · CrossRef]
    AGENTS --> EXT2[Web Search — Tavily / SerpAPI]

    DOC --> PG[(PostgreSQL 16 + pgvector)]
    RAG --> PG
    AUTH --> PG
    AGENTS --> PG
    REPORT --> PG
    API --> REDIS[(Redis — cache · rate limit)]
    AGENTS --> REDIS

    API --> BG[Background Processing<br/>FastAPI BackgroundTasks]
    BG --> DOC
    BG --> AGENTS
```

## Layering

Dependencies point inward. Nothing below the API layer imports HTTP types.

```
api  →  services  →  repositories  →  core
```

| Layer | Package | Owns |
| --- | --- | --- |
| API | `app/api` | HTTP surface, validation, envelope, auth dependencies, project scope |
| Agents | `app/agents` | LangGraph graph, shared run state, tools, prompts |
| Services | `app/services` | Business logic: ingestion, retrieval, memory, reports, export |
| Repositories | `app/db/repositories` | Queries. The only place raw SQL — including vector and FTS — is written |
| Core | `app/core` | Config, security, LLM abstraction, cache, logging, errors, envelope |

## Delivered in Phase 0

| Component | State |
| --- | --- |
| Configuration (`app/core/config.py`) | Typed Pydantic settings; the single place environment variables are read |
| Structured logging (`app/core/logging.py`) | JSON logs, one event per line, `request_id`/`run_id` correlation |
| Error contract (`app/core/errors.py`) | Full exception hierarchy mapped centrally to HTTP status and envelope codes |
| Response envelope (`app/core/envelope.py`) | `{ success, data, error }` on every response, plus pagination |
| HTTP middleware (`app/core/middleware.py`) | Request correlation, access logging, security headers |
| Health endpoint (`app/api/health.py`) | Unauthenticated liveness probe at `/health` |
| Frontend shell | Root layout, semantic design tokens for both themes, typed API client |
| Infrastructure | Docker Compose (postgres · redis · backend · frontend), reverse proxy, CI |

Feature routers, database models, migrations, agents, and retrieval arrive in the
phases that own them; nothing is stubbed ahead of its phase.

## Delivered through Phase 12

Phase 0 is the foundation above. Each later phase added the following (see
[`PHASE_LOG.md`](../PHASE_LOG.md) for the per-phase checklist):

| Phase | Added |
| --- | --- |
| 1 | Registration, login, JWT access and refresh tokens, projects |
| 3 | PDF and DOCX ingestion, OCR fallback, token-aware chunking, embeddings |
| 4 | Hybrid retrieval (pgvector + full-text search, RRF fusion, optional re-rank), cited answers |
| 5 | Seven-agent LangGraph pipeline, trace storage, Reasoning Trace panel, project memory |
| 6, 9 | Research reports and PDF, DOCX, and LaTeX export |
| 7 | Knowledge graph: entity extraction, node and edge tables, graph view |
| 8 | Dataset analytics: CSV profiling and sandboxed AI-generated analysis |
| 10 | Project roles (owner, editor, viewer), activity log, notifications, usage dashboard |
| 11 | Request correlation, health checks, CI audits, production compose overlay and proxy |
| 12 | Paper Studio: queued manuscript generation by a separate worker, versions, downloadable artifacts (see below) |

Known limits: ingestion, report and analytics `BackgroundTasks` jobs are not durable across a
restart (ingestion now marks interrupted documents failed on startup and can be retried),
browser tokens live in `localStorage`, and the analytics sandbox's resource caps need POSIX.
Paper generation is the exception: it is queued in Postgres and survives a restart.
Each limit is listed in the phase log.

## Paper Studio (Phase 12)

Paper Studio turns a project's documents and notes into a LaTeX manuscript by driving
[PaperOrchestra](../backend/PAPER_ORCHESTRA_UPSTREAM.md), an upstream multi-agent writer, as a
subprocess. It is the one place the system runs a long, expensive job, so it does not use
`BackgroundTasks`: the API only queues work, and a separate worker runs it.

```mermaid
flowchart LR
    UI[Paper Studio UI] --> API[FastAPI<br/>/papers · /jobs · /artifacts]
    API -->|insert job: queued| PG[(PostgreSQL<br/>papers · paper_jobs · …)]
    W[Paper worker<br/>app/workers/paper_worker.py] -->|claim: FOR UPDATE SKIP LOCKED<br/>lease + heartbeat| PG
    W --> SVC[PaperStudioService]
    SVC --> IB[Input builder<br/>idea_sparse.md · experimental_log.md]
    SVC --> AD[Adapter]
    AD -->|argv list, scrubbed env, own process| CLI[paper_writing_cli.py<br/>PaperOrchestra + TeX Live]
    CLI --> LLM[Gemini / Vertex AI]
    SVC -->|copy outputs| FS[(paper-data volume<br/>storage root)]
    API -->|download: resolved inside root| FS
```

**Job lifecycle.** `POST /papers/{id}/generate` inserts a `queued` job and returns `202`. The
worker claims the oldest queued job with `FOR UPDATE SKIP LOCKED`, so several workers can poll
without ever running the same job. While the upstream runs, the worker renews a **lease** on every
heartbeat and reads the job's `cancellation_requested` flag. Each state change is committed at a
stage boundary so the API (and a cancel request) never waits behind a held row lock.

| Situation | What happens |
| --- | --- |
| Success | A new `paper_versions` row, one `paper_artifacts` row per file (PDF, LaTeX, BibTeX, zip) with size and SHA-256, job `completed` |
| Upstream fails, or exits 0 without a PDF | Job `failed` with a generic message; the detail goes to the log only. An earlier good version stays current |
| User cancels a queued job | Cancelled at once |
| User cancels a running job | The worker sees the flag on its next heartbeat and **kills the child process** |
| Worker is shut down mid-run | The child is killed and the job goes back to `queued` for another worker |
| Worker crashes | The lease expires; any worker requeues the job. After 3 attempts it is failed, so a job that crashes its worker cannot loop forever |

**Trust boundaries.** The upstream is third-party code that talks to a paid API, so the adapter is
deliberately narrow.

- It is started with an argument list, never a shell, from a fixed working directory.
- Its environment is an allow-list: the API keys it needs, `PATH` and a few basics. The JWT secret,
  database URL and every other setting are withheld.
- Callers may set only three generation options (two model names and a cutoff), each a short
  string that cannot start with `-`. Plotting is forced off.
- The template id is a slug checked in the schema and again against the templates directory.
- Document text comes from `get_text_for_project`, so a paper can only read its own project's
  documents; a foreign document id is a 404.
- A download resolves the stored key against the storage root and refuses anything outside it,
  including through a symlink.
- Errors shown to users are fixed sentences. Upstream output is never put in a response.

**Authorisation.** A paper is reached through its project; reads need `viewer`, writes need `editor`,
and anything outside the caller's projects is a `404` indistinguishable from an id that never
existed.

**Deployment.** The worker is an optional Compose overlay
(`deployment/docker-compose.paper.yml`) with its own image (TeX Live, the pinned upstream checkout) and
a `paper-data` volume shared with the API. Without it the API still serves paper CRUD and queues
jobs, which simply wait. See [`paper-studio.md`](./paper-studio.md) for operation and
[`paper-studio-user-guide.md`](./paper-studio-user-guide.md) for use.

**Not built:** figure extraction, knowledge-graph and dataset inputs, citation verification (the
references table stays empty), an approval flow, and an in-browser editor.
## Communication

| From → To | Mechanism |
| --- | --- |
| Browser → Frontend | HTTPS, Next.js App Router |
| Frontend → Backend | REST/JSON, uniform envelope, `Authorization: Bearer` |
| Frontend ← Backend (answers) | Streaming response (SSE / chunked) |
| Frontend ← Backend (traces) | SSE stream of agent trace events |
| API → Services | In-process calls across typed interfaces |
| Orchestrator → Agents | LangGraph state transitions over a shared `AgentRunState` |
| Agents → LLM | `await provider.complete(...)` — cache-checked, tier-tagged, budget-bounded |
| Backend → PostgreSQL | SQLAlchemy 2.0 async, Alembic-managed schema |
| Backend → Redis | Async client: cache, rate limits, run status |

## Non-functional targets

| Target | Value |
| --- | --- |
| Simple RAG question, end to end | < 8 s |
| Multi-agent research request | < 2 min |
| External academic API response | < 5 s (p95) |
| Citation validity | 100% of citations resolve to a retrieved chunk |
| Cold-start reproducibility | Fresh clone + README → running stack, no undocumented steps |
