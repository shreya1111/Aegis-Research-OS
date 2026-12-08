import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import DashboardPage from '@/app/(workspace)/dashboard/page';
import { ApiError } from '@/lib/api/client';
import { listProjects } from '@/lib/api/projects';
import type { Page, Project } from '@/types/api';

import { makeProject } from './project-fixtures';

const notify = vi.fn();
const getValidAccessToken = vi.hoisted(() => () => Promise.resolve('tok'));

vi.mock('@/lib/auth/auth-context', () => ({ useAuth: () => ({ getValidAccessToken }) }));
vi.mock('@/lib/toast/toast-context', () => ({ useToast: () => ({ notify }) }));
vi.mock('@/lib/api/projects', () => ({ listProjects: vi.fn(), createProject: vi.fn() }));

function page(items: Project[], total: number, pageNumber = 1): Page<Project> {
  return { items, total, page: pageNumber, page_size: 24 };
}

beforeEach(() => {
  vi.mocked(listProjects).mockReset();
  notify.mockReset();
});

describe('DashboardPage', () => {
  it('lists projects with their roles', async () => {
    vi.mocked(listProjects).mockResolvedValue(
      page(
        [
          makeProject({ id: 'a', title: 'Alpha', role: 'owner' }),
          makeProject({ id: 'b', title: 'Beta', role: 'viewer' }),
        ],
        2,
      ),
    );

    render(<DashboardPage />);

    expect(await screen.findByText('Alpha')).toBeInTheDocument();
    expect(screen.getByText('Beta')).toBeInTheDocument();
    expect(screen.getByText('viewer')).toBeInTheDocument();
    expect(screen.getByText('Showing 2 of 2 projects')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /load more/i })).not.toBeInTheDocument();
  });

  it('shows an empty state with a way to create the first project', async () => {
    vi.mocked(listProjects).mockResolvedValue(page([], 0));

    render(<DashboardPage />);

    expect(await screen.findByText('No projects yet')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /create your first project/i })).toBeInTheDocument();
  });

  it('loads further pages on request, so more than the first page is reachable', async () => {
    vi.mocked(listProjects)
      .mockResolvedValueOnce(page([makeProject({ id: 'a', title: 'Alpha' })], 2, 1))
      .mockResolvedValueOnce(page([makeProject({ id: 'b', title: 'Beta' })], 2, 2));

    render(<DashboardPage />);
    await userEvent.click(await screen.findByRole('button', { name: /load more/i }));

    expect(await screen.findByText('Beta')).toBeInTheDocument();
    expect(screen.getByText('Alpha')).toBeInTheDocument();
    expect(listProjects).toHaveBeenLastCalledWith('tok', { page: 2, pageSize: 24 });
    expect(screen.queryByRole('button', { name: /load more/i })).not.toBeInTheDocument();
  });

  it('does not list a project twice when a page overlaps the previous one', async () => {
    vi.mocked(listProjects)
      .mockResolvedValueOnce(page([makeProject({ id: 'a', title: 'Alpha' })], 3, 1))
      .mockResolvedValueOnce(
        page(
          [makeProject({ id: 'a', title: 'Alpha' }), makeProject({ id: 'b', title: 'Beta' })],
          3,
          2,
        ),
      );

    render(<DashboardPage />);
    await userEvent.click(await screen.findByRole('button', { name: /load more/i }));

    await screen.findByText('Beta');
    expect(screen.getAllByText('Alpha')).toHaveLength(1);
  });

  it('keeps what is shown and reports it when loading more fails', async () => {
    vi.mocked(listProjects)
      .mockResolvedValueOnce(page([makeProject({ id: 'a', title: 'Alpha' })], 2, 1))
      .mockRejectedValueOnce(
        new ApiError({ code: 'INTERNAL_ERROR', message: 'Server down.', status: 500 }),
      );

    render(<DashboardPage />);
    await userEvent.click(await screen.findByRole('button', { name: /load more/i }));

    await waitFor(() => expect(notify).toHaveBeenCalledWith('error', 'Server down.'));
    expect(screen.getByText('Alpha')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /load more/i })).toBeEnabled();
  });

  it('offers a retry when the first load fails', async () => {
    vi.mocked(listProjects)
      .mockRejectedValueOnce(
        new ApiError({ code: 'INTERNAL_ERROR', message: 'Server down.', status: 500 }),
      )
      .mockResolvedValueOnce(page([makeProject({ title: 'Alpha' })], 1));

    render(<DashboardPage />);
    expect(await screen.findByRole('alert')).toHaveTextContent('Server down.');

    await userEvent.click(screen.getByRole('button', { name: /retry/i }));

    expect(await screen.findByText('Alpha')).toBeInTheDocument();
  });
});
