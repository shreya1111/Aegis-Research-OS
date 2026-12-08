import type { Document } from '@/types/api';

/** A ready PDF document; override fields per test. */
export function makeDocument(
  overrides: Partial<Omit<Document, 'metadata'>> & {
    metadata?: Partial<Document['metadata']>;
  } = {},
): Document {
  const { metadata, ...rest } = overrides;
  return {
    id: 'doc-1',
    project_id: 'p1',
    filename: 'paper.pdf',
    status: 'ready',
    uploaded_at: new Date().toISOString(),
    metadata: {
      title: 'A Paper',
      authors: ['Ada Lovelace'],
      page_count: 12,
      mime_type: 'application/pdf',
      size_bytes: 2048,
      ocr_used: false,
      ocr_low_confidence: false,
      ocr_min_confidence: null,
      ocr_failed_pages: 0,
      paginated: true,
      failure_reason: null,
      ...metadata,
    },
    ...rest,
  };
}
