'use client';

import { useEffect, useState } from 'react';

import { getProject } from '@/lib/api/projects';
import { useAuth } from '@/lib/auth/auth-context';
import type { ProjectRole } from '@/types/api';

export interface ProjectRoleState {
  role: ProjectRole | null;
  /** True once the role is known and is `editor` or `owner`. */
  canEdit: boolean;
  isLoading: boolean;
}

/**
 * The caller's role in a project, read from `Project.role`.
 *
 * This only decides which controls to show. The API enforces the same rule on
 * every write (a viewer gets 403), so a wrong answer here is a UX flaw, not a
 * security hole. While the role is unknown nothing is offered.
 */
export function useProjectRole(projectId: string): ProjectRoleState {
  const { getValidAccessToken } = useAuth();
  const [state, setState] = useState<{ role: ProjectRole | null; isLoading: boolean }>({
    role: null,
    isLoading: true,
  });

  useEffect(() => {
    let cancelled = false;
    setState({ role: null, isLoading: true });

    void (async () => {
      try {
        const token = await getValidAccessToken();
        if (!token) throw new Error('no session');
        const project = await getProject(token, projectId);
        if (!cancelled) setState({ role: project.role, isLoading: false });
      } catch {
        if (!cancelled) setState({ role: null, isLoading: false });
      }
    })();

    return () => {
      cancelled = true;
    };
  }, [getValidAccessToken, projectId]);

  return {
    role: state.role,
    canEdit: state.role === 'editor' || state.role === 'owner',
    isLoading: state.isLoading,
  };
}
