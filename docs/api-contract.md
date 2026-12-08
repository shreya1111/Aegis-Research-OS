# API Contract — Aegis Research OS

Authoritative reference: [`design.md` §6.1](../design.md). Resource names match
[`db-schema.md`](./db-schema.md). The running service also publishes an OpenAPI
description at `/docs` outside production; where the two disagree, the code wins.

## Conventions

**Base URL.** Versioned routes are mounted under `/api/v1`. The health probe is
mounted at the application root so deployment probes need not track API versions.

**Envelope.** Every JSON response — success and failure — uses one shape.

```json
{ "success": true, "data": {}, "error": null }
```

```json
{ "success": false, "data": null, "error": { "code": "VALIDATION_ERROR", "message": "..." } }
```

File downloads and the event stream are the two exceptions: they return the file or the
stream itself, and report failure with the same JSON envelope before they start.

**Pagination.** Most lists take `?page=&page_size=` (`page` ≥ 1, `page_size` 1–100) and
return:

```json
{ "success": true, "data": { "items": [], "total": 0, "page": 1, "page_size": 20 }, "error": null }
```

Paper Studio lists take `?limit=&offset=` instead (`limit` 1–200, `offset` ≥ 0) and
return a plain array. Document chunks use `offset` and `limit` (1–100) as well.

**Authentication.** All routes except `/health`, `/auth/register`, `/auth/login`, and
`/auth/refresh` require `Authorization: Bearer <access_token>`.

**Scoping.** Project-owned resources are addressed under `/projects/{id}/…`, or by their
own id (`/papers/{id}`, `/documents/{id}`), in which case access is resolved through the
owning project. Access to a resource outside the caller's scope returns **404**, not 403,
and the response is identical to the one for an id that does not exist: the API does not
disclose which ids are real.

**Roles.** Every project member has one role. A caller with too low a role gets **403**
(they already know the project exists).

| Role | May |
| --- | --- |
| `viewer` | Read everything in the project and ask questions |
| `editor` | Everything a viewer may, plus upload, retry and delete documents; create, edit, generate, cancel and delete papers |
| `owner` | Everything an editor may, plus rename or delete the project and manage members |

**Correlation.** Every response carries `X-Request-ID`. Clients may supply one and it
is echoed back, so a user-reported failure can be traced in the logs.

**Async operations.** Long operations return an identifier immediately; progress is
observed via a status resource or an event stream.

## Error codes

Closed enum. Clients may branch on these values.

| Code | Status | Meaning |
| --- | --- | --- |
| `VALIDATION_ERROR` | 422 | Request or domain payload invalid |
| `UNAUTHENTICATED` | 401 | Missing, malformed, expired, or revoked credentials |
| `FORBIDDEN` | 403 | Authenticated, a member, but the role is too low |
| `NOT_FOUND` | 404 | Resource absent, or outside the caller's scope |
| `CONFLICT` | 409 | Conflicts with existing state: duplicate email or upload, a job already running |
| `RATE_LIMITED` | 429 | Rate limit or usage quota exceeded |
| `UNSUPPORTED_FILE_TYPE` | 400 | Upload type not on the allow-list, or content does not match its type |
| `FILE_TOO_LARGE` | 400 | Upload exceeds the configured size limit |
| `LLM_PROVIDER_ERROR` | 502 | The language model is unavailable, not configured, or out of credit; `message` says which |
| `EXPORT_FAILED` | 500 | Artifact export rendering failed |
| `INTERNAL_ERROR` | 500 | Unexpected fault; details in logs only |

## Endpoints

### Health

| Method | Path | Auth | Purpose |
| --- | --- | --- | --- |
| GET | `/health` | none | Liveness. Returns `status`, `service`, `version`, `environment` |

### Authentication

| Method | Path | Auth | Purpose |
| --- | --- | --- | --- |
| POST | `/api/v1/auth/register` | none | Create an account |
| POST | `/api/v1/auth/login` | none | Obtain an access and a refresh token |
| POST | `/api/v1/auth/refresh` | refresh token in body | Exchange for a **new pair**. Refresh tokens are single-use: presenting a used one is `UNAUTHENTICATED` |
| POST | `/api/v1/auth/logout` | bearer | Revoke the access token and, if `refresh_token` is sent in the body, that too |
| GET | `/api/v1/auth/me` | bearer | Current user profile |

### Projects

| Method | Path | Role | Purpose |
| --- | --- | --- | --- |
| GET | `/api/v1/projects` | any | List accessible projects (paginated), each with the caller's `role` |
| POST | `/api/v1/projects` | any user | Create a project |
| GET | `/api/v1/projects/{id}` | viewer | Project detail |
| PATCH | `/api/v1/projects/{id}` | owner | Change `title` and/or `description`; `description: null` clears it; an empty body is rejected |
| DELETE | `/api/v1/projects/{id}` | owner | Delete the project, its rows, its stored documents and its paper files |

### Documents

