# Phase 12 Implementation Plan — AI Paper Studio & PaperOrchestra Integration

**Date:** November 30, 2024  
**Status:** Planning → Implementation

---

## Executive Summary

Integrating Google's PaperOrchestra research framework into Aegis Research OS to enable transformation of research materials into structured academic manuscripts with LaTeX compilation, citation validation, and multi-format export.

**Upstream Repository:** https://github.com/google-research/paper-orchestra  
**Upstream License:** Apache License 2.0 (to be verified against pinned commit)  
**Integration Approach:** Native Aegis experience with dedicated manuscript-generation subsystem

---

## Implementation Sequence

### Phase 12.0: Repository Analysis & Baseline ✓ IN PROGRESS
**Status:** Analyzing existing Aegis structure  
**Key Findings:**
- Backend: FastAPI with PostgreSQL+pgvector, Redis
- Frontend: Next.js 15 App Router with TypeScript
- 7 existing LangGraph agents operational
- Existing test infrastructure with pytest and vitest
- Docker Compose deployment ready
- Phases 0-11 complete (90.9%)

**Baseline Tests:** To be executed
- Backend: pytest suite
- Frontend: npm test
- Build: docker compose build

---

### Phase 12.1: Upstream PaperOrchestra Analysis
**Status:** PENDING  
**Tasks:**
- [ ] Clone/fetch https://github.com/google-research/paper-orchestra
- [ ] Select and pin specific Git commit SHA
- [ ] Verify Apache License 2.0
- [ ] Analyze directory structure
- [ ] Inspect paper_writing_cli.py interface
- [ ] Review methods/paper_writer.py implementation
- [ ] Identify agent implementations
- [ ] Document dependencies from requirements.txt
- [ ] Map external service requirements
- [ ] Identify security-sensitive operations
- [ ] Create upstream manifest with pinned SHA

**Key Questions:**
- What is the CLI interface contract?
- What external APIs are required?
- What are the LaTeX template requirements?
- How are figures/plots handled?
- What is the actual output structure?

---

### Phase 12.2: Integration Architecture Design
**Status:** PENDING  
**Deliverables:**
- [ ] Architecture diagram for Paper Studio subsystem
- [ ] Integration boundary definition
- [ ] PaperGenerationProvider interface specification
- [ ] PaperOrchestraAdapter implementation plan
- [ ] Data flow documentation
- [ ] Failure handling strategy

**Architecture Components:**
```
Aegis Frontend (Next.js)
    ↓
Aegis API (FastAPI)
    ↓
Paper Studio Service
    ↓
Research Input Builder → Durable Job Queue → Paper Worker
    ↓
PaperOrchestra Adapter
    ↓
Upstream CLI Execution
    ↓
Artifact Validation & Storage
```

---

### Phase 12.3: Backend Module Implementation
**Status:** PENDING  
**Modules to Create:**
- [ ] backend/app/api/v1/papers.py - REST endpoints
- [ ] backend/app/schemas/paper.py - Pydantic models
- [ ] backend/app/db/models/paper.py - SQLAlchemy models
- [ ] backend/app/db/repositories/paper_repository.py - Data access
- [ ] backend/app/services/paper_studio/ - Business logic
  - [ ] service.py - Main orchestration
  - [ ] adapter.py - Upstream integration
  - [ ] input_builder.py - Research context prep
  - [ ] artifact_manager.py - File handling
  - [ ] citation_validator.py - Citation integrity
  - [ ] provenance.py - Source tracking
  - [ ] compilation.py - LaTeX processing
  - [ ] config.py - Paper Studio config
  - [ ] errors.py - Custom exceptions
- [ ] backend/app/workers/paper_worker.py - Async job execution

---

### Phase 12.4: Database Architecture
**Status:** PENDING  
**Migration:** 0012_paper_studio_tables.py

**Tables to Create:**
1. **papers** - Manuscript metadata
2. **paper_jobs** - Generation job state
3. **paper_versions** - Version history
4. **paper_artifacts** - File storage references
5. **paper_references** - Citation tracking

