# Database Schema — Aegis Research OS

Authoritative reference: [`design.md` §7](../design.md). Table names here are the
names used in [`api-contract.md`](./api-contract.md) and [`agents.md`](./agents.md).

PostgreSQL 16 with the `pgvector` extension is the single store for relational
data, embeddings, and full-text search. Every schema change goes through an
Alembic migration; the initial migration enables the extension.

## Entity relationships (MVP)

```mermaid
erDiagram
    USERS ||--o{ PROJECTS : owns
    PROJECTS ||--o{ DOCUMENTS : contains
    DOCUMENTS ||--o{ DOCUMENT_CHUNKS : split_into
    PROJECTS ||--o{ CONVERSATIONS : has
    CONVERSATIONS ||--o{ MESSAGES : contains
    MESSAGES ||--o{ AGENT_TRACES : produced_by
    PROJECTS ||--o{ REPORTS : generates
    PROJECTS ||--o{ PROJECT_MEMORY : accumulates

    USERS {
        uuid id PK
        text email UK
        text hashed_password
        text name
        timestamptz created_at
    }
    PROJECTS {
        uuid id PK
        uuid owner_id FK
        text title
        text description
        timestamptz created_at
    }
    DOCUMENTS {
        uuid id PK
        uuid project_id FK
        text filename
        text status
        jsonb metadata
        timestamptz uploaded_at
    }
    DOCUMENT_CHUNKS {
        uuid id PK
        uuid document_id FK
        uuid project_id FK
        int chunk_index
        text content
        vector embedding
        jsonb source_ref
    }
    CONVERSATIONS {
        uuid id PK
        uuid project_id FK
        text title
        timestamptz created_at
    }
    MESSAGES {
        uuid id PK
        uuid conversation_id FK
        text role
        text content
        jsonb citations
        timestamptz created_at
    }
    AGENT_TRACES {
        uuid id PK
        uuid message_id FK
        uuid run_id
        text agent_name
        text input_summary
        text output_summary
        int tokens_used
        float latency_ms
        float estimated_cost
        timestamptz created_at
    }
    REPORTS {
        uuid id PK
        uuid project_id FK
        text type
        text content_markdown
        text status
        timestamptz created_at
    }
    PROJECT_MEMORY {
        uuid id PK
        uuid project_id FK
        text fact
        jsonb citations
        timestamptz created_at
    }
```

## Tables

| Table | Phase | Purpose |
| --- | --- | --- |
| `users` | 1 | Identity and bcrypt credentials. `email` unique, stored lower-cased. |
| `projects` | 1 | Research workspace. The tenancy boundary for all content. |
| `documents` | 3 | One uploaded source file and its `pending`/`processing`/`ready`/`failed` state. |
| `document_chunks` | 3 | Retrieval unit: content, embedding, generated `tsvector`, and citation provenance. |
| `conversations` | 4 | Chat threads, project-scoped. |
| `messages` | 4 | Turns with `role`, Markdown content, and a structured `citations` array. |
| `agent_traces` | 5 | Per-agent step record: summaries, tokens, latency, estimated cost. |
| `project_memory` | 5 | Durable, source-backed facts distilled by the Memory agent. |
| `reports` | 6 | Generated artifacts; Markdown is the source of truth. |

Stretch tables — `graph_nodes`, `graph_edges` (Phase 7), `datasets` (Phase 8),
`project_members`, `activity_log` (Phase 10), and the Paper Studio tables (Phase 12,
below) — are added by the migration for the phase that introduces them.

### Column notes

- **`document_chunks.project_id`** is denormalised from `documents` so the tenancy
  predicate applies inside the vector and FTS queries rather than after ranking.
- **`document_chunks.source_ref`** holds page number, section heading, and character
  offsets. Captured at chunk creation; it is what makes a citation verifiable.
- **`documents.metadata`** holds best-effort title/authors/page count plus the
  `ocr_used`, `ocr_low_confidence`, `ocr_min_confidence`, `ocr_failed_pages`,
  `paginated` (false for DOCX, whose pages are heading sections), `content_sha256`
  (duplicate detection) and `failure_reason`. The uploaded original is not in the database;
  it is kept under `<DATA_DIR>/documents/<project_id>/<document_id>` so a failed document
  can be retried.
- **`document_chunks.source_ref`** also carries `unit` (`section` for DOCX) and, when a
  chunk spans several headings, `sections` (all of them) beside `section` (the first).
- **`agent_traces.run_id`** groups the steps of one run and is populated before the
  assistant message exists, so a live run is streamable.
- **`agent_traces`** stores *summaries*, never full payloads — a size and a privacy
  decision.

## Delete behaviour

