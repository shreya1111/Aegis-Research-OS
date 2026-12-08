'use client';

import { MessageSquarePlus, RotateCcw } from 'lucide-react';
import { useParams } from 'next/navigation';
import { useCallback, useEffect, useRef, useState } from 'react';

import { ApiError } from '@/lib/api/client';
import { createConversation, getCurrentConversation } from '@/lib/api/conversations';
import { getChunk, listDocuments } from '@/lib/api/documents';
import { streamQuery } from '@/lib/api/query';
import { useAuth } from '@/lib/auth/auth-context';
import {
  EMPTY_FILTERS,
  dateRangeError,
  toQueryFilters,
  type ChatFilterState,
} from '@/lib/chat/filters';
import { useToast } from '@/lib/toast/toast-context';
import type { ChatMessage, ChunkDetail, Citation, Document, QuerySource } from '@/types/api';

import { ChatFilters } from '@/components/chat/ChatFilters';
import { StreamingMessage } from '@/components/chat/StreamingMessage';
import { TracePanel } from '@/components/trace/TracePanel';
import { Alert } from '@/components/ui/alert';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';

interface ChatTurn {
  id: string;
  role: 'user' | 'assistant';
  content: string;
  citations: Citation[];
  /** Passages retrieved for this answer; empty for turns loaded from history. */
  sources: QuerySource[];
  citationWarning: boolean;
  pipeline: 'rag' | 'agent';
}

interface Progress {
  stage: string;
  attempt?: number;
  sourceCount: number | null;
}

type HistoryState = 'loading' | 'ready' | 'error';

/** What the user sees while the backend works, in plain words. */
function describeProgress(progress: Progress): string {
  const found =
    progress.sourceCount === null
      ? ''
      : progress.sourceCount === 0
        ? ' No matching passages found.'
        : ` Found ${progress.sourceCount} passage${progress.sourceCount === 1 ? '' : 's'}.`;

  switch (progress.stage) {
    case 'retrieving':
      return 'Searching your documents…';
    case 'generating':
      return `Writing an answer…${found}`;
    case 'checking_citations':
      return `Checking citations…${found}`;
    case 'regenerating':
      return 'Fixing a citation the model got wrong…';
    case 'agents':
      return 'Running the multi-agent research pipeline…';
    default:
      return 'Thinking…';
  }
}

function turnFromMessage(message: ChatMessage): ChatTurn {
  return {
    id: message.id,
    role: message.role === 'user' ? 'user' : 'assistant',
    content: message.content,
    citations: message.citations,
    sources: [],
    citationWarning: false,
    pipeline: 'rag',
  };
}

/**
 * Chat UI wired to the Phase 4 hybrid RAG / Phase 5 agent-graph query
 * endpoint (design §5.7, §6.5). ``POST /projects/{id}/query/stream`` routes
 * between the two pipelines server-side and reports progress as it works; this
 * component shows that progress and then the answer, and the Reasoning Trace
 * panel alongside it for the ``run_id`` of the latest answer.
 *
 * Earlier conversation turns are loaded from the server, so a reload no longer
 * empties the chat.
 */
