import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { PaperDetail } from '@/components/papers/PaperDetail';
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
import { useProjectRole } from '@/lib/projects/use-project-role';

import { makeArtifact, makeDocument, makeJob, makePaper, makeSource } from './paper-fixtures';

const notify = vi.fn();
// A stable reference, as in the real hook: the component lists it as an effect dependency.
const getValidAccessToken = vi.hoisted(() => () => Promise.resolve('tok'));

vi.mock('next/navigation', () => ({ useParams: () => ({ id: 'p1', paperId: 'paper-1' }) }));
vi.mock('@/lib/auth/auth-context', () => ({ useAuth: () => ({ getValidAccessToken }) }));
vi.mock('@/lib/toast/toast-context', () => ({ useToast: () => ({ notify }) }));
vi.mock('@/lib/projects/use-project-role', () => ({ useProjectRole: vi.fn() }));
vi.mock('@/lib/api/documents', () => ({ listDocuments: vi.fn() }));
vi.mock('@/lib/api/papers', () => ({
  addInputSource: vi.fn(),
  cancelJob: vi.fn(),
  downloadArtifact: vi.fn(),
  generatePaper: vi.fn(),
  getPaper: vi.fn(),
  listArtifacts: vi.fn(),
  listInputSources: vi.fn(),
  listJobs: vi.fn(),
}));

interface World {
  paper?: ReturnType<typeof makePaper>;
  sources?: ReturnType<typeof makeSource>[];
  jobs?: ReturnType<typeof makeJob>[];
  artifacts?: ReturnType<typeof makeArtifact>[];
  role?: 'viewer' | 'editor' | 'owner';
}

function setup(world: World = {}): void {
  const role = world.role ?? 'editor';
  vi.mocked(useProjectRole).mockReturnValue({
    role,
    canEdit: role !== 'viewer',
    isLoading: false,
  });
  vi.mocked(getPaper).mockResolvedValue(world.paper ?? makePaper());
  vi.mocked(listInputSources).mockResolvedValue(world.sources ?? []);
  vi.mocked(listJobs).mockResolvedValue(world.jobs ?? []);
  vi.mocked(listArtifacts).mockResolvedValue(world.artifacts ?? []);
  vi.mocked(listDocuments).mockResolvedValue([makeDocument()]);
}

beforeEach(() => {
  notify.mockReset();
});

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe('PaperDetail: loading and errors', () => {
  it('shows a not-found message when the paper does not exist', async () => {
    setup();
    vi.mocked(getPaper).mockRejectedValue(
      new ApiError({ code: 'NOT_FOUND', message: 'Paper not found.', status: 404 }),
    );

    render(<PaperDetail />);

    expect(await screen.findByText('This paper was not found.')).toBeInTheDocument();
  });

  it('offers a retry after a load failure', async () => {
    setup();
    vi.mocked(getPaper).mockRejectedValueOnce(new Error('boom'));

    render(<PaperDetail />);
    await userEvent.click(await screen.findByRole('button', { name: 'Retry' }));

    expect(await screen.findByRole('heading', { name: 'Hybrid retrieval' })).toBeInTheDocument();
  });
});

describe('PaperDetail: role gating', () => {
  it('lets an editor add materials and generate', async () => {
    setup({ role: 'editor', sources: [makeSource()] });

    render(<PaperDetail />);

    expect(await screen.findByRole('button', { name: /generate manuscript/i })).toBeEnabled();
    expect(screen.getByLabelText('Add a project document')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Add note' })).toBeInTheDocument();
  });

  it('shows a viewer the paper without any write controls', async () => {
    setup({
      role: 'viewer',
      paper: makePaper({ status: 'completed' }),
      sources: [makeSource()],
      jobs: [makeJob({ status: 'completed', execution_time_seconds: 75 })],
      artifacts: [makeArtifact()],
    });

    render(<PaperDetail />);

    expect(await screen.findByText(/You have viewer access/)).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /generate/i })).not.toBeInTheDocument();
    expect(screen.queryByLabelText('Add a project document')).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Add note' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Cancel' })).not.toBeInTheDocument();
    // Reading and downloading stay available.
    expect(screen.getByRole('button', { name: 'Download PDF' })).toBeInTheDocument();
    expect(screen.getByText('Finished in 1m 15s.')).toBeInTheDocument();
  });

  it('does not fetch the project documents for a viewer', async () => {
    setup({ role: 'viewer' });

    render(<PaperDetail />);
    await screen.findByRole('heading', { name: 'Hybrid retrieval' });

    expect(listDocuments).not.toHaveBeenCalled();
  });
});

