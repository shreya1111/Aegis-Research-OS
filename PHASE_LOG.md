# Aegis Research OS - Phase Log

## Phase 0: Analysis & Planning
- ✅ Requirements gathered and documented in design.md
- ✅ Architecture specified (modular monolith with agentic core)
- ✅ Database design (PostgreSQL + pgvector, Redis)
- ✅ API contract defined

## Phase 1: Authentication & Projects
- ✅ FR-A: Registration, login, bcrypt hashing, JWT tokens
- ✅ FR-B: Project create/list/access with ownership
- ✅ Tests: Registration, project creation, ownership

## Phase 2: (Not originally numbered - see design)

## Phase 3: Document Ingestion
- ✅ FR-C: PDF/DOCX upload, text extraction, OCR fallback
- ✅ Token-aware chunking with page references
- ✅ Embedding generation with sentence-transformers
- ✅ Status tracking (pending → processing → ready/failed)

## Phase 4: Hybrid RAG
- ✅ FR-D: Semantic (pgvector) + keyword (FTS) retrieval
- ✅ RRF fusion, optional cross-encoder re-ranking
- ✅ Metadata filtering, cited answer generation
- ✅ End-to-end RAG < 8s

## Phase 5: Multi-Agent System
- ✅ FR-E: 7 LangGraph agents (Supervisor, Retrieval, Summarizer, Fact-Checker, Synthesis, Memory, Critic)
- ✅ Agent traces logged with tokens/latency/cost
- ✅ Reasoning Trace panel in frontend
- ✅ Memory agent for project-level context

## Phase 6: Research Intelligence
- ✅ FR-F: Literature review, gap analysis, source comparison, survey generation.
  Reports run the real agent pipeline over the project's documents (the templated mock was
  removed in the QA pass) and end with a References section.
- ✅ Structured Markdown export
- ✅ Citation integrity validation

## Phase 7: Knowledge Graph (Stretch)
- ✅ Entity extraction during ingestion and retrieval
- ✅ Relational node/edge tables in PostgreSQL (migration `f3f6c804751d`)
- ✅ Interactive graph visualization (reactflow) with node-details sidebar
- ✅ Graph API with node-type filtering; unit and integration tests

## Phase 8: Dataset Analytics (Stretch)
- ✅ CSV upload with pandas profiling (migration `0008`)
- ✅ AI-generated analysis code run in a constrained child process: static checks,
  isolated interpreter, scratch directory, minimal environment, timeout, POSIX rlimits
- ✅ Chart generation; editor role required to upload or delete datasets
- ⚠️ Known limit: rlimits are POSIX-only, so generated code is refused outside POSIX
  when `ENVIRONMENT=production`
## Phase 9: Reports & Export (Core/Polish)
- ✅ FR-G: Markdown → PDF/DOCX/LaTeX export
- ✅ Executive summary generator
- ✅ Reports tab with re-export options

## Phase 10: Team Collaboration (Complete)
- ✅ FR-H6: Project membership (owner/editor/viewer roles)
- ✅ FR-H7: Activity audit log
- ✅ FR-H8: In-app notifications (member added, etc.)
- ✅ FR-H9: Per-project usage dashboard (tokens, cost, query counts)
- ✅ 12/12 integration tests passing
- ✅ 81/81 frontend unit tests passing
- ✅ Member roster, role changes, removals functional
- ✅ Viewer blocked from upload/delete
- ✅ Notification scoping (only owner can mark own notifications read)

## Phase 11: Testing/Security/Deployment Continuous
Delivered:
- ✅ `X-Request-ID` correlation across proxy, API logs, and responses
- ✅ Container health checks (Postgres, Redis, backend, frontend, proxy)
- ✅ CI: ruff, strict mypy, unit and integration tests, prettier, eslint, tsc, vitest,
  next build, `pip-audit`, `npm audit`, Docker image builds
- ✅ Frontend on Next.js 15 (clears the Next.js 14 advisories); patched test toolchain
- ✅ Security headers on API responses (nosniff, referrer policy, COOP, `frame-ancestors`,
  HSTS outside development); login, register, and query rate limits
- ✅ Production compose overlay behind an nginx proxy

