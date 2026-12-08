import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { PaperStudioPanel } from '@/components/papers/PaperStudioPanel';
import { ApiError } from '@/lib/api/client';
import { createPaper, deletePaper, listPapers } from '@/lib/api/papers';
import { useProjectRole } from '@/lib/projects/use-project-role';

import { makePaper } from './paper-fixtures';

const notify = vi.fn();
const getValidAccessToken = vi.hoisted(() => () => Promise.resolve('tok'));

vi.mock('next/navigation', () => ({ useParams: () => ({ id: 'p1' }) }));
vi.mock('@/lib/auth/auth-context', () => ({ useAuth: () => ({ getValidAccessToken }) }));
vi.mock('@/lib/toast/toast-context', () => ({ useToast: () => ({ notify }) }));
vi.mock('@/lib/projects/use-project-role', () => ({ useProjectRole: vi.fn() }));
vi.mock('@/lib/api/papers', () => ({
  createPaper: vi.fn(),
  deletePaper: vi.fn(),
  listPapers: vi.fn(),
}));

function setRole(role: 'viewer' | 'editor' | 'owner' | null): void {
  vi.mocked(useProjectRole).mockReturnValue({
    role,
    canEdit: role === 'editor' || role === 'owner',
    isLoading: false,
  });
}

beforeEach(() => {
  notify.mockReset();
  setRole('editor');
  vi.mocked(listPapers).mockResolvedValue([]);
});

describe('PaperStudioPanel', () => {
  it('lists existing papers', async () => {
    vi.mocked(listPapers).mockResolvedValue([makePaper({ title: 'First paper' })]);

    render(<PaperStudioPanel />);

    expect(await screen.findByRole('link', { name: 'First paper' })).toBeInTheDocument();
    expect(listPapers).toHaveBeenCalledWith('tok', 'p1');
  });

  it('shows an error with a retry when the list cannot be loaded', async () => {
    vi.mocked(listPapers).mockRejectedValueOnce(new Error('down'));
    vi.mocked(listPapers).mockResolvedValueOnce([makePaper({ title: 'Back again' })]);

    render(<PaperStudioPanel />);
    await userEvent.click(await screen.findByRole('button', { name: 'Retry' }));

    expect(await screen.findByRole('link', { name: 'Back again' })).toBeInTheDocument();
  });

  it('creates a draft from the form and adds it to the list', async () => {
    vi.mocked(createPaper).mockResolvedValue(makePaper({ id: 'new', title: 'Brand new' }));

    render(<PaperStudioPanel />);
    await userEvent.type(await screen.findByLabelText('Title'), '  Brand new  ');
    await userEvent.type(screen.getByLabelText('Research objective'), 'Why it matters');
    await userEvent.selectOptions(screen.getByLabelText('Template'), 'iclr2025');
    await userEvent.click(screen.getByRole('button', { name: 'Create draft' }));

    await waitFor(() =>
      expect(createPaper).toHaveBeenCalledWith('tok', 'p1', {
        title: 'Brand new',
        manuscript_type: 'conference_paper',
        template_id: 'iclr2025',
        research_objective: 'Why it matters',
      }),
    );
    expect(await screen.findByRole('link', { name: 'Brand new' })).toBeInTheDocument();
    expect(screen.getByLabelText('Title')).toHaveValue('');
  });

  it('keeps the typed input and reports the error when creation fails', async () => {
    vi.mocked(createPaper).mockRejectedValue(
      new ApiError({ code: 'FORBIDDEN', message: 'Editors only.', status: 403 }),
    );

    render(<PaperStudioPanel />);
    await userEvent.type(await screen.findByLabelText('Title'), 'Keep me');
    await userEvent.click(screen.getByRole('button', { name: 'Create draft' }));

    await waitFor(() => expect(notify).toHaveBeenCalledWith('error', 'Editors only.'));
    expect(screen.getByLabelText('Title')).toHaveValue('Keep me');
  });

  it('will not submit an empty title', async () => {
    render(<PaperStudioPanel />);

    expect(await screen.findByRole('button', { name: 'Create draft' })).toBeDisabled();
  });

  it('shows a viewer the list with no form and no delete control', async () => {
    setRole('viewer');
    vi.mocked(listPapers).mockResolvedValue([makePaper({ title: 'Read only' })]);

    render(<PaperStudioPanel />);

    expect(await screen.findByRole('link', { name: 'Read only' })).toBeInTheDocument();
    expect(screen.getByText(/You have viewer access/)).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Create draft' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /delete/i })).not.toBeInTheDocument();
  });

  it('asks for confirmation before deleting', async () => {
    vi.mocked(listPapers).mockResolvedValue([makePaper({ id: 'x', title: 'Doomed' })]);
    vi.mocked(deletePaper).mockResolvedValue(undefined);

    render(<PaperStudioPanel />);
    await userEvent.click(await screen.findByRole('button', { name: 'Delete Doomed' }));

    expect(deletePaper).not.toHaveBeenCalled();
    const dialog = await screen.findByRole('dialog');
    await userEvent.click(within(dialog).getByRole('button', { name: 'Delete' }));

    await waitFor(() => expect(deletePaper).toHaveBeenCalledWith('tok', 'x'));
    await waitFor(() =>
      expect(screen.queryByRole('link', { name: 'Doomed' })).not.toBeInTheDocument(),
    );
  });

  it('keeps the paper when the delete dialog is cancelled', async () => {
    vi.mocked(listPapers).mockResolvedValue([makePaper({ title: 'Safe' })]);

    render(<PaperStudioPanel />);
    await userEvent.click(await screen.findByRole('button', { name: 'Delete Safe' }));
    const dialog = await screen.findByRole('dialog');
    await userEvent.click(within(dialog).getByRole('button', { name: 'Cancel' }));

    expect(deletePaper).not.toHaveBeenCalled();
    expect(screen.getByRole('link', { name: 'Safe' })).toBeInTheDocument();
  });
});
