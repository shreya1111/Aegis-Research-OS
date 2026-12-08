'use client';

import { useState } from 'react';

import { ApiError } from '@/lib/api/client';
import { updateProject, type UpdateProjectPayload } from '@/lib/api/projects';
import { useAuth } from '@/lib/auth/auth-context';
import { PROJECT_DESCRIPTION_MAX, PROJECT_TITLE_MAX } from '@/lib/projects/limits';
import { useToast } from '@/lib/toast/toast-context';
import type { Project } from '@/types/api';

import { Alert } from '@/components/ui/alert';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { Textarea } from '@/components/ui/textarea';

export interface EditProjectFormProps {
  project: Project;
  onSaved: (project: Project) => void;
  onCancel: () => void;
}

/**
 * Rename a project or change its description. Only the owner sees this; the API
 * enforces the same rule. Only fields that changed are sent, and emptying the
 * description clears it.
 */
export function EditProjectForm({
  project,
  onSaved,
  onCancel,
}: EditProjectFormProps): React.JSX.Element {
  const { getValidAccessToken } = useAuth();
  const { notify } = useToast();
  const [title, setTitle] = useState(project.title);
  const [description, setDescription] = useState(project.description ?? '');
  const [error, setError] = useState<string | null>(null);
  const [isSaving, setIsSaving] = useState(false);

  const trimmedTitle = title.trim();
  const trimmedDescription = description.trim();

  const changes: UpdateProjectPayload = {};
  if (trimmedTitle !== project.title) changes.title = trimmedTitle;
  if (trimmedDescription !== (project.description ?? '')) {
    changes.description = trimmedDescription === '' ? null : trimmedDescription;
  }
  const hasChanges = Object.keys(changes).length > 0;

  async function handleSubmit(event: React.FormEvent<HTMLFormElement>): Promise<void> {
    event.preventDefault();
    if (!hasChanges || trimmedTitle === '') return;

    setError(null);
    setIsSaving(true);
    try {
      const token = await getValidAccessToken();
      if (!token) {
        setError('Your session has expired. Please sign in again.');
        return;
      }
      const saved = await updateProject(token, project.id, changes);
      notify('success', 'Project updated.');
      onSaved(saved);
    } catch (caught) {
      const message = caught instanceof ApiError ? caught.message : 'Could not update the project.';
      setError(message);
      notify('error', message);
    } finally {
      setIsSaving(false);
    }
  }

  return (
    <form onSubmit={handleSubmit} className="flex flex-col gap-4" noValidate>
      {error && <Alert variant="destructive">{error}</Alert>}

      <div className="flex flex-col gap-2">
        <Label htmlFor="edit-project-title">Title</Label>
        <Input
          id="edit-project-title"
          required
          maxLength={PROJECT_TITLE_MAX}
          value={title}
          onChange={(event) => setTitle(event.target.value)}
        />
      </div>

      <div className="flex flex-col gap-2">
        <Label htmlFor="edit-project-description">Description</Label>
        <Textarea
          id="edit-project-description"
          rows={4}
          maxLength={PROJECT_DESCRIPTION_MAX}
          value={description}
          onChange={(event) => setDescription(event.target.value)}
        />
        <p className="text-metadata text-muted-foreground">
          {description.length} / {PROJECT_DESCRIPTION_MAX}
        </p>
      </div>

      <div className="flex justify-end gap-2">
        <Button type="button" variant="outline" disabled={isSaving} onClick={onCancel}>
          Cancel
        </Button>
        <Button type="submit" disabled={isSaving || !hasChanges || trimmedTitle === ''}>
          {isSaving ? 'Saving…' : 'Save changes'}
        </Button>
      </div>
    </form>
  );
}
