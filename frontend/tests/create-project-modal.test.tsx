import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { CreateProjectModal } from '@/components/projects/CreateProjectModal';
import { ApiError } from '@/lib/api/client';
import { createProject } from '@/lib/api/projects';

import { makeProject } from './project-fixtures';

const notify = vi.fn();
const getValidAccessToken = vi.hoisted(() => () => Promise.resolve('tok'));

vi.mock('@/lib/auth/auth-context', () => ({ useAuth: () => ({ getValidAccessToken }) }));
vi.mock('@/lib/toast/toast-context', () => ({ useToast: () => ({ notify }) }));
vi.mock('@/lib/api/projects', () => ({ createProject: vi.fn() }));

beforeEach(() => {
  vi.mocked(createProject).mockReset();
  notify.mockReset();
});

async function openModal(onCreated = vi.fn()): Promise<ReturnType<typeof vi.fn>> {
  render(<CreateProjectModal onCreated={onCreated} trigger={<button>New project</button>} />);
  await userEvent.click(screen.getByRole('button', { name: 'New project' }));
  return onCreated;
}

describe('CreateProjectModal', () => {
  it('takes the description in a multi-line field with a length limit and counter', async () => {
    await openModal();

    const description = screen.getByLabelText(/description/i);
    expect(description.tagName).toBe('TEXTAREA');
    expect(description).toHaveAttribute('maxlength', '2000');
    expect(screen.getByLabelText('Title')).toHaveAttribute('maxlength', '200');

    await userEvent.type(description, 'Hello');
    expect(screen.getByText('5 / 2000')).toBeInTheDocument();
  });

  it('creates the project with trimmed values, tells the user, and reports it', async () => {
    const created = makeProject({ title: 'New one' });
    vi.mocked(createProject).mockResolvedValue(created);
    const onCreated = await openModal();

    await userEvent.type(screen.getByLabelText('Title'), '  New one  ');
    await userEvent.type(screen.getByLabelText(/description/i), '  About it  ');
    await userEvent.click(screen.getByRole('button', { name: /create project/i }));

    await waitFor(() => expect(onCreated).toHaveBeenCalledWith(created));
    expect(createProject).toHaveBeenCalledWith('tok', {
      title: 'New one',
      description: 'About it',
    });
    expect(notify).toHaveBeenCalledWith('success', 'Project "New one" created.');
  });

  it('omits an empty description', async () => {
    vi.mocked(createProject).mockResolvedValue(makeProject());
    await openModal();

    await userEvent.type(screen.getByLabelText('Title'), 'Only a title');
    await userEvent.click(screen.getByRole('button', { name: /create project/i }));

    await waitFor(() => expect(createProject).toHaveBeenCalled());
    expect(createProject).toHaveBeenCalledWith('tok', {
      title: 'Only a title',
      description: undefined,
    });
  });

  it('shows the error in the form and as a toast when creation fails', async () => {
    vi.mocked(createProject).mockRejectedValue(
      new ApiError({ code: 'VALIDATION_ERROR', message: 'Title is too long.', status: 422 }),
    );
    const onCreated = await openModal();

    await userEvent.type(screen.getByLabelText('Title'), 'x');
    await userEvent.click(screen.getByRole('button', { name: /create project/i }));

    expect(await screen.findByRole('alert')).toHaveTextContent('Title is too long.');
    expect(notify).toHaveBeenCalledWith('error', 'Title is too long.');
    expect(onCreated).not.toHaveBeenCalled();
  });

  it('keeps Create disabled until there is a title', async () => {
    await openModal();

    expect(screen.getByRole('button', { name: /create project/i })).toBeDisabled();
  });
});