**Operations:**
- [ ] Design normalized schema
- [ ] Create Alembic migration
- [ ] Add foreign keys and constraints
- [ ] Add indexes for queries
- [ ] Test migration up/down
- [ ] Verify existing data preservation

---

### Phase 12.5: Research Context Integration
**Status:** PENDING  
**Tasks:**
- [ ] Design ResearchInputBuilder
- [ ] Connect to existing document service
- [ ] Support retrieval service integration
- [ ] Connect to knowledge graph
- [ ] Connect to dataset analytics
- [ ] Implement provenance tracking
- [ ] Add permission checks for all sources
- [ ] Implement input size limits
- [ ] Create research material selection UI

**Input Sources:**
- Research ideas/objectives
- Methodology descriptions
- Experimental logs
- Selected project documents
- Retrieved evidence chunks
- Academic literature (from existing connectors)
- Dataset analysis results
- Figures and tables
- Knowledge graph entities

---

### Phase 12.6: PaperOrchestra Execution Adapter
**Status:** PENDING  
**Tasks:**
- [ ] Implement subprocess execution wrapper
- [ ] Create isolated job directories
- [ ] Validate template allowlist
- [ ] Configure model allowlist
- [ ] Implement timeouts
- [ ] Add process tree termination
- [ ] Sanitize environment variables
- [ ] Capture and parse output
- [ ] Validate generated artifacts
- [ ] Compute artifact checksums
- [ ] Map upstream errors to Aegis errors
- [ ] Implement cleanup on failure

**Security Controls:**
- Argument-list execution (no shell)
- Restricted filesystem access
- Resource limits
- Timeout enforcement
- Output validation
- No credential exposure

---

### Phase 12.7: Durable Job Orchestration
**Status:** PENDING  
**Decision Required:** Select job queue system compatible with PostgreSQL/Redis

**Options to Evaluate:**
1. ARQ (async Redis queue)
2. Celery (mature, complex)
3. PostgreSQL-based queue (pg_boss style)

**Requirements:**
- [ ] Persistent job records
- [ ] Atomic job claiming
- [ ] Worker heartbeats
- [ ] Bounded retries
- [ ] Cancellation support
- [ ] Crash recovery
- [ ] Idempotent handling
- [ ] Concurrency limits
- [ ] State machine enforcement

**States:**
- queued → preparing → generating → validating → compiling → completed | failed | cancelled

---

### Phase 12.8: LLM Provider Integration
**Status:** PENDING  
**Tasks:**
- [ ] Review existing LLMProvider abstraction
- [ ] Configure writer model
- [ ] Configure reflection model
- [ ] Support OpenAI
- [ ] Support Gemini
- [ ] Test SambaNova compatibility
- [ ] Implement usage tracking
- [ ] Add cost estimation
- [ ] Enforce model allowlists
- [ ] Implement usage budgets

**Configuration:**
- PAPER_WRITER_MODEL
- PAPER_REFLECTION_MODEL
- PAPER_LLM_TIMEOUT
- PAPER_MAX_TOKENS

---

### Phase 12.9: Academic Manuscript Generation
**Status:** PENDING  
**Manuscript Types:**
- Conference paper (CVPR, ICLR templates)
- Journal article
- Technical report
- Workshop paper

**Sections to Support:**
- Title, Abstract, Keywords
- Introduction
- Related Work
- Methodology
- Experimental Setup
- Results
- Discussion
- Limitations, Future Work
- Conclusion
- References, Appendices

**Non-negotiable:** Never invent experimental results, citations, or statistical measurements

---

### Phase 12.10: Citation Integrity & Validation
**Status:** PENDING  
**Tasks:**
- [ ] Implement citation parser
- [ ] Validate BibTeX syntax
- [ ] Check citation-reference correspondence
- [ ] Validate DOI format
- [ ] Resolve DOIs (where possible)
- [ ] Detect duplicate references
- [ ] Track citation provenance
- [ ] Generate validation report
- [ ] Implement verification statuses (verified/partial/unverified/invalid)
- [ ] Require human review before approval

**Integration:**
- Use existing Crossref connector
- Use existing Semantic Scholar connector
- Use existing arXiv connector
- Use existing CORE connector

---

