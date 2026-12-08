'use client';

import { Menu, X } from 'lucide-react';
import Link from 'next/link';
import { useCallback, useEffect, useState } from 'react';

import { ApiError } from '@/lib/api/client';
import { getProject } from '@/lib/api/projects';
import { useAuth } from '@/lib/auth/auth-context';
import type { Project } from '@/types/api';

import { Skeleton } from '@/components/feedback/Skeleton';
import { SideNav } from '@/components/layout/SideNav';
import { Alert } from '@/components/ui/alert';
import { Button } from '@/components/ui/button';
import {
  Sheet,
  SheetClose,
  SheetContent,
  SheetDescription,
  SheetTitle,
} from '@/components/ui/sheet';

export interface ProjectShellProps {
  projectId: string;
  children: React.ReactNode;
}

type LoadState = 'loading' | 'ready' | 'not-found' | 'error';

/**
 * Persistent workspace layout (design §5.1): left nav docked on desktop, a
 * hamburger drawer on mobile, and a breadcrumb header. Only the main content
 * region — ``children`` — changes as the user moves between tabs.
 */
export function ProjectShell({ projectId, children }: ProjectShellProps): React.JSX.Element {
  const { getValidAccessToken } = useAuth();
  const [project, setProject] = useState<Project | null>(null);
  const [loadState, setLoadState] = useState<LoadState>('loading');
  const [drawerOpen, setDrawerOpen] = useState(false);

  const loadProject = useCallback(async () => {
    setLoadState('loading');
    try {
      const token = await getValidAccessToken();
      if (!token) {
        setLoadState('error');
        return;
      }
      setProject(await getProject(token, projectId));
      setLoadState('ready');
    } catch (caught) {
      setLoadState(
        caught instanceof ApiError && caught.code === 'NOT_FOUND' ? 'not-found' : 'error',
      );
    }
  }, [getValidAccessToken, projectId]);

  useEffect(() => {
    void loadProject();
  }, [loadProject]);

  if (loadState === 'not-found') {
    return (
      <div className="container py-10">
        <Alert variant="destructive">
          This project doesn&apos;t exist, or you don&apos;t have access to it.
        </Alert>
      </div>
    );
  }

  if (loadState === 'error') {
    return (
      <div className="container flex flex-col items-start gap-3 py-10">
        <Alert variant="destructive">Could not load this project.</Alert>
        <Button type="button" variant="outline" size="sm" onClick={() => void loadProject()}>
          Retry
        </Button>
      </div>
    );
  }

  return (
    <div className="flex flex-1 flex-col">
      {/* Breadcrumb + mobile nav toggle */}
      <div className="flex items-center gap-3 border-b-divider border-foreground px-4 py-3 lg:px-6">
        <Button
          type="button"
          variant="ghost"
          size="sm"
          className="lg:hidden"
          aria-label="Open navigation"
          aria-expanded={drawerOpen}
          onClick={() => setDrawerOpen(true)}
        >
          <Menu className="size-5" aria-hidden />
        </Button>
        <nav aria-label="Breadcrumb" className="flex min-w-0 items-center gap-2 text-small">
          <Link href="/dashboard" className="text-muted-foreground hover:text-foreground">
            Dashboard
          </Link>
          <span aria-hidden="true" className="text-muted-foreground">
            /
          </span>
          {loadState === 'loading' ? (
            <Skeleton className="h-4 w-32" />
          ) : (
            <span className="truncate font-emphasis">{project?.title}</span>
          )}
        </nav>
      </div>

      <div className="flex flex-1">
        {/* Desktop sidebar */}
        <aside className="hidden w-64 shrink-0 border-r-divider border-foreground lg:block">
          <SideNav projectId={projectId} />
        </aside>

        {/* Mobile drawer: a Radix dialog, so it traps focus, closes on Escape and locks scroll. */}
        <Sheet open={drawerOpen} onOpenChange={setDrawerOpen}>
          <SheetContent side="left" className="lg:hidden">
            <div className="flex items-center justify-between border-b-divider border-foreground px-3 py-2">
              <SheetTitle className="text-label font-emphasis uppercase tracking-widest text-muted-foreground">
                Workspace
              </SheetTitle>
              <SheetClose asChild>
                <Button type="button" variant="ghost" size="sm" aria-label="Close navigation">
                  <X className="size-4" aria-hidden />
                </Button>
              </SheetClose>
            </div>
            <SheetDescription className="sr-only">Navigate this project</SheetDescription>
            <SideNav projectId={projectId} onNavigate={() => setDrawerOpen(false)} />
          </SheetContent>
        </Sheet>
        {/* The page-level <main> lives in the workspace layout; this is only a region. */}
        <div className="min-w-0 flex-1">{children}</div>
      </div>
    </div>
  );
}
