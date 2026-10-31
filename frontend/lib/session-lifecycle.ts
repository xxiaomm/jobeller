import { apiFetch } from "./api";
import { createBrowserLogoutStore, type LogoutIntentStore, sessionIdFromToken } from "./logout-intent";
import { withSessionLock } from "./session-coordination";

export class SessionChangedError extends Error {
  constructor() { super("Sign-in was cancelled because you signed out. Please try again."); }
}

export class SessionLifecycle {
  constructor(
    readonly store: LogoutIntentStore,
    private readonly request: typeof apiFetch = apiFetch,
    private readonly lock: typeof withSessionLock = withSessionLock,
    private readonly newId: () => string = () => crypto.randomUUID(),
  ) {}

  beginLogout(token: string | null): boolean {
    return this.store.save({ id: this.newId(), pending: true, sessionId: sessionIdFromToken(token) });
  }

  // Must execute under the shared session lock. Check again after waiting for it.
  private async flushUnlocked(): Promise<void> {
    const intent = this.store.read();
    if (!intent?.pending) return;
    await this.request("/api/auth/logout", {
      method: "POST", signal: AbortSignal.timeout(15_000),
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ session_id: intent.sessionId, clear_cookie: false }),
    });
    const current = this.store.read();
    if (current?.id === intent.id && current.sessionId === intent.sessionId) {
      // Keep the tombstone after acknowledgement. A reload must remain signed out
      // even if an older in-flight refresh/OAuth response sets a cookie afterward.
      this.store.save({ ...intent, pending: false, sessionId: null });
    }
  }

  flushLogout(): Promise<void> {
    return this.lock(() => this.flushUnlocked());
  }

  refresh(): Promise<string | null> {
    return this.lock(async () => {
      if (this.store.read()) {
        await this.flushUnlocked();
        return null;
      }
      const response = await this.request("/api/auth/refresh", {
        method: "POST", signal: AbortSignal.timeout(15_000),
      });
      const data = await response.json();
      return this.store.read() ? null : data.access_token;
    });
  }

  signIn<T extends { token: string }>(operation: () => Promise<T>): Promise<T> {
    return this.lock(async () => {
      await this.flushUnlocked();
      if (this.store.read()?.pending) throw new SessionChangedError();
      const expectedId = this.store.read()?.id ?? null;
      const result = await operation();
      if ((this.store.read()?.id ?? null) !== expectedId) {
        // Logout happened during this login request. Revoke its newly issued
        // session too, keeping the newer logout intent if the network fails.
        this.beginLogout(result.token);
        try { await this.flushUnlocked(); } catch { /* Retry on reconnect. */ }
        throw new SessionChangedError();
      }
      if (!this.store.clear(expectedId)) throw new Error("Unable to clear saved sign-out state. Enable browser storage and try again.");
      return result;
    });
  }

  prepareGoogleLogin(navigate: () => void): Promise<void> {
    return this.lock(async () => {
      await this.flushUnlocked();
      const intent = this.store.read();
      if (intent?.pending || !this.store.clear(intent?.id ?? null)) throw new SessionChangedError();
      navigate();
    });
  }
}

export const sessionLifecycle = new SessionLifecycle(createBrowserLogoutStore());
