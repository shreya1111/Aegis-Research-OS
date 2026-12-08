import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { useParams } from 'next/navigation';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { ChatPanel } from '@/components/chat/ChatPanel';
import { AuthProvider } from '@/lib/auth/auth-context';
import { config } from '@/lib/config';
import { ToastProvider } from '@/lib/toast/toast-context';

vi.mock('next/navigation', () => ({
  useParams: vi.fn(),
}));

function jsonResponse(body: unknown, init: ResponseInit = {}): Response {
  return new Response(JSON.stringify(body), {
    status: init.status ?? 200,
    headers: { 'Content-Type': 'application/json', ...(init.headers ?? {}) },
  });
}

function sseResponse(events: Array<[string, unknown]>): Response {
  const body = events
    .map(([name, data]) => `event: ${name}\ndata: ${JSON.stringify(data)}\n\n`)
    .join('');
  return new Response(body, { status: 200, headers: { 'Content-Type': 'text/event-stream' } });
}

const apiBase = `${config.apiBaseUrl}${config.apiVersionPrefix}`;

const currentUser = { id: 'u1', email: 'alice@example.com', name: 'Alice', created_at: 'x' };

function jwt(): string {
  const encode = (value: object): string =>
    btoa(JSON.stringify(value)).replace(/=+$/, '').replace(/\+/g, '-').replace(/\//g, '_');
  return `${encode({ alg: 'none' })}.${encode({ exp: Math.floor(Date.now() / 1000) + 600 })}.sig`;
}

function seedStoredTokens(): void {
  window.localStorage.setItem('aegis.auth.access_token', jwt());
  window.localStorage.setItem('aegis.auth.refresh_token', 'refresh-1');
}

const emptyHistory = { conversation: null, messages: [] };

const readyDocument = {
  id: 'd1',
  project_id: 'p1',
  filename: 'paper.pdf',
  status: 'ready',
  uploaded_at: '2026-01-01T00:00:00Z',
  metadata: {
    title: null,
    authors: [],
    page_count: 3,
    mime_type: 'application/pdf',
    size_bytes: 10,
    ocr_used: false,
    ocr_low_confidence: false,
    ocr_min_confidence: null,
    failure_reason: null,
  },
};

interface Routes {
  history?: unknown;
  documents?: unknown[];
  stream?: () => Response;
  chunk?: unknown;
  newConversation?: () => Response;
}

/** A fetch stub that answers each endpoint the chat panel talks to. */
function stubApi(routes: Routes = {}): ReturnType<typeof vi.fn> {
  const fetchMock = vi.fn((url: string, _init?: RequestInit) => {
    const ok = (data: unknown): Promise<Response> =>
      Promise.resolve(jsonResponse({ success: true, data, error: null }));

    if (url === `${apiBase}/auth/me`) return ok(currentUser);
    if (url === `${apiBase}/projects/p1/conversations/current`) {
      return ok(routes.history ?? emptyHistory);
    }
    if (url === `${apiBase}/projects/p1/conversations`) {
      return routes.newConversation
        ? Promise.resolve(routes.newConversation())
        : ok({ id: 'conv-2', title: null, created_at: 'x' });
    }
    if (url === `${apiBase}/projects/p1/documents`) return ok(routes.documents ?? []);
    if (url === `${apiBase}/projects/p1/query/stream`) {
      if (!routes.stream) throw new Error('unexpected query');
      return Promise.resolve(routes.stream());
    }
    if (url.startsWith(`${apiBase}/chunks/`)) return ok(routes.chunk);
    if (url.startsWith(`${apiBase}/projects/p1/traces/`)) {
      return ok({ run_id: 'r1', steps: [] });
    }
    throw new Error(`unexpected fetch: ${url}`);
  });
  vi.stubGlobal('fetch', fetchMock);
  return fetchMock;
}

function answerEvents(overrides: Record<string, unknown> = {}): Array<[string, unknown]> {
  return [
    ['status', { stage: 'retrieving' }],
    ['sources', { count: 1 }],
    ['status', { stage: 'generating' }],
    [
      'answer',
      {
        run_id: 'r1',
        message_id: 'm1',
        answer: 'The finding is X, per the source [Doc 1, p.1].',
        citations: [
          {
            marker: 'Doc 1, p.1',
            chunk_id: 'c1',
            document_id: 'd1',
            document_filename: 'paper.pdf',
            page: 1,
            unit: 'page',
          },
        ],
        sources: [
          {
            chunk_id: 'c1',
            document_id: 'd1',
            document_filename: 'paper.pdf',
            content: 'The measured effect was X across all trials.',
            source_ref: { page_start: 1 },
            rank: 1,
          },
        ],
        citation_warning: false,
        pipeline: 'rag',
        ...overrides,
      },
    ],
  ];
}

beforeEach(() => {
  vi.mocked(useParams).mockReturnValue({ id: 'p1' });
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.clearAllMocks();
  window.localStorage.clear();
});

function Providers({ children }: { children: React.ReactNode }): React.JSX.Element {
  return (
    <AuthProvider>
      <ToastProvider>{children}</ToastProvider>
    </AuthProvider>
  );
}

function renderChatPanel(): void {
  render(<ChatPanel />, { wrapper: Providers });
}

async function ask(question: string): Promise<void> {
  const input = await screen.findByLabelText('Research question');
  await userEvent.type(input, question);
  await userEvent.click(screen.getByRole('button', { name: /send/i }));
}

describe('ChatPanel', () => {
  it('shows the empty-state prompt before any question is asked', async () => {
    seedStoredTokens();
    stubApi();
    renderChatPanel();

    expect(await screen.findByText(/ask a research question/i)).toBeInTheDocument();
  });

  it('sends a question over the stream and renders the cited answer', async () => {
    seedStoredTokens();
    const fetchMock = stubApi({ stream: () => sseResponse(answerEvents()) });
    renderChatPanel();

    await ask('What is the finding?');

    expect(await screen.findByText(/the finding is x/i)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Doc 1, p.1' })).toBeInTheDocument();

    const call = fetchMock.mock.calls.find(([url]) => String(url).endsWith('/query/stream'));
    const init = call?.[1] as RequestInit;
    expect(new Headers(init.headers).get('Authorization')).toMatch(/^Bearer /);
    expect(JSON.parse(init.body as string)).toEqual({ question: 'What is the finding?' });
  });

  it('opens a citation to show the document, page and passage', async () => {
    seedStoredTokens();
    stubApi({ stream: () => sseResponse(answerEvents()) });
    renderChatPanel();
    await ask('What is the finding?');

    await userEvent.click(await screen.findByRole('button', { name: 'Doc 1, p.1' }));

    const dialog = screen.getByRole('dialog');
    expect(dialog).toHaveTextContent('paper.pdf');
    expect(dialog).toHaveTextContent('Page 1');
    expect(dialog).toHaveTextContent('The measured effect was X across all trials.');
  });

  it('shows a citation-warning notice when the backend flags one', async () => {
    seedStoredTokens();
    stubApi({
      stream: () =>
        sseResponse(
          answerEvents({
            answer: 'An answer with an unresolved citation.',
            citations: [],
            sources: [],
            citation_warning: true,
          }),
        ),
    });
    renderChatPanel();

    await ask('A question.');

    expect(await screen.findByText(/could not be fully verified/i)).toBeInTheDocument();
  });

  it('labels an agent-pipeline answer distinctly from a RAG answer', async () => {
    seedStoredTokens();
    stubApi({
      stream: () =>
        sseResponse(
          answerEvents({
            answer: 'A synthesised multi-agent answer.',
            citations: [],
            sources: [],
            pipeline: 'agent',
          }),
        ),
    });
    renderChatPanel();

    await ask('Compare A and B and identify open gaps.');

    expect(await screen.findByText(/multi-agent research pipeline/i)).toBeInTheDocument();
  });

  it('shows progress while the answer is being prepared', async () => {
    seedStoredTokens();
    let release: (() => void) | undefined;
    const gate = new Promise<void>((resolve) => {
      release = resolve;
    });
    const encoder = new TextEncoder();
    stubApi({
      stream: () =>
        new Response(
          new ReadableStream({
            async start(controller) {
              controller.enqueue(
                encoder.encode(
                  'event: status\ndata: {"stage":"retrieving"}\n\nevent: sources\ndata: {"count":3}\n\nevent: status\ndata: {"stage":"generating"}\n\n',
                ),
              );
              await gate;
              controller.close();
            },
          }),
          { status: 200, headers: { 'Content-Type': 'text/event-stream' } },
        ),
    });
    renderChatPanel();

    await ask('A question.');

    expect(await screen.findByText(/found 3 passages/i)).toBeInTheDocument();
    release?.();
  });

  it('shows an error with a retry that resends the same question', async () => {
    seedStoredTokens();
    let attempts = 0;
    stubApi({
      stream: () => {
        attempts += 1;
        return attempts === 1
          ? sseResponse([['error', { code: 'LLM_PROVIDER_ERROR', message: 'The model is busy.' }]])
          : sseResponse(answerEvents());
      },
    });
    renderChatPanel();

    await ask('A question.');

    await waitFor(() =>
      expect(within(screen.getByRole('alert')).getByText('The model is busy.')).toBeInTheDocument(),
    );

    await userEvent.click(screen.getByRole('button', { name: /try again/i }));

    expect(await screen.findByText(/the finding is x/i)).toBeInTheDocument();
    expect(attempts).toBe(2);
    // The question is shown once, not duplicated by the retry.
    expect(screen.getAllByText('A question.')).toHaveLength(1);
  });

  it('shows an error message when the request is refused before streaming', async () => {
    seedStoredTokens();
    stubApi({
      stream: () =>
        jsonResponse(
          {
            success: false,
            data: null,
            error: { code: 'RATE_LIMITED', message: 'Too many questions.' },
          },
          { status: 429 },
        ),
    });
    renderChatPanel();

    await ask('A question.');

    await waitFor(() => expect(screen.getByRole('alert')).toHaveTextContent('Too many questions.'));
  });

  it('loads earlier messages so a reload keeps the conversation', async () => {
    seedStoredTokens();
    stubApi({
      history: {
        conversation: { id: 'conv-1', title: 'Earlier', created_at: 'x' },
        messages: [
          { id: 'u1', role: 'user', content: 'What is X?', citations: [], created_at: 'x' },
          {
            id: 'a1',
            role: 'assistant',
            content: 'X is a thing [Doc 1, p.2].',
            citations: [{ marker: 'Doc 1, p.2', chunk_id: 'c9', document_id: 'd1', page: 2 }],
            created_at: 'x',
          },
        ],
      },
    });
    renderChatPanel();

    expect(await screen.findByText('What is X?')).toBeInTheDocument();
    expect(screen.getByText(/x is a thing/i)).toBeInTheDocument();
    expect(screen.queryByText(/ask a research question/i)).not.toBeInTheDocument();
  });

  it('fetches the passage for a citation in loaded history', async () => {
    seedStoredTokens();
    const fetchMock = stubApi({
      history: {
        conversation: { id: 'conv-1', title: null, created_at: 'x' },
        messages: [
          {
            id: 'a1',
            role: 'assistant',
            content: 'X is a thing [Doc 1, p.2].',
            citations: [{ marker: 'Doc 1, p.2', chunk_id: 'c9', document_id: 'd1', page: 2 }],
            created_at: 'x',
          },
        ],
      },
      chunk: {
        id: 'c9',
        chunk_index: 0,
        content: 'The stored passage text.',
        source_ref: {},
        document_id: 'd1',
        document_filename: 'stored.pdf',
      },
    });
    renderChatPanel();

    await userEvent.click(await screen.findByRole('button', { name: 'Doc 1, p.2' }));

    const dialog = await screen.findByRole('dialog');
    await waitFor(() => expect(dialog).toHaveTextContent('The stored passage text.'));
    expect(dialog).toHaveTextContent('stored.pdf');
    expect(fetchMock.mock.calls.some(([url]) => String(url).endsWith('/chunks/c9'))).toBe(true);
  });

  it('starts a new chat, clearing the visible messages', async () => {
    seedStoredTokens();
    const fetchMock = stubApi({
      history: {
        conversation: { id: 'conv-1', title: null, created_at: 'x' },
        messages: [
          { id: 'u1', role: 'user', content: 'What is X?', citations: [], created_at: 'x' },
        ],
      },
    });
    renderChatPanel();
    await screen.findByText('What is X?');

    await userEvent.click(screen.getByRole('button', { name: /new chat/i }));

    expect(await screen.findByText(/ask a research question/i)).toBeInTheDocument();
    expect(screen.queryByText('What is X?')).not.toBeInTheDocument();
    const created = fetchMock.mock.calls.find(
      ([url, init]) =>
        String(url) === `${apiBase}/projects/p1/conversations` &&
        (init as RequestInit | undefined)?.method === 'POST',
    );
    expect(created).toBeDefined();
  });

  it('sends the chosen filters with the question', async () => {
    seedStoredTokens();
    const fetchMock = stubApi({
      documents: [readyDocument],
      stream: () => sseResponse(answerEvents()),
    });
    renderChatPanel();

    await userEvent.click(await screen.findByRole('button', { name: /filters/i }));
    await userEvent.click(await screen.findByRole('checkbox', { name: 'paper.pdf' }));
    await userEvent.type(screen.getByLabelText('Section contains'), 'Methods');
    await ask('What was the method?');

    await screen.findByText(/the finding is x/i);
    const call = fetchMock.mock.calls.find(([url]) => String(url).endsWith('/query/stream'));
    expect(JSON.parse((call?.[1] as RequestInit).body as string)).toEqual({
      question: 'What was the method?',
      filters: { document_ids: ['d1'], section_contains: 'Methods' },
    });
  });

  it('blocks sending while the date range is back to front', async () => {
    seedStoredTokens();
    stubApi({ documents: [readyDocument] });
    renderChatPanel();

    await userEvent.click(await screen.findByRole('button', { name: /filters/i }));
    await userEvent.type(screen.getByLabelText('Uploaded from'), '2026-05-10');
    await userEvent.type(screen.getByLabelText('Uploaded until'), '2026-05-01');
    await userEvent.type(screen.getByLabelText('Research question'), 'A question.');

    expect(screen.getByRole('button', { name: /send/i })).toBeDisabled();
  });

  it('disables the send button while a question is empty', async () => {
    seedStoredTokens();
    stubApi();
    renderChatPanel();

    await screen.findByLabelText('Research question');
    expect(screen.getByRole('button', { name: /send/i })).toBeDisabled();
  });
});
