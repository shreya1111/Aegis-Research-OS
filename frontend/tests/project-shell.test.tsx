import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { ProjectShell } from '@/components/layout/ProjectShell';
import { getProject } from '@/lib/api/projects';

import { makeProject } from './project-fixtures';

const getValidAccessToken = vi.hoisted(() => () => Promise.resolve('tok'));

vi.mock('next/navigation', () => ({ usePathname: () => '/projects/p1' }));
vi.mock('@/lib/auth/auth-context', () => ({ useAuth: () => ({ getValidAccessToken }) }));
vi.mock('@/lib/api/projects', () => ({ getProject: vi.fn() }));

beforeEach(() => {
  vi.mocked(getProject).mockReset();
  vi.mocked(getProject).mockResolvedValue(makeProject());
});

describe('ProjectShell', () => {
  it('shows the project in the breadcrumb and renders its page', async () => {
    render(
      <ProjectShell projectId="p1">
        <p>Page body</p>
      </ProjectShell>,
    );

    expect(await screen.findByText('Transformer efficiency')).toBeInTheDocument();
    expect(screen.getByText('Page body')).toBeInTheDocument();
  });

  it('does not add a second <main>, since the workspace layout already has one', async () => {
    render(
      <ProjectShell projectId="p1">
        <p>Page body</p>
      </ProjectShell>,
    );
    await screen.findByText('Transformer efficiency');

    expect(document.querySelectorAll('main')).toHaveLength(0);
  });

  it('opens the mobile navigation as a dialog and closes it on Escape', async () => {
    render(
      <ProjectShell projectId="p1">
        <p>Page body</p>
      </ProjectShell>,
    );
    await screen.findByText('Transformer efficiency');

    await userEvent.click(screen.getByRole('button', { name: 'Open navigation' }));

    const drawer = await screen.findByRole('dialog');
    expect(drawer).toHaveTextContent('Workspace');

    await userEvent.keyboard('{Escape}');

    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
  });

  it('closes the drawer when a destination is chosen', async () => {
    render(
      <ProjectShell projectId="p1">
        <p>Page body</p>
      </ProjectShell>,
    );
    await screen.findByText('Transformer efficiency');
    await userEvent.click(screen.getByRole('button', { name: 'Open navigation' }));
    const drawer = await screen.findByRole('dialog');

    const links = drawer.querySelectorAll('a');
    expect(links.length).toBeGreaterThan(0);
    await userEvent.click(links[0] as HTMLAnchorElement);

    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
  });

  it('says so when the project does not exist', async () => {
    const { ApiError } = await import('@/lib/api/client');
    vi.mocked(getProject).mockRejectedValue(
      new ApiError({ code: 'NOT_FOUND', message: 'nope', status: 404 }),
    );

    render(
      <ProjectShell projectId="p1">
        <p>Page body</p>
      </ProjectShell>,
    );

    expect(await screen.findByRole('alert')).toHaveTextContent(/doesn.t exist/i);
  });
});
