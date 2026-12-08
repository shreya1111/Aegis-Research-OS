import { describe, expect, it } from 'vitest';

import {
  EMPTY_FILTERS,
  countActiveFilters,
  dateRangeError,
  toQueryFilters,
} from '@/lib/chat/filters';

describe('toQueryFilters', () => {
  it('is undefined when nothing is set', () => {
    expect(toQueryFilters(EMPTY_FILTERS)).toBeUndefined();
  });

  it('maps every filter, covering whole UTC days for the date range', () => {
    expect(
      toQueryFilters({
        documentIds: ['d1', 'd2'],
        uploadedAfter: '2026-01-01',
        uploadedBefore: '2026-01-31',
        sectionContains: '  Methods ',
      }),
    ).toEqual({
      document_ids: ['d1', 'd2'],
      uploaded_after: '2026-01-01T00:00:00Z',
      uploaded_before: '2026-01-31T23:59:59Z',
      section_contains: 'Methods',
    });
  });

  it('drops a section filter that is only whitespace', () => {
    expect(toQueryFilters({ ...EMPTY_FILTERS, sectionContains: '   ' })).toBeUndefined();
  });
});

describe('countActiveFilters', () => {
  it('counts each kind of filter once', () => {
    expect(countActiveFilters(EMPTY_FILTERS)).toBe(0);
    expect(
      countActiveFilters({
        documentIds: ['d1', 'd2', 'd3'],
        uploadedAfter: '2026-01-01',
        uploadedBefore: '',
        sectionContains: 'x',
      }),
    ).toBe(3);
  });
});

describe('dateRangeError', () => {
  it('flags a start date after the end date', () => {
    expect(
      dateRangeError({
        ...EMPTY_FILTERS,
        uploadedAfter: '2026-02-01',
        uploadedBefore: '2026-01-01',
      }),
    ).not.toBeNull();
  });

  it('accepts an ordered, same-day or open-ended range', () => {
    expect(
      dateRangeError({
        ...EMPTY_FILTERS,
        uploadedAfter: '2026-01-01',
        uploadedBefore: '2026-01-01',
      }),
    ).toBeNull();
    expect(dateRangeError({ ...EMPTY_FILTERS, uploadedAfter: '2026-01-01' })).toBeNull();
  });
});
