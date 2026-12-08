# Aegis Research OS

Autonomous multi-agent AI research assistant. Create a project workspace, upload your
sources, and ask research-grade questions: a coordinated set of specialised agents
plans the work, retrieves evidence from your documents and the open academic web,
verifies claims against those sources, and composes cited research artifacts you can
export as PDF, DOCX, or LaTeX. **Paper Studio** drafts a LaTeX manuscript from a project's documents and notes.

Three commitments shape the system:

- **Grounded, never guessed.** Every claim carries a citation to a chunk that was
  actually retrieved, enforced by a validation gate plus dedicated Fact-Checker and
  Critic agents.
- **Transparent reasoning.** A Reasoning Trace panel shows which agent ran, what it
  produced, and what it cost — in tokens, latency, and dollars.
- **Operationally simple.** Four moving parts: PostgreSQL (with pgvector), Redis,
  FastAPI, Next.js.

## Documentation

| Document | Contents |
| --- | --- |
| [`design.md`](./design.md) | Full system design — the authoritative reference |
| [`docs/architecture.md`](./docs/architecture.md) | Architecture at a glance, layering, delivered state |
| [`docs/db-schema.md`](./docs/db-schema.md) | ER diagram, tables, indexing, multi-tenancy |
| [`docs/agents.md`](./docs/agents.md) | The seven core agents: purpose, I/O, tier, tools |
| [`docs/api-contract.md`](./docs/api-contract.md) | Endpoints, roles, envelope, error codes, rate limits |
| [`docs/paper-studio-user-guide.md`](./docs/paper-studio-user-guide.md) | Using Paper Studio: writing a paper, materials, generation, what to check |
| [`docs/paper-studio.md`](./docs/paper-studio.md) | Running and testing Paper Studio: the worker, settings, security model, tests |
| [`backend/evaluation/`](./backend/evaluation/README.md) | Gold-standard retrieval evaluation and the stack smoke test |

## Technology

| Layer | Choice |
| --- | --- |
| Frontend | Next.js 15 (App Router), TypeScript, Tailwind CSS |
| Backend | FastAPI, Python 3.11+, Pydantic v2 |
| Database | PostgreSQL 16 with pgvector — relational data, embeddings, and full-text search |
| Cache | Redis — response cache, external-source cache, rate limiting, run status |
| Orchestration | LangGraph (from Phase 5) |
| Deployment | Docker Compose; single VM or PaaS |

## Prerequisites

- Docker and Docker Compose — the only requirement for running the full stack
- For running a workspace directly: Python 3.11+ and Node.js 20+

## Quick start

```bash
git clone <repository-url>
cd aegis-research-os

# Create .env from the documented contract, then set POSTGRES_PASSWORD
cp .env.example .env

docker compose --env-file .env -f deployment/docker-compose.yml -f deployment/docker-compose.dev.yml up
```

| Service | URL |
| --- | --- |
| Frontend | http://localhost:3000 |
| Backend health | http://localhost:8000/health |
| API docs (non-production only) | http://localhost:8000/docs |

The landing page reports whether the API is reachable, so a successful start is
visible without reading logs.

`--env-file .env` is required: Compose otherwise looks for `.env` next to the compose
files (`deployment/`), not in the repository root.

## Local development without Docker

One script provisions both workspaces and is safe to re-run:

```powershell
# Windows
pwsh ./scripts/dev-setup.ps1
```

```bash
# Linux / macOS
./scripts/dev-setup.sh
```

Then run each workspace directly:

```bash
# Backend — from backend/
.venv/bin/python -m uvicorn app.main:app --reload      # Windows: .venv\Scripts\python.exe

# Frontend — from frontend/
npm run dev
```

## Quality gates

`scripts/verify.ps1` (or `verify.sh`) runs every gate in the same order as CI:

| Workspace | Gates |
| --- | --- |
| Backend | `ruff check`, `ruff format --check`, `mypy app tests evaluation`, `pytest` |
| Frontend | `prettier --check`, `eslint`, `tsc --noEmit`, `vitest run`, `next build` |

CI additionally audits dependencies (`pip-audit`, `npm audit`) and builds both Docker
images. LLM providers are always stubbed in tests: the suite is deterministic and
never spends API budget.

