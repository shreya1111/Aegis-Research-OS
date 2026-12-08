'use client';

import { useEffect, useId, useRef, useState } from 'react';

import { cn } from '@/lib/utils/cn';
import type { ChunkDetail, Citation, QuerySource } from '@/types/api';

/** Longest excerpt shown in the popover; the full passage is in the document viewer. */
const EXCERPT_LIMIT = 700;

export interface CitationChipProps {
  marker: string;
  citation: Citation | undefined;
  /** The retrieved passage this citation points at, when the answer just arrived. */
  source?: QuerySource;
  /**
   * Fetches a passage by chunk id. Used for answers loaded from history, which
   * carry citations but not their text.
   */
  loadChunk?: (chunkId: string) => Promise<ChunkDetail>;
  /** Link to the cited document's page, when it can be opened. */
  documentHref?: string;
}

/** "Page 2" or "Section 3", matching how the citation marker itself reads. */
export function describeLocation(citation: Citation): string | null {
  if (typeof citation.page !== 'number') return null;
  return citation.unit === 'section' ? `Section ${citation.page}` : `Page ${citation.page}`;
}

function truncate(text: string): string {
  return text.length > EXCERPT_LIMIT ? `${text.slice(0, EXCERPT_LIMIT).trimEnd()}…` : text;
}

type ExcerptState =
  | { status: 'idle' }
  | { status: 'loading' }
  | { status: 'ready'; filename: string; text: string }
  | { status: 'error' };

/**
 * One inline citation marker (design §8.8, e.g. `[Doc 1, p.2]`), rendered as a
 * small clickable chip. A marker that never resolved against the citation map
 * (design §8.8 step 4, the citation-validity enforcement point) renders as
 * plain, unstyled text instead of a chip: an unverifiable claim must never
 * look like a verified one.
 *
 * Opening a chip shows where the claim comes from: the document, the page or
 * section, and the passage itself.
 */
export function CitationChip({
  marker,
  citation,
  source,
  loadChunk,
  documentHref,
}: CitationChipProps): React.JSX.Element {
  const [open, setOpen] = useState(false);
  const [fetched, setFetched] = useState<ExcerptState>({ status: 'idle' });
  const containerRef = useRef<HTMLSpanElement>(null);
  const popoverId = useId();
  const requestedRef = useRef(false);

  const chunkId = citation?.chunk_id;
  const needsFetch = open && !source && chunkId !== undefined && loadChunk !== undefined;

  useEffect(() => {
    if (!needsFetch || !chunkId || !loadChunk || requestedRef.current) return;

    requestedRef.current = true;
    setFetched({ status: 'loading' });
    loadChunk(chunkId)
      .then((chunk) => {
        setFetched({ status: 'ready', filename: chunk.document_filename, text: chunk.content });
      })
      .catch(() => {
        setFetched({ status: 'error' });
      });
  }, [needsFetch, chunkId, loadChunk]);
  useEffect(() => {
    if (!open) return;
    function handlePointerDown(event: PointerEvent): void {
      if (containerRef.current && !containerRef.current.contains(event.target as Node)) {
        setOpen(false);
      }
    }
    function handleKeyDown(event: KeyboardEvent): void {
      if (event.key === 'Escape') {
        setOpen(false);
      }
    }
    document.addEventListener('pointerdown', handlePointerDown);
    document.addEventListener('keydown', handleKeyDown);
    return () => {
      document.removeEventListener('pointerdown', handlePointerDown);
      document.removeEventListener('keydown', handleKeyDown);
    };
  }, [open]);

  if (!citation) {
    return <span className="text-muted-foreground">[{marker}]</span>;
  }

  const location = describeLocation(citation);
  const filename =
    source?.document_filename ??
    citation.document_filename ??
    (fetched.status === 'ready' ? fetched.filename : undefined);
  const excerpt = source?.content ?? (fetched.status === 'ready' ? fetched.text : undefined);

  return (
    <span ref={containerRef} className="relative inline-block">
      <button
        type="button"
        onClick={() => {
          // Reopening after a failed load tries again.
          if (!open && fetched.status === 'error') {
            requestedRef.current = false;
            setFetched({ status: 'idle' });
          }
          setOpen((current) => !current);
        }}
        aria-expanded={open}
        aria-controls={popoverId}
        className={cn(
          'mx-0.5 inline-flex items-center rounded-control border-annotation border-foreground bg-primary',
          'px-1.5 py-0.5 text-metadata font-emphasis text-primary-foreground hover:bg-accent',
        )}
      >
        {marker}
      </button>
      {open && (
        <span
          id={popoverId}
          role="dialog"
          aria-label={`Source for citation ${marker}`}
          className={cn(
            'absolute left-0 top-full z-20 mt-1 block w-80 max-w-[calc(100vw-3rem)] rounded-control',
            'border-panel border-foreground bg-card p-3 text-left text-small shadow-brutal-sm',
          )}
        >
          {citation.external_source ? (
            <>
              <span className="block font-emphasis">{citation.external_source.title}</span>
              <span className="mt-1 block text-metadata text-muted-foreground">
                {citation.external_source.provider}
              </span>
              {citation.external_source.url && (
                <a
                  href={citation.external_source.url}
                  target="_blank"
                  rel="noreferrer noopener"
                  className="mt-2 inline-block underline underline-offset-4"
                >
                  View source
                </a>
              )}
            </>
          ) : (
            <>
              <span className="block break-words font-emphasis">
                {filename ?? 'Document source'}
              </span>
              {location && (
                <span className="mt-1 block text-metadata text-muted-foreground">{location}</span>
              )}
              {excerpt && (
                <span className="mt-2 block max-h-48 overflow-y-auto whitespace-pre-wrap border-l-4 border-foreground pl-2 text-muted-foreground">
                  {truncate(excerpt)}
                </span>
              )}
              {fetched.status === 'loading' && (
                <span className="mt-2 block text-metadata text-muted-foreground">
                  Loading passage…
                </span>
              )}
              {fetched.status === 'error' && (
                <span className="mt-2 block text-metadata text-destructive">
                  The passage could not be loaded. The document may have been deleted.
                </span>
              )}
              {documentHref && (
                <a href={documentHref} className="mt-2 inline-block underline underline-offset-4">
                  Open documents
                </a>
              )}
            </>
          )}
        </span>
      )}
    </span>
  );
}
