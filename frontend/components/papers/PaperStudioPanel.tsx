'use client';

import { useParams } from 'next/navigation';
import { useCallback, useEffect, useState } from 'react';

import { ApiError } from '@/lib/api/client';
import { createPaper, deletePaper, listPapers } from '@/lib/api/papers';
import { useAuth } from '@/lib/auth/auth-context';
import { useProjectRole } from '@/lib/projects/use-project-role';
import { useToast } from '@/lib/toast/toast-context';
import { isPaperInFlight, type Paper, type PaperCreateInput } from '@/types/paper';

import { Alert } from '@/components/ui/alert';
import { Button } from '@/components/ui/button';
import {
  Dialog,
  DialogClose,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog';

import { CreatePaperForm } from './CreatePaperForm';
import { PaperList } from './PaperList';

type LoadState = 'loading' | 'ready' | 'error';

//: Refresh while any paper is queued or generating (the worker runs in another process).
const POLL_INTERVAL_MS = 3000;

export function PaperStudioPanel(): React.JSX.Element {
  const params = useParams<{ id: string }>();
  const projectId = params.id;
  const { getValidAccessToken } = useAuth();
  const { notify } = useToast();
  const { role, canEdit } = useProjectRole(projectId);

  const [papers, setPapers] = useState<Paper[]>([]);
  const [loadState, setLoadState] = useState<LoadState>('loading');
  const [pendingDelete, setPendingDelete] = useState<Paper | null>(null);
  const [deletingId, setDeletingId] = useState<string | null>(null);

  const fetchPapers = useCallback(
    async (mode: 'initial' | 'refresh') => {
      if (mode === 'initial') setLoadState('loading');
      try {
        const token = await getValidAccessToken();
        if (!token) {
          setLoadState('error');
          return;
        }
        setPapers(await listPapers(token, projectId));
        setLoadState('ready');
      } catch {
        // A failed background refresh keeps the last good list.
        if (mode === 'initial') setLoadState('error');
      }
    },
    [getValidAccessToken, projectId],
  );

  useEffect(() => {
    void fetchPapers('initial');
  }, [fetchPapers]);

  useEffect(() => {
    if (!papers.some(isPaperInFlight)) return;
    const timer = window.setInterval(() => void fetchPapers('refresh'), POLL_INTERVAL_MS);
    return () => window.clearInterval(timer);
  }, [papers, fetchPapers]);

  const handleCreate = useCallback(
    async (input: PaperCreateInput) => {
      try {
        const token = await getValidAccessToken();
        if (!token) throw new Error('Your session has expired. Please sign in again.');
        const paper = await createPaper(token, projectId, input);
        setPapers((current) => [paper, ...current]);
        notify('success', 'Draft created. Open it to add research materials.');
      } catch (caught) {
        notify(
          'error',
          caught instanceof Error && caught.message
            ? caught.message
            : 'Could not create the paper.',
        );
        throw caught; // lets the form keep its input
      }
    },
    [getValidAccessToken, notify, projectId],
  );

  const handleConfirmDelete = useCallback(async () => {
    if (!pendingDelete) return;
    const target = pendingDelete;
    setPendingDelete(null);
    setDeletingId(target.id);
    try {
      const token = await getValidAccessToken();
      if (!token) {
        notify('error', 'Your session has expired. Please sign in again.');
        return;
      }
      await deletePaper(token, target.id);
      setPapers((current) => current.filter((paper) => paper.id !== target.id));
      notify('success', 'Paper deleted.');
    } catch (caught) {
      notify('error', caught instanceof ApiError ? caught.message : 'Could not delete the paper.');
    } finally {
      setDeletingId(null);
    }
  }, [getValidAccessToken, notify, pendingDelete]);

  return (
    <div className="container flex max-w-3xl flex-col gap-6 py-10">
      <div>
        <h1 className="text-h1 font-semibold">Paper Studio</h1>
        <p className="text-body-sm text-muted-foreground">
          Turn this project&apos;s research materials into a LaTeX manuscript. Generation runs in
          the background and can take several minutes.
        </p>
      </div>

      {role !== null && !canEdit && (
        <Alert>
          You have viewer access. You can read papers and download finished manuscripts. Creating,
          generating and deleting need the editor role.
        </Alert>
      )}

      {canEdit && <CreatePaperForm onCreate={handleCreate} />}

      <section className="flex flex-col gap-3 border-t pt-6">
        <h2 className="text-h2 font-semibold">Papers</h2>

        {loadState === 'error' ? (
          <Alert variant="destructive" className="flex-col items-start gap-3">
            <span>Could not load papers.</span>
            <Button
              type="button"
              variant="outline"
              size="sm"
              onClick={() => void fetchPapers('initial')}
            >
              Retry
            </Button>
          </Alert>
        ) : (
          <PaperList
            projectId={projectId}
            papers={papers}
            isLoading={loadState === 'loading'}
            onDelete={canEdit ? setPendingDelete : undefined}
            deletingId={deletingId}
          />
        )}
      </section>

      <Dialog
        open={pendingDelete !== null}
        onOpenChange={(open) => {
          if (!open) setPendingDelete(null);
        }}
      >
        <DialogContent>
          <DialogHeader>
            <DialogTitle>Delete this paper?</DialogTitle>
            <DialogDescription>
              &ldquo;{pendingDelete?.title}&rdquo; and all its generated files will be removed. This
              cannot be undone.
            </DialogDescription>
          </DialogHeader>
          <DialogFooter>
            <DialogClose asChild>
              <Button type="button" variant="outline">
                Cancel
              </Button>
            </DialogClose>
            <Button type="button" variant="destructive" onClick={() => void handleConfirmDelete()}>
              Delete
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
}