Backend integration tests run against a real PostgreSQL instance and need a
dedicated `aegis_test` database (schema is created and dropped per test, so this
database stays empty between runs — it only needs to exist once):

```bash
docker compose --env-file .env -f deployment/docker-compose.yml -f deployment/docker-compose.dev.yml \
  exec postgres psql -U aegis -d aegis -c "CREATE DATABASE aegis_test"
```

## Paper Studio

Paper Studio needs a separate worker, so it is an optional Compose overlay. Without it the pages
and API work and generation jobs wait in the queue.

```bash
# Set GEMINI_API_KEY (or VERTEX_AI_PROJECT and VERTEX_AI_LOCATION) in .env, then:
docker compose --env-file .env -f deployment/docker-compose.yml \
  -f deployment/docker-compose.dev.yml -f deployment/docker-compose.paper.yml up -d
```

The worker image carries TeX Live and is large: build it on its own first
(`… build paper-worker`). See [`docs/paper-studio.md`](./docs/paper-studio.md).

## Evaluation and smoke test

Two scripts under `backend/evaluation/` (run from `backend/`):

```bash
python -m evaluation.run_eval                    # retrieval precision@k, hit rate, MRR on a gold set
python -m evaluation.run_eval --llm live         # also answer quality, latency, cost (spends LLM credit)
python -m evaluation.smoke --base-url http://localhost:8000   # walks the main flows on a running stack
```

`run_eval` uses a throwaway database and the real embedding model; `smoke` exercises the deployed
containers. See [`backend/evaluation/README.md`](./backend/evaluation/README.md) for the results so far.
## Configuration

`.env.example` is the configuration contract (`deployment/.env.example` is an identical copy used by the setup scripts) — every variable documented
with a placeholder, extended by the phase that introduces it. `.env` is gitignored and
must never be committed. Secrets are read only through the typed settings object in
`backend/app/core/config.py`; a missing or malformed value fails at startup rather
than mid-request. Only non-sensitive `NEXT_PUBLIC_`-prefixed values reach the browser.

## Repository layout

```
aegis-research-os/
├── frontend/          Next.js 15 App Router — app/ components/ lib/ types/ tests/
├── backend/           FastAPI — app/{api,agents,core,db,schemas,services,workers}, tests/, evaluation/
├── docs/              Architecture, schema, agent roster, API contract
├── deployment/        Compose files, Dockerfiles, reverse proxy, .env.example
├── scripts/           dev-setup, verify
└── .github/workflows/ CI pipeline
```

## Security notes

- JWT access and refresh tokens, bcrypt password hashing, Redis-backed revocation.
- Project-scoped authorisation resolved as a dependency before any handler body runs;
  unauthorised access returns 404.
- Uniform error envelope: stable codes and safe messages outward, detail to logs only.
- Structured JSON logs correlated by `request_id`; passwords, tokens, keys, and full
  document text are never logged.
- **Dependency audits:** the frontend runs on the maintained Next.js 15 line. CI fails
  on critical `npm audit` and `pip-audit` findings and prints the remainder rather than
  suppressing them.
- **Token storage:** the browser keeps access and refresh tokens in `localStorage`
  (design §9.2 accepts this for the MVP). An XSS bug would expose them; the short
  access-token TTL and server-side revocation limit the damage. Moving to httpOnly
  cookies is the planned hardening step.
- **Analytics sandbox:** AI-generated analysis code runs in a resource-limited child
  process. The memory, CPU, and file-size caps need POSIX, so the backend refuses to
  run generated code on a non-POSIX host when `ENVIRONMENT=production`.
- **Background jobs:** ingestion, reports, and analytics use FastAPI `BackgroundTasks`,
  which are not durable across a restart. Their status is stored in the database so a
  stuck job is visible and can be re-run (design §R18); interrupted ingestion is marked failed
  on startup and can be retried. Paper generation is queued in Postgres and run by a worker with
  leases, so it survives restarts.
- **Paper generation** runs a third-party tool as a subprocess: no shell, a scrubbed environment,
  whitelisted options, and a download path that cannot leave its storage root. Details and the
  tests that cover them are in [`docs/paper-studio.md`](./docs/paper-studio.md).

## Licence

MIT.
