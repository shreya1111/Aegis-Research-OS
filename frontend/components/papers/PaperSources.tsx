'use client';

import { FileText, StickyNote } from 'lucide-react';
import { useState } from 'react';

import type { Document } from '@/types/api';
import type { PaperInputSource } from '@/types/paper';

import { Button } from '@/components/ui/button';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { Textarea } from '@/components/ui/textarea';

const NOTE_MAX_CHARS = 20000;

interface PaperSourcesProps {
  sources: PaperInputSource[];
  /** Every document in the project; only processed, not-yet-added ones are offered. */
  documents: Document[];
  canEdit: boolean;
  /** Disables adding while a job is running: the worker has already read the inputs. */
  locked: boolean;
  onAddDocument: (document: Document) => Promise<void>;
  onAddNote: (name: string, text: string) => Promise<void>;
}

export function PaperSources({
  sources,
  documents,
  canEdit,
  locked,
  onAddDocument,
  onAddNote,
}: PaperSourcesProps): React.JSX.Element {
  const [noteName, setNoteName] = useState('');
  const [noteText, setNoteText] = useState('');
  const [busy, setBusy] = useState(false);

  const added = new Set(sources.map((source) => source.source_id).filter(Boolean));
  const available = documents.filter((doc) => doc.status === 'ready' && !added.has(doc.id));
  const disabled = busy || locked;

  async function run(action: () => Promise<void>): Promise<boolean> {
    setBusy(true);
    try {
      await action();
      return true;
    } catch {
      return false; // the caller has already told the user
    } finally {
      setBusy(false);
    }
  }

  async function handleAddNote(event: React.FormEvent<HTMLFormElement>): Promise<void> {
    event.preventDefault();
    if (!noteName.trim() || !noteText.trim()) return;
    const ok = await run(() => onAddNote(noteName.trim(), noteText.trim()));
    if (ok) {
      setNoteName('');
      setNoteText('');
    }
  }

  return (
    <Card>
      <CardHeader>
        <CardTitle>Research materials</CardTitle>
        <CardDescription>
          The manuscript is written from these. Add documents from this project and your own notes,
          such as results and experiment logs.
        </CardDescription>
      </CardHeader>
      <CardContent className="flex flex-col gap-6">
        {sources.length === 0 ? (
          <p className="text-body-sm text-muted-foreground">Nothing added yet.</p>
        ) : (
          <ul className="flex flex-col gap-2">
            {sources.map((source) => {
              const Icon = source.source_type === 'document' ? FileText : StickyNote;
              return (
                <li key={source.id} className="text-body-sm flex items-center gap-2">
                  <Icon className="size-4 shrink-0 text-muted-foreground" aria-hidden />
                  <span className="min-w-0 truncate">{source.source_name}</span>
                  <span className="text-caption shrink-0 text-muted-foreground">
                    {source.source_type === 'document' ? 'Document' : 'Note'}
                  </span>
                </li>
              );
            })}
          </ul>
        )}

        {canEdit && locked && (
          <p className="text-caption text-muted-foreground">
            Materials are locked while a generation is running.
          </p>
        )}

        {canEdit && (
          <div className="flex flex-col gap-2">
            <Label htmlFor="paper-add-document">Add a project document</Label>
            <div className="flex gap-2">
              <select
                id="paper-add-document"
                className="h-12 min-w-0 flex-1 rounded-control border-panel border-input bg-card px-4 text-body font-reading disabled:cursor-not-allowed disabled:opacity-50"
                defaultValue=""
                disabled={disabled || available.length === 0}
                onChange={(event) => {
                  const doc = available.find((candidate) => candidate.id === event.target.value);
                  event.target.value = '';
                  if (doc) void run(() => onAddDocument(doc));
                }}
              >
                <option value="">
                  {available.length === 0
                    ? 'No processed documents to add'
                    : 'Choose a document to add…'}
                </option>
                {available.map((doc) => (
                  <option key={doc.id} value={doc.id}>
                    {doc.filename}
                  </option>
                ))}
              </select>
            </div>
          </div>
        )}

        {canEdit && (
          <form onSubmit={(event) => void handleAddNote(event)} className="flex flex-col gap-3">
            <Label htmlFor="paper-note-name">Add a note</Label>
            <Input
              id="paper-note-name"
              value={noteName}
              maxLength={200}
              onChange={(event) => setNoteName(event.target.value)}
              placeholder="Title, e.g. Experimental results"
              disabled={disabled}
            />
            <Textarea
              id="paper-note-text"
              aria-label="Note text"
              value={noteText}
              maxLength={NOTE_MAX_CHARS}
              onChange={(event) => setNoteText(event.target.value)}
              placeholder="Paste results, an experiment log, or anything the paper should draw on."
              disabled={disabled}
            />
            <Button
              type="submit"
              variant="outline"
              disabled={disabled || !noteName.trim() || !noteText.trim()}
              className="self-start"
            >
              {busy ? 'Adding…' : 'Add note'}
            </Button>
          </form>
        )}
      </CardContent>
    </Card>
  );
}
