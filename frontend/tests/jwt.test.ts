import { describe, expect, it } from 'vitest';

import { isTokenExpired, readTokenExpiry } from '@/lib/auth/jwt';

function jwt(payload: object): string {
  const encode = (value: object): string =>
    btoa(JSON.stringify(value)).replace(/=+$/, '').replace(/\+/g, '-').replace(/\//g, '_');
  return `${encode({ alg: 'none' })}.${encode(payload)}.sig`;
}

const NOW = Date.UTC(2026, 0, 1, 12, 0, 0);
const nowSeconds = NOW / 1000;

describe('readTokenExpiry', () => {
  it('reads the exp claim', () => {
    expect(readTokenExpiry(jwt({ exp: 1234567890 }))).toBe(1234567890);
  });

  it('returns null for anything that is not a readable JWT', () => {
    expect(readTokenExpiry('not-a-jwt')).toBeNull();
    expect(readTokenExpiry('a.!!!.c')).toBeNull();
    expect(readTokenExpiry(jwt({ sub: 'x' }))).toBeNull();
    expect(readTokenExpiry(jwt({ exp: 'soon' }))).toBeNull();
  });
});

describe('isTokenExpired', () => {
  it('is false well before expiry', () => {
    expect(isTokenExpired(jwt({ exp: nowSeconds + 600 }), NOW)).toBe(false);
  });

  it('is true once expired', () => {
    expect(isTokenExpired(jwt({ exp: nowSeconds - 1 }), NOW)).toBe(true);
  });

  it('treats a token about to expire as expired, so it is refreshed before use', () => {
    expect(isTokenExpired(jwt({ exp: nowSeconds + 10 }), NOW)).toBe(true);
  });

  it('treats an unreadable token as expired', () => {
    expect(isTokenExpired('garbage', NOW)).toBe(true);
  });
});
