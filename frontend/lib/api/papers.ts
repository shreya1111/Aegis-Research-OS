import { config } from '@/lib/config';
import type {
  Paper,
  PaperArtifact,
  PaperCreateInput,
  PaperInputSource,
  PaperInputSourceCreateInput,
  PaperJob,
} from '@/types/paper';

import { ApiError, apiRequest } from './client';

// Every function takes the access token first and required, like the other
// resource modules. (An optional token makes it easy to forget, and the request
// then fails with a 401 that looks like a backend problem.)

export async function listPapers(token: string, projectId: string): Promise<Paper[]> {
  return await apiRequest<Paper[]>(`/projects/${projectId}/papers`, { token });
}

export async function createPaper(
  token: string,
  projectId: string,
  input: PaperCreateInput,
): Promise<Paper> {
  return await apiRequest<Paper>(`/projects/${projectId}/papers`, {
    method: 'POST',
    body: input,
    token,
  });
}

export async function getPaper(token: string, paperId: string): Promise<Paper> {
  return await apiRequest<Paper>(`/papers/${paperId}`, { token });
}

export async function deletePaper(token: string, paperId: string): Promise<void> {
  return await apiRequest<void>(`/papers/${paperId}`, { method: 'DELETE', token });
}

export async function listInputSources(
  token: string,
  paperId: string,
): Promise<PaperInputSource[]> {
  return await apiRequest<PaperInputSource[]>(`/papers/${paperId}/input-sources`, { token });
}

export async function addInputSource(
  token: string,
  paperId: string,
  input: PaperInputSourceCreateInput,
): Promise<PaperInputSource> {
  return await apiRequest<PaperInputSource>(`/papers/${paperId}/input-sources`, {
    method: 'POST',
    body: input,
    token,
  });
}

/** Queue a generation job. Model settings are server-side defaults. */
export async function generatePaper(token: string, paperId: string): Promise<PaperJob> {
  return await apiRequest<PaperJob>(`/papers/${paperId}/generate`, { method: 'POST', token });
}

export async function listJobs(token: string, paperId: string): Promise<PaperJob[]> {
  return await apiRequest<PaperJob[]>(`/papers/${paperId}/jobs`, { token });
}

export async function cancelJob(token: string, jobId: string): Promise<PaperJob> {
  return await apiRequest<PaperJob>(`/jobs/${jobId}/cancel`, { method: 'POST', token });
}

export async function listArtifacts(token: string, paperId: string): Promise<PaperArtifact[]> {
  return await apiRequest<PaperArtifact[]>(`/papers/${paperId}/artifacts`, { token });
}

/**
 * Download an artifact as a Blob. A plain `<a href>` cannot be used because the
 * route needs the bearer token. A failure carries the backend's envelope, so it
 * is surfaced as an `ApiError` like every other call.
 */
export async function downloadArtifact(token: string, artifactId: string): Promise<Blob> {
  let response: Response;
  try {
    response = await fetch(
      `${config.apiBaseUrl}${config.apiVersionPrefix}/artifacts/${artifactId}/download`,
      { headers: { Authorization: `Bearer ${token}` } },
    );
  } catch {
    throw new ApiError({
      code: 'INTERNAL_ERROR',
      message: 'The server could not be reached.',
      status: 0,
    });
  }

  if (!response.ok) {
    let code: ApiError['code'] = 'INTERNAL_ERROR';
    let message = 'The file could not be downloaded.';
    try {
      const envelope = (await response.json()) as {
        error?: { code?: ApiError['code']; message?: string } | null;
      };
      code = envelope.error?.code ?? code;
      message = envelope.error?.message ?? message;
    } catch {
      // Non-JSON error body (proxy failure): keep the generic message.
    }
    throw new ApiError({
      code,
      message,
      status: response.status,
      requestId: response.headers.get('X-Request-ID'),
    });
  }

  return await response.blob();
}