### Phase 12.11: Figure & Plotting Integration
**Status:** PENDING - Initially Disabled  
**Phase 1 Approach:**
- [ ] Support existing analytics figures
- [ ] Support user-uploaded figures
- [ ] Implement figure captions
- [ ] Add figure references
- [ ] Disable automated plotting by default

**Future (requires isolation):**
- [ ] Design plotting sandbox
- [ ] Implement isolated execution
- [ ] Add resource limits
- [ ] Test safety boundaries

---

### Phase 12.12: LaTeX Compilation & Templates
**Status:** PENDING  
**Tasks:**
- [ ] Inspect upstream templates
- [ ] Verify CVPR 2025 template
- [ ] Verify ICLR 2025 template
- [ ] Create template registry
- [ ] Implement secure compilation
- [ ] Disable shell escape
- [ ] Add execution timeout
- [ ] Restrict filesystem access
- [ ] Validate PDF output
- [ ] Support LaTeX project export

**Export Formats:**
- Compiled PDF
- Complete LaTeX ZIP
- Manuscript source
- BibTeX bibliography
- Figures
- Validation report
- Provenance manifest

---

### Phase 12.13: API Implementation
**Status:** PENDING  
**Endpoints to Implement:**

```
POST   /api/v1/projects/{project_id}/papers        - Create manuscript
GET    /api/v1/projects/{project_id}/papers        - List manuscripts
GET    /api/v1/papers/{paper_id}                   - Get manuscript details
GET    /api/v1/papers/{paper_id}/status            - Get generation status
GET    /api/v1/papers/{paper_id}/references        - Get references
GET    /api/v1/papers/{paper_id}/versions          - Get version history
PATCH  /api/v1/papers/{paper_id}/sections          - Edit manuscript
POST   /api/v1/papers/{paper_id}/revise            - Request revision
POST   /api/v1/papers/{paper_id}/cancel            - Cancel generation
POST   /api/v1/papers/{paper_id}/retry             - Retry failed job
GET    /api/v1/papers/{paper_id}/export            - Download artifact
DELETE /api/v1/papers/{paper_id}                   - Delete manuscript
```

**Requirements:**
- [ ] Request validation
- [ ] Response envelopes
- [ ] Pagination support
- [ ] Idempotency protection
- [ ] Error handling
- [ ] Activity logging

---

### Phase 12.14: Authentication & Authorization
**Status:** PENDING  
**Tasks:**
- [ ] Reuse existing JWT auth
- [ ] Reuse project membership system
- [ ] Enforce RBAC per endpoint
- [ ] Test owner permissions
- [ ] Test editor permissions
- [ ] Test viewer permissions
- [ ] Test non-member access (404)
- [ ] Prevent cross-project leakage

**Permission Matrix:**
| Action | Owner | Editor | Viewer |
|--------|-------|--------|--------|
| View | ✓ | ✓ | ✓ |
| Create | ✓ | ✓ | ✗ |
| Edit | ✓ | ✓ | ✗ |
| Generate | ✓ | ✓ | ✗ |
| Cancel | ✓ | ✓ | ✗ |
| Delete | ✓ | ✗ | ✗ |

---

### Phase 12.15: Frontend Implementation
**Status:** PENDING  
**Route:** `frontend/app/(workspace)/projects/[id]/papers/page.tsx`

**Components to Create:**
- [ ] ManuscriptDashboard - List and status
- [ ] ManuscriptCreationWizard - Multi-step form
- [ ] GenerationProgress - Live status display
- [ ] ManuscriptEditor - Section editing with version control
- [ ] PDFPreview - Preview and download
- [ ] ReferencesPanel - Citation list with validation status
- [ ] ExportPanel - Multi-format downloads

**API Client:**
- [ ] `frontend/lib/api/papers.ts` - Typed API client

**UI Requirements:**
- [ ] Light theme compatibility (dark mode removed)
- [ ] Keyboard accessibility
- [ ] Responsive design
- [ ] Loading states
- [ ] Error states
- [ ] Empty states
- [ ] Permission-based controls

---

