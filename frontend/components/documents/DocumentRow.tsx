'use client';

import { ChevronDown, ChevronUp, RotateCcw, Trash2 } from 'lucide-react';
import { useState } from 'react';

import { canRetryDocument, describeUnitCount } from '@/lib/documents/status';
import { formatBytes, formatDate } from '@/lib/utils/format';
import type { Document } from '@/types/api';

import { Alert } from '@/components/ui/alert';
import { Button } from '@/components/ui/button';
import { DeleteDocumentDialog } from '@/components/documents/DeleteDocumentDialog';
import { DocumentChunkViewer } from '@/components/documents/DocumentChunkViewer';
import { DocumentStatusBadge } from '@/components/documents/DocumentStatusBadge';

export interface DocumentRowProps {
  document: Document;
  isDeleting: boolean;
  onDelete: (documentId: string) => void;
  /** Reprocess a failed or stuck document. Omit to hide the control. */
  onRetry?: (documentId: string) => void;
  isRetrying?: boolean;
  /** Whether the viewer may change documents (retry, delete). */
  canEdit?: boolean;
}

/**
 * One document in the list, with an expandable details panel, a view of its
 * extracted text, and retry/delete actions (design §5.7 DocumentRow +
 * DocumentMetadataPanel, FR-C10). On mobile this is a stacked row rather than a
 * wide table (design §5.8).
 *
 * A failed document says why on the row itself: the reason is the one thing the
 * user needs, and hiding it behind "Details" left failures looking unexplained.
 */
export function DocumentRow({
  document,
  isDeleting,
  onDelete,
  onRetry,
  isRetrying = false,
  canEdit = true,
}: DocumentRowProps): React.JSX.Element {
  const [expanded, setExpanded] = useState(false);
  const [showText, setShowText] = useState(false);
  const { metadata } = document;

  const failedPages = metadata.ocr_failed_pages ?? 0;
  const showRetry = canEdit && onRetry !== undefined && canRetryDocument(document);
  const isStalled = showRetry && document.status !== 'failed';

  return (
    <li id={`document-${document.id}`} className="rounded-control border-panel border-foreground">
      <div className="flex flex-col gap-3 p-4 sm:flex-row sm:items-center sm:justify-between">
        <div className="min-w-0 space-y-1">
          <p className="truncate font-emphasis">{document.filename}</p>
          <p className="text-metadata text-muted-foreground">
            Uploaded {formatDate(document.uploaded_at)} · {formatBytes(metadata.size_bytes)}
          </p>
          {document.status === 'failed' && metadata.failure_reason && (
            <p className="line-clamp-2 text-small text-destructive">{metadata.failure_reason}</p>
          )}
          {isStalled && (
            <p className="text-small text-muted-foreground">
              This is taking unusually long. Retry to process it again.
            </p>
          )}
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <DocumentStatusBadge status={document.status} />
          {showRetry && (
            <Button
              type="button"
              variant="outline"
              size="sm"
              disabled={isRetrying}
              onClick={() => onRetry?.(document.id)}
            >
              <RotateCcw className={isRetrying ? 'size-4 animate-spin' : 'size-4'} aria-hidden />
              {isRetrying ? 'Retrying…' : 'Retry'}
            </Button>
          )}
          <Button
            type="button"
            variant="ghost"
            size="sm"
            aria-expanded={expanded}
            onClick={() => setExpanded((value) => !value)}
          >
            {expanded ? 'Hide' : 'Details'}
            {expanded ? (
              <ChevronUp className="size-4" aria-hidden />
            ) : (
              <ChevronDown className="size-4" aria-hidden />
            )}
          </Button>
          {canEdit && (
            <DeleteDocumentDialog
              filename={document.filename}
              isDeleting={isDeleting}
              onConfirm={() => onDelete(document.id)}
              trigger={
                <Button type="button" variant="ghost" size="sm" className="text-destructive">
                  <Trash2 className="size-4" aria-hidden />
                  Delete
                </Button>
              }
            />
          )}
        </div>
      </div>

      {expanded && (
        <div className="space-y-3 border-t-divider border-foreground p-4 text-small">
          {document.status === 'failed' && metadata.failure_reason && (
            <Alert variant="destructive">{metadata.failure_reason}</Alert>
          )}
          {failedPages > 0 && (
            <Alert variant="warning">
              OCR could not read {failedPages} page{failedPages === 1 ? '' : 's'}, so{' '}
              {failedPages === 1 ? 'its' : 'their'} text is missing from this document.
            </Alert>
          )}
          {metadata.ocr_low_confidence && failedPages === 0 && (
            <Alert variant="warning">
              This document was read with OCR at low confidence; extracted text may be unreliable.
            </Alert>
          )}
          <dl className="grid grid-cols-1 gap-x-6 gap-y-2 sm:grid-cols-2">
            <MetadataField label="Title" value={metadata.title ?? '—'} />
            <MetadataField
              label="Authors"
              value={metadata.authors.length > 0 ? metadata.authors.join(', ') : '—'}
            />
            <MetadataField label="Length" value={describeUnitCount(metadata)} />
            <MetadataField label="Type" value={metadata.mime_type} />
            <MetadataField label="Size" value={formatBytes(metadata.size_bytes)} />
            <MetadataField label="OCR used" value={metadata.ocr_used ? 'Yes' : 'No'} />
            {metadata.ocr_used && metadata.ocr_min_confidence !== null && (
              <MetadataField
                label="Lowest OCR confidence"
                value={`${Math.round(metadata.ocr_min_confidence)}%`}
              />
            )}
          </dl>

          {document.status === 'ready' && (
            <div className="flex flex-col gap-3">
              <Button
                type="button"
                variant="outline"
                size="sm"
                className="self-start"
                aria-expanded={showText}
                onClick={() => setShowText((value) => !value)}
              >
                {showText ? 'Hide extracted text' : 'View extracted text'}
              </Button>
              {showText && <DocumentChunkViewer documentId={document.id} />}
            </div>
          )}
        </div>
      )}
    </li>
  );
}

function MetadataField({ label, value }: { label: string; value: string }): React.JSX.Element {
  return (
    <div className="flex flex-col gap-0.5">
      <dt className="text-metadata text-muted-foreground">{label}</dt>
      <dd className="break-words">{value}</dd>
    </div>
  );
}
