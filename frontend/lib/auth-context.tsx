"use client";

import {
  createContext, useCallback, useContext, useEffect, useRef, useState,
} from "react";

import { apiFetch, googleLoginUrl, isAuthenticationError } from "@/lib/api";
import { LOGOUT_INTENT_KEY } from "@/lib/logout-intent";
import { createLogoutChannel } from "@/lib/session-coordination";
import { SessionChangedError, sessionLifecycle } from "@/lib/session-lifecycle";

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
  login: (email: string, password: string) => Promise<void>;
  beginGoogleLogin: () => Promise<void>;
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
  const [notice, setNotice] = useState<string | null>(null);
  const refreshInFlight = useRef<Promise<boolean> | null>(null);
  const sessionGeneration = useRef(0);
  const sessionRefreshEnabled = useRef(true);
  const hasAuthenticatedSession = useRef(false);
  const retryAttempt = useRef(0);
  const retryTimeout = useRef<number | null>(null);
  const retryRefresh = useRef<() => void>(() => undefined);
  const logoutChannel = useRef<ReturnType<typeof createLogoutChannel> | null>(null);
  const persistenceFailed = useRef(false);

  const clearSession = useCallback(() => {
    sessionRefreshEnabled.current = false;
    hasAuthenticatedSession.current = false;
    setToken(null);
    setUser(null);
  }, []);

  const updateLogoutNotice = useCallback(() => {
    const pending = sessionLifecycle.store.read()?.pending;
    setNotice(pending ? (persistenceFailed.current
      ? "Sign-out could not be saved. Reconnect to finish signing out before closing this page."
      : "You are signed out. Server sign-out will retry when the connection is restored.") : null);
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
    const delay = Math.min(SESSION_RETRY_MAX_MS, SESSION_RETRY_INITIAL_MS * 2 ** retryAttempt.current);
    retryAttempt.current += 1;
    retryTimeout.current = window.setTimeout(() => {
      retryTimeout.current = null;
      retryRefresh.current();
    }, delay);
  }, []);

  const refreshSession = useCallback(() => {
    const intent = sessionLifecycle.store.read();
    if (!sessionRefreshEnabled.current && !intent?.pending) return Promise.resolve(false);
    if (refreshInFlight.current) return refreshInFlight.current;
    if (intent) {
      clearSession();
      setIsLoading(false);
      updateLogoutNotice();
    }
    const generation = sessionGeneration.current;
    const request = (async () => {
      if (!intent) setIsLoading(true);
      let finishLoading = true;
      try {
        const newToken = await sessionLifecycle.refresh();
        if (sessionGeneration.current !== generation) return false;
        if (!newToken || sessionLifecycle.store.read()) {
          clearSession();
          cancelRetry();
          updateLogoutNotice();
          if (sessionLifecycle.store.read()?.pending) scheduleRetry();
          return false;
        }
        const response = await apiFetch("/api/auth/me", {
          token: newToken, signal: AbortSignal.timeout(15_000),
        });
        const currentUser = await response.json();
        if (sessionGeneration.current !== generation || sessionLifecycle.store.read()) return false;
        sessionRefreshEnabled.current = true;
        hasAuthenticatedSession.current = true;
        setToken(newToken);
        setUser(currentUser);
        cancelRetry();
        return true;
      } catch (error) {
        if (sessionGeneration.current !== generation) return false;
        if (sessionLifecycle.store.read()) {
          clearSession();
          updateLogoutNotice();
          if (sessionLifecycle.store.read()?.pending) scheduleRetry();
        } else if (isAuthenticationError(error)) {
          cancelRetry();
          clearSession();
        } else {
          finishLoading = hasAuthenticatedSession.current;
          scheduleRetry();
        }
        return false;
      } finally {
        if (sessionGeneration.current === generation && finishLoading) setIsLoading(false);
        refreshInFlight.current = null;
      }
    })();
    refreshInFlight.current = request;
    return request;
  }, [cancelRetry, clearSession, scheduleRetry, updateLogoutNotice]);

  useEffect(() => {
    retryRefresh.current = () => { void refreshSession(); };
  }, [refreshSession]);

  useEffect(() => {
    const afterCurrentRefresh = (operation: () => void) => {
      const pending = refreshInFlight.current;
      if (pending) void pending.then(operation);
      else operation();
    };
    const onLogout = () => {
      // An older broadcast can arrive after an explicit new login cleared the
      // marker. Persistent intent is authoritative, not message arrival order.
      if (!sessionLifecycle.store.read()) return;
      sessionGeneration.current += 1;
      cancelRetry();
      clearSession();
      setIsLoading(false);
      updateLogoutNotice();
      afterCurrentRefresh(() => {
        if (sessionLifecycle.store.read()?.pending) scheduleRetry();
      });
    };
    const onLogin = () => {
      if (sessionLifecycle.store.read()) return;
      sessionGeneration.current += 1;
      cancelRetry();
      sessionRefreshEnabled.current = true;
      afterCurrentRefresh(() => { void refreshSession(); });
    };
    const channel = createLogoutChannel(onLogout, onLogin);
    const onStorage = (event: StorageEvent) => {
      if (event.key !== LOGOUT_INTENT_KEY && event.key !== null) return;
      if (sessionLifecycle.store.read()) onLogout();
      else onLogin();
    };
    logoutChannel.current = channel;
    window.addEventListener("storage", onStorage);
    return () => {
      channel.close();
      logoutChannel.current = null;
      window.removeEventListener("storage", onStorage);
    };
  }, [cancelRetry, clearSession, refreshSession, scheduleRetry, updateLogoutNotice]);

  useEffect(() => {
    let active = true;
    queueMicrotask(() => { if (active) void refreshSession(); });
    return () => { active = false; cancelRetry(); };
  }, [cancelRetry, refreshSession]);

  useEffect(() => {
    const handleOnline = () => { cancelRetry(); void refreshSession(); };
    window.addEventListener("online", handleOnline);
    return () => window.removeEventListener("online", handleOnline);
  }, [cancelRetry, refreshSession]);

  useEffect(() => {
    if (!token) return;
    const timeout = window.setTimeout(() => { void refreshSession(); }, ACCESS_TOKEN_REFRESH_INTERVAL_MS);
    return () => window.clearTimeout(timeout);
  }, [token, refreshSession]);

  const login = useCallback(async (email: string, password: string) => {
    const generation = ++sessionGeneration.current;
    cancelRetry();
    sessionRefreshEnabled.current = false;
    setIsLoading(true);
    try {
      const result = await sessionLifecycle.signIn(async () => {
        const response = await apiFetch("/api/auth/login", {
          method: "POST", signal: AbortSignal.timeout(15_000),
          headers: { "Content-Type": "application/x-www-form-urlencoded" },
          body: new URLSearchParams({ username: email, password }),
        });
        const { access_token: newToken } = await response.json();
        const me = await apiFetch("/api/auth/me", { token: newToken, signal: AbortSignal.timeout(15_000) });
        return { token: newToken as string, user: await me.json() as User };
      });
      if (sessionGeneration.current !== generation || sessionLifecycle.store.read()) throw new SessionChangedError();
      sessionRefreshEnabled.current = true;
      hasAuthenticatedSession.current = true;
      persistenceFailed.current = false;
      setToken(result.token);
      setUser(result.user);
      setNotice(null);
      logoutChannel.current?.notifyLogin();
    } catch (error) {
      if (sessionLifecycle.store.read()) {
        clearSession();
        updateLogoutNotice();
        if (sessionLifecycle.store.read()?.pending) scheduleRetry();
      } else if (sessionGeneration.current === generation) {
        sessionRefreshEnabled.current = true;
      }
      throw error;
    } finally {
      if (sessionGeneration.current === generation) setIsLoading(false);
    }
  }, [cancelRetry, clearSession, scheduleRetry, updateLogoutNotice]);

  const beginGoogleLogin = useCallback(async () => {
    await sessionLifecycle.prepareGoogleLogin(() => { window.location.href = googleLoginUrl(); });
  }, []);

  const logout = useCallback(async () => {
    persistenceFailed.current = !sessionLifecycle.beginLogout(token);
    sessionGeneration.current += 1;
    cancelRetry();
    clearSession();
    setIsLoading(false);
    updateLogoutNotice();
    logoutChannel.current?.notifyLogout();
    try {
      await sessionLifecycle.flushLogout();
      updateLogoutNotice();
      if (sessionLifecycle.store.read()?.pending) scheduleRetry();
    } catch {
      updateLogoutNotice();
      scheduleRetry();
    }
  }, [token, cancelRetry, clearSession, scheduleRetry, updateLogoutNotice]);

  return (
    <AuthContext.Provider value={{ token, user, isLoading, login, beginGoogleLogin, refreshSession, logout }}>
      {notice && <p role="status" className="border-b border-amber-200 bg-amber-50 px-6 py-3 text-sm text-amber-900">{notice}</p>}
      {children}
    </AuthContext.Provider>
  );
}

export function useAuth(): AuthContextValue {
  const context = useContext(AuthContext);
  if (!context) throw new Error("useAuth must be used within an AuthProvider");
  return context;
}
