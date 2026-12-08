import { render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';

import { ProjectCard } from '@/components/projects/ProjectCard';

import { makeProject } from './project-fixtures';

describe('ProjectCard', () => {
  it('links to the project and shows its title and description', () => {
    render(<ProjectCard project={makeProject()} />);

    expect(screen.getByRole('link')).toHaveAttribute('href', '/projects/p1');
    expect(screen.getByText('Transformer efficiency')).toBeInTheDocument();
    expect(screen.getByText('A literature review.')).toBeInTheDocument();
  });

  it('shows the caller role so owned and shared projects are distinguishable', () => {
    const { rerender } = render(<ProjectCard project={makeProject({ role: 'owner' })} />);
    expect(screen.getByText('owner')).toBeInTheDocument();

    rerender(<ProjectCard project={makeProject({ role: 'viewer' })} />);
    expect(screen.getByText('viewer')).toBeInTheDocument();
  });

  it('shows no role badge when the role is unknown', () => {
    render(<ProjectCard project={makeProject({ role: null })} />);

    expect(screen.queryByText(/owner|editor|viewer/)).not.toBeInTheDocument();
  });

  it('falls back to a placeholder when there is no description', () => {
    render(<ProjectCard project={makeProject({ description: null })} />);

    expect(screen.getByText('No description yet.')).toBeInTheDocument();
  });
});