Not delivered (tracked as follow-ups):
- ⬜ Metrics endpoint
- ⬜ Full Content-Security-Policy for the Next.js frontend
- ⬜ httpOnly-cookie token storage (tokens are in `localStorage`; design §9.2)
- ⬜ Durable job queue (`BackgroundTasks` jobs do not survive a restart; design R18)
- ⬜ Stronger analytics sandbox boundary (container or unprivileged user)

## Phase 12: AI Paper Studio & PaperOrchestra Integration (BUILT AND TESTED; NO REAL GENERATION RUN YET)

### Session 1: Upstream Analysis & Database Schema ✅ COMPLETE
- ✅ Cloned and analyzed PaperOrchestra upstream repository
- ✅ Pinned commit: `d9bae997e793a015ed38bb1605be9eb58c00284f`
- ✅ Verified Apache License 2.0
- ✅ Documented CLI interface, input/output structure, dependencies
- ✅ Created `backend/PAPER_ORCHESTRA_UPSTREAM.md` - comprehensive upstream documentation
- ✅ Designed database schema with 6 tables:
  - `papers` - Manuscript metadata and state
  - `paper_jobs` - Job tracking with worker management
  - `paper_versions` - Version history with branching support
  - `paper_artifacts` - File storage references
  - `paper_references` - Citation tracking and verification
  - `paper_input_sources` - Research material provenance
- ✅ Created migration `0010_paper_studio_tables.py` (850 lines)
- ✅ Created SQLAlchemy models in `backend/app/db/models/paper.py` (550 lines)
- ✅ Updated Project model with papers relationship
- ✅ Session report and documentation complete

### Session 2: Backend Core Services ✅ VERIFIED
Schemas, repository, input builder, CLI adapter, orchestration service, config.
Verified by running, not just compiling: the app imports and ORM mappers configure; migration
`0010` applies to a fresh Postgres (all six `paper*` tables); 304 of 305 unit tests pass (the
new Paper Studio tests are in `tests/unit/test_paper_studio.py`); `ruff check`, `ruff format
--check` and strict `mypy` are clean on all Phase 12 files.

### Session 3: API, Worker and Deployment ✅ VERIFIED (real upstream not yet run)
- 16 operations under `/projects/{id}/papers`, `/papers/{id}/...`, `/jobs/{id}`,
  `/artifacts/{id}/download`. Any project member reads; the editor role is required to create,
  edit, add inputs, generate, cancel and delete. Non-members get 404.
- Worker (`python -m app.workers.paper_worker`): `FOR UPDATE SKIP LOCKED` claim, lease heartbeat
  every 30 s on its own DB session, cancellation honoured mid-run (child CLI killed), stale-lease
  requeue capped at 3 attempts, minimal environment for the upstream subprocess, structured JSON
  logs, environment report at startup.
- Deployment: `deployment/Dockerfile.paper-worker` (pinned upstream commit, TeX Live, upstream in
  its own venv, non-root) and the opt-in overlay `deployment/docker-compose.paper.yml` (worker
  service + `paper-data` volume shared with the API). Without the overlay, jobs stay queued.
- Verified in the built image: `pdflatex`/`bibtex` present; both shipped templates (`cvpr2025`,
  `iclr2025`) compile with the upstream's own `compile_latex`; upstream imports and CLI parse.
- Verified on the running stack: a job is claimed by the worker container and, with no LLM key,
  fails fast as `not_configured` without launching the CLI.
- Verified earlier against a stub CLI (not repeated after the last refactors): success path
  (version + 4 checksummed artifacts + download), upstream failure with no stderr leak, cancel
  while running, re-run producing version 2.
- Upstream facts corrected from source: templates are in `templates/`; the only guaranteed output
  is `final_paper.pdf`; LaTeX is `content_refinement_workdir/final_refined_paper.tex`; the CLI
  catches its own errors and can exit 0 without a PDF, which Aegis treats as failure. Only
  Gemini/Vertex credentials work for the core pipeline. See `backend/PAPER_ORCHESTRA_UPSTREAM.md`.

### Known gaps before Phase 12 can be called production-ready
- **No real generation has run.** It needs `GEMINI_API_KEY` (or Vertex AI settings) in `.env`.
  The output layout is read from source, not observed.
