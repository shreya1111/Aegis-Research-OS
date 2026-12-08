'use client';

import { ArrowLeft, Download, Play, X } from 'lucide-react';
import Link from 'next/link';
import { useParams } from 'next/navigation';
import { useCallback, useEffect, useState } from 'react';

import { ApiError } from '@/lib/api/client';
import { listDocuments } from '@/lib/api/documents';
import {
  addInputSource,
  cancelJob,
  downloadArtifact,
  generatePaper,
  getPaper,
  listArtifacts,
  listInputSources,
  listJobs,
} from '@/lib/api/papers';
import { useAuth } from '@/lib/auth/auth-context';
import { useProjectRole } from '@/lib/projects/use-project-role';
import { useToast } from '@/lib/toast/toast-context';
import { formatBytes, formatDistanceToNow } from '@/lib/utils/format';
import type { Document } from '@/types/api';
import {
  isJobActive,
  isPaperInFlight,
  type Paper,
  type PaperArtifact,
  type PaperInputSource,
  type PaperJob,
} from '@/types/paper';

import { Skeleton } from '@/components/feedback/Skeleton';
import { Alert } from '@/components/ui/alert';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';

import { ARTIFACT_ORDER, artifactLabel, manuscriptTypeLabel, templateLabel } from './paper-labels';
import { JobStatusBadge, PaperStatusBadge } from './PaperStatusBadge';
import { PaperSources } from './PaperSources';

type LoadState = 'loading' | 'ready' | 'not-found' | 'error';

//: Refresh while the paper or any of its jobs is still moving.
const POLL_INTERVAL_MS = 3000;

function errorMessage(error: unknown, fallback: string): string {
  return error instanceof ApiError && error.message ? error.message : fallback;
}

function formatDuration(totalSeconds: number): string {
  const minutes = Math.floor(totalSeconds / 60);
  const seconds = totalSeconds % 60;
  return minutes > 0 ? `${minutes}m ${seconds}s` : `${seconds}s`;
}

