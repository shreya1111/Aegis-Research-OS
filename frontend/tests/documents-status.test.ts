import { describe, expect, it } from 'vitest';

import { STALE_AFTER_MS, canRetryDocument, describeUnitCount } from '@/lib/documents/status';

import { makeDocument } from './document-fixtures';

const NOW = Date.UTC(2026, 5, 1, 12, 0, 0);
const agoMs = (ms: number): string => new Date(NOW - ms).toISOString();

describe('canRetryDocument', () => {
  it('always allows retrying a failed document', () => {
    expect(
      canRetryDocument(makeDocument({ status: 'failed', uploaded_at: agoMs(1000) }), NOW),
    ).toBe(true);
  });

  it('does not offer retry while a recent document is still being processed', () => {
    expect(
      canRetryDocument(makeDocument({ status: 'processing', uploaded_at: agoMs(60_000) }), NOW),
    ).toBe(false);
    expect(
      canRetryDocument(makeDocument({ status: 'pending', uploaded_at: agoMs(60_000) }), NOW),
    ).toBe(false);
  });

  it('offers retry once an unfinished document has plainly stalled', () => {
    expect(
      canRetryDocument(
        makeDocument({ status: 'processing', uploaded_at: agoMs(STALE_AFTER_MS + 1) }),
        NOW,
      ),
    ).toBe(true);
    expect(
      canRetryDocument(
        makeDocument({ status: 'pending', uploaded_at: agoMs(STALE_AFTER_MS + 1) }),
        NOW,
      ),
    ).toBe(true);
  });

  it('never offers retry for a ready document', () => {
    expect(
      canRetryDocument(
        makeDocument({ status: 'ready', uploaded_at: agoMs(STALE_AFTER_MS * 5) }),
        NOW,
      ),
    ).toBe(false);
  });
});

describe('describeUnitCount', () => {
  it('counts pages for a paginated document', () => {
    expect(describeUnitCount(makeDocument({ metadata: { page_count: 12 } }).metadata)).toBe(
      '12 pages',
    );
    expect(describeUnitCount(makeDocument({ metadata: { page_count: 1 } }).metadata)).toBe(
      '1 page',
    );
  });

  it('counts sections for a DOCX, matching its sec.N citations', () => {
    expect(
      describeUnitCount(makeDocument({ metadata: { page_count: 4, paginated: false } }).metadata),
    ).toBe('4 sections');
  });

  it('shows a dash when the count is unknown', () => {
    expect(describeUnitCount(makeDocument({ metadata: { page_count: null } }).metadata)).toBe('—');
  });
});
