import { afterEach, describe, expect, it, vi } from 'vitest';

import {
  addInputSource,
  cancelJob,
  createPaper,
  deletePaper,
  downloadArtifact,
  generatePaper,
  listPapers,
} from '@/lib/api/papers';
import { config } from '@/lib/config';

import { makeJob, makePaper } from './paper-fixtures';

function jsonResponse(body: unknown, init: ResponseInit = {}): Response {
  return new Response(JSON.stringify(body), {
    status: init.status ?? 200,
    headers: { 'Content-Type': 'application/json', ...(init.headers ?? {}) },
  });
}

const apiBase = `${config.apiBaseUrl}${config.apiVersionPrefix}`;

function stubFetch(response: Response): ReturnType<typeof vi.fn> {
  const fetchMock = vi.fn(() => Promise.resolve(response));
  vi.stubGlobal('fetch', fetchMock);
  return fetchMock;
}

function lastCall(fetchMock: ReturnType<typeof vi.fn>): [string, RequestInit] {
  return fetchMock.mock.calls[0]! as unknown as [string, RequestInit];
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('papers API', () => {
  it('lists papers for a project with the bearer token', async () => {
    const fetchMock = stubFetch(jsonResponse({ success: true, data: [makePaper()], error: null }));

    const papers = await listPapers('tok', 'p1');

    expect(papers).toHaveLength(1);
    const [url, init] = lastCall(fetchMock);
    expect(url).toBe(`${apiBase}/projects/p1/papers`);
    expect(new Headers(init.headers).get('Authorization')).toBe('Bearer tok');
  });

  it('creates a paper with a JSON body', async () => {
    const fetchMock = stubFetch(jsonResponse({ success: true, data: makePaper(), error: null }));

    await createPaper('tok', 'p1', {
      title: 'T',
      manuscript_type: 'conference_paper',
      template_id: 'cvpr2025',
    });

    const [url, init] = lastCall(fetchMock);
    expect(url).toBe(`${apiBase}/projects/p1/papers`);
    expect(init.method).toBe('POST');
    expect(JSON.parse(init.body as string)).toEqual({
      title: 'T',
      manuscript_type: 'conference_paper',
      template_id: 'cvpr2025',
    });
  });

  it('adds a note as a user_input source carrying its text in metadata', async () => {
    const fetchMock = stubFetch(jsonResponse({ success: true, data: {}, error: null }));

    await addInputSource('tok', 'paper-1', {
      source_type: 'user_input',
      source_name: 'Results',
      source_metadata: { text: 'hello' },
    });

    const [url, init] = lastCall(fetchMock);
    expect(url).toBe(`${apiBase}/papers/paper-1/input-sources`);
    expect(JSON.parse(init.body as string)).toEqual({
      source_type: 'user_input',
      source_name: 'Results',
      source_metadata: { text: 'hello' },
    });
  });

  it('queues generation without a body', async () => {
    const fetchMock = stubFetch(jsonResponse({ success: true, data: makeJob(), error: null }));

    await generatePaper('tok', 'paper-1');

    const [url, init] = lastCall(fetchMock);
    expect(url).toBe(`${apiBase}/papers/paper-1/generate`);
    expect(init.method).toBe('POST');
    expect(init.body).toBeUndefined();
  });

  it('cancels a job and deletes a paper', async () => {
    const fetchMock = stubFetch(jsonResponse({ success: true, data: makeJob(), error: null }));
    await cancelJob('tok', 'job-1');
    expect(lastCall(fetchMock)[0]).toBe(`${apiBase}/jobs/job-1/cancel`);

    const deleteMock = stubFetch(jsonResponse({ success: true, data: null, error: null }));
    await expect(deletePaper('tok', 'paper-1')).resolves.toBeNull();
    const [url, init] = lastCall(deleteMock);
    expect(url).toBe(`${apiBase}/papers/paper-1`);
    expect(init.method).toBe('DELETE');
  });

  it('surfaces API failures as ApiError', async () => {
    stubFetch(
      jsonResponse(
        { success: false, data: null, error: { code: 'FORBIDDEN', message: 'Editors only.' } },
        { status: 403 },
      ),
    );

    await expect(generatePaper('tok', 'paper-1')).rejects.toMatchObject({
      code: 'FORBIDDEN',
      status: 403,
    });
  });
});

describe('downloadArtifact', () => {
  it('returns the file as a Blob and sends the token', async () => {
    const fetchMock = stubFetch(new Response('%PDF-1.4', { status: 200 }));

    const blob = await downloadArtifact('tok', 'art-1');

    // jsdom's Blob has no .text(); size proves the body was passed through.
    expect(blob).toBeInstanceOf(Blob);
    expect(blob.size).toBe('%PDF-1.4'.length);
    const [url, init] = lastCall(fetchMock);
    expect(url).toBe(`${apiBase}/artifacts/art-1/download`);
    expect(new Headers(init.headers).get('Authorization')).toBe('Bearer tok');
  });

  it('turns an error envelope into an ApiError', async () => {
    stubFetch(
      jsonResponse(
        {
          success: false,
          data: null,
          error: { code: 'NOT_FOUND', message: 'Artifact not found.' },
        },
        { status: 404 },
      ),
    );

    await expect(downloadArtifact('tok', 'art-1')).rejects.toMatchObject({
      code: 'NOT_FOUND',
      status: 404,
      message: 'Artifact not found.',
    });
  });

  it('falls back to a generic message for a non-JSON failure', async () => {
    stubFetch(new Response('<html>bad gateway</html>', { status: 502 }));

    await expect(downloadArtifact('tok', 'art-1')).rejects.toMatchObject({
      code: 'INTERNAL_ERROR',
      status: 502,
      message: 'The file could not be downloaded.',
    });
  });

  it('reports an unreachable server', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(() => Promise.reject(new TypeError('network'))),
    );

    await expect(downloadArtifact('tok', 'art-1')).rejects.toMatchObject({
      message: 'The server could not be reached.',
      status: 0,
    });
  });
});
