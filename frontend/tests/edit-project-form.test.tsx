import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { EditProjectForm } from '@/components/projects/EditProjectForm';
import { ApiError } from '@/lib/api/client';
import { updateProject } from '@/lib/api/projects';

import { makeProject } from './project-fixtures';

const notify = vi.fn();
const getValidAccessToken = vi.hoisted(() => () => Promise.resolve('tok'));

vi.mock('@/lib/auth/auth-context', () => ({ useAuth: () => ({ getValidAccessToken }) }));
vi.mock('@/lib/toast/toast-context', () => ({ useToast: () => ({ notify }) }));
vi.mock('@/lib/api/projects', () => ({ updateProject: vi.fn() }));

beforeEach(() => {
  vi.mocked(updateProject).mockReset();
  notify.mockReset();
});

function renderForm(): { onSaved: ReturnType<typeof vi.fn>; onCancel: ReturnType<typeof vi.fn> } {
  const onSaved = vi.fn();
  const onCancel = vi.fn();
  render(<EditProjectForm project={makeProject()} onSaved={onSaved} onCancel={onCancel} />);
  return { onSaved, onCancel };
}

describe('EditProjectForm', () => {
  it('starts filled with the current values and cannot be saved until something changes', () => {
    renderForm();

    expect(screen.getByLabelText('Title')).toHaveValue('Transformer efficiency');
    expect(screen.getByLabelText('Description')).toHaveValue('A literature review.');
    expect(screen.getByRole('button', { name: /save changes/i })).toBeDisabled();
  });

  it('sends only the field that changed', async () => {
    const saved = makeProject({ title: 'Renamed' });
    vi.mocked(updateProject).mockResolvedValue(saved);
    const { onSaved } = renderForm();

    const title = screen.getByLabelText('Title');
    await userEvent.clear(title);
    await userEvent.type(title, 'Renamed');
    await userEvent.click(screen.getByRole('button', { name: /save changes/i }));

    await waitFor(() => expect(onSaved).toHaveBeenCalledWith(saved));
    expect(updateProject).toHaveBeenCalledWith('tok', 'p1', { title: 'Renamed' });
    expect(notify).toHaveBeenCalledWith('success', 'Project updated.');
  });

  it('clears the description by sending null when it is emptied', async () => {
    vi.mocked(updateProject).mockResolvedValue(makeProject({ description: null }));
    renderForm();

    await userEvent.clear(screen.getByLabelText('Description'));
    await userEvent.click(screen.getByRole('button', { name: /save changes/i }));

    await waitFor(() => expect(updateProject).toHaveBeenCalled());
    expect(updateProject).toHaveBeenCalledWith('tok', 'p1', { description: null });
  });

  it('will not save a blank title', async () => {
    renderForm();

    await userEvent.clear(screen.getByLabelText('Title'));

    expect(screen.getByRole('button', { name: /save changes/i })).toBeDisabled();
  });

  it('shows the error and a toast when saving fails, and does not close', async () => {
    vi.mocked(updateProject).mockRejectedValue(
      new ApiError({ code: 'FORBIDDEN', message: 'Only the owner can do that.', status: 403 }),
    );
    const { onSaved } = renderForm();

    await userEvent.type(screen.getByLabelText('Title'), '!');
    await userEvent.click(screen.getByRole('button', { name: /save changes/i }));

    expect(await screen.findByRole('alert')).toHaveTextContent('Only the owner can do that.');
    expect(notify).toHaveBeenCalledWith('error', 'Only the owner can do that.');
    expect(onSaved).not.toHaveBeenCalled();
  });

  it('cancels without saving', async () => {
    const { onCancel } = renderForm();

    await userEvent.click(screen.getByRole('button', { name: /cancel/i }));

    expect(onCancel).toHaveBeenCalled();
    expect(updateProject).not.toHaveBeenCalled();
  });
});
