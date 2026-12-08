import { afterEach, describe, expect, it, vi } from 'vitest';

import { ApiError } from '@/lib/api/client';
import { streamQuery } from '@/lib/api/query';
import { config } from '@/lib/config';

const url = `${config.apiBaseUrl}${config.apiVersionPrefix}/projects/p1/query/stream`;

function sseBody(chunks: string[]): Response {
  const encoder = new TextEncoder();
  return new Response(
    new ReadableStream({
      start(controller) {
        for (const chunk of chunks) controller.enqueue(encoder.encode(chunk));
        controller.close();
      },
    }),
    { status: 200, headers: { 'Content-Type': 'text/event-stream' } },
  );
}

const answer = { run_id: 'r1', message_id: 'm1', answer: 'Hi', citations: [], sources: [] };

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('streamQuery', () => {
  it('reports progress, then resolves with the answer', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(() =>
        Promise.resolve(
          sseBody([
            'event: status\ndata: {"stage":"retrieving"}\n\n',
            'event: sources\ndata: {"count":4}\n\n',
            `event: answer\ndata: ${JSON.stringify(answer)}\n\n`,
          ]),
        ),
      ),
    );
    const stages: string[] = [];
    const counts: number[] = [];

    const result = await streamQuery(
      'tok',
      'p1',
      { question: 'Q?' },
      { onStatus: (stage) => stages.push(stage), onSources: (count) => counts.push(count) },
    );

    expect(result).toEqual(answer);
    expect(stages).toEqual(['retrieving']);
    expect(counts).toEqual([4]);
  });

  it('reassembles an event split across network chunks', async () => {
    const payload = `event: answer\ndata: ${JSON.stringify(answer)}\n\n`;
    vi.stubGlobal(
      'fetch',
      vi.fn(() => Promise.resolve(sseBody([payload.slice(0, 20), payload.slice(20)]))),
    );

    await expect(streamQuery('tok', 'p1', { question: 'Q?' })).resolves.toEqual(answer);
  });

  it('posts the question with a bearer token', async () => {
    const fetchMock = vi.fn((_url: string, _init?: RequestInit) =>
      Promise.resolve(sseBody([`event: answer\ndata: ${JSON.stringify(answer)}\n\n`])),
    );
    vi.stubGlobal('fetch', fetchMock);

    await streamQuery('tok', 'p1', { question: 'Q?', filters: { section_contains: 'Methods' } });

    const [calledUrl, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(calledUrl).toBe(url);
    expect(init.method).toBe('POST');
    expect(new Headers(init.headers).get('Authorization')).toBe('Bearer tok');
    expect(JSON.parse(init.body as string)).toEqual({
      question: 'Q?',
      filters: { section_contains: 'Methods' },
    });
  });

  it('throws the error event as an ApiError with its code', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(() =>
        Promise.resolve(
          sseBody([
            'event: error\ndata: {"code":"LLM_PROVIDER_ERROR","message":"Out of credits."}\n\n',
          ]),
        ),
      ),
    );

    await expect(streamQuery('tok', 'p1', { question: 'Q?' })).rejects.toMatchObject({
      name: 'ApiError',
      code: 'LLM_PROVIDER_ERROR',
      message: 'Out of credits.',
    });
  });

  it('maps an unknown error code to INTERNAL_ERROR', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(() =>
        Promise.resolve(sseBody(['event: error\ndata: {"code":"WAT","message":"Odd."}\n\n'])),
      ),
    );

    await expect(streamQuery('tok', 'p1', { question: 'Q?' })).rejects.toMatchObject({
      code: 'INTERNAL_ERROR',
    });
  });

  it('throws when the stream closes without an answer', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(() => Promise.resolve(sseBody(['event: status\ndata: {"stage":"retrieving"}\n\n']))),
    );

    await expect(streamQuery('tok', 'p1', { question: 'Q?' })).rejects.toThrow(/closed/i);
  });

  it('throws the envelope error when refused before the stream opens', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(() =>
        Promise.resolve(
          new Response(
            JSON.stringify({
              success: false,
              data: null,
              error: { code: 'FORBIDDEN', message: 'No access.' },
            }),
            { status: 403, headers: { 'Content-Type': 'application/json' } },
          ),
        ),
      ),
    );

    const error = await streamQuery('tok', 'p1', { question: 'Q?' }).catch((e: unknown) => e);

    expect(error).toBeInstanceOf(ApiError);
    expect(error).toMatchObject({ code: 'FORBIDDEN', status: 403 });
  });

  it('throws a reachability error when the network fails', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(() => Promise.reject(new TypeError('offline'))),
    );

    await expect(streamQuery('tok', 'p1', { question: 'Q?' })).rejects.toThrow(
      /could not be reached/i,
    );
  });
});
