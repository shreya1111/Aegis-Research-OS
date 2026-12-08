/** Presentation rules for a document's processing state. */

import type { Document, DocumentMetadata } from '@/types/api';

/** Matches the server: a document unfinished this long is treated as stuck. */
export const STALE_AFTER_MS = 10 * 60 * 1000;

/**
 * Whether Retry should be offered. A failed document can always be retried; one
 * still pending or processing only after it has plainly stalled (the server
 * refuses sooner, since its worker may still be running).
 */
export function canRetryDocument(document: Document, now: number = Date.now()): boolean {
  if (document.status === 'failed') return true;
  if (document.status === 'pending' || document.status === 'processing') {
    return now - new Date(document.uploaded_at).getTime() >= STALE_AFTER_MS;
  }
  return false;
}

/**
 * "12 pages" or "4 sections". A DOCX has no fixed pages, so its count is of
 * logical sections and is labelled as such, matching the `sec.N` citations.
 */
export function describeUnitCount(metadata: DocumentMetadata): string {
  if (metadata.page_count === null) return '—';
  const unit = metadata.paginated === false ? 'section' : 'page';
  return `${metadata.page_count} ${unit}${metadata.page_count === 1 ? '' : 's'}`;
}
