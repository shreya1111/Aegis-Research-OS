# Paper Studio — operations and development

For users, see [`paper-studio-user-guide.md`](./paper-studio-user-guide.md). For how it fits the
system, see [`architecture.md`](./architecture.md#paper-studio-phase-12). The endpoints are in
[`api-contract.md`](./api-contract.md#paper-studio-phase-12).

## What runs where

| Part | Where | Does |
| --- | --- | --- |
| API routes | `backend/app/api/v1/papers.py` | CRUD, queue a job, list, download. Never runs generation |
| Service | `backend/app/services/paper_studio/service.py` | Rules (one active job, source checks), and the generation workflow the worker calls |
| Input builder | `…/input_builder.py` | Writes `idea_sparse.md` and `experimental_log.md` from the paper and its sources |
| Adapter | `…/adapter.py` | Runs the upstream CLI as a subprocess, finds its outputs |
| Worker | `backend/app/workers/paper_worker.py`, started by `backend/run_paper_worker.py` | Claims queued jobs, renews its lease, recovers dead jobs |
| Upstream | PaperOrchestra, pinned in `deployment/Dockerfile.paper-worker` | Writes the manuscript. Not part of this repository |

The API image does not contain the upstream. Only the worker image does, so a deployment without the
worker still serves the Paper Studio pages and queues jobs that wait.

## Turning generation on

1. Put a model credential in `.env`: `GEMINI_API_KEY`, or `VERTEX_AI_PROJECT` with
   `VERTEX_AI_LOCATION`. The upstream's outline stage supports Gemini or Vertex AI; an OpenAI key
   alone is not enough. Without one the job fails at once as `not_configured`.
2. Build the worker image **on its own**. It carries TeX Live and OpenCV and is large; building it
   alongside the full stack exhausted the local container engine's memory.

   ```bash
   docker compose --env-file .env -f deployment/docker-compose.yml \
     -f deployment/docker-compose.dev.yml -f deployment/docker-compose.paper.yml build paper-worker
   ```
3. Start everything with the overlay:

   ```bash
   docker compose --env-file .env -f deployment/docker-compose.yml \
     -f deployment/docker-compose.dev.yml -f deployment/docker-compose.paper.yml up -d
   ```

For production, add `-f deployment/docker-compose.prod.yml`. That combination resolves to a valid
configuration (`docker compose … config`), but it has **not been run**.

## Settings

All are read through `backend/app/core/config.py`; `.env.example` documents each.

| Variable | Default | Meaning |
| --- | --- | --- |
| `GEMINI_API_KEY`, `VERTEX_AI_PROJECT`, `VERTEX_AI_LOCATION` | empty | Credentials for the upstream. Passed to the child process only |
| `PAPER_ORCHESTRA_PATH` | `../paper-orchestra-upstream` | The upstream checkout (`/opt/paper-orchestra` in the worker image) |
| `PAPER_TEMPLATES_PATH` | `<upstream>/templates` | One directory per template id. These are the ids users can choose |
| `PAPER_ORCHESTRA_PYTHON` | `python` | Interpreter for the upstream, which has its own dependencies |
| `PAPER_STORAGE_PATH` | `<DATA_DIR>/papers` | Where artifacts are stored. **The API and the worker must share it** (the `paper-data` volume) |
| `PAPER_GENERATION_TIMEOUT_SECONDS` | `3600` | A run longer than this is killed and fails as `timeout` |
| `PAPER_WORKER_LEASE_MINUTES` | `60` | How long a job stays claimed without a heartbeat. The worker renews it every 30 s |
| `PAPER_ORCHESTRA_COMMIT` | pinned SHA | The upstream commit baked into the worker image |

## Checking that it works

At start the worker logs `paper_worker.environment_ok` or `paper_worker.environment_incomplete`
with the list of what is missing: the CLI, the interpreter, templates, `pdflatex`, `bibtex`, or
credentials. It keeps running when incomplete, and jobs fail with a clear status until fixed, so
read the log after deploying.

```bash
docker compose … logs paper-worker | grep paper_worker
```

| Log event | Meaning |
| --- | --- |
| `paper_worker.started` / `.stopped` | Process lifecycle |
| `paper_worker.job_claimed` | A job was taken |
| `paper_worker.stale_job` | A dead worker's job was requeued (`exhausted: true` means failed) |
| `paper.generation.completed` / `.failed` / `.cancelled` | Outcome. A failure's full cause, including the upstream's error output, is in the line before it |
| `paper_orchestra.cli_failed`, `paper_orchestra.no_pdf` | The upstream stopped, or exited 0 without a PDF. Its output tail is logged here and **only** here |

Users see fixed sentences. Upstream output is never put in an API response, because it can contain
paths and key fragments.

### Common problems

| Symptom | Check |
| --- | --- |
| Jobs stay `queued` | Is the worker running (`ps`), and did it log `environment_incomplete`? |
| `not_configured` | A credential is missing in the **worker's** environment, not only the API's |
| `upstream_error` straight away | `paper_orchestra.cli_failed` in the worker log. Usually a bad key, a missing template or no `pdflatex` |
| `worker_timeout` | The worker died mid-run three times. Look for an out-of-memory kill |
| Download is 404 although the job completed | The API and the worker do not share `PAPER_STORAGE_PATH` |
| A job stuck in `generating` | Its lease is still live. After `PAPER_WORKER_LEASE_MINUTES` without a heartbeat any worker requeues it |

## Security model

The upstream is third-party code with network access and a paid API key, so these controls matter.
Each is covered by an automated test (see below).

- **No shell.** The command is an argument list. A model name containing `; rm -rf /` stays one
  argument.
- **Scrubbed environment.** The child receives `PATH`, a few basics and the model credentials. The
  JWT secret, database URL and everything else are withheld.
- **Whitelisted options.** Only two model names and a research cutoff can be set, as short strings
  that do not start with `-`. Plotting is forced off.
- **Template ids** are slugs, checked in the schema and again against the templates directory.
- **Tenant isolation.** A paper reads only its own project's documents. Another tenant's paper,
  job, artifact or document is `404` with exactly the message an unused id gets.
- **Roles.** Reads need `viewer`; writes need `editor`. Removing or demoting a member takes effect
  on their next request.
- **Download guard.** The stored key is resolved against the storage root; keys that escape it, by
  `..`, an absolute path or a symlink, are `404`.
- **Safe errors.** Messages are fixed sentences; job and artifact responses omit worker identity,
  leases, paths and config.
- **Cost control.** One active job per paper, enforced under a row lock, and a worker that runs one
  job at a time. Cancelling kills the child process.

## Tests

| File | What it proves | Needs |
| --- | --- | --- |
| `tests/unit/test_paper_studio.py` | Schemas, config whitelist, adapter command and environment, input builder, output location, artifact copying, the download path guard, the heartbeat loop, error classification | Nothing |
| `tests/integration/test_papers_api.py` | The role matrix for every route and actor, tenant isolation, uniform not-found, path traversal, hostile input, lifecycle, file clean-up on paper and project delete | `aegis_test` database |
| `tests/integration/test_paper_worker.py` | The real worker against Postgres and a stand-in upstream: success and stored outputs, failure without leaks, no PDF, missing credentials, cancel kills the process, shutdown requeues, two workers never share a job, crash recovery, attempt limit | `aegis_test` database |
| `tests/integration/test_paper_repository.py` | Row locking, `SKIP LOCKED`, the one-active-job race, stale-job detection, constraints, cascades | `aegis_test` database |

```bash
cd backend
pytest tests/unit/test_paper_studio.py
pytest tests/integration/test_papers_api.py tests/integration/test_paper_worker.py \
       tests/integration/test_paper_repository.py
```

**The stand-in upstream.** `tests/integration/paper_fixtures.py` writes a small script that behaves
like `paper_writing_cli.py`: it records its arguments, environment and input files, and writes the
files the upstream writes. A mode file switches it between success, crash, no-PDF and a slow run
(used to test cancellation). Everything on our side of the process boundary is real. What is
**not** exercised is the real upstream, so the output layout it assumes is still read from source,
not observed. Treat the first real run as a test of that assumption.

## Not built

- Figure extraction, and knowledge-graph or dataset inputs (only `document` and `user_input`).
- Citation verification: `paper_references` is never written, so the references list is empty.
- An approval flow (the columns exist and are reserved).
- A manuscript editor, version comparison, in-browser PDF preview, and choosing models in the UI.
- Sandboxing beyond the controls above: the upstream runs as the worker's user with network access.

## Upgrading the upstream

Follow [`backend/PAPER_ORCHESTRA_UPSTREAM.md`](../backend/PAPER_ORCHESTRA_UPSTREAM.md). In short:
change `PAPER_ORCHESTRA_COMMIT`, rebuild the worker image on its own, run one real generation, and
confirm `locate_outputs` still finds the PDF, LaTeX and BibTeX where it expects them.
