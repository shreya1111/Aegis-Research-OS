'use client';

import { Trash2 } from 'lucide-react';
import Link from 'next/link';

import { formatDistanceToNow } from '@/lib/utils/format';
import type { Paper } from '@/types/paper';

import { EmptyState } from '@/components/feedback/EmptyState';
import { Skeleton } from '@/components/feedback/Skeleton';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card';

import { manuscriptTypeLabel, templateLabel } from './paper-labels';
import { PaperStatusBadge } from './PaperStatusBadge';

interface PaperListProps {
  projectId: string;
  papers: Paper[];
  isLoading: boolean;
  /** Omit to hide the delete control (viewers). */
  onDelete?: (paper: Paper) => void;
  deletingId?: string | null;
}

export function PaperList({
  projectId,
  papers,
  isLoading,
  onDelete,
  deletingId = null,
}: PaperListProps): React.JSX.Element {
  if (isLoading) {
    return (
      <div className="flex flex-col gap-4">
        {[0, 1, 2].map((index) => (
          <Card key={index}>
            <CardHeader>
              <Skeleton className="h-5 w-2/3" />
              <Skeleton className="h-4 w-40" />
            </CardHeader>
          </Card>
        ))}
      </div>
    );
  }

  if (papers.length === 0) {
    return (
      <EmptyState
        title="No papers yet"
        description="Create a paper draft, add research materials from this project, then generate a manuscript."
      />
    );
  }

  return (
    <ul className="flex flex-col gap-4">
      {papers.map((paper) => (
        <li key={paper.id}>
          <Card>
            <CardHeader className="flex-row items-start justify-between gap-4">
              <div className="flex min-w-0 flex-col gap-1">
                <CardTitle className="truncate">
                  <Link
                    href={`/projects/${projectId}/papers/${paper.id}`}
                    className="hover:underline"
                  >
                    {paper.title}
                  </Link>
                </CardTitle>
                <p className="text-caption text-muted-foreground">
                  {manuscriptTypeLabel(paper.manuscript_type)} · {templateLabel(paper.template_id)}{' '}
                  · updated {formatDistanceToNow(paper.updated_at)}
                </p>
              </div>
              <PaperStatusBadge status={paper.status} />
            </CardHeader>
            <CardContent className="flex items-center justify-between gap-3">
              <p className="text-body-sm text-muted-foreground">
                {paper.current_version > 0 && paper.status === 'completed'
                  ? `Version ${paper.current_version}`
                  : 'No manuscript generated yet'}
              </p>
              <div className="flex items-center gap-2">
                <Button asChild variant="outline" size="sm">
                  <Link href={`/projects/${projectId}/papers/${paper.id}`}>Open</Link>
                </Button>
                {onDelete && (
                  <Button
                    type="button"
                    variant="ghost"
                    size="sm"
                    className="text-destructive"
                    aria-label={`Delete ${paper.title}`}
                    disabled={deletingId === paper.id}
                    onClick={() => onDelete(paper)}
                  >
                    <Trash2 className="size-4" aria-hidden />
                  </Button>
                )}
              </div>
            </CardContent>
          </Card>
        </li>
      ))}
    </ul>
  );
}
