# Phase 12 Quick Reference Card

## 📊 Progress Tracker

```
Session 1: Upstream Analysis & Database Schema     ████████████████████ 100% ✅
Session 2: Backend Core Services                   ████████████████████ 100% ✅ verified
Session 3: API Endpoints & Worker                  ████████████████████ 100% ✅ (stub CLI only)
Session 4: Frontend UI                             ░░░░░░░░░░░░░░░░░░░░   0% ⏳
Session 5: Testing & Documentation                 ░░░░░░░░░░░░░░░░░░░░   0% ⏳
                                                   ━━━━━━━━━━━━━━━━━━━━
Overall Phase 12 Progress:                         ████████████░░░░░░░░  60%
```

---

## 📁 Session 1 Artifacts

### Created Files
```
backend/
  ├── PAPER_ORCHESTRA_UPSTREAM.md           ✅ Upstream docs
  └── app/
      └── db/
          ├── models/
          │   └── paper.py                  ✅ 6 models
          └── migrations/versions/
              └── 0010_paper_studio_tables.py ✅ Migration

PHASE_12_IMPLEMENTATION_PLAN.md             ✅ Master plan
PHASE_12_SESSION_1_REPORT.md                ✅ Detailed report
SESSION_1_SUMMARY.md                        ✅ Quick summary
PHASE_12_QUICK_REFERENCE.md                 ✅ This file
```

---

## 📁 Session 2 Artifacts

### Created Files
```
backend/
  └── app/
      ├── schemas/
      │   └── paper.py                      ✅ Pydantic schemas (400 lines)
      ├── db/repositories/
      │   └── paper_repository.py           ✅ CRUD operations (550 lines)
      └── services/paper_studio/
          ├── __init__.py                   ✅ Module exports
          ├── service.py                    ✅ Orchestration (480 lines)
          ├── adapter.py                    ✅ CLI adapter (320 lines)
          └── input_builder.py              ✅ Input prep (270 lines)
  └── tests/schemas/
      └── test_paper.py                     ✅ Schema tests (120 lines)

```

### Modified Files
```
backend/app/core/config.py                  ✅ Paper Studio config
backend/app/core/errors.py                  ✅ Custom exceptions
backend/app/schemas/__init__.py             ✅ Schema exports
backend/app/db/models/__init__.py           ✅ Model exports
```

---

## 🗄️ Database Schema

### Tables
```
papers              → Main manuscript metadata
paper_jobs          → Job execution & worker management
paper_versions      → Version history & editing
paper_artifacts     → File storage references
paper_references    → Citation tracking & verification
paper_input_sources → Research material provenance
```

### Key Relationships
```
Project (1) ──→ (N) Paper
Paper (1) ──→ (N) PaperJob
Paper (1) ──→ (N) PaperVersion
Paper (1) ──→ (N) PaperArtifact
Paper (1) ──→ (N) PaperReference
Paper (1) ──→ (N) PaperInputSource
```

---

## 🔗 PaperOrchestra Integration

### Pinned Commit
```
d9bae997e793a015ed38bb1605be9eb58c00284f
```

### CLI Command
```bash
python paper_writing_cli.py \
  --raw_materials_dir <path> \
  --latex_template_dir <path> \
  --output_dir <path> \
  --use_plotting false
```

### Supported Templates
- `cvpr2025` - Computer Vision & Pattern Recognition
- `iclr2025` - Int'l Conference on Learning Representations

---

## 📋 Session 2 Checklist

### Files to Create
```
[✅] backend/app/schemas/paper.py
[✅] backend/app/db/repositories/paper_repository.py
[✅] backend/app/services/paper_studio/__init__.py
[✅] backend/app/services/paper_studio/service.py
[✅] backend/app/services/paper_studio/adapter.py
[✅] backend/app/services/paper_studio/input_builder.py
[✅] backend/app/core/config.py (updated)
[✅] backend/app/core/errors.py (updated)
[✅] backend/tests/schemas/test_paper.py
```

### Implementation Order
1. ✅ Pydantic schemas (request/response)
2. ✅ Repository CRUD operations
3. ✅ Input builder service
4. ✅ PaperOrchestra adapter
5. ✅ Main orchestration service
6. ✅ Configuration updates
7. ✅ Unit tests

## 📁 Session 3 Artifacts

### Created Files
```
backend/
  └── app/
      ├── api/v1/
      │   └── papers.py                     ✅ REST API (720 lines)
      └── workers/
          ├── __init__.py                   ✅ Module exports
          └── paper_worker.py               ✅ Background worker (300 lines)
  └── run_paper_worker.py                   ✅ Worker CLI wrapper

```

### Modified Files
```
backend/app/api/v1/router.py                ✅ Router registration
backend/app/schemas/paper.py                ✅ Reserved-name fixes (metadata, model_config)
.env.example                                ✅ Paper Studio config
```

**API operations**: 16 (see `GET /openapi.json`): paper CRUD and listing, input sources,
generate / jobs / cancel, versions, artifacts + download, references.
---

## 📋 Session 3 Checklist

### Files to Create
```
[✅] backend/app/api/v1/papers.py
[✅] backend/app/workers/__init__.py
[✅] backend/app/workers/paper_worker.py
[✅] backend/run_paper_worker.py
[✅] .env.example (updated)
```

