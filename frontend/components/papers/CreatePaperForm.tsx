'use client';

import { useState } from 'react';

import {
  MANUSCRIPT_TYPES,
  PAPER_TEMPLATES,
  type ManuscriptType,
  type PaperCreateInput,
} from '@/types/paper';

import { Button } from '@/components/ui/button';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { Textarea } from '@/components/ui/textarea';

import { MANUSCRIPT_TYPE_LABELS, templateLabel } from './paper-labels';

const SELECT_CLASS =
  'h-12 w-full rounded-control border-panel border-input bg-card px-4 text-body font-reading disabled:cursor-not-allowed disabled:opacity-50';

interface CreatePaperFormProps {
  /** Resolves once the paper exists; rejects (and the form keeps its input) otherwise. */
  onCreate: (input: PaperCreateInput) => Promise<void>;
}

export function CreatePaperForm({ onCreate }: CreatePaperFormProps): React.JSX.Element {
  const [title, setTitle] = useState('');
  const [manuscriptType, setManuscriptType] = useState<ManuscriptType>('conference_paper');
  const [templateId, setTemplateId] = useState<string>(PAPER_TEMPLATES[0]);
  const [objective, setObjective] = useState('');
  const [methodology, setMethodology] = useState('');
  const [isSubmitting, setIsSubmitting] = useState(false);

  async function handleSubmit(event: React.FormEvent<HTMLFormElement>): Promise<void> {
    event.preventDefault();
    if (!title.trim()) return;

    setIsSubmitting(true);
    try {
      await onCreate({
        title: title.trim(),
        manuscript_type: manuscriptType,
        template_id: templateId,
        ...(objective.trim() ? { research_objective: objective.trim() } : {}),
        ...(methodology.trim() ? { methodology_summary: methodology.trim() } : {}),
      });
      setTitle('');
      setObjective('');
      setMethodology('');
    } catch {
      // The caller reports the error; keep what the user typed so they can retry.
    } finally {
      setIsSubmitting(false);
    }
  }

  return (
    <Card>
      <CardHeader>
        <CardTitle>New paper</CardTitle>
        <CardDescription>
          Start a draft. You add research materials and generate the manuscript on the next screen.
        </CardDescription>
      </CardHeader>
      <CardContent>
        <form onSubmit={(event) => void handleSubmit(event)} className="flex flex-col gap-5">
          <div className="flex flex-col gap-2">
            <Label htmlFor="paper-title">Title</Label>
            <Input
              id="paper-title"
              value={title}
              maxLength={500}
              onChange={(event) => setTitle(event.target.value)}
              placeholder="e.g. Hybrid retrieval for citation-grounded answers"
              disabled={isSubmitting}
              required
            />
          </div>

          <div className="grid gap-5 sm:grid-cols-2">
            <div className="flex flex-col gap-2">
              <Label htmlFor="paper-type">Type</Label>
              <select
                id="paper-type"
                className={SELECT_CLASS}
                value={manuscriptType}
                onChange={(event) => setManuscriptType(event.target.value as ManuscriptType)}
                disabled={isSubmitting}
              >
                {MANUSCRIPT_TYPES.map((type) => (
                  <option key={type} value={type}>
                    {MANUSCRIPT_TYPE_LABELS[type]}
                  </option>
                ))}
              </select>
            </div>
            <div className="flex flex-col gap-2">
              <Label htmlFor="paper-template">Template</Label>
              <select
                id="paper-template"
                className={SELECT_CLASS}
                value={templateId}
                onChange={(event) => setTemplateId(event.target.value)}
                disabled={isSubmitting}
              >
                {PAPER_TEMPLATES.map((template) => (
                  <option key={template} value={template}>
                    {templateLabel(template)}
                  </option>
                ))}
              </select>
            </div>
          </div>

          <div className="flex flex-col gap-2">
            <Label htmlFor="paper-objective">Research objective</Label>
            <Textarea
              id="paper-objective"
              value={objective}
              onChange={(event) => setObjective(event.target.value)}
              placeholder="What question does the paper answer, and why does it matter?"
              disabled={isSubmitting}
            />
          </div>

          <div className="flex flex-col gap-2">
            <Label htmlFor="paper-methodology">Methodology summary</Label>
            <Textarea
              id="paper-methodology"
              value={methodology}
              onChange={(event) => setMethodology(event.target.value)}
              placeholder="How was the work done? Data, models, evaluation."
              disabled={isSubmitting}
            />
          </div>

          <Button type="submit" disabled={isSubmitting || !title.trim()} className="w-full">
            {isSubmitting ? 'Creating…' : 'Create draft'}
          </Button>
        </form>
      </CardContent>
    </Card>
  );
}
