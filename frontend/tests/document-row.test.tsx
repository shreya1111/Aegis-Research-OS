import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';

import { DocumentRow } from '@/components/documents/DocumentRow';
import { STALE_AFTER_MS } from '@/lib/documents/status';

import { makeDocument } from './document-fixtures';

vi.mock('@/components/documents/DocumentChunkViewer', () => ({
  DocumentChunkViewer: ({ documentId }: { documentId: string }) => (
    <div data-testid="chunk-viewer">{documentId}</div>
  ),
}));

function renderRow(
  document = makeDocument(),
  props: Partial<React.ComponentProps<typeof DocumentRow>> = {},
): { onRetry: ReturnType<typeof vi.fn>; onDelete: ReturnType<typeof vi.fn> } {
  const onRetry = vi.fn();
  const onDelete = vi.fn();
  render(
    <ul>
      <DocumentRow
        document={document}
        isDeleting={false}
        onDelete={onDelete}
        onRetry={onRetry}
        {...props}
      />
    </ul>,
  );
  return { onRetry, onDelete };
}

const failed = makeDocument({
  status: 'failed',
  metadata: { failure_reason: 'No text could be extracted from this document.' },
});

describe('DocumentRow', () => {
  it('shows why a failed document failed without opening the details', () => {
    renderRow(failed);

    expect(screen.getByText('No text could be extracted from this document.')).toBeInTheDocument();
  });

  it('offers Retry for a failed document and calls it with the document id', async () => {
    const { onRetry } = renderRow(failed);

    await userEvent.click(screen.getByRole('button', { name: /retry/i }));

    expect(onRetry).toHaveBeenCalledWith('doc-1');
  });

  it('disables Retry while a retry is running', () => {
    renderRow(failed, { isRetrying: true });

    expect(screen.getByRole('button', { name: /retrying/i })).toBeDisabled();
  });

  it('does not offer Retry for a ready or recently started document', () => {
    renderRow(makeDocument({ status: 'ready' }));
    expect(screen.queryByRole('button', { name: /retry/i })).not.toBeInTheDocument();
  });

  it('offers Retry for a document stuck processing, and says it is taking long', () => {
    renderRow(
      makeDocument({
        status: 'processing',
        uploaded_at: new Date(Date.now() - STALE_AFTER_MS - 60_000).toISOString(),
      }),
    );

    expect(screen.getByRole('button', { name: /retry/i })).toBeInTheDocument();
    expect(screen.getByText(/taking unusually long/i)).toBeInTheDocument();
  });

  it('hides Retry and Delete from a viewer', () => {
    renderRow(failed, { canEdit: false });

    expect(screen.queryByRole('button', { name: /retry/i })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /delete/i })).not.toBeInTheDocument();
  });

  it('warns how many pages OCR could not read', async () => {
    renderRow(makeDocument({ metadata: { ocr_used: true, ocr_failed_pages: 2 } }));

    await userEvent.click(screen.getByRole('button', { name: /details/i }));

    expect(screen.getByRole('alert')).toHaveTextContent(/OCR could not read 2 pages/i);
  });

  it('shows the lowest OCR confidence when OCR was used', async () => {
    renderRow(makeDocument({ metadata: { ocr_used: true, ocr_min_confidence: 71.6 } }));

    await userEvent.click(screen.getByRole('button', { name: /details/i }));

    expect(screen.getByText('Lowest OCR confidence')).toBeInTheDocument();
    expect(screen.getByText('72%')).toBeInTheDocument();
  });

  it('labels a DOCX length in sections', async () => {
    renderRow(makeDocument({ metadata: { page_count: 5, paginated: false } }));

    await userEvent.click(screen.getByRole('button', { name: /details/i }));

    expect(screen.getByText('5 sections')).toBeInTheDocument();
  });

  it('opens the extracted text only for a ready document, on request', async () => {
    renderRow(makeDocument({ status: 'ready' }));
    await userEvent.click(screen.getByRole('button', { name: /details/i }));
    expect(screen.queryByTestId('chunk-viewer')).not.toBeInTheDocument();

    await userEvent.click(screen.getByRole('button', { name: /view extracted text/i }));

    expect(screen.getByTestId('chunk-viewer')).toHaveTextContent('doc-1');
  });

  it('offers no text viewer for a failed document, which has no chunks', async () => {
    renderRow(failed);

    await userEvent.click(screen.getByRole('button', { name: /details/i }));

    expect(screen.queryByRole('button', { name: /view extracted text/i })).not.toBeInTheDocument();
  });
});
