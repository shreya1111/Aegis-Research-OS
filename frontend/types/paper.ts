/** Wire types for Paper Studio (Phase 12). Mirror `backend/app/schemas/paper.py`. */

export const MANUSCRIPT_TYPES = [
  'conference_paper',
  'journal_article',
  'technical_report',
  'workshop_paper',
] as const;
export type ManuscriptType = (typeof MANUSCRIPT_TYPES)[number];

/** Templates the pinned PaperOrchestra commit ships. */
export const PAPER_TEMPLATES = ['cvpr2025', 'iclr2025'] as const;
export type PaperTemplate = (typeof PAPER_TEMPLATES)[number];

export type PaperStatus = 'draft' | 'queued' | 'generating' | 'completed' | 'failed' | 'approved';

export type PaperJobStatus =
  | 'queued'
  | 'preparing'
  | 'generating'
  | 'validating'
  | 'compiling'
  | 'completed'
  | 'failed'
  | 'cancelling'
  | 'cancelled';

export type PaperArtifactType =
  | 'compiled_pdf'
  | 'latex_source'
  | 'latex_project_zip'
  | 'bibtex'
  | 'figure'
  | 'validation_report'
  | 'provenance_manifest';

export interface Paper {
  id: string;
  project_id: string;
  title: string;
  abstract: string | null;
  manuscript_type: ManuscriptType;
  template_id: string;
  research_objective: string | null;
  methodology_summary: string | null;
  metadata: Record<string, unknown> | null;
  creator_id: string | null;
  status: PaperStatus;
  current_version: number;
  is_approved: boolean;
  created_at: string;
  updated_at: string;
  completed_at: string | null;
}

export interface PaperCreateInput {
  title: string;
  manuscript_type: ManuscriptType;
  template_id: string;
  research_objective?: string;
  methodology_summary?: string;
}

export interface PaperJob {
  id: string;
  paper_id: string;
  status: PaperJobStatus;
  current_stage: string | null;
  attempt_count: number;
  cancellation_requested: boolean;
  /** A safe, user-facing message. Raw upstream output is never returned. */
  error_type: string | null;
  error_message: string | null;
  started_at: string | null;
  completed_at: string | null;
  execution_time_seconds: number | null;
  created_at: string;
}

export type PaperInputSourceType = 'document' | 'user_input';

export interface PaperInputSource {
  id: string;
  paper_id: string;
  source_type: string;
  source_id: string | null;
  source_name: string;
  source_metadata: Record<string, unknown> | null;
  included_at: string;
}

export interface PaperInputSourceCreateInput {
  source_type: PaperInputSourceType;
  source_name: string;
  source_id?: string;
  source_metadata?: Record<string, unknown>;
}

export interface PaperArtifact {
  id: string;
  paper_id: string;
  version_id: string | null;
  artifact_type: PaperArtifactType;
  filename: string;
  mime_type: string;
  file_size_bytes: number;
  sha256_checksum: string | null;
  created_at: string;
}

/** Job states in which a worker may still be running the job. */
export const ACTIVE_JOB_STATUSES: readonly PaperJobStatus[] = [
  'queued',
  'preparing',
  'generating',
  'validating',
  'compiling',
  'cancelling',
];

export function isJobActive(job: Pick<PaperJob, 'status'>): boolean {
  return ACTIVE_JOB_STATUSES.includes(job.status);
}

/** True while a paper's generation has not reached a terminal state. */
export function isPaperInFlight(paper: Pick<Paper, 'status'>): boolean {
  return paper.status === 'queued' || paper.status === 'generating';
}
