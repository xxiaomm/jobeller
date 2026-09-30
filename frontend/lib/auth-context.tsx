"use client";

import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useRef,
  useState,
} from "react";

import { apiFetch } from "@/lib/api";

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

export function AuthProvider({ children }: { children: React.ReactNode }) {
  const [token, setToken] = useState<string | null>(null);
  const [user, setUser] = useState<User | null>(null);
  const [isLoading, setIsLoading] = useState(true);
  const refreshInFlight = useRef<Promise<boolean> | null>(null);
  const sessionGeneration = useRef(0);

  const clearSession = useCallback(() => {
    setToken(null);
    setUser(null);
  }, []);

  const establishSession = useCallback(async (newToken: string, generation: number) => {
    const response = await apiFetch("/api/auth/me", { token: newToken });
    const currentUser = await response.json();
    if (sessionGeneration.current !== generation) return false;
    setToken(newToken);
    setUser(currentUser);
    return true;
  }, []);

  const refreshSession = useCallback(() => {
    if (refreshInFlight.current) return refreshInFlight.current;

    const generation = sessionGeneration.current;
    const request = (async () => {
      setIsLoading(true);
      try {
        const response = await apiFetch("/api/auth/refresh", { method: "POST" });
        const data = await response.json();
        return await establishSession(data.access_token, generation);
      } catch {
        if (sessionGeneration.current === generation) clearSession();
        return false;
      } finally {
        if (sessionGeneration.current === generation) setIsLoading(false);
        refreshInFlight.current = null;
      }
    })();
    refreshInFlight.current = request;
    return request;
  }, [clearSession, establishSession]);

  useEffect(() => {
    void refreshSession();
  }, [refreshSession]);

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
    clearSession();
    setIsLoading(false);
    try {
      await apiFetch("/api/auth/logout", { method: "POST" });
    } catch {
      // Local auth state is still cleared if the server is temporarily unreachable.
    }
  }, [clearSession]);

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