describe('PaperDetail: generation', () => {
  it('blocks generation until a research material exists', async () => {
    setup({ sources: [] });

    render(<PaperDetail />);

    expect(await screen.findByRole('button', { name: /generate manuscript/i })).toBeDisabled();
    expect(screen.getByText('Add at least one research material first.')).toBeInTheDocument();
  });

  it('queues a job and reports it', async () => {
    setup({ sources: [makeSource()] });
    vi.mocked(generatePaper).mockResolvedValue(makeJob());

    render(<PaperDetail />);
    await userEvent.click(await screen.findByRole('button', { name: /generate manuscript/i }));

    await waitFor(() => expect(generatePaper).toHaveBeenCalledWith('tok', 'paper-1'));
    expect(notify).toHaveBeenCalledWith(
      'info',
      'Generation queued. This can take several minutes.',
    );
  });

  it('shows the server message when queuing is refused', async () => {
    setup({ sources: [makeSource()] });
    vi.mocked(generatePaper).mockRejectedValue(
      new ApiError({
        code: 'CONFLICT',
        message: 'Paper generation is already in progress.',
        status: 409,
      }),
    );

    render(<PaperDetail />);
    await userEvent.click(await screen.findByRole('button', { name: /generate manuscript/i }));

    await waitFor(() =>
      expect(notify).toHaveBeenCalledWith('error', 'Paper generation is already in progress.'),
    );
  });

  it('disables generation and locks materials while a job runs', async () => {
    setup({
      paper: makePaper({ status: 'generating' }),
      sources: [makeSource()],
      jobs: [makeJob({ status: 'generating', current_stage: 'Running PaperOrchestra' })],
    });

    render(<PaperDetail />);

    expect(await screen.findByText('Running PaperOrchestra')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /generate manuscript/i })).toBeDisabled();
    expect(
      screen.getByText('Materials are locked while a generation is running.'),
    ).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Add note' })).toBeDisabled();
  });

  it('cancels a running job', async () => {
    setup({
      paper: makePaper({ status: 'generating' }),
      sources: [makeSource()],
      jobs: [makeJob({ id: 'job-9', status: 'generating' })],
    });
    vi.mocked(cancelJob).mockResolvedValue(makeJob({ id: 'job-9', cancellation_requested: true }));

    render(<PaperDetail />);
    await userEvent.click(await screen.findByRole('button', { name: 'Cancel' }));

    await waitFor(() => expect(cancelJob).toHaveBeenCalledWith('tok', 'job-9'));
  });

  it('replaces the cancel button once cancellation is requested', async () => {
    setup({
      paper: makePaper({ status: 'generating' }),
      sources: [makeSource()],
      jobs: [makeJob({ status: 'generating', cancellation_requested: true })],
    });

    render(<PaperDetail />);

    expect(await screen.findByText('Cancellation requested.')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Cancel' })).not.toBeInTheDocument();
  });

  it('shows the safe failure message from the job', async () => {
    setup({
      paper: makePaper({ status: 'failed' }),
      sources: [makeSource()],
      jobs: [
        makeJob({
          status: 'failed',
          error_type: 'not_configured',
          error_message: 'Paper generation is not configured on this server.',
        }),
      ],
    });

    render(<PaperDetail />);

    expect(
      await screen.findByText('Paper generation is not configured on this server.'),
    ).toBeInTheDocument();
  });

  it('refreshes on a timer while generation is in flight', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    setup({
      paper: makePaper({ status: 'generating' }),
      sources: [makeSource()],
      jobs: [makeJob({ status: 'generating' })],
    });

    render(<PaperDetail />);
    await screen.findByRole('heading', { name: 'Hybrid retrieval' });
    const callsBefore = vi.mocked(getPaper).mock.calls.length;

    await vi.advanceTimersByTimeAsync(3100);

    expect(vi.mocked(getPaper).mock.calls.length).toBeGreaterThan(callsBefore);
  });

  it('does not poll when nothing is running', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    setup({ paper: makePaper({ status: 'completed' }), jobs: [makeJob({ status: 'completed' })] });

    render(<PaperDetail />);
    await screen.findByRole('heading', { name: 'Hybrid retrieval' });
    const callsBefore = vi.mocked(getPaper).mock.calls.length;

    await vi.advanceTimersByTimeAsync(10_000);

    expect(vi.mocked(getPaper).mock.calls.length).toBe(callsBefore);
  });
});

