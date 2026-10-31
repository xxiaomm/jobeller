"use client";

import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useRef,
  useState,
} from "react";

import { addFavorite, fetchFavoriteJobs, removeFavorite } from "@/lib/api";
import { useAuth } from "@/lib/auth-context";

type FavoritesContextValue = {
  isLoading: boolean;
  isFavorited: (jobId: number) => boolean;
  isPending: (jobId: number) => boolean;
  errorFor: (jobId: number) => string | undefined;
  toggle: (jobId: number) => Promise<void>;
};

const FavoritesContext = createContext<FavoritesContextValue | null>(null);

export function FavoritesProvider({ children }: { children: React.ReactNode }) {
  const { token } = useAuth();
  const [favoriteIds, setFavoriteIds] = useState<Set<number>>(new Set());
  const [isLoading, setIsLoading] = useState(!!token);
  const [pendingIds, setPendingIds] = useState<Set<number>>(new Set());
  const [errors, setErrors] = useState<Map<number, string>>(new Map());
  const operations = useRef(new Map<number, object>());

  useEffect(() => {
    const activeOperations = operations.current;
    activeOperations.clear();
    let cancelled = false;
    queueMicrotask(() => {
      if (cancelled) return;
      setPendingIds(new Set());
      setErrors(new Map());
      if (!token) {
        setFavoriteIds(new Set());
        setIsLoading(false);
        return;
      }
      setIsLoading(true);
      void fetchFavoriteJobs(token)
        .then((jobs) => {
          if (!cancelled) setFavoriteIds(new Set(jobs.map((job) => job.id)));
        })
        .catch(() => {
          if (!cancelled) setFavoriteIds(new Set());
        })
        .finally(() => {
          if (!cancelled) setIsLoading(false);
        });
    });

    return () => {
      cancelled = true;
      activeOperations.clear();
    };
  }, [token]);

  const isFavorited = useCallback((jobId: number) => favoriteIds.has(jobId), [favoriteIds]);

  const toggle = useCallback(
    async (jobId: number) => {
      if (!token || isLoading || operations.current.has(jobId)) return;
      const operation = {};
      operations.current.set(jobId, operation);
      setPendingIds((prev) => new Set(prev).add(jobId));
      setErrors((prev) => {
        const next = new Map(prev);
        next.delete(jobId);
        return next;
      });
      const wasFavorited = favoriteIds.has(jobId);

      setFavoriteIds((prev) => {
        const next = new Set(prev);
        if (wasFavorited) next.delete(jobId);
        else next.add(jobId);
        return next;
      });

      try {
        if (wasFavorited) await removeFavorite(jobId, token);
        else await addFavorite(jobId, token);
      } catch {
        if (operations.current.get(jobId) !== operation) return;
        setFavoriteIds((prev) => {
          const next = new Set(prev);
          if (wasFavorited) next.add(jobId);
          else next.delete(jobId);
          return next;
        });
        setErrors((prev) => new Map(prev).set(jobId, "Could not update saved job. Please try again."));
      } finally {
        if (operations.current.get(jobId) === operation) {
          operations.current.delete(jobId);
          setPendingIds((prev) => {
            const next = new Set(prev);
            next.delete(jobId);
            return next;
          });
        }
      }
    },
    [token, favoriteIds, isLoading],
  );

  return (
    <FavoritesContext.Provider
      value={{
        isLoading, isFavorited, toggle,
        isPending: (jobId) => isLoading || pendingIds.has(jobId),
        errorFor: (jobId) => errors.get(jobId),
      }}
    >
      {children}
    </FavoritesContext.Provider>
  );
}

export function useFavorites(): FavoritesContextValue {
  const context = useContext(FavoritesContext);
  if (!context) throw new Error("useFavorites must be used within a FavoritesProvider");
  return context;
}
