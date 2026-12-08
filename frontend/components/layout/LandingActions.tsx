'use client';

import Link from 'next/link';

import { useAuth } from '@/lib/auth/auth-context';

import { Button } from '@/components/ui/button';

export type LandingPlacement = 'header' | 'hero' | 'closing';

/**
 * The landing page's calls to action. A signed-in visitor is offered the
 * dashboard instead of "Create account", which would only bounce them there.
 *
 * The page is rendered on the server, so this is the one client piece: it reads
 * the session in the browser and swaps the buttons once it is known.
 */
export function LandingActions({ placement }: { placement: LandingPlacement }): React.JSX.Element {
  const { user } = useAuth();

  if (user) {
    return (
      <Button
        asChild
        size={placement === 'header' ? 'sm' : 'lg'}
        variant={placement === 'header' ? 'primary' : 'contrast'}
      >
        <Link href="/dashboard">
          {placement === 'header' ? 'Dashboard' : 'Open your dashboard'}
        </Link>
      </Button>
    );
  }

  if (placement === 'header') {
    return (
      <>
        <Button asChild variant="ghost" size="sm">
          <Link href="/login">Sign in</Link>
        </Button>
        <Button asChild size="sm">
          <Link href="/register">Get started</Link>
        </Button>
      </>
    );
  }

  if (placement === 'hero') {
    return (
      <>
        <Button asChild size="lg" variant="contrast">
          <Link href="/register">Create account</Link>
        </Button>
        <Button asChild variant="outline" size="lg">
          <Link href="/login">Sign in</Link>
        </Button>
      </>
    );
  }

  return (
    <Button asChild size="lg" variant="contrast">
      <Link href="/register">Get started</Link>
    </Button>
  );
}
