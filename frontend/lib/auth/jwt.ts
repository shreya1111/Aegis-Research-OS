/**
 * Read a JWT's expiry without verifying it.
 *
 * Verification is the server's job. The client only needs to know whether its
 * access token is probably still good, so it can skip a round trip before each
 * request and refresh ahead of time instead.
 */

/** Seconds of margin so a token is refreshed just before it would fail in flight. */
const EXPIRY_SKEW_SECONDS = 30;

/** The token's `exp` claim in seconds since the epoch, or `null` if unreadable. */
export function readTokenExpiry(token: string): number | null {
  const payload = token.split('.')[1];
  if (!payload) return null;

  try {
    const base64 = payload.replace(/-/g, '+').replace(/_/g, '/');
    const padded = base64.padEnd(base64.length + ((4 - (base64.length % 4)) % 4), '=');
    const claims = JSON.parse(atob(padded)) as { exp?: unknown };
    return typeof claims.exp === 'number' ? claims.exp : null;
  } catch {
    return null;
  }
}

/** `true` when the token is expired, about to expire, or cannot be read. */
export function isTokenExpired(token: string, nowMs: number = Date.now()): boolean {
  const expiry = readTokenExpiry(token);
  return expiry === null || expiry * 1000 - EXPIRY_SKEW_SECONDS * 1000 <= nowMs;
}