Every content table reaches `projects` by foreign key with `ON DELETE CASCADE`, so
deleting a project removes its documents, chunks, conversations, messages, traces,
memory, and reports in one transaction.

## Indexing

| Table | Index | Serves |
| --- | --- | --- |
| `users` | unique (`email`) | Login lookup and uniqueness |
| `projects` | (`owner_id`, `created_at` DESC) | Dashboard listing |
| `documents` | (`project_id`, `uploaded_at` DESC) | Documents tab |
| `documents` | (`project_id`, `status`) partial on non-`ready` | Ingestion status polling |
| `document_chunks` | HNSW (`project_id`, `embedding`) cosine | Project-scoped semantic search |
| `document_chunks` | GIN on `tsvector(content)` | Keyword search |
| `document_chunks` | (`document_id`, `chunk_index`) | Ordered reconstruction, citation resolution |
| `messages` | (`conversation_id`, `created_at`) | Chat pagination |
| `agent_traces` | (`run_id`, `created_at`) | Trace panel, in order |
| `reports` | (`project_id`, `created_at` DESC) | Reports tab |

ANN indexes are approximate: the keyword path hedges recall loss, and the index is
built after bulk ingestion. Build parameters are recorded in the migration so
retrieval measurements stay reproducible.

## Paper Studio tables (Phase 12)

```mermaid
erDiagram
    PROJECTS ||--o{ PAPERS : contains
    PAPERS ||--o{ PAPER_JOBS : queues
    PAPERS ||--o{ PAPER_VERSIONS : has
    PAPERS ||--o{ PAPER_ARTIFACTS : stores
    PAPERS ||--o{ PAPER_REFERENCES : cites
    PAPERS ||--o{ PAPER_INPUT_SOURCES : draws_on
    PAPER_VERSIONS ||--o{ PAPER_ARTIFACTS : produced
    PAPER_VERSIONS ||--o{ PAPER_VERSIONS : parent_of
    DOCUMENTS |o--o{ PAPER_REFERENCES : source_document
```

| Table | Purpose |
| --- | --- |
| `papers` | One manuscript: `title`, `manuscript_type`, `template_id`, `status` (`draft`, `queued`, `generating`, `completed`, `failed`), `current_version`, objective and methodology text, approval and validation fields (reserved), `creator_id` |
| `paper_jobs` | One generation attempt and the worker queue. `status` (`queued` … `completed`, `failed`, `cancelled`), `current_stage`, `attempt_count`, lease (`worker_id`, `worker_lease_expires_at`, `last_heartbeat_at`), cancellation flag, `error_type` / `error_message` / `error_details`, `generation_config`, timing, token and cost fields |
| `paper_versions` | An immutable snapshot: `version_number` (unique per paper), `manuscript_content` (LaTeX), `parent_version_id`, `is_ai_generated` |
| `paper_artifacts` | A stored file of a version: `artifact_type` (`compiled_pdf`, `latex_source`, `bibtex`, `latex_project_zip`), `storage_key`, `filename`, `mime_type`, `file_size_bytes`, `sha256_checksum` |
| `paper_references` | Bibliography entries with `verification_status`. Nothing writes to it yet |
| `paper_input_sources` | What a paper is written from: a `document` (by `source_id`) or a `user_input` note (text in `source_metadata`) |

### Column notes

- **`paper_artifacts.storage_key`** is relative to the storage root (`PAPER_STORAGE_PATH`), never an
  absolute path, and is never returned by the API. The download route resolves it and refuses
  anything outside the root.
- **`paper_jobs`** is both the audit record and the queue: workers claim with
  `FOR UPDATE SKIP LOCKED` on `status = 'queued'`, ordered by `created_at`. Worker identity, lease,
  raw error details and the generation config are not exposed to clients.
- **`paper_jobs.error_message`** is a fixed, user-safe sentence. Upstream output goes to the log.
- **`paper_versions (paper_id, version_number)`** is unique, so two runs cannot both write version N.
- **One active job per paper** is enforced in the service by a locked check, not by a database
  constraint; see the concurrency test in `tests/integration/test_papers_api.py`.

### Delete behaviour

`papers.project_id` is `ON DELETE CASCADE`, and so is every table that points at `papers`, so
deleting a paper or a project removes the rows in one transaction. **Files do not cascade.** After
the commit the API removes `<PAPER_STORAGE_PATH>/<paper_id>/` for each paper deleted, whether the
paper or its whole project went. Creator, approver and revision-author columns are
`ON DELETE SET NULL`, so deleting a user keeps the manuscript.
## Multi-tenancy

Shared schema with row-level scoping; `project` is the boundary. Repository methods
touching project content require a `project_id` argument, so a cross-tenant query is
unwritable through the sanctioned API. Unauthorised access returns 404, never 403.
