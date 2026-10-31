import { describe, expect, it, vi } from "vitest";

import { type apiFetch } from "./api";
import { type LogoutIntent, type LogoutIntentStore } from "./logout-intent";
import { SessionChangedError, SessionLifecycle } from "./session-lifecycle";

function harness() {
  let intent: LogoutIntent | null = null;
  let id = 0;
  const store: LogoutIntentStore = {
    read: () => intent,
    save: (value) => { intent = value; return true; },
    clear: (expected) => {
      if ((intent?.id ?? null) !== expected) return false;
      intent = null;
      return true;
    },
  };
  const request = vi.fn<typeof apiFetch>();
  let queue = Promise.resolve();
  const lock = <T>(operation: () => Promise<T>): Promise<T> => {
    const pending = queue.then(operation);
    queue = pending.then(() => undefined, () => undefined);
    return pending;
  };
  const controller = () => new SessionLifecycle(store, request, lock, () => `logout-${++id}`);
  return { store, request, controller };
}

const ok = () => Promise.resolve(new Response(null, { status: 204 }));
const response = (token: string) => Promise.resolve(new Response(JSON.stringify({ access_token: token })));

function deferred<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((done) => { resolve = done; });
  return { promise, resolve };
}

describe("durable sign-out", () => {
  it("stays signed out after offline logout, reload, acknowledgement, and another reload", async () => {
    const { store, request, controller } = harness();
    controller().beginLogout(null);
    request.mockRejectedValue(new TypeError("offline"));
    await expect(controller().flushLogout()).rejects.toThrow("offline");
    await expect(controller().refresh()).rejects.toThrow("offline");
    expect(store.read()?.pending).toBe(true);
    expect(request.mock.calls.every(([path]) => path === "/api/auth/logout")).toBe(true);
    request.mockImplementation(ok);
    expect(await controller().refresh()).toBeNull();
    expect(store.read()?.pending).toBe(false);
    request.mockClear();
    expect(await controller().refresh()).toBeNull();
    expect(request).not.toHaveBeenCalled();
  });

  it("only clears the marker after an explicit successful login", async () => {
    const { store, request, controller } = harness();
    const session = controller();
    session.beginLogout(null);
    const events: string[] = [];
    request.mockImplementation(async () => { events.push("logout"); return new Response(null, { status: 204 }); });
    await session.signIn(async () => { events.push("login"); return { token: "new-token" }; });
    expect(events).toEqual(["logout", "login"]);
    expect(store.read()).toBeNull();
  });

  it("does not start password or Google login while the old logout is offline", async () => {
    const { store, request, controller } = harness();
    const session = controller();
    session.beginLogout(null);
    request.mockRejectedValue(new TypeError("offline"));
    const login = vi.fn(async () => ({ token: "new" }));
    const navigate = vi.fn();
    await expect(session.signIn(login)).rejects.toThrow("offline");
    await expect(session.prepareGoogleLogin(navigate)).rejects.toThrow("offline");
    expect(login).not.toHaveBeenCalled();
    expect(navigate).not.toHaveBeenCalled();
    expect(store.read()?.pending).toBe(true);
  });

  it("cleans up pending logout before Google navigation", async () => {
    const { store, request, controller } = harness();
    const session = controller();
    session.beginLogout(null);
    request.mockImplementation(ok);
    const navigate = vi.fn(() => { expect(store.read()).toBeNull(); });
    await session.prepareGoogleLogin(navigate);
    expect(navigate).toHaveBeenCalledOnce();
    expect(request).toHaveBeenCalledOnce();
  });

  it("keeps the tombstone after a failed explicit login", async () => {
    const { store, request, controller } = harness();
    const session = controller();
    session.beginLogout(null);
    request.mockImplementation(ok);
    await expect(session.signIn(async () => { throw new Error("bad password"); })).rejects.toThrow("bad password");
    expect(store.read()).not.toBeNull();
    expect(await session.refresh()).toBeNull();
  });

  it("does not let an old logout acknowledgement clear a newer intent", async () => {
    const { store, request, controller } = harness();
    const old = controller();
    old.beginLogout(null);
    const waiting = deferred<Response>();
    request.mockReturnValue(waiting.promise);
    const flush = old.flushLogout();
    await vi.waitFor(() => expect(request).toHaveBeenCalledOnce());
    controller().beginLogout(null);
    const newer = store.read();
    waiting.resolve(new Response(null, { status: 204 }));
    await flush;
    expect(store.read()).toEqual(newer);
    expect(store.read()?.pending).toBe(true);
  });

  it("does not send a queued stale logout after a new login has cleared its intent", async () => {
    const { request, controller } = harness();
    const session = controller();
    session.beginLogout(null);
    request.mockImplementation(ok);
    const login = session.signIn(async () => ({ token: "new" }));
    const staleFlush = session.flushLogout();
    await Promise.all([login, staleFlush]);
    expect(request).toHaveBeenCalledOnce();
    expect(JSON.parse(request.mock.calls[0][1]?.body as string).clear_cookie).toBe(false);
  });

  it("discards an in-flight refresh when logout arrives", async () => {
    const { store, request, controller } = harness();
    const session = controller();
    const pending = deferred<Response>();
    request.mockReturnValue(pending.promise);
    const refresh = session.refresh();
    await vi.waitFor(() => expect(request).toHaveBeenCalledOnce());
    controller().beginLogout(null);
    pending.resolve(new Response(JSON.stringify({ access_token: "old" })));
    expect(await refresh).toBeNull();
    expect(store.read()?.pending).toBe(true);
  });

  it("cancels a login overtaken by logout and revokes its newly issued session", async () => {
    const { store, request, controller } = harness();
    const session = controller();
    const pending = deferred<{ token: string }>();
    request.mockImplementation(ok);
    const login = session.signIn(() => pending.promise);
    const failure = expect(login).rejects.toBeInstanceOf(SessionChangedError);
    await Promise.resolve();
    await Promise.resolve();
    session.beginLogout(null);
    pending.resolve({ token: "new-but-cancelled" });
    await failure;
    expect(request.mock.calls.every(([path]) => path === "/api/auth/logout")).toBe(true);
    expect(store.read()).not.toBeNull();
    expect(await session.refresh()).toBeNull();
  });

  it("preserves ordinary transient refresh failures for retry without marking logout", async () => {
    const { store, request, controller } = harness();
    const session = controller();
    request.mockRejectedValueOnce(new TypeError("offline")).mockImplementationOnce(() => response("still-valid"));
    await expect(session.refresh()).rejects.toThrow("offline");
    expect(store.read()).toBeNull();
    expect(await session.refresh()).toBe("still-valid");
  });
});
