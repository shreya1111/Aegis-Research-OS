# Phase 12 — Paper Studio: implementation report

Status: **built and tested; never run against the real generation engine.** Everything on our side
of the process boundary is verified. The one thing that has not happened is a real manuscript being
generated, because that needs a Gemini key this environment does not have.

## What Paper Studio does

A researcher creates a paper in a project, attaches material (project documents and typed notes),
and asks for a manuscript. A separate worker runs PaperOrchestra, an upstream multi-agent writer, as
a subprocess. The result is stored as a new version with a PDF, the LaTeX source, a BibTeX file and
a zip of the whole run, all downloadable.

## What was built

| Session | Delivered |
| --- | --- |
| 1 | Analysis of the upstream; six tables (`papers`, `paper_jobs`, `paper_versions`, `paper_artifacts`, `paper_references`, `paper_input_sources`) and migration `0010` |
| 2 | Services: input builder, subprocess adapter, generation workflow, error classification |
| 3 | 16 API routes; the worker (claiming, leases, heartbeats, recovery); worker image and Compose overlay |
| 4 | Frontend: Paper Studio tab, paper page, sources, generation status, downloads, role-aware controls |
| 5 | 108 integration tests against Postgres, three defects fixed, documentation |

## Design decisions

- **A database queue and a separate worker, not `BackgroundTasks`.** A run takes minutes to hours
  and spends money. A restart must not lose it and a crash must not run it twice, so jobs are rows
  claimed with `FOR UPDATE SKIP LOCKED`, held by a lease the worker renews, and recovered when the
  lease lapses, up to three attempts.
- **The upstream is a subprocess, not a library.** It has its own large dependency set, needs
  TeX Live, and is third-party code. Isolating it keeps the API image small and lets the adapter
  control exactly what it receives: no shell, an allow-listed environment, whitelisted options.
- **Generic errors outward, detail to the log.** The upstream's error output can hold paths and key
  fragments, so users see fixed sentences and the cause is only in the worker log.
- **Authorisation through the project.** A paper has no owner of its own; access follows project
  membership, and anything out of scope is a 404 identical to a missing id.
- **Files cascade by hand.** The database cascades rows; files do not, so the API removes a paper's
  files after the commit when the paper or its project is deleted.

## How it was verified

| Check | Result |
| --- | --- |
| Backend, full suite | 702 tests pass; see "Final run" below |
| Frontend (from Session 4) | `tsc`, eslint, prettier and `next build` pass; the Paper Studio components and API client have unit tests |
| Role matrix | Every route, for anonymous, non-member, viewer, editor and owner callers |
| Tenant isolation | Foreign paper, job, artifact, project and document are 404 with the same body as an unused id; another tenant's rows and files are untouched by writes and deletes |
| Path traversal | `..`, absolute keys, empty keys and a symlink out of the root all give 404 and leak nothing |
| Hostile input | Unsafe template ids, off-whitelist or flag-like generation settings, bad source types, oversized notes, malformed ids, out-of-range limits |
| Worker | Success with stored, checksummed outputs; upstream crash; no PDF; missing credentials; cancel kills the child process; shutdown requeues; two workers never share a job; crash recovery and the attempt limit; the child sees none of the server's secrets |
| Concurrency | Two simultaneous generate requests queue exactly one job (a forced interleaving, not luck) |
| Deployment config | The production and paper overlays together resolve to a valid Compose config |

### Final run

- Full backend suite: **702 passed** (unit and integration), run before the last edits to the test files,
  which changed only type annotations and a helper.
- After those edits: mypy on `app tests evaluation` reports **no issues** in 216 files (with the dev stub
  packages installed), and the paper and evaluation tests (**207**) pass again. `ruff check` and
  `ruff format --check` are clean.
- The frontend was not changed in Session 5; its last full run (268 tests, `next build`) is recorded in
  the Phases 1-4 entry of `PHASE_LOG.md`.

### Defects found by the Session 5 tests, now fixed

1. **Existence oracle.** A paper id from another tenant answered "Project not found" while an unused
   id answered "Paper not found", so the API told a caller which ids were real. Both now answer
   "Paper not found."
2. **Orphaned files.** Deleting a project removed its papers' rows but left their generated
   manuscripts on disk, indefinitely. They are removed after the commit, the same way document files
   already were.
3. **Double generation.** Two concurrent `generate` requests could both pass the "no active job"
   check and queue two paid runs. The paper row is now locked before the check. The first, API-level
   test of this passed by chance, which is why a second test forces the interleaving.

## What has not been verified

- **A real generation.** No test has run PaperOrchestra. The tests use a stand-in that writes the
  files the upstream is documented to write. The upstream's actual output layout, its timing and
  its failure modes are read from its source, not observed. `locate_outputs` is the one place that
  assumption lives; the first real run should confirm it.
- **A browser.** The Paper Studio pages were checked by component tests, a production build and
  HTTP, but never opened in a browser, so layout and styling are unseen.
- **The production overlay running.** Its merged config is valid; it has not been started.
- **Load.** One worker, one job at a time. Many users queueing at once has not been exercised.
- **Windows workers.** The worker's signal handling has a Windows fallback that is untested; the
  container is Linux.

## Known limitations

- Only documents and typed notes can be inputs. No figure extraction, and no knowledge-graph or
  dataset inputs.
- References are not verified and the references list is empty. The user guide tells users to
  check citations themselves.
- No approval flow (columns reserved), no in-app editor, no version comparison.
- The upstream runs as the worker's user with network access. The controls are the ones listed
  above; there is no filesystem or network sandbox around it.
- A new paper reports `current_version = 1` before any version exists (the column default). It is
  harmless, since `versions` is empty, but it is misleading and worth a later change.

## Documentation delivered

| Document | For |
| --- | --- |
| `docs/paper-studio-user-guide.md` | Researchers using the feature |
| `docs/paper-studio.md` | Operators and developers: enabling, settings, diagnosing, security model, tests |
| `docs/api-contract.md` | Rewritten: roles, all current endpoints, the event stream, rate limits as actually configured |
| `docs/architecture.md`, `docs/db-schema.md` | Paper Studio sections |
| `README.md` | Overview, quick start for the overlay, evaluation |
| `backend/PAPER_ORCHESTRA_UPSTREAM.md` | The integration manifest (from Session 1) |

## Reproducing the checks

```bash
cd backend
ruff check . && ruff format --check . && mypy app tests evaluation
pytest tests/unit/test_paper_studio.py
pytest tests/integration/test_papers_api.py tests/integration/test_paper_worker.py \
       tests/integration/test_paper_repository.py     # needs the aegis_test database
```

To finish the phase: set `GEMINI_API_KEY`, build the worker image on its own, generate one paper
from two real documents, and compare the files in the worker's output directory with
`locate_outputs`.
