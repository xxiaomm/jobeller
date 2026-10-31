// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { createBrowserLogoutStore, LOGOUT_INTENT_KEY, sessionIdFromToken } from "./logout-intent";

beforeEach(() => {
  localStorage.clear();
  document.cookie = `${LOGOUT_INTENT_KEY}=; Path=/; Max-Age=0`;
});
afterEach(() => vi.restoreAllMocks());

describe("logout intent persistence", () => {
  it("survives a new store/page instance and contains no credentials", () => {
    const intent = { id: "logout-id", pending: true, sessionId: "nonsecret-session-id" };
    expect(createBrowserLogoutStore().save(intent)).toBe(true);
    expect(createBrowserLogoutStore().read()).toEqual(intent);
    expect(JSON.parse(localStorage.getItem(LOGOUT_INTENT_KEY)!)).toEqual(intent);
    expect(createBrowserLogoutStore().clear("outdated-id")).toBe(false);
    expect(createBrowserLogoutStore().read()).toEqual(intent);
  });

  it("uses a noncredential cookie when localStorage writes are blocked", () => {
    vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => { throw new Error("quota"); });
    const intent = { id: "cookie-fallback", pending: true, sessionId: null };
    expect(createBrowserLogoutStore().save(intent)).toBe(true);
    expect(createBrowserLogoutStore().read()).toEqual(intent);
    expect(createBrowserLogoutStore().clear(intent.id)).toBe(true);
    expect(createBrowserLogoutStore().read()).toBeNull();
  });

  it("keeps the current page signed out and reports failed persistence if both stores are blocked", () => {
    vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => { throw new Error("blocked"); });
    vi.spyOn(document, "cookie", "set").mockImplementation(() => { throw new Error("blocked"); });
    const store = createBrowserLogoutStore();
    const intent = { id: "memory-only", pending: true, sessionId: null };
    expect(store.save(intent)).toBe(false);
    expect(store.read()).toEqual(intent);
  });

  it("fails closed for corrupt persistent markers", () => {
    localStorage.setItem(LOGOUT_INTENT_KEY, "bad json");
    expect(createBrowserLogoutStore().read()?.pending).toBe(true);
  });

  it("extracts only the nonsecret session ID without persisting a JWT", () => {
    const token = `header.${btoa(JSON.stringify({ sid: "session-123" }))}.signature`;
    expect(sessionIdFromToken(token)).toBe("session-123");
    expect(sessionIdFromToken("not-a-token")).toBeNull();
    expect(sessionIdFromToken(null)).toBeNull();
  });
});
