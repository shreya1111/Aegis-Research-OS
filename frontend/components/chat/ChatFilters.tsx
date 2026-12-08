'use client';

import { Filter, X } from 'lucide-react';
import { useId, useState } from 'react';

import {
  EMPTY_FILTERS,
  countActiveFilters,
  dateRangeError,
  type ChatFilterState,
} from '@/lib/chat/filters';
import type { Document } from '@/types/api';

import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';

export interface ChatFiltersProps {
  /** Documents that can be searched (processed ones only). */
  documents: Document[];
  value: ChatFilterState;
  onChange: (next: ChatFilterState) => void;
  disabled?: boolean;
}

/**
 * Narrows what a question searches: specific documents, an upload date range,
 * or a section heading. Collapsed by default so the common case, asking across
 * the whole project, stays uncluttered; a badge shows how many are active.
 */
export function ChatFilters({
  documents,
  value,
  onChange,
  disabled = false,
}: ChatFiltersProps): React.JSX.Element {
  const [open, setOpen] = useState(false);
  const panelId = useId();
  const active = countActiveFilters(value);
  const rangeError = dateRangeError(value);

  function toggleDocument(documentId: string): void {
    const selected = value.documentIds.includes(documentId)
      ? value.documentIds.filter((id) => id !== documentId)
      : [...value.documentIds, documentId];
    onChange({ ...value, documentIds: selected });
  }

  return (
    <div className="mx-auto w-full max-w-prose">
      <div className="flex items-center gap-2">
        <Button
          type="button"
          variant="outline"
          size="sm"
          aria-expanded={open}
          aria-controls={panelId}
          onClick={() => setOpen((current) => !current)}
        >
          <Filter className="size-4" aria-hidden />
          Filters
          {active > 0 && (
            <span
              aria-label={`${active} active`}
              className="inline-flex min-w-5 items-center justify-center rounded-control bg-primary px-1 text-metadata text-primary-foreground"
            >
              {active}
            </span>
          )}
        </Button>
        {active > 0 && (
          <Button
            type="button"
            variant="ghost"
            size="sm"
            disabled={disabled}
            onClick={() => onChange(EMPTY_FILTERS)}
          >
            <X className="size-4" aria-hidden />
            Clear
          </Button>
        )}
      </div>

      {open && (
        <div
          id={panelId}
          className="mt-3 flex flex-col gap-4 rounded-control border-panel border-foreground bg-card p-4"
        >
          <fieldset className="flex flex-col gap-2" disabled={disabled}>
            <legend className="mb-1 text-label font-emphasis">Documents</legend>
            {documents.length === 0 ? (
              <p className="text-small text-muted-foreground">
                No processed documents yet. Upload one to search it specifically.
              </p>
            ) : (
              <>
                <p className="text-metadata text-muted-foreground">
                  {value.documentIds.length === 0
                    ? 'Searching all documents. Tick some to search only those.'
                    : `Searching ${value.documentIds.length} selected.`}
                </p>
                <ul className="flex max-h-40 flex-col gap-1 overflow-y-auto">
                  {documents.map((document) => (
                    <li key={document.id}>
                      <label className="flex cursor-pointer items-center gap-2 text-small">
                        <input
                          type="checkbox"
                          className="size-4 accent-primary"
                          checked={value.documentIds.includes(document.id)}
                          onChange={() => toggleDocument(document.id)}
                        />
                        <span className="min-w-0 truncate">{document.filename}</span>
                      </label>
                    </li>
                  ))}
                </ul>
              </>
            )}
          </fieldset>

          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            <div className="flex flex-col gap-1.5">
              <Label htmlFor={`${panelId}-after`}>Uploaded from</Label>
              <Input
                id={`${panelId}-after`}
                type="date"
                value={value.uploadedAfter}
                max={value.uploadedBefore || undefined}
                disabled={disabled}
                onChange={(event) => onChange({ ...value, uploadedAfter: event.target.value })}
              />
            </div>
            <div className="flex flex-col gap-1.5">
              <Label htmlFor={`${panelId}-before`}>Uploaded until</Label>
              <Input
                id={`${panelId}-before`}
                type="date"
                value={value.uploadedBefore}
                min={value.uploadedAfter || undefined}
                disabled={disabled}
                onChange={(event) => onChange({ ...value, uploadedBefore: event.target.value })}
              />
            </div>
          </div>
          {rangeError && (
            <p role="alert" className="text-small text-destructive">
              {rangeError}
            </p>
          )}

          <div className="flex flex-col gap-1.5">
            <Label htmlFor={`${panelId}-section`}>Section contains</Label>
            <Input
              id={`${panelId}-section`}
              value={value.sectionContains}
              maxLength={200}
              placeholder="e.g. Methods"
              disabled={disabled}
              onChange={(event) => onChange({ ...value, sectionContains: event.target.value })}
            />
            <p className="text-metadata text-muted-foreground">
              Only passages under a matching heading are searched. Documents without headings are
              skipped when this is set.
            </p>
          </div>
        </div>
      )}
    </div>
  );
}