| Method | Path | Role | Purpose |
| --- | --- | --- | --- |
| POST | `/api/v1/projects/{id}/documents` | editor | Upload a PDF or DOCX (multipart). `409` if the same content is already in the project |
| GET | `/api/v1/projects/{id}/documents` | viewer | List documents with processing status |
| GET | `/api/v1/documents/{id}` | viewer | Detail and metadata (`failure_reason`, `ocr_failed_pages`, `paginated`, …) |
| POST | `/api/v1/documents/{id}/retry` | editor | Process a `failed` document, or one stuck unfinished for 10 minutes, again from its stored original. `202`; `409` otherwise |
| GET | `/api/v1/documents/{id}/chunks?offset=&limit=` | viewer | The extracted text, chunk by chunk, in reading order |
| GET | `/api/v1/chunks/{id}` | viewer | One chunk with its document's filename; backs opening a citation |
| DELETE | `/api/v1/documents/{id}` | editor | Delete a document, its chunks and its stored original |

### Questions, streaming and history

`filters` is optional on both query routes: `document_ids`, `uploaded_after`,
`uploaded_before` (must not precede `uploaded_after`), and `section_contains` (matches any
heading a passage sits under).

| Method | Path | Role | Purpose |
| --- | --- | --- | --- |
| POST | `/api/v1/projects/{id}/query` | viewer | Run hybrid RAG, or the agent pipeline for multi-part requests; returns the finished answer, its citations and its sources |
| POST | `/api/v1/projects/{id}/query/stream` | viewer | Same, as Server-Sent Events (below) |
| GET | `/api/v1/projects/{id}/conversations` | viewer | Conversations, newest first |
| GET | `/api/v1/projects/{id}/conversations/current` | viewer | The conversation the next question continues, with its messages (`conversation` is `null` before the first question) |
| GET | `/api/v1/projects/{id}/conversations/{cid}/messages` | viewer | One conversation's messages, oldest first |
| POST | `/api/v1/projects/{id}/conversations` | viewer | Start an empty conversation; it becomes the current one |
| GET | `/api/v1/projects/{id}/traces/{run_id}` | viewer | Ordered agent trace for a run |

**Query stream.** `text/event-stream`, one JSON object per `data:` line, with `: keep-alive`
comments every 15 s. Refusals that happen before the stream opens (401, 403, 404, 422, 429)
are ordinary envelope responses. Events:

| Event | Data | Meaning |
| --- | --- | --- |
| `status` | `{ "stage": "retrieving" \| "generating" \| "checking_citations" \| "regenerating" \| "agents", "attempt"?: n }` | A stage began |
| `sources` | `{ "count": n }` | Retrieval finished |
| `answer` | the same object `/query` returns | Final event on success. The answer is committed before this is sent |
| `error` | `{ "code", "message" }` | Final event on failure |

The model's reply is not streamed token by token: its citations are validated as a whole
before anything is shown as final. Only `[Doc N, …]` markers (and external-provider labels)
count as citations; any that do not resolve to a retrieved passage are retried with
feedback, then stripped and flagged with `citation_warning`.

### Paper Studio (Phase 12)

A paper belongs to a project. Reads need `viewer`; every write needs `editor`. Generation
is queued here and run by a separate worker: no request ever waits on it.

| Method | Path | Role | Purpose |
| --- | --- | --- | --- |
| POST | `/api/v1/projects/{id}/papers` | editor | Create a draft. Body: `title`, `manuscript_type`, `template_id`, optional `abstract`, `research_objective`, `methodology_summary` |
| GET | `/api/v1/projects/{id}/papers?status=&limit=&offset=` | viewer | List a project's papers |
| GET | `/api/v1/papers/{id}` | viewer | One paper |
| GET | `/api/v1/papers/{id}/full` | viewer | A paper with its jobs, versions, artifacts, references and input sources |
| PATCH | `/api/v1/papers/{id}` | editor | Edit text fields, type or template. Status, version and approval cannot be set |
| DELETE | `/api/v1/papers/{id}` | editor | Delete the paper, its rows and its stored files |
| POST | `/api/v1/papers/{id}/input-sources` | editor | Attach research material: a `document` from the same project (its `source_id`), or a `user_input` note (`source_metadata.text`, up to 50 000 characters) |
| GET | `/api/v1/papers/{id}/input-sources?source_type=` | viewer | List the materials |
| POST | `/api/v1/papers/{id}/generate` | editor | Queue a job (`202`). Optional body `{ "generation_config": { … } }`. `422` if there is no source or the config is not allowed; `409` while another job is active |
| GET | `/api/v1/papers/{id}/jobs?limit=` | viewer | The paper's jobs, newest first |
| GET | `/api/v1/jobs/{id}` | viewer | Job status, stage and, on failure, a safe message |
| POST | `/api/v1/jobs/{id}/cancel` | editor | Cancel a queued job at once, or ask a running one to stop; `409` if it has finished |
| GET | `/api/v1/papers/{id}/versions` | viewer | Generated versions, oldest first |
| GET | `/api/v1/papers/{id}/artifacts?artifact_type=` | viewer | PDF, LaTeX, BibTeX and zip files |
| GET | `/api/v1/artifacts/{id}/download` | viewer | The file itself, with its stored filename and type |
| GET | `/api/v1/papers/{id}/references` | viewer | Reference list (empty until citation verification exists) |