export function ChatPanel(): React.JSX.Element {
  const params = useParams<{ id: string }>();
  const projectId = params.id;
  const { getValidAccessToken } = useAuth();
  const { notify } = useToast();

  const [draft, setDraft] = useState('');
  const [turns, setTurns] = useState<ChatTurn[]>([]);
  const [historyState, setHistoryState] = useState<HistoryState>('loading');
  const [activeRunId, setActiveRunId] = useState<string | null>(null);
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [progress, setProgress] = useState<Progress | null>(null);
  const [error, setError] = useState<string | null>(null);
  /** The question whose answer failed, offered again by "Try again". */
  const [failedQuestion, setFailedQuestion] = useState<string | null>(null);
  const [filters, setFilters] = useState<ChatFilterState>(EMPTY_FILTERS);
  const [documents, setDocuments] = useState<Document[]>([]);
  const [isStartingNew, setIsStartingNew] = useState(false);

  const abortRef = useRef<AbortController | null>(null);
  const bottomRef = useRef<HTMLDivElement>(null);

  // Cancel an in-flight question when the panel goes away.
  useEffect(() => () => abortRef.current?.abort(), []);

  // Load the conversation history and the documents the filters can pick from.
  useEffect(() => {
    let cancelled = false;

    void (async () => {
      try {
        const token = await getValidAccessToken();
        if (!token) {
          if (!cancelled) setHistoryState('ready');
          return;
        }

        const [current, allDocuments] = await Promise.allSettled([
          getCurrentConversation(token, projectId),
          listDocuments(token, projectId),
        ]);
        if (cancelled) return;

        if (current.status === 'fulfilled') {
          setTurns(current.value.messages.map(turnFromMessage));
          setHistoryState('ready');
        } else {
          setHistoryState('error');
        }
        if (allDocuments.status === 'fulfilled') {
          setDocuments(allDocuments.value.filter((document) => document.status === 'ready'));
        }
      } catch {
        if (!cancelled) setHistoryState('error');
      }
    })();

    return () => {
      cancelled = true;
    };
  }, [getValidAccessToken, projectId]);

  // Keep the newest message in view.
  useEffect(() => {
    bottomRef.current?.scrollIntoView?.({ block: 'end' });
  }, [turns, isSubmitting, progress, error]);

  const loadChunk = useCallback(
    async (chunkId: string): Promise<ChunkDetail> => {
      const token = await getValidAccessToken();
      if (!token) throw new Error('no session');
      return getChunk(token, chunkId);
    },
    [getValidAccessToken],
  );

  const ask = useCallback(
    async (question: string, options: { showQuestion: boolean }) => {
      setError(null);
      setFailedQuestion(null);
      setIsSubmitting(true);
      setProgress({ stage: '', sourceCount: null });

      if (options.showQuestion) {
        setTurns((current) => [
          ...current,
          {
            id: crypto.randomUUID(),
            role: 'user',
            content: question,
            citations: [],
            sources: [],
            citationWarning: false,
            pipeline: 'rag',
          },
        ]);
      }

      const controller = new AbortController();
      abortRef.current = controller;

      try {
        const token = await getValidAccessToken();
        if (!token) {
          setError('Your session has expired. Please sign in again.');
          return;
        }

        const response = await streamQuery(
          token,
          projectId,
          { question, filters: toQueryFilters(filters) },
          {
            signal: controller.signal,
            onStatus: (stage, attempt) =>
              setProgress((current) => ({
                stage,
                attempt,
                sourceCount: current?.sourceCount ?? null,
              })),
            onSources: (count) =>
              setProgress((current) => ({
                stage: current?.stage ?? '',
                attempt: current?.attempt,
                sourceCount: count,
              })),
          },
        );

        setActiveRunId(response.run_id);
        setTurns((current) => [
          ...current,
          {
            id: response.message_id,
            role: 'assistant',
            content: response.answer,
            citations: response.citations,
            sources: response.sources,
            citationWarning: response.citation_warning,
            pipeline: response.pipeline,
          },
        ]);
      } catch (caught) {
        if (caught instanceof DOMException && caught.name === 'AbortError') {
          return;
        }
        const message =
          caught instanceof ApiError
            ? caught.message
            : 'Something went wrong answering that question.';
        setError(message);
        setFailedQuestion(question);
        notify('error', message);
      } finally {
        setIsSubmitting(false);
        setProgress(null);
      }
    },
    [filters, getValidAccessToken, notify, projectId],
  );

  const handleSubmit = useCallback(
    (event: React.FormEvent<HTMLFormElement>) => {
      event.preventDefault();
      const question = draft.trim();
      if (!question || isSubmitting || dateRangeError(filters)) {
        return;
      }
      setDraft('');
      void ask(question, { showQuestion: true });
    },
    [ask, draft, filters, isSubmitting],
  );

  const handleRetry = useCallback(() => {
    if (failedQuestion && !isSubmitting) {
      void ask(failedQuestion, { showQuestion: false });
    }
  }, [ask, failedQuestion, isSubmitting]);

  const handleNewChat = useCallback(async () => {
    if (isSubmitting || isStartingNew) return;
    setIsStartingNew(true);
    try {
      const token = await getValidAccessToken();
      if (!token) {
        notify('error', 'Your session has expired. Please sign in again.');
        return;
      }
      await createConversation(token, projectId);
      setTurns([]);
      setActiveRunId(null);
      setError(null);
      setFailedQuestion(null);
    } catch (caught) {
      notify(
        'error',
        caught instanceof ApiError ? caught.message : 'Could not start a new conversation.',
      );
    } finally {
      setIsStartingNew(false);
    }
  }, [getValidAccessToken, isStartingNew, isSubmitting, notify, projectId]);

  const rangeInvalid = dateRangeError(filters) !== null;

  return (
    <div className="flex h-full">
      <div className="flex min-w-0 flex-1 flex-col">
        <div className="flex-1 overflow-y-auto p-4 lg:p-6">
          <div className="mx-auto flex max-w-prose flex-col gap-4">
            {turns.length > 0 && (
              <div className="flex justify-end">
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  disabled={isSubmitting || isStartingNew}
                  onClick={() => void handleNewChat()}
                >
                  <MessageSquarePlus className="size-4" aria-hidden />
                  New chat
                </Button>
              </div>
            )}

            {historyState === 'loading' && turns.length === 0 && (
              <p className="text-small text-muted-foreground" role="status">
                Loading conversation…
              </p>
            )}

            {historyState === 'error' && (
              <Alert variant="warning">
                Earlier messages could not be loaded. You can still ask a new question.
              </Alert>
            )}

            {turns.length === 0 && historyState !== 'loading' ? (
              <div className="flex flex-col items-center gap-3 rounded-control border-panel border-dashed px-6 py-16 text-center">
                <h3 className="text-h3 font-emphasis">Ask a research question</h3>
                <p className="max-w-md text-small text-muted-foreground">
                  Simple factual questions run a fast retrieval-and-answer pass. A multi-part
                  request — try one of these — dispatches the full multi-agent pipeline instead:
                </p>
                <ul className="flex flex-col gap-1 text-small text-muted-foreground">
                  <li>&ldquo;Summarise the methodology across my uploaded papers.&rdquo;</li>
                  <li>&ldquo;Compare approach A and approach B and identify open gaps.&rdquo;</li>
                  <li>&ldquo;What does the literature say about X, with citations?&rdquo;</li>
                </ul>
              </div>
            ) : (
              turns.map((turn) => (
                <div
                  key={turn.id}
                  className={
                    turn.role === 'user'
                      ? 'ml-auto max-w-[80%] rounded-control border-panel border-foreground bg-primary px-4 py-2 text-small text-primary-foreground'
                      : 'mr-auto max-w-[80%] rounded-control border-panel border-foreground bg-card px-4 py-3 text-small'
                  }
                >
                  {turn.role === 'assistant' ? (
                    <>
                      <StreamingMessage
                        content={turn.content}
                        citations={turn.citations}
                        sources={turn.sources}
                        loadChunk={loadChunk}
                        documentsHref={`/projects/${projectId}/documents`}
                      />
                      {turn.citationWarning && (
                        <p className="mt-2 text-metadata text-warning">
                          Some citations in this answer could not be fully verified.
                        </p>
                      )}
                      {turn.pipeline === 'agent' && (
                        <p className="mt-2 text-metadata text-muted-foreground">
                          Answered by the multi-agent research pipeline — see the trace panel for
                          each step.
                        </p>
                      )}
                    </>
                  ) : (
                    turn.content
                  )}
                </div>
              ))
            )}

            {isSubmitting && (
              <div
                role="status"
                className="mr-auto max-w-[80%] rounded-control border-panel border-foreground bg-card px-4 py-3 text-small text-muted-foreground"
              >
                {describeProgress(progress ?? { stage: '', sourceCount: null })}
              </div>
            )}

            {error && (
              <Alert variant="destructive" className="flex-col items-start gap-3">
                <span>{error}</span>
                {failedQuestion && (
                  <Button type="button" variant="outline" size="sm" onClick={handleRetry}>
                    <RotateCcw className="size-4" aria-hidden />
                    Try again
                  </Button>
                )}
              </Alert>
            )}

            <div ref={bottomRef} />
          </div>
        </div>

        <form onSubmit={handleSubmit} className="flex flex-col gap-3 border-t-divider p-4 lg:p-6">
          <ChatFilters
            documents={documents}
            value={filters}
            onChange={setFilters}
            disabled={isSubmitting}
          />
          <div className="mx-auto flex w-full max-w-prose items-center gap-2">
            <Input
              value={draft}
              onChange={(event) => setDraft(event.target.value)}
              placeholder="Ask a question about your research…"
              aria-label="Research question"
              maxLength={4000}
              disabled={isSubmitting}
            />
            <Button
              type="submit"
              disabled={draft.trim().length === 0 || isSubmitting || rangeInvalid}
            >
              Send
            </Button>
          </div>
        </form>
      </div>

      <TracePanel projectId={projectId} runId={activeRunId} />
    </div>
  );
}
