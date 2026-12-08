'use client';

import { useCallback, useEffect, useState } from 'react';

import { ApiError } from '@/lib/api/client';
import { listProjects } from '@/lib/api/projects';
import { useAuth } from '@/lib/auth/auth-context';

import { Alert } from '@/components/ui/alert';
import { Button } from '@/components/ui/button';
import { EmptyState } from '@/components/feedback/EmptyState';
import { CreateProjectModal } from '@/components/projects/CreateProjectModal';
import { ProjectCard } from '@/components/projects/ProjectCard';
import { ProjectGridSkeleton } from '@/components/projects/ProjectGridSkeleton';
import { useToast } from '@/lib/toast/toast-context';
import type { Project } from '@/types/api';

type LoadState = 'loading' | 'ready' | 'error';

const PAGE_SIZE = 24;

/** Append a page, skipping projects already listed (a new project shifts the page boundaries). */
function mergeProjects(current: Project[], incoming: Project[]): Project[] {
  const known = new Set(current.map((project) => project.id));
  return [...current, ...incoming.filter((project) => !known.has(project.id))];
}

export default function DashboardPage(): React.JSX.Element {
  const { getValidAccessToken } = useAuth();
  const { notify } = useToast();
  const [projects, setProjects] = useState<Project[]>([]);
  const [total, setTotal] = useState(0);
  const [page, setPage] = useState(1);
  const [loadState, setLoadState] = useState<LoadState>('loading');
  const [isLoadingMore, setIsLoadingMore] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const loadProjects = useCallback(async () => {
    setLoadState('loading');
    setError(null);
    try {
      const token = await getValidAccessToken();
      if (!token) {
        setError('Your session has expired. Please sign in again.');
        setLoadState('error');
        return;
      }
      const first = await listProjects(token, { page: 1, pageSize: PAGE_SIZE });
      setProjects(first.items);
      setTotal(first.total);
      setPage(1);
      setLoadState('ready');
    } catch (caught) {
      setError(caught instanceof ApiError ? caught.message : 'Could not load your projects.');
      setLoadState('error');
    }
  }, [getValidAccessToken]);

  useEffect(() => {
    void loadProjects();
  }, [loadProjects]);

  async function handleLoadMore(): Promise<void> {
    setIsLoadingMore(true);
    try {
      const token = await getValidAccessToken();
      if (!token) {
        notify('error', 'Your session has expired. Please sign in again.');
        return;
      }
      const next = await listProjects(token, { page: page + 1, pageSize: PAGE_SIZE });
      setProjects((current) => mergeProjects(current, next.items));
      setTotal(next.total);
      setPage(page + 1);
    } catch (caught) {
      notify(
        'error',
        caught instanceof ApiError ? caught.message : 'Could not load more projects.',
      );
    } finally {
      setIsLoadingMore(false);
    }
  }

  function handleCreated(project: Project): void {
    setProjects((current) => [project, ...current]);
    setTotal((current) => current + 1);
  }

  const hasMore = projects.length < total;

  return (
    <div className="container flex flex-col gap-gap py-10">
      <div className="flex items-center justify-between">
        <div>
          <h1 className="brutal-display">Dashboard</h1>
          <p className="text-reading text-muted-foreground">
            Pick up a research workspace, or start a new one.
          </p>
        </div>
        {loadState === 'ready' && projects.length > 0 && (
          <CreateProjectModal
            onCreated={handleCreated}
            trigger={
              <Button type="button" size="md">
                New project
              </Button>
            }
          />
        )}
      </div>

      {loadState === 'loading' && <ProjectGridSkeleton />}

      {loadState === 'error' && error && (
        <Alert variant="destructive" className="flex-col items-start gap-3">
          <span>{error}</span>
          <Button type="button" variant="outline" size="sm" onClick={() => void loadProjects()}>
            Retry
          </Button>
        </Alert>
      )}

      {loadState === 'ready' && projects.length === 0 && (
        <EmptyState
          title="No projects yet"
          description="A project is a research workspace with its own documents, conversations, and memory. Create one to get started."
          action={
            <CreateProjectModal
              onCreated={handleCreated}
              trigger={
                <Button type="button" size="lg">
                  Create your first project
                </Button>
              }
            />
          }
        />
      )}

      {loadState === 'ready' && projects.length > 0 && (
        <>
          <div className="grid grid-cols-1 gap-gap sm:grid-cols-2 lg:grid-cols-3">
            {projects.map((project) => (
              <ProjectCard key={project.id} project={project} />
            ))}
          </div>
          <div className="flex flex-col items-center gap-2">
            <p className="text-small text-muted-foreground" role="status">
              Showing {projects.length} of {total} project{total === 1 ? '' : 's'}
            </p>
            {hasMore && (
              <Button
                type="button"
                variant="outline"
                disabled={isLoadingMore}
                onClick={() => void handleLoadMore()}
              >
                {isLoadingMore ? 'Loading…' : 'Load more'}
              </Button>
            )}
          </div>
        </>
      )}
    </div>
  );
}
