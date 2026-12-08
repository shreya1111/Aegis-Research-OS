import { act, renderHook, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { AuthProvider, useAuth } from '@/lib/auth/auth-context';
import { config } from '@/lib/config';

function jsonResponse(body: unknown, init: ResponseInit = {}): Response {
  return new Response(JSON.stringify(body), {
    status: init.status ?? 200,
    headers: { 'Content-Type': 'application/json', ...(init.headers ?? {}) },
  });
}

/** An unsigned JWT whose only meaningful claim is `exp`. */
function jwt(expiresInSeconds: number, tag = 'a'): string {
  const encode = (value: object): string =>
    btoa(JSON.stringify(value)).replace(/=+$/, '').replace(/\+/g, '-').replace(/\//g, '_');
  const exp = Math.floor(Date.now() / 1000) + expiresInSeconds;
  return `${encode({ alg: 'none' })}.${encode({ exp, tag })}.sig`;
}

const unauthenticated = (): Response =>
  jsonResponse(
    { success: false, data: null, error: { code: 'UNAUTHENTICATED', message: 'x' } },
    { status: 401 },
  );

const apiBase = `${config.apiBaseUrl}${config.apiVersionPrefix}`;
const profile = {
  id: 'user-1',
  email: 'alice@example.com',
  name: 'Alice',
  created_at: '2026-01-01T00:00:00Z',
};

function store(accessToken: string, refreshToken: string): void {
  window.localStorage.setItem('aegis.auth.access_token', accessToken);
  window.localStorage.setItem('aegis.auth.refresh_token', refreshToken);
}

beforeEach(() => {
  window.localStorage.clear();
});

afterEach(() => {
  vi.unstubAllGlobals();
  window.localStorage.clear();
});

describe('AuthProvider', () => {
  it('starts with no user and stops loading when no tokens are stored', async () => {
    vi.stubGlobal('fetch', vi.fn());

    const { result } = renderHook(() => useAuth(), { wrapper: AuthProvider });
    await waitFor(() => expect(result.current.isLoading).toBe(false));

    expect(result.current.user).toBeNull();
  });

  it('logs in, stores tokens, and exposes the user', async () => {
    const fetchMock = vi.fn((url: string) => {
      if (url === `${apiBase}/auth/login`) {
        return Promise.resolve(
          jsonResponse({
            success: true,
            data: { access_token: 'access-1', refresh_token: 'refresh-1', token_type: 'bearer' },
            error: null,
          }),
        );
      }
      if (url === `${apiBase}/auth/me`) {
        return Promise.resolve(jsonResponse({ success: true, data: profile, error: null }));
      }
      throw new Error(`unexpected fetch: ${url}`);
    });
    vi.stubGlobal('fetch', fetchMock);

    const { result } = renderHook(() => useAuth(), { wrapper: AuthProvider });
    await waitFor(() => expect(result.current.isLoading).toBe(false));

    await act(async () => {
      await result.current.login('alice@example.com', 'correct-horse');
    });

    expect(result.current.user).toEqual(profile);
    expect(window.localStorage.getItem('aegis.auth.access_token')).toBe('access-1');
    expect(window.localStorage.getItem('aegis.auth.refresh_token')).toBe('refresh-1');
  });

  it('restores a session from stored tokens on mount', async () => {
    store(jwt(600), 'refresh-1');
    vi.stubGlobal(
      'fetch',
      vi.fn(() => Promise.resolve(jsonResponse({ success: true, data: profile, error: null }))),
    );

    const { result } = renderHook(() => useAuth(), { wrapper: AuthProvider });

    await waitFor(() => expect(result.current.user).toEqual(profile));
  });

  it('refreshes an expired access token during session restore and stores the rotated pair', async () => {
    const fresh = jwt(600, 'fresh');
    store(jwt(-60), 'refresh-1');
    const fetchMock = vi.fn((url: string, init?: RequestInit) => {
      if (url === `${apiBase}/auth/refresh`) {
        expect(JSON.parse(init?.body as string)).toEqual({ refresh_token: 'refresh-1' });
        return Promise.resolve(
          jsonResponse({
            success: true,
            data: { access_token: fresh, refresh_token: 'refresh-2', token_type: 'bearer' },
            error: null,
          }),
        );
      }
      if (url === `${apiBase}/auth/me`) {
        expect(new Headers(init?.headers).get('Authorization')).toBe(`Bearer ${fresh}`);
        return Promise.resolve(jsonResponse({ success: true, data: profile, error: null }));
      }
      throw new Error(`unexpected fetch: ${url}`);
    });
    vi.stubGlobal('fetch', fetchMock);

    const { result } = renderHook(() => useAuth(), { wrapper: AuthProvider });

    await waitFor(() => expect(result.current.user).toEqual(profile));
    expect(window.localStorage.getItem('aegis.auth.access_token')).toBe(fresh);
    expect(window.localStorage.getItem('aegis.auth.refresh_token')).toBe('refresh-2');
  });

  it('clears stored tokens when the refresh token is also invalid', async () => {
    store(jwt(-60), 'expired-refresh');
    vi.stubGlobal(
      'fetch',
      vi.fn(() => Promise.resolve(unauthenticated())),
    );

    const { result } = renderHook(() => useAuth(), { wrapper: AuthProvider });

    await waitFor(() => expect(result.current.isLoading).toBe(false));
    expect(result.current.user).toBeNull();
    expect(window.localStorage.getItem('aegis.auth.access_token')).toBeNull();
    expect(window.localStorage.getItem('aegis.auth.refresh_token')).toBeNull();
  });

  it('keeps stored tokens when the server cannot be reached on mount', async () => {
    store(jwt(600), 'refresh-1');
    vi.stubGlobal(
      'fetch',
      vi.fn(() => Promise.reject(new TypeError('network down'))),
    );

    const { result } = renderHook(() => useAuth(), { wrapper: AuthProvider });

    await waitFor(() => expect(result.current.isLoading).toBe(false));
    expect(result.current.user).toBeNull();
    expect(window.localStorage.getItem('aegis.auth.refresh_token')).toBe('refresh-1');
  });

  it('logout revokes both tokens, then clears the user and stored tokens', async () => {
    const access = jwt(600);
    store(access, 'refresh-1');
    const fetchMock = vi.fn((url: string, init?: RequestInit) => {
      if (url === `${apiBase}/auth/logout`) {
        expect(new Headers(init?.headers).get('Authorization')).toBe(`Bearer ${access}`);
        expect(JSON.parse(init?.body as string)).toEqual({ refresh_token: 'refresh-1' });
        return Promise.resolve(jsonResponse({ success: true, data: null, error: null }));
      }
      return Promise.resolve(jsonResponse({ success: true, data: profile, error: null }));
    });
    vi.stubGlobal('fetch', fetchMock);

    const { result } = renderHook(() => useAuth(), { wrapper: AuthProvider });
    await waitFor(() => expect(result.current.user).toEqual(profile));

    await act(async () => {
      await result.current.logout();
    });

    expect(fetchMock).toHaveBeenCalledWith(`${apiBase}/auth/logout`, expect.anything());
    expect(result.current.user).toBeNull();
    expect(window.localStorage.getItem('aegis.auth.access_token')).toBeNull();
  });

  it('logout still signs out locally when the server is unreachable', async () => {
    store(jwt(600), 'refresh-1');
    vi.stubGlobal(
      'fetch',
      vi.fn((url: string) =>
        url === `${apiBase}/auth/logout`
          ? Promise.reject(new TypeError('network down'))
          : Promise.resolve(jsonResponse({ success: true, data: profile, error: null })),
      ),
    );

    const { result } = renderHook(() => useAuth(), { wrapper: AuthProvider });
    await waitFor(() => expect(result.current.user).toEqual(profile));

    await act(async () => {
      await result.current.logout();
    });

    expect(result.current.user).toBeNull();
    expect(window.localStorage.getItem('aegis.auth.refresh_token')).toBeNull();
  });

  it('useAuth throws when used outside an AuthProvider', () => {
    // React logs the thrown error to console.error even when the test catches
    // it; suppressed here so the expected failure does not pollute test output.
    const consoleError = vi.spyOn(console, 'error').mockImplementation(() => {});

    expect(() => renderHook(() => useAuth())).toThrow(
      'useAuth must be used within an AuthProvider.',
    );

    consoleError.mockRestore();
  });
});

describe('getValidAccessToken', () => {
  async function mountSettled(): Promise<
    ReturnType<typeof renderHook<ReturnType<typeof useAuth>, unknown>>
  > {
    const rendered = renderHook(() => useAuth(), { wrapper: AuthProvider });
    await waitFor(() => expect(rendered.result.current.isLoading).toBe(false));
    return rendered;
  }

  it('returns null when nothing is stored', async () => {
    vi.stubGlobal('fetch', vi.fn());
    const { result } = await mountSettled();

    expect(await result.current.getValidAccessToken()).toBeNull();
  });

  it('returns a still-valid token without any network call', async () => {
    const access = jwt(600);
    store(access, 'refresh-1');
    const fetchMock = vi.fn(() =>
      Promise.resolve(jsonResponse({ success: true, data: profile, error: null })),
    );
    vi.stubGlobal('fetch', fetchMock);
    const { result } = await mountSettled();
    fetchMock.mockClear();

    expect(await result.current.getValidAccessToken()).toBe(access);
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('refreshes an expired token once even when several callers ask at the same time', async () => {
    store(jwt(600), 'refresh-1');
    const fresh = jwt(600, 'fresh');
    let refreshCalls = 0;
    const fetchMock = vi.fn((url: string) => {
      if (url === `${apiBase}/auth/refresh`) {
        refreshCalls += 1;
        return new Promise<Response>((resolve) =>
          setTimeout(
            () =>
              resolve(
                jsonResponse({
                  success: true,
                  data: { access_token: fresh, refresh_token: 'refresh-2', token_type: 'bearer' },
                  error: null,
                }),
              ),
            10,
          ),
        );
      }
      return Promise.resolve(jsonResponse({ success: true, data: profile, error: null }));
    });
    vi.stubGlobal('fetch', fetchMock);
    const { result } = await mountSettled();

    // The stored token expires after the session was restored.
    store(jwt(-60), 'refresh-1');
    const tokens = await Promise.all([
      result.current.getValidAccessToken(),
      result.current.getValidAccessToken(),
      result.current.getValidAccessToken(),
    ]);

    expect(refreshCalls).toBe(1);
    expect(tokens).toEqual([fresh, fresh, fresh]);
    expect(window.localStorage.getItem('aegis.auth.refresh_token')).toBe('refresh-2');
  });

  it('adopts a session another tab already rotated instead of signing out', async () => {
    store(jwt(600), 'refresh-1');
    const rotated = jwt(600, 'other-tab');
    const fetchMock = vi.fn((url: string) => {
      if (url === `${apiBase}/auth/refresh`) {
        // Another tab won the race: it stored new tokens, and ours is now spent.
        store(rotated, 'refresh-other');
        return Promise.resolve(unauthenticated());
      }
      return Promise.resolve(jsonResponse({ success: true, data: profile, error: null }));
    });
    vi.stubGlobal('fetch', fetchMock);
    const { result } = await mountSettled();

    store(jwt(-60), 'refresh-1');

    expect(await result.current.getValidAccessToken()).toBe(rotated);
    expect(result.current.user).toEqual(profile);
  });

  it('signs the user out when the refresh token is rejected', async () => {
    store(jwt(600), 'refresh-1');
    const fetchMock = vi.fn((url: string) =>
      url === `${apiBase}/auth/refresh`
        ? Promise.resolve(unauthenticated())
        : Promise.resolve(jsonResponse({ success: true, data: profile, error: null })),
    );
    vi.stubGlobal('fetch', fetchMock);
    const { result } = await mountSettled();

    store(jwt(-60), 'refresh-1');
    let token: string | null = 'unset';
    await act(async () => {
      token = await result.current.getValidAccessToken();
    });

    expect(token).toBeNull();
    expect(result.current.user).toBeNull();
    expect(window.localStorage.getItem('aegis.auth.refresh_token')).toBeNull();
  });
});
