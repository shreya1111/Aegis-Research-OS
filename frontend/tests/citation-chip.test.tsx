import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';

import { CitationChip } from '@/components/chat/CitationChip';
import type { Citation } from '@/types/api';

const documentCitation: Citation = {
  marker: 'Doc 1, p.2',
  chunk_id: 'c1',
  document_id: 'd1',
  page: 2,
};

const externalCitation: Citation = {
  marker: 'arXiv 1',
  external_source: { title: 'A Paper', url: 'https://example.com/paper', provider: 'arXiv' },
};

describe('CitationChip', () => {
  it('renders an unresolved marker as plain text, never as a chip', () => {
    render(<CitationChip marker="Doc 99, p.1" citation={undefined} />);

    expect(screen.getByText('[Doc 99, p.1]')).toBeInTheDocument();
    expect(screen.queryByRole('button')).not.toBeInTheDocument();
  });

  it('renders a resolved document citation as a clickable chip', () => {
    render(<CitationChip marker="Doc 1, p.2" citation={documentCitation} />);

    expect(screen.getByRole('button', { name: 'Doc 1, p.2' })).toBeInTheDocument();
  });

  it('opens a popover with page info for a document citation on click', async () => {
    render(<CitationChip marker="Doc 1, p.2" citation={documentCitation} />);

    await userEvent.click(screen.getByRole('button', { name: 'Doc 1, p.2' }));

    expect(screen.getByRole('dialog')).toHaveTextContent('Page 2');
  });

  it('opens a popover with the source link for an external citation', async () => {
    render(<CitationChip marker="arXiv 1" citation={externalCitation} />);

    await userEvent.click(screen.getByRole('button', { name: 'arXiv 1' }));

    const dialog = screen.getByRole('dialog');
    expect(dialog).toHaveTextContent('A Paper');
    expect(dialog).toHaveTextContent('arXiv');
    expect(screen.getByRole('link', { name: /view source/i })).toHaveAttribute(
      'href',
      'https://example.com/paper',
    );
  });

  it('labels a DOCX citation as a section, not a page', async () => {
    render(
      <CitationChip
        marker="Doc 1, sec.3"
        citation={{ ...documentCitation, marker: 'Doc 1, sec.3', page: 3, unit: 'section' }}
      />,
    );

    await userEvent.click(screen.getByRole('button', { name: 'Doc 1, sec.3' }));

    const dialog = screen.getByRole('dialog');
    expect(dialog).toHaveTextContent('Section 3');
    expect(dialog).not.toHaveTextContent('Page 3');
  });

  it('shows the filename and passage from the retrieved source', async () => {
    render(
      <CitationChip
        marker="Doc 1, p.2"
        citation={documentCitation}
        source={{
          chunk_id: 'c1',
          document_id: 'd1',
          document_filename: 'paper.pdf',
          content: 'The passage text.',
          source_ref: {},
          rank: 1,
        }}
      />,
    );

    await userEvent.click(screen.getByRole('button', { name: 'Doc 1, p.2' }));

    const dialog = screen.getByRole('dialog');
    expect(dialog).toHaveTextContent('paper.pdf');
    expect(dialog).toHaveTextContent('The passage text.');
  });

  it('loads the passage on demand when only a chunk id is known', async () => {
    const loadChunk = vi.fn().mockResolvedValue({
      id: 'c1',
      chunk_index: 0,
      content: 'Fetched passage.',
      source_ref: {},
      document_id: 'd1',
      document_filename: 'fetched.pdf',
    });
    render(<CitationChip marker="Doc 1, p.2" citation={documentCitation} loadChunk={loadChunk} />);

    await userEvent.click(screen.getByRole('button', { name: 'Doc 1, p.2' }));

    await waitFor(() => expect(screen.getByRole('dialog')).toHaveTextContent('Fetched passage.'));
    expect(screen.getByRole('dialog')).toHaveTextContent('fetched.pdf');
    expect(loadChunk).toHaveBeenCalledTimes(1);
    expect(loadChunk).toHaveBeenCalledWith('c1');
  });

  it('says so when the passage cannot be loaded, and retries on reopen', async () => {
    const loadChunk = vi.fn().mockRejectedValueOnce(new Error('gone')).mockResolvedValue({
      id: 'c1',
      chunk_index: 0,
      content: 'Back again.',
      source_ref: {},
      document_id: 'd1',
      document_filename: 'x.pdf',
    });
    render(<CitationChip marker="Doc 1, p.2" citation={documentCitation} loadChunk={loadChunk} />);
    const chip = screen.getByRole('button', { name: 'Doc 1, p.2' });

    await userEvent.click(chip);
    await waitFor(() =>
      expect(screen.getByRole('dialog')).toHaveTextContent(/could not be loaded/i),
    );

    await userEvent.click(chip);
    await userEvent.click(chip);

    await waitFor(() => expect(screen.getByRole('dialog')).toHaveTextContent('Back again.'));
    expect(loadChunk).toHaveBeenCalledTimes(2);
  });

  it('closes the popover on Escape', async () => {
    render(<CitationChip marker="Doc 1, p.2" citation={documentCitation} />);

    await userEvent.click(screen.getByRole('button', { name: 'Doc 1, p.2' }));
    expect(screen.getByRole('dialog')).toBeInTheDocument();

    await userEvent.keyboard('{Escape}');

    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  });
});
