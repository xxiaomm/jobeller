const SESSION_LOCK = "jobeller-auth-session";
const LOGOUT_CHANNEL = "jobeller-auth-events";
let localQueue: Promise<void> = Promise.resolve();

export async function withSessionLock<T>(operation: () => Promise<T>): Promise<T> {
  if (typeof navigator !== "undefined" && navigator.locks) {
    return await navigator.locks.request(SESSION_LOCK, operation);
  }
  // Backend locking and its fixed grace window also protect browsers without Web Locks.
  const request = localQueue.then(operation);
  localQueue = request.then(() => undefined, () => undefined);
  return request;
}

export function createLogoutChannel(onLogout: () => void, onLogin: () => void = () => undefined) {
  let channel: BroadcastChannel | null = null;
  try {
    if (typeof BroadcastChannel !== "undefined") {
      channel = new BroadcastChannel(LOGOUT_CHANNEL);
      channel.onmessage = (event: MessageEvent) => {
        if (event.data?.type === "logout") onLogout();
        if (event.data?.type === "login") onLogin();
      };
    }
  } catch {
    // Some browsers restrict cross-tab messaging in private/storage-restricted contexts.
  }
  return {
    notifyLogout: () => channel?.postMessage({ type: "logout" }),
    notifyLogin: () => channel?.postMessage({ type: "login" }),
    close: () => channel?.close(),
  };
}