### Phase 12.16: Collaboration & Activity Integration
**Status:** PENDING  
**Tasks:**
- [ ] Log manuscript created events
- [ ] Log generation requested events
- [ ] Log generation completed events
- [ ] Log generation failed events
- [ ] Log manuscript edited events
- [ ] Log manuscript deleted events
- [ ] Add completion notifications
- [ ] Add failure notifications
- [ ] Integrate usage tracking (tokens, cost)
- [ ] Update usage dashboard

---

### Phase 12.17: Security Hardening
**Status:** PENDING  
**Threat Model Review:**
- [ ] Broken object-level authorization
- [ ] Cross-project data leakage
- [ ] Prompt injection via research materials
- [ ] Command injection in subprocess
- [ ] Path traversal in artifacts
- [ ] Archive traversal (ZIP bombs)
- [ ] Symlink attacks
- [ ] Malicious uploaded files
- [ ] Resource exhaustion
- [ ] Unsafe LaTeX execution
- [ ] SSRF via external URLs
- [ ] Credential exposure in logs
- [ ] XSS in manuscript preview
- [ ] Worker compromise
- [ ] Dependency vulnerabilities
- [ ] Race conditions
- [ ] Duplicate job execution

**Controls:**
- Secure defaults
- Restricted filesystem access
- Isolated worker environment
- Sanitized logs
- Canonical path validation
- Artifact retention policies
- Resource limits

---

### Phase 12.18: Deployment & Infrastructure
**Status:** PENDING  
**Docker Configuration:**
- [ ] deployment/Dockerfile.paper-worker
- [ ] Update docker-compose.yml
- [ ] Update docker-compose.dev.yml
- [ ] Update docker-compose.prod.yml
- [ ] Add artifact storage volume
- [ ] Configure worker health checks
- [ ] Add resource restrictions

**Environment Variables:**
```bash
PAPER_STUDIO_ENABLED=true
PAPER_ORCHESTRA_COMMIT=<SHA>
PAPER_WRITER_MODEL=gpt-4
PAPER_REFLECTION_MODEL=gpt-4
PAPER_PLOTTING_ENABLED=false
PAPER_JOB_TIMEOUT_SECONDS=1800
PAPER_MAX_CONCURRENT_JOBS=3
PAPER_MAX_RETRIES=2
PAPER_MAX_INPUT_SIZE_MB=50
PAPER_ARTIFACT_STORAGE_DIR=/var/aegis/paper-artifacts
PAPER_RETENTION_DAYS=90
```

---

## Testing Strategy

### Unit Tests
- [ ] Paper schema validation
- [ ] Research input builder
- [ ] Provenance generation
- [ ] Template/model allowlists
- [ ] Artifact path validation
- [ ] Citation parsing
- [ ] DOI validation
- [ ] State transitions
- [ ] Configuration validation
- [ ] Error handling

### Integration Tests
- [ ] Database migrations
- [ ] Repository CRUD operations
- [ ] API endpoint coverage
- [ ] RBAC enforcement
- [ ] Job queue operations
- [ ] Worker execution
- [ ] Artifact collection
- [ ] Export functionality

### Security Tests
- [ ] Cross-project isolation
- [ ] Permission enforcement per role
- [ ] Path traversal prevention
- [ ] Command injection prevention
- [ ] Credential leak prevention
- [ ] Malicious input handling

### End-to-End Tests
- [ ] Complete manuscript lifecycle
- [ ] Generation failure and retry
- [ ] Cancellation during generation
- [ ] Viewer access restrictions
- [ ] Worker restart recovery

### Live Integration Tests (Optional, with credentials)
- [ ] Real PaperOrchestra generation
- [ ] Actual manuscript artifact validation
- [ ] LaTeX compilation success

---

## Quality Gates

### Backend
```bash
ruff check .
ruff format --check .
mypy app tests
pytest -m unit
pytest -m integration
```

### Frontend
```bash
npm ci
npm run format:check
npm run lint
npm run type-check
npm run test
npm run build
```

### Infrastructure
```bash
docker compose config
docker compose build
alembic check
```

**Coverage Target:** ≥85% for new code

---

## Documentation Requirements