- Only `document` and `user_input` input sources are supported. Figure extraction, knowledge-graph
  and dataset sources, citation verification (`paper_references` stays empty) and the approval
  flow are not implemented.
- ~~No repository/API tests against a real database, no worker integration test.~~ Done in Session 5
  (see below).
- `.env.example` and `deployment/.env.example` are in sync. The production overlay combined with
  the paper overlay now resolves to a valid config (`docker compose … config`), but it has not been
  started.
- `alembic check` reports cosmetic drift (column comments, a few extra indexes in the migration).
  No type or nullability differences.
- ~~`test_strips_windows_style_paths` fails in the Linux container.~~ Fixed with the Phases 1-4 work.
- The worker image is large (TeX Live, OpenCV) and building it next to a full stack exhausted the
  local Kiri engine's memory; build it on its own.

**Progress**: Sessions 1-3 complete and verified except for a real LLM run. Frontend (Session 4)
remains.

### Session 4: Frontend UI ✅ CORE FLOW VERIFIED (subset of the original plan)
Built: a "Paper Studio" project tab (`/projects/[id]/papers`) and a paper page
(`/projects/[id]/papers/[paperId]`).
- List with status badges and 3 s polling while anything is queued or generating; create form
  (title, type, template, objective, methodology); delete with confirmation.
- Paper page: research materials (add processed project documents, or paste notes), generate,
  live job status and stage, cancel, failure message, and downloads (PDF, LaTeX, BibTeX, zip)
  fetched with the bearer token.
- Viewers see everything but no write controls; `useProjectRole` reads `Project.role` and fails
  closed. The API enforces the same rule.
- Typed API module (`lib/api/papers.ts`, token required on every call), `types/paper.ts`, a
  `Textarea` primitive.
- Verified: `format:check`, `lint`, `type-check`, `next build` and all 168 vitest tests pass (55 are
  new, in `tests/api-papers`, `paper-list`, `paper-detail`, `paper-studio-panel`,
  `use-project-role`); both routes serve 200 from `next dev`; the live API responses match the
  TypeScript types field by field.
- Backend changes made for the UI: note text is written into the manuscript input verbatim and
  bounded to 50,000 characters; job, artifact and version responses no longer expose worker
  identity, lease timestamps, raw error details, generation config or server storage paths.

Not built from the original plan: manuscript editor and version history, in-browser PDF preview,
references panel (there is nothing to show until citation verification exists), multi-step wizard,
editing a paper after creation, and choosing models in the UI.

Not verified: the pages were never rendered in a real browser (no browser tool was available), so
layout and styling are untested beyond compiling. The existing Reports panel still never fetches
its list and calls `createReport` without a token; that predates Phase 12 and is untouched.

### Session 5: Testing & Documentation ✅ DONE, except the items that need a model key or a browser
**New tests (all against real Postgres; 108 cases: 78 API, 19 worker, 11 repository):**
- `tests/integration/test_papers_api.py`: a role matrix over every route and every kind of caller
  (anonymous, non-member, viewer, editor, owner); tenant isolation including "a foreign id is
  indistinguishable from a missing one"; path traversal on download (`..`, absolute keys, symlinks);
  hostile template ids, generation settings, sources and ids; the generate/cancel lifecycle; file
  clean-up on paper and project deletion.
- `tests/integration/test_paper_worker.py`: the real worker and adapter against Postgres and a
  stand-in upstream CLI: success with stored, checksummed outputs; upstream crash without leaking its
  output; exit 0 without a PDF; missing credentials; **cancel kills the child process**; shutdown
  requeues; two workers never share a job; crash recovery and the attempt limit; the child's
  environment carries no server secrets.
- `tests/integration/test_paper_repository.py`: row locking, `SKIP LOCKED`, the concurrent-generate
  race, stale-job detection, constraints, cascades.

**Defects the new tests found, now fixed:**
1. *Existence oracle.* A paper id from another tenant answered "Project not found" while an unused id
   answered "Paper not found", so the API revealed which ids are real. Both now say "Paper not found."
2. *Orphaned files.* Deleting a project removed its papers' rows but left their generated
   manuscripts on disk. They are now removed after the commit, like the project's documents.
