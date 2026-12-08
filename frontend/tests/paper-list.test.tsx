import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';

import { PaperList } from '@/components/papers/PaperList';

import { makePaper } from './paper-fixtures';

describe('PaperList', () => {
  it('shows an empty state when there are no papers', () => {
    render(<PaperList projectId="p1" papers={[]} isLoading={false} />);

    expect(screen.getByText('No papers yet')).toBeInTheDocument();
  });

  it('shows skeletons instead of the empty state while loading', () => {
    render(<PaperList projectId="p1" papers={[]} isLoading />);

    expect(screen.queryByText('No papers yet')).not.toBeInTheDocument();
  });

  it.each([
    ['draft', 'Draft'],
    ['queued', 'Queued'],
    ['generating', 'Generating'],
    ['completed', 'Completed'],
    ['failed', 'Failed'],
  ] as const)('labels a %s paper as %s', (status, label) => {
    render(<PaperList projectId="p1" papers={[makePaper({ status })]} isLoading={false} />);

    expect(screen.getByText(label)).toBeInTheDocument();
  });

  it('links each paper to its detail page', () => {
    render(
      <PaperList
        projectId="p1"
        papers={[makePaper({ id: 'abc', title: 'My paper' })]}
        isLoading={false}
      />,
    );

    expect(screen.getByRole('link', { name: 'My paper' })).toHaveAttribute(
      'href',
      '/projects/p1/papers/abc',
    );
  });

  it('only reports a version once a manuscript exists', () => {
    const { rerender } = render(
      <PaperList projectId="p1" papers={[makePaper({ status: 'draft' })]} isLoading={false} />,
    );
    expect(screen.getByText('No manuscript generated yet')).toBeInTheDocument();

    rerender(
      <PaperList
        projectId="p1"
        papers={[makePaper({ status: 'completed', current_version: 2 })]}
        isLoading={false}
      />,
    );
    expect(screen.getByText('Version 2')).toBeInTheDocument();
  });

  it('hides the delete control unless a handler is provided', () => {
    render(<PaperList projectId="p1" papers={[makePaper()]} isLoading={false} />);

    expect(screen.queryByRole('button', { name: /delete/i })).not.toBeInTheDocument();
  });

  it('calls onDelete with the paper', async () => {
    const onDelete = vi.fn();
    const paper = makePaper({ title: 'Doomed' });
    render(<PaperList projectId="p1" papers={[paper]} isLoading={false} onDelete={onDelete} />);

    await userEvent.click(screen.getByRole('button', { name: 'Delete Doomed' }));

    expect(onDelete).toHaveBeenCalledWith(paper);
  });
});
