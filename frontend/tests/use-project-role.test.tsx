import { renderHook, waitFor } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';

import { getProject } from '@/lib/api/projects';
import { useProjectRole } from '@/lib/projects/use-project-role';
import type { Project, ProjectRole } from '@/types/api';

const getValidAccessToken = vi.hoisted(() => () => Promise.resolve('tok'));

vi.mock('@/lib/auth/auth-context', () => ({ useAuth: () => ({ getValidAccessToken }) }));
vi.mock('@/lib/api/projects', () => ({ getProject: vi.fn() }));

function project(role: ProjectRole | null): Project {
  return { id: 'p1', title: 'P', description: null, created_at: '2026-01-01T00:00:00Z', role };
}

describe('useProjectRole', () => {
  it('offers nothing while the role is unknown', () => {
    vi.mocked(getProject).mockReturnValue(new Promise(() => {}));

    const { result } = renderHook(() => useProjectRole('p1'));

    expect(result.current).toEqual({ role: null, canEdit: false, isLoading: true });
  });

  it.each([
    ['owner', true],
    ['editor', true],
    ['viewer', false],
  ] as const)('maps %s to canEdit=%s', async (role, canEdit) => {
    vi.mocked(getProject).mockResolvedValue(project(role));

    const { result } = renderHook(() => useProjectRole('p1'));

    await waitFor(() => expect(result.current.isLoading).toBe(false));
    expect(result.current).toEqual({ role, canEdit, isLoading: false });
    expect(getProject).toHaveBeenCalledWith('tok', 'p1');
  });

  it('fails closed when the project cannot be loaded', async () => {
    vi.mocked(getProject).mockRejectedValue(new Error('down'));

    const { result } = renderHook(() => useProjectRole('p1'));

    await waitFor(() => expect(result.current.isLoading).toBe(false));
    expect(result.current).toEqual({ role: null, canEdit: false, isLoading: false });
  });

  it('fails closed when the response has no role', async () => {
    vi.mocked(getProject).mockResolvedValue(project(null));

    const { result } = renderHook(() => useProjectRole('p1'));

    await waitFor(() => expect(result.current.isLoading).toBe(false));
    expect(result.current.canEdit).toBe(false);
  });
});