3. *Double generation.* Two concurrent `generate` requests could both pass the "no active job"
   check and queue two paid runs. The paper row is now locked first.

**Documentation:** API contract rewritten (it described Phase 0, and did not cover the Phases 1-4
changes); architecture and schema docs extended; new user guide
(`docs/paper-studio-user-guide.md`) and operations guide (`docs/paper-studio.md`); README;
final report `PHASE_12_IMPLEMENTATION_REPORT.md`.

**Still not done (needs something this environment lacks):**
- ⬜ A real generation with a Gemini key, and with it the observed output layout. The tests use a
  stand-in for the upstream, so the layout `locate_outputs` expects is still read from source.
- ⬜ A browser check of the Paper Studio pages (no browser tool was available).
- ⬜ Starting the production overlay with the paper overlay.
## Phases 1-4 audit and hardening (Foundation, UI/UX, Document Intelligence, Hybrid RAG)

Audited against `03_phase_prompts.md` (1 Foundation, 2 Premium UI/UX, 3 Document Intelligence, 4 Hybrid RAG). The dark-mode toggle from the Phase 2 prompt was **not** re-added: it was removed on request.

### Fixed or added
- **Phase 1:** `PATCH /projects/{id}` (owner only; `null` clears the description). Refresh tokens now rotate: each works once, reuse is rejected, and logout revokes the refresh token too. Dashboard no longer stops at 50 projects ("Load more"). Compose now passes `.env` to the backend, and uploads go to a writable named volume (`/var/lib/aegis/data`). Added shadcn `components.json`. The client no longer calls `/auth/me` before every request: it reads the token's expiry locally, and concurrent refreshes share one request (needed because refresh tokens are single-use).
- **Phase 2:** removed the nested `<main>`; the mobile drawer is a Radix dialog (Escape, focus trap, scroll lock); landing page uses icons instead of emoji, has working footer anchors, and shows a Dashboard link when signed in; project cards show the caller's role; create-project uses a textarea with length limits and toasts; toasts fit narrow screens; deleted the unused theme code.
- **Phase 3:** documents no longer stick in `pending` when embedding or the database fails (marked failed with a reason; a startup sweep recovers interrupted ones); fixed an infinite loop in chunking on a single oversized word; OCR failures are recorded instead of stored as empty `ready` documents; page limit is checked before OCR; the file is opened once, not per page; uploads are size-checked while streaming; file signatures are checked; filenames are sanitised (including Windows paths); duplicate uploads return 409; originals are kept so `POST /documents/{id}/retry` works; chunk viewer endpoints; DOCX tables are extracted and DOCX "pages" are cited as `sec.N`; better title and author detection. UI: failure reason on the row, Retry, OCR details, chunk viewer, role-aware controls.
- **Phase 4:** section filter (matches any heading a chunk contains); filters reach the agent path; citation markers are validated strictly (only `[Doc N ...]` and provider labels count) and retried with feedback, then stripped with a warning flag; "no sources" answers skip the LLM; `POST /query/stream` sends progress as SSE; chat history endpoints and a "New chat" button; clickable citations show the document, page or section and the passage; filters UI; retry and toasts on errors; a missing key or an out-of-credit account gives a specific message instead of a vague 502. The reranker import is lazy.
- **Evaluation:** `backend/evaluation/` holds a 9-question gold set over 3 generated documents, metrics, a runner and a README. `evaluation/smoke.py` checks the deployed stack over HTTP.
- **Build:** added a root `.dockerignore`. The build context was the whole repository, so a host `node_modules` or `.next` could overwrite the container's.

### Verified
- Backend: 594 tests (unit and integration), ruff, ruff format, and mypy on pp tests evaluation (no issues, with the dev stub packages installed).
- Frontend: tsc, eslint, prettier, vitest (268 tests, up from 168), `next build`.
- Running stack (Kiri): all five containers up; frontend pages return 200; CORS allows `PATCH`, `Authorization` and the stream headers; `evaluation/smoke.py` passes 31 checks (register, rotation and reuse, logout revoking, project update, upload, duplicate 409, bad file 400, DOCX non-paginated, stored originals, chunk viewer, retry refusal, stream progress and error event, filters, history, delete cleanup).
- Retrieval on the gold set (250-token chunks): hit rate@5 0.889, MRR 0.852 (0.905 with the reranker). See `backend/evaluation/README.md`.

