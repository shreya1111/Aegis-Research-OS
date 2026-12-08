import type { Document } from '@/types/api';
import type { Paper, PaperArtifact, PaperInputSource, PaperJob } from '@/types/paper';

export function makePaper(overrides: Partial<Paper> = {}): Paper {
  return {
    id: 'paper-1',
    project_id: 'p1',
    title: 'Hybrid retrieval',
    abstract: null,
    manuscript_type: 'conference_paper',
    template_id: 'cvpr2025',
    research_objective: null,
    methodology_summary: null,
    metadata: null,
    creator_id: 'u1',
    status: 'draft',
    current_version: 1,
    is_approved: false,
    created_at: '2026-01-01T00:00:00Z',
    updated_at: '2026-01-01T00:00:00Z',
    completed_at: null,
    ...overrides,
  };
}

export function makeJob(overrides: Partial<PaperJob> = {}): PaperJob {
  return {
    id: 'job-1',
    paper_id: 'paper-1',
    status: 'queued',
    current_stage: null,
    attempt_count: 0,
    cancellation_requested: false,
    error_type: null,
    error_message: null,
    started_at: null,
    completed_at: null,
    execution_time_seconds: null,
    created_at: '2026-01-01T00:00:00Z',
    ...overrides,
  };
}

export function makeSource(overrides: Partial<PaperInputSource> = {}): PaperInputSource {
  return {
    id: 'src-1',
    paper_id: 'paper-1',
    source_type: 'user_input',
    source_id: null,
    source_name: 'Results',
    source_metadata: { text: 'x' },
    included_at: '2026-01-01T00:00:00Z',
    ...overrides,
  };
}

export function makeArtifact(overrides: Partial<PaperArtifact> = {}): PaperArtifact {
  return {
    id: 'art-1',
    paper_id: 'paper-1',
    version_id: 'v1',
    artifact_type: 'compiled_pdf',
    filename: 'final_paper.pdf',
    mime_type: 'application/pdf',
    file_size_bytes: 2048,
    sha256_checksum: 'a'.repeat(64),
    created_at: '2026-01-01T00:00:00Z',
    ...overrides,
  };
}

export function makeDocument(overrides: Partial<Document> = {}): Document {
  return {
    id: 'doc-1',
    project_id: 'p1',
    filename: 'paper.pdf',
    status: 'ready',
    metadata: {
      title: null,
      authors: [],
      page_count: 3,
      mime_type: 'application/pdf',
      size_bytes: 100,
      ocr_used: false,
      ocr_low_confidence: false,
      ocr_min_confidence: null,
      failure_reason: null,
    },
    uploaded_at: '2026-01-01T00:00:00Z',
    ...overrides,
  };
}