export function PaperDetail(): React.JSX.Element {
  const params = useParams<{ id: string; paperId: string }>();
  const projectId = params.id;
  const paperId = params.paperId;
  const { getValidAccessToken } = useAuth();
  const { notify } = useToast();
  const { role, canEdit } = useProjectRole(projectId);

  const [paper, setPaper] = useState<Paper | null>(null);
  const [sources, setSources] = useState<PaperInputSource[]>([]);
  const [jobs, setJobs] = useState<PaperJob[]>([]);
  const [artifacts, setArtifacts] = useState<PaperArtifact[]>([]);
  const [documents, setDocuments] = useState<Document[]>([]);
  const [loadState, setLoadState] = useState<LoadState>('loading');
  const [isQueueing, setIsQueueing] = useState(false);
  const [cancellingId, setCancellingId] = useState<string | null>(null);
  const [downloadingId, setDownloadingId] = useState<string | null>(null);

  const fetchAll = useCallback(
    async (mode: 'initial' | 'refresh') => {
      if (mode === 'initial') setLoadState('loading');
      try {
        const token = await getValidAccessToken();
        if (!token) {
          setLoadState('error');
          return;
        }
        const [nextPaper, nextSources, nextJobs, nextArtifacts] = await Promise.all([
          getPaper(token, paperId),
          listInputSources(token, paperId),
          listJobs(token, paperId),
          listArtifacts(token, paperId),
        ]);
        setPaper(nextPaper);
        setSources(nextSources);
        setJobs(nextJobs);
        setArtifacts(nextArtifacts);
        setLoadState('ready');
      } catch (caught) {
        if (mode === 'initial') {
          setLoadState(
            caught instanceof ApiError && caught.code === 'NOT_FOUND' ? 'not-found' : 'error',
          );
        }
      }
    },
    [getValidAccessToken, paperId],
  );

  useEffect(() => {
    void fetchAll('initial');
  }, [fetchAll]);

  // Only editors can add materials, so only they need the project's documents.
  useEffect(() => {
    if (!canEdit) return;
    let cancelled = false;
    void (async () => {
      try {
        const token = await getValidAccessToken();
        if (!token) return;
        const list = await listDocuments(token, projectId);
        if (!cancelled) setDocuments(list);
      } catch {
        // The picker simply stays empty; notes can still be added.
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [canEdit, getValidAccessToken, projectId]);

  const inFlight = paper !== null && (isPaperInFlight(paper) || jobs.some(isJobActive));

  useEffect(() => {
    if (!inFlight) return;
    const timer = window.setInterval(() => void fetchAll('refresh'), POLL_INTERVAL_MS);
    return () => window.clearInterval(timer);
  }, [inFlight, fetchAll]);

  async function withToken<T>(action: (token: string) => Promise<T>): Promise<T> {
    const token = await getValidAccessToken();
    if (!token)
      throw new ApiError({
        code: 'UNAUTHENTICATED',
        message: 'Your session has expired. Please sign in again.',
        status: 401,
      });
    return await action(token);
  }

  async function handleGenerate(): Promise<void> {
    setIsQueueing(true);
    try {
      await withToken((token) => generatePaper(token, paperId));
      notify('info', 'Generation queued. This can take several minutes.');
      await fetchAll('refresh');
    } catch (caught) {
      notify('error', errorMessage(caught, 'Could not start generation.'));
    } finally {
      setIsQueueing(false);
    }
  }

  async function handleCancel(job: PaperJob): Promise<void> {
    setCancellingId(job.id);
    try {
      await withToken((token) => cancelJob(token, job.id));
      notify('info', 'Cancellation requested.');
      await fetchAll('refresh');
    } catch (caught) {
      notify('error', errorMessage(caught, 'Could not cancel the job.'));
    } finally {
      setCancellingId(null);
    }
  }

  async function handleAddDocument(doc: Document): Promise<void> {
    try {
      const created = await withToken((token) =>
        addInputSource(token, paperId, {
          source_type: 'document',
          source_name: doc.filename,
          source_id: doc.id,
        }),
      );
      setSources((current) => [...current, created]);
    } catch (caught) {
      notify('error', errorMessage(caught, 'Could not add the document.'));
      throw caught;
    }
  }

  async function handleAddNote(name: string, text: string): Promise<void> {
    try {
      const created = await withToken((token) =>
        addInputSource(token, paperId, {
          source_type: 'user_input',
          source_name: name,
          source_metadata: { text },
        }),
      );
      setSources((current) => [...current, created]);
    } catch (caught) {
      notify('error', errorMessage(caught, 'Could not add the note.'));
      throw caught;
    }
  }

  async function handleDownload(artifact: PaperArtifact): Promise<void> {
    setDownloadingId(artifact.id);
    try {
      const blob = await withToken((token) => downloadArtifact(token, artifact.id));
      const url = window.URL.createObjectURL(blob);
      const link = document.createElement('a');
      link.href = url;
      link.download = artifact.filename;
      document.body.appendChild(link);
      link.click();
      document.body.removeChild(link);
      window.URL.revokeObjectURL(url);
    } catch (caught) {
      notify('error', errorMessage(caught, 'Could not download the file.'));
    } finally {
      setDownloadingId(null);
    }
  }

  const backLink = (
    <Link
      href={`/projects/${projectId}/papers`}
      className="text-body-sm inline-flex items-center gap-1.5 text-muted-foreground hover:text-foreground"
    >
      <ArrowLeft className="size-4" aria-hidden />
      All papers
    </Link>
  );

  if (loadState === 'loading') {
    return (
      <div className="container flex max-w-3xl flex-col gap-4 py-10">
        <Skeleton className="h-8 w-2/3" />
        <Skeleton className="h-40 w-full" />
        <Skeleton className="h-40 w-full" />
      </div>
    );
  }

  if (loadState === 'not-found' || loadState === 'error' || paper === null) {
    return (
      <div className="container flex max-w-3xl flex-col gap-4 py-10">
        {backLink}
        <Alert variant="destructive" className="flex-col items-start gap-3">
          <span>
            {loadState === 'not-found' ? 'This paper was not found.' : 'Could not load this paper.'}
          </span>
          {loadState === 'error' && (
            <Button
              type="button"
              variant="outline"
              size="sm"
              onClick={() => void fetchAll('initial')}
            >
              Retry
            </Button>
          )}
        </Alert>
      </div>
    );
  }

  const latestJob = jobs[0] ?? null;
  const olderJobs = jobs.slice(1, 6);
  const latestVersionId = artifacts[0]?.version_id ?? null;
  const downloadable = artifacts
    .filter((artifact) => artifact.version_id === latestVersionId)
    .sort(
      (a, b) => ARTIFACT_ORDER.indexOf(a.artifact_type) - ARTIFACT_ORDER.indexOf(b.artifact_type),
    );
  const noSources = sources.length === 0;
  const generateDisabled = !canEdit || inFlight || isQueueing || noSources;

  return (
    <div className="container flex max-w-3xl flex-col gap-6 py-10">
      {backLink}

      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="flex min-w-0 flex-col gap-1">
          <h1 className="text-h1 font-semibold">{paper.title}</h1>
          <p className="text-caption text-muted-foreground">
            {manuscriptTypeLabel(paper.manuscript_type)} · {templateLabel(paper.template_id)} ·
            updated {formatDistanceToNow(paper.updated_at)}
          </p>
        </div>
        <PaperStatusBadge status={paper.status} />
      </div>

      {role !== null && !canEdit && (
        <Alert>
          You have viewer access. You can read this paper and download finished manuscripts.
        </Alert>
      )}

      {(paper.research_objective || paper.methodology_summary) && (
        <Card>
          <CardContent className="text-body-sm flex flex-col gap-3 pt-4">
            {paper.research_objective && (
              <div>
                <h2 className="font-semibold">Research objective</h2>
                <p className="whitespace-pre-wrap text-muted-foreground">
                  {paper.research_objective}
                </p>
              </div>
            )}
            {paper.methodology_summary && (
              <div>
                <h2 className="font-semibold">Methodology</h2>
                <p className="whitespace-pre-wrap text-muted-foreground">
                  {paper.methodology_summary}
                </p>
              </div>
            )}
          </CardContent>
        </Card>
      )}

      <PaperSources
        sources={sources}
        documents={documents}
        canEdit={canEdit}
        locked={inFlight}
        onAddDocument={handleAddDocument}
        onAddNote={handleAddNote}
      />

      <Card>
        <CardHeader>
          <CardTitle>Generation</CardTitle>
          <CardDescription>
            A background worker writes the manuscript, then compiles it to PDF.
          </CardDescription>
        </CardHeader>
        <CardContent className="flex flex-col gap-4">
          {canEdit && (
            <div className="flex flex-col gap-2">
              <Button
                type="button"
                onClick={() => void handleGenerate()}
                disabled={generateDisabled}
                className="self-start"
              >
                <Play className="size-4" aria-hidden />
                {isQueueing
                  ? 'Queuing…'
                  : paper.status === 'completed'
                    ? 'Generate a new version'
                    : 'Generate manuscript'}
              </Button>
              {noSources && (
                <p className="text-caption text-muted-foreground">
                  Add at least one research material first.
                </p>
              )}
            </div>
          )}

          {latestJob ? (
            <div className="flex flex-col gap-2 rounded-surface border p-3">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex items-center gap-2">
                  <JobStatusBadge status={latestJob.status} />
                  <span className="text-caption text-muted-foreground">
                    started {formatDistanceToNow(latestJob.created_at)}
                  </span>
                </div>
                {canEdit && isJobActive(latestJob) && !latestJob.cancellation_requested && (
                  <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    disabled={cancellingId === latestJob.id}
                    onClick={() => void handleCancel(latestJob)}
                  >
                    <X className="size-4" aria-hidden />
                    Cancel
                  </Button>
                )}
              </div>
              {isJobActive(latestJob) && latestJob.current_stage && (
                <p className="text-body-sm text-muted-foreground">{latestJob.current_stage}</p>
              )}
              {isJobActive(latestJob) && latestJob.cancellation_requested && (
                <p className="text-body-sm text-muted-foreground">Cancellation requested.</p>
              )}
              {latestJob.status === 'failed' && (
                <p className="text-body-sm text-destructive">
                  {latestJob.error_message ?? 'Generation failed.'}
                </p>
              )}
              {latestJob.status === 'completed' && latestJob.execution_time_seconds !== null && (
                <p className="text-body-sm text-muted-foreground">
                  Finished in {formatDuration(latestJob.execution_time_seconds)}.
                </p>
              )}
            </div>
          ) : (
            <p className="text-body-sm text-muted-foreground">No generation has run yet.</p>
          )}

          {olderJobs.length > 0 && (
            <details className="text-body-sm">
              <summary className="cursor-pointer text-muted-foreground">Earlier runs</summary>
              <ul className="mt-2 flex flex-col gap-2">
                {olderJobs.map((job) => (
                  <li key={job.id} className="flex items-center gap-2">
                    <JobStatusBadge status={job.status} />
                    <span className="text-caption text-muted-foreground">
                      {formatDistanceToNow(job.created_at)}
                    </span>
                  </li>
                ))}
              </ul>
            </details>
          )}
        </CardContent>
      </Card>

      {downloadable.length > 0 && (
        <Card>
          <CardHeader>
            <CardTitle>Manuscript files</CardTitle>
            <CardDescription>Version {paper.current_version}</CardDescription>
          </CardHeader>
          <CardContent>
            <ul className="flex flex-col gap-2">
              {downloadable.map((artifact) => (
                <li key={artifact.id} className="flex items-center justify-between gap-3">
                  <div className="flex min-w-0 flex-col">
                    <span className="text-body-sm font-medium">
                      {artifactLabel(artifact.artifact_type)}
                    </span>
                    <span className="text-caption truncate text-muted-foreground">
                      {artifact.filename} · {formatBytes(artifact.file_size_bytes)}
                    </span>
                  </div>
                  <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    disabled={downloadingId === artifact.id}
                    aria-label={`Download ${artifactLabel(artifact.artifact_type)}`}
                    onClick={() => void handleDownload(artifact)}
                  >
                    <Download className="size-4" aria-hidden />
                    {downloadingId === artifact.id ? 'Downloading…' : 'Download'}
                  </Button>
                </li>
              ))}
            </ul>
          </CardContent>
        </Card>
      )}
    </div>
  );
}
