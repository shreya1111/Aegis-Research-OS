import { render, screen } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { LandingActions } from '@/components/layout/LandingActions';

const auth = vi.hoisted(() => ({ user: null as { name: string } | null }));
vi.mock('@/lib/auth/auth-context', () => ({ useAuth: () => ({ user: auth.user }) }));

beforeEach(() => {
  auth.user = null;
});

describe('LandingActions', () => {
  it('offers sign in and sign up to a visitor in the header', () => {
    render(<LandingActions placement="header" />);

    expect(screen.getByRole('link', { name: 'Sign in' })).toHaveAttribute('href', '/login');
    expect(screen.getByRole('link', { name: 'Get started' })).toHaveAttribute('href', '/register');
    expect(screen.queryByRole('link', { name: /dashboard/i })).not.toBeInTheDocument();
  });

  it('offers account creation in the hero and a single call to action at the end', () => {
    const { unmount } = render(<LandingActions placement="hero" />);
    expect(screen.getByRole('link', { name: 'Create account' })).toBeInTheDocument();
    unmount();

    render(<LandingActions placement="closing" />);
    expect(screen.getAllByRole('link')).toHaveLength(1);
    expect(screen.getByRole('link', { name: 'Get started' })).toHaveAttribute('href', '/register');
  });

  it.each(['header', 'hero', 'closing'] as const)(
    'offers only the dashboard to a signed-in user in the %s',
    (placement) => {
      auth.user = { name: 'Alice' };

      render(<LandingActions placement={placement} />);

      const links = screen.getAllByRole('link');
      expect(links).toHaveLength(1);
      expect(links[0]).toHaveAttribute('href', '/dashboard');
    },
  );
});