### Not verified
- **A real LLM answer.** The OpenAI account in `.env` has no credit (HTTP 429, `credit_balance_exhausted`), so answer quality, keyword recall, latency and cost per query are unmeasured, and the streamed `answer` event and chat history have only been tested with a stub LLM. Run `python -m evaluation.run_eval --llm live` once credit is added.
- **A browser.** No browser session was driven; the UI is covered by component tests, a production build and HTTP checks, not by clicking through it.
- The Phase 12 paper worker still needs a Gemini key to generate a paper.
- `heat-green-roofs` misses the top five in the gold set: a known retrieval weakness, not tuned away.

### Operational notes
- `.env` LLM lines were changed to match the OpenAI key already there (base URL, models `gpt-4.1-mini` / `gpt-4.1`, cost per 1K tokens). The provider setting was left as it was.
- On Windows the Kiri app (`kiri-win.exe`) must be running for `docker` to work; the engine drops its pipe now and then, and `kiri start` plus `kiri engine restart` recovers it.

## QA pass (full feature test and debug)

### Method
- `backend/evaluation/acceptance.py`: 207 end-to-end checks across auth, projects, members, documents, query, agents, reports, graph, analytics, notifications, papers, CORS and error shape. It runs against a second backend (own database, Redis db and data dir) wired to `evaluation/fake_llm_server.py`, a fake OpenAI-compatible server that also injects failures (`INVENT`, `INJECT`, `QUOTA`, `FLAKY`, `BADCODE`).
- A Playwright (Chromium) click-through of the running UI: 37 steps, no HTTP 5xx.
- Full backend suite, frontend suite, linters and type checks (see "Verified").

### Bugs found and fixed
| Severity | Bug | Fix |
| --- | --- | --- |
| High | Writes were committed after the response was sent, so a login right after register failed about 30% of the time. | `CommitBeforeResponseMiddleware`; 0 of 20 failures afterwards. |
| High | `GET /graph/data`, node details and search returned 500 because enum-annotated columns were declared `String`. | `str_enum` column helper (still VARCHAR, no migration). |
| High | Reports ran on a canned mock and ignored the project's documents. | Real agent pipeline, References section, clear failure when there are no READY documents. |
| Medium | The critic's "revise" retried with an identical prompt (LLM cache hit), and an invented citation survived to the user in the agent path. | Rejection reason added to the retry prompt; unresolved markers stripped. |
| Medium | `POST /graph/relationships` returned 500 for a missing node, allowed cross-project edges and self-edges. | 404 / 422 validation scoped to the project. |
| Medium | Deleting a graph node that had relationships crashed. | Edge cascade on the node relationships. |
| Medium | A header-only or binary CSV (or NaN in a profile) left a dataset `pending` forever. | `DatasetRejectedError`, rollback before recording failure, NaN to null. |
| Medium | Paper Studio: existence oracle on paper ids, orphaned paper files on project delete, double generation race. | Uniform 404, file cleanup, row lock. |
| Low | `%` and `_` acted as wildcards in graph search. | Escaped `contains`. |
| Low | `credit_balance_exhausted` was not recognised as a quota error. | Added. |

### Verified
- Backend: 786 tests, ruff, ruff format, mypy on `app tests evaluation` (225 files, no issues).
- Frontend: 268 vitest tests, tsc, prettier, eslint (only the existing `app/layout.tsx` font warning).
- Acceptance sweep: 207 passed, 0 failed. Migrations apply from scratch, `downgrade base` and re-upgrade work.

### Not verified
- Real LLM answers and real Paper generation (no OpenAI credit, no Gemini key).
- Load and concurrency limits beyond the specific races above.
- The production compose overlay.
- **Known drift:** `alembic check` reports differences between the models and the migrated schema: index names and composite indexes on `activity_log`, `notifications`, `paper_artifacts`, `paper_jobs`, `analytics_*`, `ix_document_chunks_embedding_hnsw` (migration only), and column comments on the paper tables. The database works. A future autogenerate will propose these changes, so review it before applying.
