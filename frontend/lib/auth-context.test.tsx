// @vitest-environment jsdom
import { act, useEffect } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { ApiError, apiFetch } from "./api";
import { AuthProvider, useAuth } from "./auth-context";
import { LOGOUT_INTENT_KEY } from "./logout-intent";

vi.mock("./api", async (original) => {
  const actual = await original<typeof import("./api")>();
  return { ...actual, apiFetch: vi.fn() };
});

const request = vi.mocked(apiFetch);
const user = { id: 1, email: "user@example.com", full_name: null, created_at: "2026-10-31",
  auth_provider: "email", email_verified: true, google_linked: false, password_enabled: true };
let root: Root | null;
let host: HTMLDivElement;
let auth: ReturnType<typeof useAuth>;

function Probe() {
  const value = useAuth();
  useEffect(() => { auth = value; }, [value]);
  return <span data-state>{value.isLoading ? "loading" : value.user?.email ?? "guest"}</span>;
}

async function mount() {
  root = createRoot(host);
  await act(async () => { root!.render(<AuthProvider><Probe /></AuthProvider>); });
}

beforeEach(() => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  vi.stubGlobal("BroadcastChannel", undefined);
  localStorage.clear();
  document.cookie = `${LOGOUT_INTENT_KEY}=; Path=/; Max-Age=0`;
  request.mockReset();
  host = document.createElement("div");
  document.body.appendChild(host);
  root = null;
});

afterEach(async () => {
  await act(async () => { root?.unmount(); });
  root = null;
  host.remove();
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

describe("AuthProvider logout recovery", () => {
  it("renders guest immediately after offline logout reload without calling refresh/me", async () => {
    localStorage.setItem(LOGOUT_INTENT_KEY, JSON.stringify({ id: "offline", pending: true, sessionId: "old" }));
    request.mockRejectedValue(new TypeError("offline"));
    await mount();
    expect(host.querySelector("[data-state]")?.textContent).toBe("guest");
    expect(request.mock.calls.every(([path]) => path === "/api/auth/logout")).toBe(true);
    expect(localStorage.getItem(LOGOUT_INTENT_KEY)).not.toBeNull();
    request.mockResolvedValue(new Response(null, { status: 204 }));
    await act(async () => { window.dispatchEvent(new Event("online")); });
    expect(JSON.parse(localStorage.getItem(LOGOUT_INTENT_KEY)!).pending).toBe(false);
    expect(host.querySelector("[data-state]")?.textContent).toBe("guest");
    request.mockClear();
    await act(async () => { root!.unmount(); });
    await mount();
    expect(request).not.toHaveBeenCalled();
    expect(host.querySelector("[data-state]")?.textContent).toBe("guest");
  });

  it("finishes pending logout before an explicit new password login", async () => {
    localStorage.setItem(LOGOUT_INTENT_KEY, JSON.stringify({ id: "pending-login", pending: true, sessionId: "old" }));
    request.mockRejectedValue(new TypeError("offline"));
    await mount();
    request.mockClear();
    request.mockImplementation(async (path) => path === "/api/auth/logout"
      ? new Response(null, { status: 204 })
      : new Response(JSON.stringify(path === "/api/auth/me" ? user : { access_token: "new-token" })));
    await act(async () => { await auth.login(user.email, "Password123!"); });
    expect(request.mock.calls.map(([path]) => path)).toEqual([
      "/api/auth/logout", "/api/auth/login", "/api/auth/me",
    ]);
    expect(localStorage.getItem(LOGOUT_INTENT_KEY)).toBeNull();
    expect(host.querySelector("[data-state]")?.textContent).toBe(user.email);
  });

  it("retains authenticated UI during a temporary refresh network/500 failure", async () => {
    request.mockImplementation(async (path) => new Response(JSON.stringify(
      path === "/api/auth/me" ? user : { access_token: "token" },
    )));
    await mount();
    expect(host.querySelector("[data-state]")?.textContent).toBe(user.email);
    request.mockRejectedValueOnce(new TypeError("offline"));
    await act(async () => { await auth.refreshSession(); });
    expect(host.querySelector("[data-state]")?.textContent).toBe(user.email);
    request.mockRejectedValueOnce(new ApiError("backend unavailable", 500));
    await act(async () => { await auth.refreshSession(); });
    expect(host.querySelector("[data-state]")?.textContent).toBe(user.email);
    expect(localStorage.getItem(LOGOUT_INTENT_KEY)).toBeNull();
  });

  it("saves logout intent before requesting the server and retries with backoff", async () => {
    request.mockImplementation(async (path) => new Response(JSON.stringify(
      path === "/api/auth/me" ? user : { access_token: "token" },
    )));
    await mount();
    vi.useFakeTimers();
    request.mockImplementation(async () => {
      expect(JSON.parse(localStorage.getItem(LOGOUT_INTENT_KEY)!).pending).toBe(true);
      throw new TypeError("offline");
    });
    await act(async () => { await auth.logout(); });
    expect(host.querySelector("[data-state]")?.textContent).toBe("guest");
    const calls = request.mock.calls.length;
    request.mockResolvedValue(new Response(null, { status: 204 }));
    await act(async () => { await vi.advanceTimersByTimeAsync(2_000); });
    expect(request.mock.calls.length).toBe(calls + 1);
    expect(JSON.parse(localStorage.getItem(LOGOUT_INTENT_KEY)!).pending).toBe(false);
  });

  it("clears a tab on a persisted logout event, including when BroadcastChannel is unavailable", async () => {
    request.mockImplementation(async (path) => new Response(JSON.stringify(
      path === "/api/auth/me" ? user : { access_token: "token" },
    )));
    await mount();
    localStorage.setItem(LOGOUT_INTENT_KEY, JSON.stringify({ id: "other-tab", pending: true, sessionId: null }));
    await act(async () => { window.dispatchEvent(new StorageEvent("storage", { key: LOGOUT_INTENT_KEY })); });
    expect(host.querySelector("[data-state]")?.textContent).toBe("guest");
  });
});