### To Create/Update:
- [ ] README.md - Add Paper Studio section
- [ ] PHASE_LOG.md - Phase 12 entry
- [ ] docs/paper-studio.md - Comprehensive guide
- [ ] docs/architecture.md - Add Paper Studio architecture
- [ ] docs/api-contract.md - Add paper endpoints
- [ ] docs/db-schema.md - Add paper tables
- [ ] .env.example - Add Paper Studio variables
- [ ] UPSTREAM_ATTRIBUTION.md - PaperOrchestra license and attribution

**Documentation Sections:**
- Feature overview
- Architecture diagram
- Installation guide
- Configuration reference
- API documentation
- Workflow guide
- Security model
- Testing guide
- Troubleshooting
- Known limitations

---

## Definition of Done

### Core Requirements
- [ ] Pinned PaperOrchestra source available
- [ ] License and attribution complete
- [ ] Database migrations work
- [ ] Paper Studio UI accessible
- [ ] Manuscript creation works
- [ ] Research materials correctly scoped
- [ ] Durable worker implemented
- [ ] Actual upstream generation invoked
- [ ] Job failures detected reliably
- [ ] Cancellation and retry work
- [ ] Artifacts validated and stored
- [ ] Manuscript editing functional
- [ ] References available
- [ ] PDF/LaTeX export work
- [ ] RBAC enforced server-side
- [ ] Cross-project access prevented
- [ ] Existing functionality intact
- [ ] Security tests pass
- [ ] New tests pass
- [ ] Regression tests pass
- [ ] Builds succeed
- [ ] Documentation updated

### Live Verification (requires credentials)
- [ ] Successful real generation with valid artifacts

---

## Risk Assessment

### High Risk
1. **Upstream API stability** - PaperOrchestra may change
   - Mitigation: Pin specific commit SHA
2. **LaTeX compilation security** - Arbitrary code execution risk
   - Mitigation: Sandboxed execution, disabled shell escape
3. **Long-running jobs** - Worker reliability
   - Mitigation: Durable queue, heartbeats, recovery

### Medium Risk
1. **LLM provider compatibility** - Not all providers may work
   - Mitigation: Document tested providers explicitly
2. **Resource consumption** - Large documents, complex generation
   - Mitigation: Resource limits, timeouts, quotas
3. **Citation validation accuracy** - May not catch all issues
   - Mitigation: Multiple validation layers, human review required

### Low Risk
1. **UI complexity** - Many features to implement
   - Mitigation: Phased rollout, existing component patterns
2. **Documentation coverage** - Large feature surface
   - Mitigation: Template-based docs, code examples

---

## Implementation Timeline Estimate

**Total Estimated Effort:** 60-80 hours

| Phase | Estimated Hours | Priority |
|-------|----------------|----------|
| 12.0 Analysis | 2-4 | Critical |
| 12.1 Upstream | 4-6 | Critical |
| 12.2 Architecture | 4-6 | Critical |
| 12.3-12.4 Backend | 10-15 | Critical |
| 12.5-12.6 Integration | 8-12 | Critical |
| 12.7 Job Queue | 6-8 | Critical |
| 12.8 LLM | 3-5 | Critical |
| 12.9-12.10 Generation | 6-8 | Critical |
| 12.11 Figures | 2-3 | Medium |
| 12.12 LaTeX | 4-6 | Critical |
| 12.13 API | 4-6 | Critical |
| 12.14 Auth | 2-3 | Critical |
| 12.15 Frontend | 10-15 | Critical |
| 12.16 Integration | 2-3 | Medium |
| 12.17 Security | 4-6 | Critical |
| 12.18 Deployment | 3-5 | Critical |
| Testing | 8-12 | Critical |
| Documentation | 6-8 | Critical |

---

## Next Steps

1. ✅ Create implementation plan (this document)
2. ⏳ Execute baseline tests on existing system
3. ⏳ Fetch and analyze PaperOrchestra upstream
4. ⏳ Begin Phase 12.3 backend implementation
5. Continue systematically through all phases

---

**Status:** Plan Complete - Ready for Implementation  
**Start Date:** November 30, 2024  
**Expected Completion:** TBD based on actual execution
