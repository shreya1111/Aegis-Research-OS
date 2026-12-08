/** Chat filter state and its conversion to the query API's `filters` payload. */

import type { QueryFilters } from '@/types/api';

/** What the filter form holds. Dates are `YYYY-MM-DD`, as a date input yields them. */
export interface ChatFilterState {
  documentIds: string[];
  uploadedAfter: string;
  uploadedBefore: string;
  sectionContains: string;
}

export const EMPTY_FILTERS: ChatFilterState = {
  documentIds: [],
  uploadedAfter: '',
  uploadedBefore: '',
  sectionContains: '',
};

/** How many separate filters are set, for the badge on the filter toggle. */
export function countActiveFilters(state: ChatFilterState): number {
  return [
    state.documentIds.length > 0,
    state.uploadedAfter !== '',
    state.uploadedBefore !== '',
    state.sectionContains.trim() !== '',
  ].filter(Boolean).length;
}

/** `null` when the date range is back to front, so the form can say so before sending. */
export function dateRangeError(state: ChatFilterState): string | null {
  if (state.uploadedAfter && state.uploadedBefore && state.uploadedAfter > state.uploadedBefore) {
    return 'The start date must not be after the end date.';
  }
  return null;
}

/**
 * The API payload for a filter state, or `undefined` when nothing is set (so the
 * request searches the whole project).
 *
 * The range covers whole days in UTC: the start of the first day through the end
 * of the last.
 */
export function toQueryFilters(state: ChatFilterState): QueryFilters | undefined {
  const filters: QueryFilters = {};

  if (state.documentIds.length > 0) filters.document_ids = state.documentIds;
  if (state.uploadedAfter) filters.uploaded_after = `${state.uploadedAfter}T00:00:00Z`;
  if (state.uploadedBefore) filters.uploaded_before = `${state.uploadedBefore}T23:59:59Z`;
  const section = state.sectionContains.trim();
  if (section) filters.section_contains = section;

  return Object.keys(filters).length > 0 ? filters : undefined;
}
