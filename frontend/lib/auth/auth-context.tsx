'use client';

import { createContext, useCallback, useContext, useEffect, useMemo, useState } from 'react';

import {
  fetchCurrentUser,
  login as loginRequest,
  logout as logoutRequest,
  refreshAccessToken,
  register as registerRequest,
} from '@/lib/api/auth';
import { ApiError } from '@/lib/api/client';
import { isTokenExpired } from '@/lib/auth/jwt';
import {
  clearStoredTokens,
  readStoredTokens,
  writeStoredTokens,
  type StoredTokens,
} from '@/lib/auth/token-storage';
import type { UserProfile } from '@/types/api';

export interface AuthContextValue {
  /** The authenticated user, or `null` once the initial check has settled. */
  user: UserProfile | null;
  /** `true` while the initial session check (or a login/register call) is in flight. */
  isLoading: boolean;
  login: (email: string, password: string) => Promise<void>;
  register: (email: string, password: string, name: string) => Promise<void>;
  logout: () => Promise<void>;
  /** Read the current access token, refreshing it first if it has expired. */
  getValidAccessToken: () => Promise<string | null>;
}

const AuthContext = createContext<AuthContextValue | null>(null);

/**
 * The refresh currently in flight, shared by every caller.
 *
 * The server rotates refresh tokens: each one works once. Two overlapping
 * refreshes with the same token would make the second look like token reuse
 * and sign the user out, so concurrent callers must wait on one request.
 */
let refreshInFlight: Promise<StoredTokens | null> | null = null;

/**
 * Exchange the stored refresh token for a new pair and store it.
 *
 * Resolves `null` when the session is over (no tokens, or the refresh token was
 * rejected, in which case stored tokens are cleared). Other failures, such as a
 * network error, are rethrown so a flaky connection does not sign the user out.
 */
function refreshStoredTokens(): Promise<StoredTokens | null> {
  if (refreshInFlight) {
    return refreshInFlight;
  }

  refreshInFlight = (async () => {
    const stored = readStoredTokens();
    if (!stored) {
      return null;
    }

    try {
      const pair = await refreshAccessToken(stored.refreshToken);
      const next = { accessToken: pair.access_token, refreshToken: pair.refresh_token };
      writeStoredTokens(next);
      return next;
    } catch (error) {
      if (!(error instanceof ApiError) || error.code !== 'UNAUTHENTICATED') {
        throw error;
      }
      // Another tab may have rotated the token first, which spends ours. If it
      // left a usable session in storage, adopt that instead of signing out.
      const latest = readStoredTokens();
      if (
        latest &&
        latest.refreshToken !== stored.refreshToken &&
        !isTokenExpired(latest.accessToken)
      ) {
        return latest;
      }
      clearStoredTokens();
      return null;
    }
  })().finally(() => {
    refreshInFlight = null;
  });

  return refreshInFlight;
}

/**
 * Resolve the current user for the stored tokens, refreshing once if the access
 * token has expired (design §9.2, "refresh interceptor").
 */
async function resolveSession(): Promise<UserProfile | null> {
  const stored = readStoredTokens();
  if (!stored) {
    return null;
  }

  if (!isTokenExpired(stored.accessToken)) {
    try {
      return await fetchCurrentUser(stored.accessToken);
    } catch (error) {
      if (!(error instanceof ApiError) || error.code !== 'UNAUTHENTICATED') {
        throw error;
      }
    }
  }

  const refreshed = await refreshStoredTokens();
  return refreshed ? fetchCurrentUser(refreshed.accessToken) : null;
}

export function AuthProvider({ children }: { children: React.ReactNode }): React.JSX.Element {
  const [user, setUser] = useState<UserProfile | null>(null);
  const [isLoading, setIsLoading] = useState(true);

  useEffect(() => {
    let isMounted = true;

    resolveSession()
      .then((profile) => {
        if (isMounted) setUser(profile);
      })
      .catch(() => {
        // The server could not be reached. Stored tokens are kept so the next
        // load can retry; for now the user simply is not signed in.
        if (isMounted) setUser(null);
      })
      .finally(() => {
        if (isMounted) setIsLoading(false);
      });

    return () => {
      isMounted = false;
    };
  }, []);

  const login = useCallback(async (email: string, password: string) => {
    setIsLoading(true);
    try {
      const tokens = await loginRequest({ email, password });
      writeStoredTokens({ accessToken: tokens.access_token, refreshToken: tokens.refresh_token });
      const profile = await fetchCurrentUser(tokens.access_token);
      setUser(profile);
    } finally {
      setIsLoading(false);
    }
  }, []);

  const register = useCallback(
    async (email: string, password: string, name: string) => {
      setIsLoading(true);
      try {
        await registerRequest({ email, password, name });
        await login(email, password);
      } finally {
        setIsLoading(false);
      }
    },
    [login],
  );

  const logout = useCallback(async () => {
    const stored = readStoredTokens();
    if (stored) {
      try {
        // Both tokens are revoked server-side, so a copied refresh token
        // cannot outlive the sign-out.
        await logoutRequest(stored.accessToken, stored.refreshToken);
      } catch {
        // Logout is best-effort: the client clears local state regardless, so
        // a transient network failure never traps the user in a signed-in UI.
      }
    }
    clearStoredTokens();
    setUser(null);
  }, []);

  const getValidAccessToken = useCallback(async (): Promise<string | null> => {
    const stored = readStoredTokens();
    if (!stored) {
      return null;
    }
    // The expiry is read from the token itself, so a valid token costs no
    // network call. A token the server has since revoked fails on first use
    // with UNAUTHENTICATED, like any other expired session.
    if (!isTokenExpired(stored.accessToken)) {
      return stored.accessToken;
    }

    const refreshed = await refreshStoredTokens();
    if (!refreshed) {
      setUser(null);
      return null;
    }
    return refreshed.accessToken;
  }, []);

  const value = useMemo<AuthContextValue>(
    () => ({ user, isLoading, login, register, logout, getValidAccessToken }),
    [user, isLoading, login, register, logout, getValidAccessToken],
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth(): AuthContextValue {
  const context = useContext(AuthContext);
  if (!context) {
    throw new Error('useAuth must be used within an AuthProvider.');
  }
  return context;
}
