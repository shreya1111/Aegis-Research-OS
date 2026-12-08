'use client';

import { useCallback, useEffect, useState } from 'react';

import { ApiError } from '@/lib/api/client';
import { listDocumentChunks } from '@/lib/api/documents';
import { useAuth } from '@/lib/auth/auth-context';
import type { DocumentChunk } from '@/types/api';

import { Alert } from '@/components/ui/alert';
import { Button } from '@/components/ui/button';

const PAGE_SIZE = 20;

export interface DocumentChunkViewerProps {
  documentId: string;
}

/** "Page 3 · Methods" for a chunk, from the location the ingestion recorded. */
function describeChunk(chunk: DocumentChunk): string {
  const ref = chunk.source_ref;
  const start = typeof ref.page_start === 'number' ? ref.page_start : null;
  const end = typeof ref.page_end === 'number' ? ref.page_end : start;
  const noun = ref.unit === 'section' ? 'Section' : 'Page';

  const parts: string[] = [];
  if (start !== null) {
    parts.push(end !== null && end !== start ? `${noun}s ${start}–${end}` : `${noun} ${start}`);
  }
  if (typeof ref.section === 'string') parts.push(ref.section);
  return parts.join(' · ');
}

/**
 * The text extracted from a document, in reading order. Lets a user check what
 * the system actually read, which is the first thing to look at when an answer
 * seems to miss something (a scanned page that OCR garbled, say).
 */
export function DocumentChunkViewer({ documentId }: DocumentChunkViewerProps): React.JSX.Element {
  const { getValidAccessToken } = useAuth();
  const [chunks, setChunks] = useState<DocumentChunk[]>([]);
  const [isLoading, setIsLoading] = useState(true);
  const [hasMore, setHasMore] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(
    async (offset: number) => {
      setIsLoading(true);
      setError(null);
      try {
        const token = await getValidAccessToken();
        if (!token) {
          setError('Your session has expired. Please sign in again.');
          return;
        }
        const page = await listDocumentChunks(token, documentId, { offset, limit: PAGE_SIZE });
        setChunks((current) => (offset === 0 ? page : [...current, ...page]));
        setHasMore(page.length === PAGE_SIZE);
      } catch (caught) {
        setError(caught instanceof ApiError ? caught.message : 'Could not load the text.');
      } finally {
        setIsLoading(false);
      }
    },
    [documentId, getValidAccessToken],
  );

  useEffect(() => {
    void load(0);
  }, [load]);

  return (
    <div className="flex flex-col gap-3">
      {error && <Alert variant="destructive">{error}</Alert>}

      {!isLoading && !error && chunks.length === 0 && (
        <p className="text-small text-muted-foreground">
          No text was extracted from this document.
        </p>
      )}

      {chunks.length > 0 && (
        <ol className="flex max-h-96 flex-col gap-3 overflow-y-auto" aria-label="Extracted text">
          {chunks.map((chunk) => (
            <li key={chunk.id} className="border-l-4 border-foreground pl-3">
              <p className="mb-1 text-metadata text-muted-foreground">
                Passage {chunk.chunk_index + 1}
                {describeChunk(chunk) && ` · ${describeChunk(chunk)}`}
              </p>
              <p className="whitespace-pre-wrap break-words text-small">{chunk.content}</p>
            </li>
          ))}
        </ol>
      )}

      {isLoading && (
        <p role="status" className="text-small text-muted-foreground">
          Loading text…
        </p>
      )}

      {hasMore && !isLoading && (
        <Button
          type="button"
          variant="outline"
          size="sm"
          className="self-start"
          onClick={() => void load(chunks.length)}
        >
          Load more
        </Button>
      )}
    </div>
  );
}
