/** Chat history resource client (design §6.5, FR-D). */

import { apiRequest } from '@/lib/api/client';
import type { Conversation, CurrentConversation } from '@/types/api';

/** The conversation the next question continues, with its stored messages. */
export async function getCurrentConversation(
  token: string,
  projectId: string,
): Promise<CurrentConversation> {
  return apiRequest<CurrentConversation>(`/projects/${projectId}/conversations/current`, {
    token,
    cache: 'no-store',
  });
}

/** Start an empty conversation; it becomes the one the next question continues. */
export async function createConversation(token: string, projectId: string): Promise<Conversation> {
  return apiRequest<Conversation>(`/projects/${projectId}/conversations`, {
    method: 'POST',
    token,
  });
}
