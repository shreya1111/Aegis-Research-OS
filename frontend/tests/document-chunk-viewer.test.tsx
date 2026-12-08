import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { DocumentChunkViewer } from '@/components/documents/DocumentChunkViewer';
import { listDocumentChunks } from '@/lib/api/documents';
import { ApiError } from '@/lib/api/client';
import type { DocumentChunk } from '@/types/api';

const getValidAccessToken = vi.hoisted(() => () => Promise.resolve('tok'));

vi.mock('@/lib/auth/auth-context', () => ({ useAuth: () => ({ getValidAccessToken }) }));
vi.mock('@/lib/api/documents', () => ({ listDocumentChunks: vi.fn() }));

function chunk(index: number, sourceRef: Record<string, unknown> = {}): DocumentChunk {
  return {
    id: `c${index}`,
    chunk_index: index,
    content: `Text of passage ${index + 1}.`,
    source_ref: sourceRef,
  };
}

beforeEach(() => {
  vi.mocked(listDocumentChunks).mockReset();
});

describe('DocumentChunkViewer', () => {
  it('lists the extracted passages with their page and section', async () => {
    vi.mocked(listDocumentChunks).mockResolvedValue([
      chunk(0, { page_start: 1, page_end: 2, section: 'Introduction' }),
      chunk(1, { page_start: 3, page_end: 3 }),
    ]);

    render(<DocumentChunkViewer documentId="d1" />);

    expect(await screen.findByText('Text of passage 1.')).toBeInTheDocument();
    expect(screen.getByText(/Pages 1–2 · Introduction/)).toBeInTheDocument();
    expect(screen.getByText(/Passage 2 · Page 3/)).toBeInTheDocument();
    expect(listDocumentChunks).toHaveBeenCalledWith('tok', 'd1', { offset: 0, limit: 20 });
  });

  it('labels a DOCX passage as a section', async () => {
    vi.mocked(listDocumentChunks).mockResolvedValue([
      chunk(0, { page_start: 2, page_end: 2, unit: 'section' }),
    ]);

    render(<DocumentChunkViewer documentId="d1" />);

    expect(await screen.findByText(/Section 2/)).toBeInTheDocument();
  });

  it('loads the next page of passages on request', async () => {
    const firstPage = Array.from({ length: 20 }, (_, index) => chunk(index));
    vi.mocked(listDocumentChunks)
      .mockResolvedValueOnce(firstPage)
      .mockResolvedValueOnce([chunk(20)]);

    render(<DocumentChunkViewer documentId="d1" />);
    await userEvent.click(await screen.findByRole('button', { name: /load more/i }));

    expect(await screen.findByText('Text of passage 21.')).toBeInTheDocument();
    expect(listDocumentChunks).toHaveBeenLastCalledWith('tok', 'd1', { offset: 20, limit: 20 });
    expect(screen.queryByRole('button', { name: /load more/i })).not.toBeInTheDocument();
  });

  it('says so when nothing was extracted', async () => {
    vi.mocked(listDocumentChunks).mockResolvedValue([]);

    render(<DocumentChunkViewer documentId="d1" />);

    expect(await screen.findByText(/no text was extracted/i)).toBeInTheDocument();
  });

  it('shows the error when loading fails', async () => {
    vi.mocked(listDocumentChunks).mockRejectedValue(
      new ApiError({ code: 'NOT_FOUND', message: 'Document not found.', status: 404 }),
    );

    render(<DocumentChunkViewer documentId="d1" />);

    await waitFor(() => expect(screen.getByRole('alert')).toHaveTextContent('Document not found.'));
  });
});
