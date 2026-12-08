import type { Project } from '@/types/api';

export function makeProject(overrides: Partial<Project> = {}): Project {
  return {
    id: 'p1',
    title: 'Transformer efficiency',
    description: 'A literature review.',
    created_at: '2026-01-05T00:00:00Z',
    role: 'owner',
    ...overrides,
  };
}
