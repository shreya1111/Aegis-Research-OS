import Link from 'next/link';

import { Badge } from '@/components/ui/badge';
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card';
import { formatDate } from '@/lib/utils/format';
import type { Project } from '@/types/api';

export function ProjectCard({ project }: { project: Project }): React.JSX.Element {
  return (
    <Link href={`/projects/${project.id}`} className="block">
      <Card className="h-full transition-colors hover:border-primary/50">
        <CardHeader className="flex-row items-start justify-between gap-3 space-y-0">
          <CardTitle className="line-clamp-1">{project.title}</CardTitle>
          {/* Shown for every role: whether you own a project or were invited to it
              tells you what you can do inside. */}
          {project.role && (
            <Badge
              variant={project.role === 'owner' ? 'primary' : 'secondary'}
              className="shrink-0"
            >
              {project.role}
            </Badge>
          )}
        </CardHeader>
        <CardContent className="flex flex-col gap-2">
          <p className="line-clamp-2 text-small text-muted-foreground">
            {project.description ?? 'No description yet.'}
          </p>
          <p className="text-metadata text-muted-foreground">
            Created {formatDate(project.created_at)}
          </p>
        </CardContent>
      </Card>
    </Link>
  );
}