`manuscript_type` is one of `conference_paper`, `journal_article`, `technical_report`,
`workshop_paper`. `template_id` is a lowercase slug (`^[a-z0-9][a-z0-9_-]{0,63}$`) naming a
template installed on the worker, such as `cvpr2025`.

`generation_config` accepts only `writer_model_name`, `reflection_model_name` and
`research_cutoff`: non-empty strings of at most 100 characters, none starting with `-`.
Anything else is `422`. Plotting is always off and cannot be enabled.

Job `status` moves through `queued → preparing → generating → compiling → completed`, or
ends in `failed` or `cancelled`. Job and artifact responses never include worker identity,
leases, raw errors, server paths, or the generation config.

### Reports, stretch features

| Method | Path | Purpose |
| --- | --- | --- |
| POST | `/api/v1/projects/{id}/reports` | Generate a report (`literature_review`, `gap_analysis`, `source_comparison`, `survey`) |
| GET | `/api/v1/projects/{id}/reports` | List generated reports (paginated) |
| GET | `/api/v1/reports/{report_id}` | Report Markdown and citations |
| DELETE | `/api/v1/reports/{report_id}` | Delete a report |
| GET | `/api/v1/reports/{report_id}/export?format=` | Export as `markdown`, `html`, `latex`, `docx`, or `pdf` |
| POST | `/api/v1/reports/{report_id}/summary` | Generate an executive summary |
| GET | `/api/v1/projects/{id}/graph/data` | Knowledge graph nodes and edges (optional node-type filter) |
| GET | `/api/v1/projects/{id}/graph/stats` | Node and edge counts |
| GET | `/api/v1/projects/{id}/graph/search?q=` | Node name search (`%` and `_` match literally) |
| GET/DELETE | `/api/v1/projects/{id}/graph/nodes/{node_id}` | Node details, or delete a node and its relationships |
| POST | `/api/v1/projects/{id}/graph/relationships` | Add a relationship (both nodes must belong to the project) |
| DELETE | `/api/v1/projects/{id}/graph/relationships/{edge_id}` | Delete a relationship |
| POST | `/api/v1/projects/{id}/graph/rebuild` | Rebuild the graph from the project's documents |
| POST/GET | `/api/v1/projects/{id}/analytics/datasets` | CSV upload and profiling; list datasets |
| GET/DELETE | `/api/v1/analytics/datasets/{dataset_id}` | Dataset and profile; delete |
| POST/GET | `/api/v1/analytics/datasets/{dataset_id}/analyze`, `/analyses` | Start an analysis; list analyses |
| GET | `/api/v1/analytics/analyses/{analysis_id}` | Analysis result and charts |
| GET | `/api/v1/notifications` | The caller's notifications |
| POST | `/api/v1/notifications/{notification_id}/read` | Mark a notification read |
| GET/POST/PATCH/DELETE | `/api/v1/projects/{id}/members` | Membership and roles (owner) |
| GET | `/api/v1/projects/{id}/activity` | Activity audit log |
| GET | `/api/v1/projects/{id}/usage` | Token, cost, and run counts from `agent_traces` |

### Behaviour guarantees

- **Commit before response.** `CommitBeforeResponseMiddleware` commits the request's database
  session before the response is sent. A client that receives a `2xx` can read the write
  immediately. `POST /query/stream` opts out because it commits as it streams.
- **Reports are grounded.** Generation runs the real agent pipeline over the project's `READY`
  documents, keeps the result out of the chat history, and appends a References section. A
  project with no `READY` documents, or a degraded run, ends with report `status = "failed"`
  and a plain-language reason. No placeholder report is saved. Citation markers that do not
  resolve to a retrieved source are stripped.
- **Analytics jobs are asynchronous.** Upload returns a dataset with `status = "pending"`.
  It becomes `profiled` or `failed`. A header-only, empty or non-UTF-8 CSV ends `failed` with a
  user-safe reason and is never left `pending`. Profiles contain no `NaN` or `inf` (stored as
  `null`).
- **Graph relationships.** A missing endpoint returns `404`, a self-relationship returns `422`,
  and endpoints from another project are treated as missing.

## Rate limits

| Scope | Basis | Default |
| --- | --- | --- |
| `/auth/register` | Per IP | 5 per minute |
| `/auth/login` | Per IP and per email | 5 per minute |
| `/projects/{id}/query`, `/query/stream` | Per user | 20 per minute |

The limits are settings (`RATE_LIMIT_LOGIN_PER_MINUTE`, `RATE_LIMIT_REGISTER_PER_MINUTE`,
`RATE_LIMIT_QUERY_PER_MINUTE`). Exceeding one returns 429 with `error.code = "RATE_LIMITED"`. No other
route is rate-limited. Paper Studio is bounded instead by the one-active-job rule and a worker
that runs one job at a time.
