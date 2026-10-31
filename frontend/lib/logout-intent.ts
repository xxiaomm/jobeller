export const LOGOUT_INTENT_KEY = "jobeller_logout_intent";

export type LogoutIntent = {
  id: string;
  pending: boolean;
  sessionId: string | null;
};

export interface LogoutIntentStore {
  read(): LogoutIntent | null;
  save(intent: LogoutIntent): boolean;
  clear(expectedId: string | null): boolean;
}

function decode(value: string): LogoutIntent {
  try {
    const parsed = JSON.parse(value);
    if (typeof parsed.id === "string" && parsed.id.length > 0 && typeof parsed.pending === "boolean" &&
        (parsed.sessionId === null || (typeof parsed.sessionId === "string" &&
          parsed.sessionId.length > 0 && parsed.sessionId.length <= 64))) return parsed;
  } catch { /* A malformed logout marker must not re-enable automatic login. */ }
  return { id: "unreadable-logout-intent", pending: true, sessionId: null };
}

// Only logout intent and a non-secret session identifier are persisted. Never tokens.
export function createBrowserLogoutStore(): LogoutIntentStore {
  let transient: LogoutIntent | null = null;
  function cookieValue(): string | null {
    try {
      const cookie = document.cookie.split("; ").find((entry) => entry.startsWith(`${LOGOUT_INTENT_KEY}=`));
      return cookie ? decodeURIComponent(cookie.slice(LOGOUT_INTENT_KEY.length + 1)) : null;
    } catch { return null; }
  }
  function writeCookie(value: string, maxAge: number) {
    document.cookie = `${LOGOUT_INTENT_KEY}=${encodeURIComponent(value)}; Path=/; Max-Age=${maxAge}; SameSite=Lax${location.protocol === "https:" ? "; Secure" : ""}`;
  }
  const store: LogoutIntentStore = {
    read() {
      const cookie = cookieValue();
      if (cookie !== null) return decode(cookie);
      try {
        const value = localStorage.getItem(LOGOUT_INTENT_KEY);
        if (value !== null) return decode(value);
      } catch { /* Try the cookie fallback, then the current page's memory. */ }
      return transient;
    },
    save(intent) {
      const value = JSON.stringify(intent);
      let saved = false;
      try {
        localStorage.setItem(LOGOUT_INTENT_KEY, value);
        saved = localStorage.getItem(LOGOUT_INTENT_KEY) === value;
      } catch { /* Quota/private mode can block writes even when reads work. */ }
      try {
        if (!saved || cookieValue() !== null) {
          writeCookie(value, 90 * 24 * 60 * 60);
          saved = cookieValue() === value || saved;
        }
      } catch { /* The provider reports when neither persistence mechanism works. */ }
      transient = saved ? null : intent;
      return saved;
    },
    clear(expectedId) {
      if ((store.read()?.id ?? null) !== expectedId) return false;
      try { localStorage.removeItem(LOGOUT_INTENT_KEY); } catch { /* Verify below. */ }
      try { writeCookie("", 0); } catch { /* Verify below. */ }
      transient = null;
      return store.read() === null;
    },
  };
  return store;
}

export function sessionIdFromToken(token: string | null): string | null {
  if (!token) return null;
  try {
    const encoded = token.split(".")[1].replace(/-/g, "+").replace(/_/g, "/");
    const { sid } = JSON.parse(atob(encoded.padEnd(Math.ceil(encoded.length / 4) * 4, "=")));
    return typeof sid === "string" && sid.length > 0 && sid.length <= 64 ? sid : null;
  } catch { return null; }
}
