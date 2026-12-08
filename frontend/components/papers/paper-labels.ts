import type { ManuscriptType, PaperArtifactType } from '@/types/paper';

export const MANUSCRIPT_TYPE_LABELS: Record<ManuscriptType, string> = {
  conference_paper: 'Conference paper',
  journal_article: 'Journal article',
  technical_report: 'Technical report',
  workshop_paper: 'Workshop paper',
};

export const TEMPLATE_LABELS: Record<string, string> = {
  cvpr2025: 'CVPR 2025',
  iclr2025: 'ICLR 2025',
};

export function manuscriptTypeLabel(type: string): string {
  return MANUSCRIPT_TYPE_LABELS[type as ManuscriptType] ?? type;
}

export function templateLabel(templateId: string): string {
  return TEMPLATE_LABELS[templateId] ?? templateId;
}

const ARTIFACT_LABELS: Partial<Record<PaperArtifactType, string>> = {
  compiled_pdf: 'PDF',
  latex_source: 'LaTeX source',
  bibtex: 'BibTeX',
  latex_project_zip: 'Full project (.zip)',
};

export function artifactLabel(type: string): string {
  return ARTIFACT_LABELS[type as PaperArtifactType] ?? type;
}

/** Display order for the download list: the finished paper first. */
export const ARTIFACT_ORDER: readonly string[] = [
  'compiled_pdf',
  'latex_source',
  'bibtex',
  'latex_project_zip',
];