### Implementation Order
1. ✅ API endpoint routes
2. ✅ Access control and dependencies
3. ✅ Background worker implementation
4. ✅ Worker CLI script
5. ✅ Router registration
6. ✅ Configuration updates

---

## 🧪 Testing Strategy

### Session 1 (Complete) ✅
- ✅ Schema design reviewed
- ⏳ Migration test (deferred to Session 5)

### Session 2 (Complete) ✅
- ✅ Schema validation unit tests
- ✅ Syntax validation for all modules
- ⏳ Repository tests (deferred to Session 5)
- ⏳ Service tests (deferred to Session 5)

### Session 3 (Complete) ✅
- ✅ API syntax validation
- ✅ Worker syntax validation
- ✅ Router registration verified
- ⏳ API endpoint tests (deferred to Session 5)
- ⏳ Worker execution tests (deferred to Session 5)
- ⏳ Integration tests (deferred to Session 5)

### Session 4 (Planned)
- [ ] Frontend component tests
- [ ] API client tests
- [ ] UI interaction tests

### Session 5 (Planned)
- [ ] E2E tests
- [ ] API integration tests
- [ ] Worker tests
- [ ] Security tests
- [ ] Migration test with Docker
- [ ] Live integration test

---

## 🚀 Deployment Requirements

### Environment Variables (all in `.env.example`)
```bash
PAPER_ORCHESTRA_PATH / PAPER_TEMPLATES_PATH   # set by the worker image; defaults for local runs
PAPER_ORCHESTRA_PYTHON                         # interpreter with the upstream's dependencies
PAPER_STORAGE_PATH                             # empty = ${DATA_DIR}/papers; API and worker must share it
PAPER_GENERATION_TIMEOUT_SECONDS=3600
PAPER_WORKER_LEASE_MINUTES=60
GEMINI_API_KEY / VERTEX_AI_PROJECT + VERTEX_AI_LOCATION   # required for real generation
PAPER_ORCHESTRA_COMMIT                         # pinned upstream commit baked into the worker image
```
### Docker
```
[x] deployment/Dockerfile.paper-worker       (TeX Live, pinned upstream, non-root)
[x] deployment/docker-compose.paper.yml      (opt-in overlay: paper-worker + paper-data volume)
[x] deployment/Dockerfile.backend            (creates /var/lib/aegis/papers for the shared volume)
[ ] docker-compose.prod.yml combined with the paper overlay (untested)
```
---

## 📖 Documentation Status

### Completed ✅
- [x] Implementation plan
- [x] Upstream analysis
- [x] Database schema documentation
- [x] Session 1 report

### Pending ⏳
- [ ] API endpoint documentation
- [ ] Service layer documentation
- [ ] Worker setup guide
- [ ] User guide
- [ ] Architecture diagram update

---

## 🎯 Next Milestone

**Session 4 Goal:** Implement frontend UI for Paper Studio

**Success Criteria:**
- [ ] Papers tab in project view
- [ ] Paper creation wizard
- [ ] Input source selector
- [ ] Generation status dashboard
- [ ] Job progress monitoring
- [ ] Artifact viewer/downloader
- [ ] Citation reference browser

**Estimated Time:** 4-5 hours  
**Entry Point:** `frontend/src/app/(authenticated)/projects/[id]/papers/page.tsx`

---

## 💡 Quick Commands

### Run Backend (with API)
```bash
docker compose up backend
# API available at http://localhost:8000
```

### Run the stack with the worker
```bash
docker compose --env-file .env \
  -f deployment/docker-compose.yml -f deployment/docker-compose.dev.yml \
  -f deployment/docker-compose.paper.yml up -d postgres redis backend paper-worker
# Build the worker image on its own first; it is large (TeX Live, OpenCV).
```

### Test API Endpoints
```bash
# List papers (requires auth)
curl -H "Authorization: Bearer <token>" \
  http://localhost:8000/api/v1/projects/{project_id}/papers
```
### Check Migration Status
```bash
docker compose exec backend alembic current
docker compose exec backend alembic upgrade head
```

### Run Tests
```bash
docker compose exec backend pytest tests/schemas/test_paper.py -v
docker compose exec backend pytest tests/api/test_papers.py -v  # Future
```

### Check Database
```bash
docker compose exec postgres psql -U aegis -d aegis
\dt paper*  # List paper tables
SELECT * FROM paper_jobs WHERE status = 'queued';
```

---

## 🔍 Key Design Patterns

### Worker Job Claiming
```python
# Atomic job claim with lease
job = session.query(PaperJob).filter(
    PaperJob.status == "queued",
    PaperJob.worker_lease_expires_at < now()
).with_for_update(skip_locked=True).first()
```

### Version Management
```python
# Create new version
version = PaperVersion(
    paper_id=paper.id,
    version_number=paper.current_version + 1,
    parent_version_id=current_version.id,
    is_ai_generated=False
)
```

### Citation Verification
```python
# Track verification attempts
reference.verification_status = "verified"
reference.verification_details = {
    "doi_resolved": True,
    "metadata_matched": True,
    "timestamp": now()
}
```

---

**Last Updated:** January 2025  
**Current Session:** 3 of 5 (backend verified against a stub; see PHASE_LOG.md for known gaps)  
**Next Session:** Session 4 - Frontend UI  
