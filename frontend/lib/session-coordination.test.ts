import { afterEach, describe, expect, it, vi } from "vitest";

import { createLogoutChannel, withSessionLock } from "./session-coordination";

afterEach(() => vi.unstubAllGlobals());

describe("cross-tab session locking", () => {
  it("serializes refresh/logout operations using the same browser lock", async () => {
    let queue = Promise.resolve();
    const request = vi.fn((name: string, operation: () => Promise<unknown>) => {
      const pending = queue.then(operation);
      queue = pending.then(() => undefined, () => undefined);
      return pending;
    });
    vi.stubGlobal("navigator", { locks: { request } });
    const events: string[] = [];
    await Promise.all([
      withSessionLock(async () => {
        events.push("refresh started");
        await Promise.resolve();
        events.push("refresh finished");
      }),
      withSessionLock(async () => { events.push("logout"); }),
    ]);
    expect(events).toEqual(["refresh started", "refresh finished", "logout"]);
    expect(request.mock.calls.map(([name]) => name)).toEqual([
      "jobeller-auth-session", "jobeller-auth-session",
    ]);
  });

  it("works without Web Locks and propagates request failures", async () => {
    vi.stubGlobal("navigator", {});
    await expect(withSessionLock(async () => "token")).resolves.toBe("token");
    await expect(withSessionLock(async () => { throw new Error("offline"); })).rejects.toThrow("offline");
  });
});

describe("cross-tab logout events", () => {
  it("notifies other tabs without broadcasting credentials and closes cleanly", async () => {
    const messages: unknown[] = [];
    const channels = new Set<FakeChannel>();
    class FakeChannel {
      onmessage: ((event: { data: unknown }) => void) | null = null;
      constructor(public name: string) { channels.add(this); }
      postMessage(data: unknown) {
        messages.push(data);
        for (const channel of channels) {
          if (channel !== this && channel.name === this.name) channel.onmessage?.({ data });
        }
      }
      close() { channels.delete(this); }
    }
    vi.stubGlobal("BroadcastChannel", FakeChannel);
    const firstLogout = vi.fn();
    const secondLogout = vi.fn();
    const first = createLogoutChannel(firstLogout);
    const second = createLogoutChannel(secondLogout);
    first.notifyLogout();
    expect(firstLogout).not.toHaveBeenCalled();
    expect(secondLogout).toHaveBeenCalledOnce();
    expect(messages).toEqual([{ type: "logout" }]);
    second.close();
    first.notifyLogout();
    expect(secondLogout).toHaveBeenCalledOnce();
    first.close();
    expect(channels.size).toBe(0);
  });

  it("continues when cross-tab messaging is unavailable", () => {
    vi.stubGlobal("BroadcastChannel", undefined);
    const channel = createLogoutChannel(vi.fn());
    expect(() => channel.notifyLogout()).not.toThrow();
    expect(() => channel.close()).not.toThrow();
  });
});
