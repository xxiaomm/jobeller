const SESSION_LOCK = "jobeller-auth-session";
const LOGOUT_CHANNEL = "jobeller-auth-events";

export async function withSessionLock<T>(operation: () => Promise<T>): Promise<T> {
  if (typeof navigator !== "undefined" && navigator.locks) {
    return await navigator.locks.request(SESSION_LOCK, operation);
  }
  // Backend locking and its fixed grace window also protect browsers without Web Locks.
  return operation();
}

export function createLogoutChannel(onLogout: () => void) {
  let channel: BroadcastChannel | null = null;
  try {
    if (typeof BroadcastChannel !== "undefined") {
      channel = new BroadcastChannel(LOGOUT_CHANNEL);
      channel.onmessage = (event: MessageEvent) => {
        if (event.data?.type === "logout") onLogout();
      };
    }
  } catch {
    // Some browsers restrict cross-tab messaging in private/storage-restricted contexts.
  }
  return {
    notifyLogout: () => channel?.postMessage({ type: "logout" }),
    close: () => channel?.close(),
  };
}
