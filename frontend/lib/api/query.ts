/** Query / agent-run resource client (design §6.1, §6.5, FR-D, FR-E). */

import { ApiError, apiRequest } from '@/lib/api/client';
import { SseParser } from '@/lib/api/sse';
import { config } from '@/lib/config';
import type {
  ApiResponse,
  ErrorCode,
  QueryRequestPayload,
  QueryResponse,
  TraceRun,
} from '@/types/api';
import { ERROR_CODES } from '@/types/api';

export async function runQuery(
  token: string,
  projectId: string,
  payload: QueryRequestPayload,
): Promise<QueryResponse> {
  return apiRequest<QueryResponse>(`/projects/${projectId}/query`, {
    method: 'POST',
    body: payload,
    token,
  });
}

/** Progress while a question is being answered. */
export interface QueryStreamHandlers {
  /** A pipeline stage began: `retrieving`, `generating`, `checking_citations`, `regenerating`, `agents`. */
  onStatus?: (stage: string, attempt?: number) => void;
  /** Retrieval finished and found this many source passages. */
  onSources?: (count: number) => void;
  signal?: AbortSignal;
}

function asErrorCode(value: unknown): ErrorCode {
  return ERROR_CODES.includes(value as ErrorCode) ? (value as ErrorCode) : 'INTERNAL_ERROR';
}

/**
 * Ask a question and receive progress as Server-Sent Events, then the answer.
 *
 * The model's reply is not streamed token by token: its citations are validated
 * as a whole before it is shown, so what arrives progressively is the work
 * (stages and the number of sources found), then the final answer.
 *
 * Failures that happen before the stream opens (auth, permission, rate limit)
 * arrive as an ordinary JSON envelope and fail here the same way as `runQuery`.
 *
 * @throws {ApiError} on any failure, including an `error` event or a stream that
 * ends without an answer.
 */
export async function streamQuery(
  token: string,
  projectId: string,
  payload: QueryRequestPayload,
  handlers: QueryStreamHandlers = {},
): Promise<QueryResponse> {
  let response: Response;
  try {
    response = await fetch(
      `${config.apiBaseUrl}${config.apiVersionPrefix}/projects/${projectId}/query/stream`,
      {
        method: 'POST',
        headers: {
          Accept: 'text/event-stream',
          'Content-Type': 'application/json',
          Authorization: `Bearer ${token}`,
        },
        body: JSON.stringify(payload),
        signal: handlers.signal,
      },
    );
  } catch (caught) {
    if (caught instanceof DOMException && caught.name === 'AbortError') throw caught;
    throw new ApiError({
      code: 'INTERNAL_ERROR',
      message: 'The server could not be reached.',
      status: 0,
    });
  }

  const requestId = response.headers.get('X-Request-ID');

  if (!response.ok || !response.body) {
    let envelope: ApiResponse<unknown> | null = null;
    try {
      envelope = (await response.json()) as ApiResponse<unknown>;
    } catch {
      envelope = null;
    }
    throw new ApiError({
      code: envelope?.error?.code ?? 'INTERNAL_ERROR',
      message: envelope?.error?.message ?? 'The request failed.',
      status: response.status,
      requestId,
    });
  }

  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  const parser = new SseParser();
  let answer: QueryResponse | null = null;

  try {
    for (;;) {
      const { value, done } = await reader.read();
      const messages = parser.push(decoder.decode(value, { stream: !done }));

      for (const message of messages) {
        let data: Record<string, unknown>;
        try {
          data = JSON.parse(message.data) as Record<string, unknown>;
        } catch {
          continue;
        }

        if (message.event === 'status') {
          handlers.onStatus?.(
            String(data.stage ?? ''),
            typeof data.attempt === 'number' ? data.attempt : undefined,
          );
        } else if (message.event === 'sources') {
          handlers.onSources?.(typeof data.count === 'number' ? data.count : 0);
        } else if (message.event === 'answer') {
          answer = data as unknown as QueryResponse;
        } else if (message.event === 'error') {
          throw new ApiError({
            code: asErrorCode(data.code),
            message: typeof data.message === 'string' ? data.message : 'The request failed.',
            status: response.status,
            requestId,
          });
        }
      }
      if (done) break;
    }
  } finally {
    reader.releaseLock();
  }

  if (!answer) {
    throw new ApiError({
      code: 'INTERNAL_ERROR',
      message: 'The connection closed before an answer arrived.',
      status: response.status,
      requestId,
    });
  }
  return answer;
}

export async function getTrace(token: string, projectId: string, runId: string): Promise<TraceRun> {
  return apiRequest<TraceRun>(`/projects/${projectId}/traces/${runId}`, {
    token,
    cache: 'no-store',
  });
}
