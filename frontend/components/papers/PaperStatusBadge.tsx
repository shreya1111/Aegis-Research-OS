import {
  AlertCircle,
  Ban,
  CheckCircle2,
  Clock,
  FileText,
  Loader2,
  type LucideIcon,
} from 'lucide-react';

import { cn } from '@/lib/utils/cn';
import type { PaperJobStatus, PaperStatus } from '@/types/paper';

interface StatusStyle {
  label: string;
  className: string;
  Icon: LucideIcon;
  spin?: boolean;
}

const INFO = 'border-info/30 bg-info/10 text-info';
const SUCCESS = 'border-success/30 bg-success/10 text-success';
const FAILURE = 'border-destructive/30 bg-destructive/10 text-destructive';
const NEUTRAL = 'border-border bg-muted text-muted-foreground';

export const PAPER_STATUS_STYLES: Record<PaperStatus, StatusStyle> = {
  draft: { label: 'Draft', className: NEUTRAL, Icon: FileText },
  queued: { label: 'Queued', className: INFO, Icon: Clock },
  generating: { label: 'Generating', className: INFO, Icon: Loader2, spin: true },
  completed: { label: 'Completed', className: SUCCESS, Icon: CheckCircle2 },
  failed: { label: 'Failed', className: FAILURE, Icon: AlertCircle },
  approved: { label: 'Approved', className: SUCCESS, Icon: CheckCircle2 },
};

export const JOB_STATUS_STYLES: Record<PaperJobStatus, StatusStyle> = {
  queued: { label: 'Queued', className: INFO, Icon: Clock },
  preparing: { label: 'Preparing', className: INFO, Icon: Loader2, spin: true },
  generating: { label: 'Generating', className: INFO, Icon: Loader2, spin: true },
  validating: { label: 'Validating', className: INFO, Icon: Loader2, spin: true },
  compiling: { label: 'Compiling', className: INFO, Icon: Loader2, spin: true },
  completed: { label: 'Completed', className: SUCCESS, Icon: CheckCircle2 },
  failed: { label: 'Failed', className: FAILURE, Icon: AlertCircle },
  cancelling: { label: 'Cancelling', className: NEUTRAL, Icon: Loader2, spin: true },
  cancelled: { label: 'Cancelled', className: NEUTRAL, Icon: Ban },
};

function Badge({ style }: { style: StatusStyle }): React.JSX.Element {
  const { Icon } = style;
  return (
    <span
      className={cn(
        'text-caption inline-flex shrink-0 items-center gap-1.5 rounded-full border px-2.5 py-0.5 font-medium',
        style.className,
      )}
    >
      <Icon className={cn('size-3.5', style.spin && 'animate-spin')} aria-hidden />
      {style.label}
    </span>
  );
}

export function PaperStatusBadge({ status }: { status: PaperStatus }): React.JSX.Element {
  return <Badge style={PAPER_STATUS_STYLES[status]} />;
}

export function JobStatusBadge({ status }: { status: PaperJobStatus }): React.JSX.Element {
  return <Badge style={JOB_STATUS_STYLES[status]} />;
}
