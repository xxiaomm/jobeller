"use client";

import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useRef,
  useState,
} from "react";

import { apiFetch, isAuthenticationError } from "@/lib/api";
import { createLogoutChannel, withSessionLock } from "@/lib/session-coordination";

type User = {
  id: number;
  email: string;
  full_name: string | null;
  created_at: string;
  auth_provider: "google" | "email" | "email+google";
  email_verified: boolean;
  google_linked: boolean;
  password_enabled: boolean;
};

type AuthContextValue = {
  token: string | null;
  user: User | null;
  isLoading: boolean;
  login: (token: string) => Promise<void>;
  refreshSession: () => Promise<boolean>;
  logout: () => Promise<void>;
};

const AuthContext = createContext<AuthContextValue | null>(null);
const ACCESS_TOKEN_REFRESH_INTERVAL_MS = 10 * 60 * 1000;
const SESSION_RETRY_INITIAL_MS = 2_000;
const SESSION_RETRY_MAX_MS = 30_000;

export function AuthProvider({ children }: { children: React.ReactNode }) {
  const [token, setToken] = useState<string | null>(null);
  const [user, setUser] = useState<User | null>(null);
  const [isLoading, setIsLoading] = useState(true);
  const refreshInFlight = useRef<Promise<boolean> | null>(null);
  const sessionGeneration = useRef(0);
  const sessionRefreshEnabled = useRef(true);
  const hasAuthenticatedSession = useRef(false);
  const retryAttempt = useRef(0);
  const retryTimeout = useRef<number | null>(null);
  const retryRefresh = useRef<() => void>(() => undefined);
  const logoutChannel = useRef<ReturnType<typeof createLogoutChannel> | null>(null);

  const clearSession = useCallback(() => {
    sessionRefreshEnabled.current = false;
    hasAuthenticatedSession.current = false;
    setToken(null);
    setUser(null);
  }, []);

  const cancelRetry = useCallback(() => {
    retryAttempt.current = 0;
    if (retryTimeout.current !== null) {
      window.clearTimeout(retryTimeout.current);
      retryTimeout.current = null;
    }
  }, []);

  const scheduleRetry = useCallback(() => {
    if (retryTimeout.current !== null) return;
    const delay = Math.min(
      SESSION_RETRY_MAX_MS,
      SESSION_RETRY_INITIAL_MS * 2 ** retryAttempt.current,
    );
    retryAttempt.current += 1;
    retryTimeout.current = window.setTimeout(() => {
      retryTimeout.current = null;
      retryRefresh.current();
    }, delay);
  }, []);

  const establishSession = useCallback(async (newToken: string, generation: number) => {
    const response = await apiFetch("/api/auth/me", { token: newToken });
    const currentUser = await response.json();
    if (sessionGeneration.current !== generation) return false;
    sessionRefreshEnabled.current = true;
    hasAuthenticatedSession.current = true;
    setToken(newToken);
    setUser(currentUser);
    return true;
  }, []);

  const refreshSession = useCallback(() => {
    if (!sessionRefreshEnabled.current) return Promise.resolve(false);
    if (refreshInFlight.current) return refreshInFlight.current;

    const generation = sessionGeneration.current;
    const request = (async () => {
      setIsLoading(true);
      let finishLoading = true;
      try {
        const data = await withSessionLock(async () => {
          // A queued tab may have logged out while another tab held the lock.
          if (sessionGeneration.current !== generation || !sessionRefreshEnabled.current) return null;
          const response = await apiFetch("/api/auth/refresh", {
            method: "POST", signal: AbortSignal.timeout(15_000),
          });
          return response.json();
        });
        if (!data) return false;
        const established = await establishSession(data.access_token, generation);
        if (established) cancelRetry();
        return established;
      } catch (error) {
        if (sessionGeneration.current !== generation) return false;
        if (isAuthenticationError(error)) {
          cancelRetry();
          clearSession();
        } else {
          finishLoading = hasAuthenticatedSession.current;
          scheduleRetry();
        }
        return false;
      } finally {
        if (sessionGeneration.current === generation && finishLoading) {
          setIsLoading(false);
        }
        refreshInFlight.current = null;
      }
    })();
    refreshInFlight.current = request;
    return request;
  }, [cancelRetry, clearSession, establishSession, scheduleRetry]);

  useEffect(() => {
    retryRefresh.current = () => {
      void refreshSession();
    };
  }, [refreshSession]);

  useEffect(() => {
    const channel = createLogoutChannel(() => {
      sessionGeneration.current += 1;
      cancelRetry();
      clearSession();
      setIsLoading(false);
    });
    logoutChannel.current = channel;
    return () => {
      channel.close();
      logoutChannel.current = null;
    };
  }, [cancelRetry, clearSession]);

  useEffect(() => {
    void refreshSession();
    return cancelRetry;
  }, [cancelRetry, refreshSession]);

  useEffect(() => {
    const handleOnline = () => {
      cancelRetry();
      void refreshSession();
    };
    window.addEventListener("online", handleOnline);
    return () => window.removeEventListener("online", handleOnline);
  }, [cancelRetry, refreshSession]);

  useEffect(() => {
    if (!token) return;
    const timeout = window.setTimeout(() => {
      void refreshSession();
    }, ACCESS_TOKEN_REFRESH_INTERVAL_MS);
    return () => window.clearTimeout(timeout);
  }, [token, refreshSession]);

  const login = useCallback(
    async (newToken: string) => {
      const generation = ++sessionGeneration.current;
      sessionRefreshEnabled.current = true;
      setIsLoading(true);
      try {
        await establishSession(newToken, generation);
      } finally {
        if (sessionGeneration.current === generation) setIsLoading(false);
      }
    },
    [establishSession],
  );

  const logout = useCallback(async () => {
    sessionGeneration.current += 1;
    cancelRetry();
    clearSession();
    setIsLoading(false);
    logoutChannel.current?.notifyLogout();
    try {
      await withSessionLock(() => apiFetch("/api/auth/logout", {
        method: "POST", signal: AbortSignal.timeout(15_000),
      }));
    } catch {
      // Local auth state is still cleared if the server is temporarily unreachable.
    }
  }, [cancelRetry, clearSession]);

  return (
    <AuthContext.Provider
      value={{ token, user, isLoading, login, refreshSession, logout }}
    >
      {children}
    </AuthContext.Provider>
  );
}

export function useAuth(): AuthContextValue {
  const context = useContext(AuthContext);
  if (!context) throw new Error("useAuth must be used within an AuthProvider");
  return context;
}
