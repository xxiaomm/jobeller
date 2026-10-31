// @vitest-environment jsdom
import { act, useEffect } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

import { FavoriteButton } from "@/components/favorite-button";
import { addFavorite, fetchFavoriteJobs, removeFavorite } from "./api";
import { FavoritesProvider, useFavorites } from "./favorites-context";

const auth = vi.hoisted(() => ({ token: "token" as string | null, user: { id: 1 } as { id: number } | null }));
vi.mock("./auth-context", () => ({ useAuth: () => auth }));
vi.mock("./api", () => ({ addFavorite: vi.fn(), fetchFavoriteJobs: vi.fn(), removeFavorite: vi.fn() }));
vi.mock("next/navigation", () => ({ useRouter: () => ({ push: vi.fn() }) }));

let host: HTMLDivElement;
let root: Root;
let favorites: ReturnType<typeof useFavorites>;
function Probe() {
  const value = useFavorites();
  useEffect(() => { favorites = value; }, [value]);
  return <><FavoriteButton jobId={1} /><FavoriteButton jobId={1} /><FavoriteButton jobId={2} /></>;
}
async function render() {
  await act(async () => { root.render(<FavoritesProvider><Probe /></FavoritesProvider>); });
}
function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (error: Error) => void;
  const promise = new Promise<T>((yes, no) => { resolve = yes; reject = no; });
  return { promise, resolve, reject };
}

beforeEach(() => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  vi.resetAllMocks();
  auth.token = "token";
  auth.user = { id: 1 };
  vi.mocked(fetchFavoriteJobs).mockResolvedValue([]);
  host = document.createElement("div");
  document.body.appendChild(host);
  root = createRoot(host);
});
afterEach(async () => {
  await act(async () => { root.unmount(); });
  host.remove();
  vi.unstubAllGlobals();
});

it("deduplicates same-tick toggles and disables every button for the pending job", async () => {
  const request = deferred<Awaited<ReturnType<typeof addFavorite>>>();
  vi.mocked(addFavorite).mockReturnValue(request.promise);
  await render();
  let first!: Promise<void>;
  await act(async () => {
    first = favorites.toggle(1);
    await favorites.toggle(1);
  });
  expect(addFavorite).toHaveBeenCalledTimes(1);
  const buttons = host.querySelectorAll("button");
  expect(buttons[0].disabled).toBe(true);
  expect(buttons[1].disabled).toBe(true);
  expect(buttons[2].disabled).toBe(false);
  await act(async () => { request.resolve({ job_id: 1, favorited: true }); await first; });
  expect(buttons[0].disabled).toBe(false);
  expect(buttons[0].getAttribute("aria-pressed")).toBe("true");
});

it("rolls back failed changes, shows an accessible error, and allows retry", async () => {
  vi.mocked(addFavorite).mockRejectedValueOnce(new Error("offline")).mockResolvedValue({ job_id: 1, favorited: true });
  await render();
  await act(async () => { await favorites.toggle(1); });
  expect(favorites.isFavorited(1)).toBe(false);
  expect(host.querySelector('[role="alert"]')?.textContent).toContain("Please try again");
  expect(host.querySelector("button")?.disabled).toBe(false);
  await act(async () => { await favorites.toggle(1); });
  expect(favorites.isFavorited(1)).toBe(true);
  expect(host.querySelector('[role="alert"]')).toBeNull();
  vi.mocked(removeFavorite).mockRejectedValueOnce(new Error("offline"));
  await act(async () => { await favorites.toggle(1); });
  expect(favorites.isFavorited(1)).toBe(true);
});

it("ignores a failed old request after logout instead of restoring another user's favorites", async () => {
  vi.mocked(fetchFavoriteJobs).mockResolvedValue([{ id: 1 }] as Awaited<ReturnType<typeof fetchFavoriteJobs>>);
  const request = deferred<void>();
  vi.mocked(removeFavorite).mockReturnValue(request.promise);
  await render();
  let operation!: Promise<void>;
  await act(async () => { operation = favorites.toggle(1); });
  auth.token = null;
  auth.user = null;
  await render();
  await act(async () => { request.reject(new Error("offline")); await operation; });
  expect(favorites.isFavorited(1)).toBe(false);
  expect(favorites.errorFor(1)).toBeUndefined();
});

it("prevents changes until the initial favorites have loaded", async () => {
  let finish!: (jobs: Awaited<ReturnType<typeof fetchFavoriteJobs>>) => void;
  vi.mocked(fetchFavoriteJobs).mockReturnValue(new Promise((resolve) => { finish = resolve; }));
  await render();
  expect(host.querySelector("button")?.disabled).toBe(true);
  await act(async () => { await favorites.toggle(1); });
  expect(addFavorite).not.toHaveBeenCalled();
  await act(async () => { finish([]); });
  expect(host.querySelector("button")?.disabled).toBe(false);
});