describe('PaperDetail: materials', () => {
  it('adds a note with its text in the source metadata', async () => {
    setup();
    vi.mocked(addInputSource).mockResolvedValue(
      makeSource({ source_name: 'Results', source_metadata: { text: 'Accuracy rose.' } }),
    );

    render(<PaperDetail />);
    await userEvent.type(await screen.findByPlaceholderText(/Title, e\.g\./), 'Results');
    await userEvent.type(screen.getByLabelText('Note text'), 'Accuracy rose.');
    await userEvent.click(screen.getByRole('button', { name: 'Add note' }));

    await waitFor(() =>
      expect(addInputSource).toHaveBeenCalledWith('tok', 'paper-1', {
        source_type: 'user_input',
        source_name: 'Results',
        source_metadata: { text: 'Accuracy rose.' },
      }),
    );
    expect(await screen.findByText('Results')).toBeInTheDocument();
  });

  it('adds a processed project document', async () => {
    setup();
    vi.mocked(addInputSource).mockResolvedValue(
      makeSource({ source_type: 'document', source_id: 'doc-1', source_name: 'paper.pdf' }),
    );

    render(<PaperDetail />);
    const picker = await screen.findByLabelText('Add a project document');
    await waitFor(() =>
      expect(screen.getByRole('option', { name: 'paper.pdf' })).toBeInTheDocument(),
    );
    await userEvent.selectOptions(picker, 'doc-1');

    await waitFor(() =>
      expect(addInputSource).toHaveBeenCalledWith('tok', 'paper-1', {
        source_type: 'document',
        source_name: 'paper.pdf',
        source_id: 'doc-1',
      }),
    );
  });

  it('only offers documents that are processed and not already added', async () => {
    setup({
      sources: [
        makeSource({ source_type: 'document', source_id: 'doc-1', source_name: 'paper.pdf' }),
      ],
    });
    vi.mocked(listDocuments).mockResolvedValue([
      makeDocument({ id: 'doc-1', filename: 'paper.pdf' }),
      makeDocument({ id: 'doc-2', filename: 'pending.pdf', status: 'processing' }),
      makeDocument({ id: 'doc-3', filename: 'good.pdf' }),
    ]);

    render(<PaperDetail />);
    await screen.findByLabelText('Add a project document');

    await waitFor(() =>
      expect(screen.getByRole('option', { name: 'good.pdf' })).toBeInTheDocument(),
    );
    expect(screen.queryByRole('option', { name: 'paper.pdf' })).not.toBeInTheDocument();
    expect(screen.queryByRole('option', { name: 'pending.pdf' })).not.toBeInTheDocument();
  });
});

describe('PaperDetail: downloads', () => {
  it('lists the latest version first as PDF, then source, bibliography and archive', async () => {
    setup({
      paper: makePaper({ status: 'completed', current_version: 2 }),
      artifacts: [
        makeArtifact({
          id: 'a-zip',
          artifact_type: 'latex_project_zip',
          filename: 'full_output.zip',
          version_id: 'v2',
        }),
        makeArtifact({
          id: 'a-bib',
          artifact_type: 'bibtex',
          filename: 'references.bib',
          version_id: 'v2',
        }),
        makeArtifact({
          id: 'a-pdf',
          artifact_type: 'compiled_pdf',
          filename: 'final_paper.pdf',
          version_id: 'v2',
        }),
        makeArtifact({
          id: 'a-old',
          artifact_type: 'compiled_pdf',
          filename: 'old.pdf',
          version_id: 'v1',
        }),
      ],
    });

    render(<PaperDetail />);

    const buttons = await screen.findAllByRole('button', { name: /^Download / });
    expect(buttons.map((button) => button.getAttribute('aria-label'))).toEqual([
      'Download PDF',
      'Download BibTeX',
      'Download Full project (.zip)',
    ]);
    expect(screen.queryByText(/old\.pdf/)).not.toBeInTheDocument();
  });

  it('downloads through the authenticated API', async () => {
    setup({
      paper: makePaper({ status: 'completed' }),
      artifacts: [makeArtifact({ id: 'a-pdf' })],
    });
    vi.mocked(downloadArtifact).mockResolvedValue(new Blob(['%PDF']));
    const createObjectURL = vi.fn(() => 'blob:x');
    const revokeObjectURL = vi.fn();
    vi.stubGlobal('URL', { ...URL, createObjectURL, revokeObjectURL });
    const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {});

    render(<PaperDetail />);
    await userEvent.click(await screen.findByRole('button', { name: 'Download PDF' }));

    await waitFor(() => expect(downloadArtifact).toHaveBeenCalledWith('tok', 'a-pdf'));
    expect(click).toHaveBeenCalled();
    expect(revokeObjectURL).toHaveBeenCalledWith('blob:x');
  });

  it('tells the user when a download fails', async () => {
    setup({
      paper: makePaper({ status: 'completed' }),
      artifacts: [makeArtifact()],
    });
    vi.mocked(downloadArtifact).mockRejectedValue(
      new ApiError({ code: 'NOT_FOUND', message: 'Artifact file not found.', status: 404 }),
    );

    render(<PaperDetail />);
    await userEvent.click(await screen.findByRole('button', { name: 'Download PDF' }));

    await waitFor(() => expect(notify).toHaveBeenCalledWith('error', 'Artifact file not found.'));
  });
});
