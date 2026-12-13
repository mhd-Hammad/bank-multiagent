export type Role = "user" | "assistant";

export interface ChatMessage {
  role: Role;
  content: string;
}

export interface Session {
  customerId: string;
}

interface Handlers {
  onDelta: (text: string) => void;
  onError: (message: string) => void;
  // the session is over and the customer must sign in again
  onSignedOut: () => void;
}

// the login token lives only in this variable so a script in the page cannot read it from storage
// a reload clears it and restoreSession gets a new one from the refresh cookie
let accessToken: string | null = null;
// one refresh at a time because every refresh replaces the refresh token and a second one at the same moment would look like a stolen token
let refreshing: Promise<Session | null> | null = null;

async function readSession(response: Response): Promise<Session | null> {
  if (!response.ok) {
    accessToken = null;
    return null;
  }
  const body = (await response.json()) as { access_token: string; customer_id: string };
  accessToken = body.access_token;
  return { customerId: body.customer_id };
}

// swaps the refresh cookie for a new login token and the browser sends the cookie by itself
function refresh(): Promise<Session | null> {
  if (!refreshing) {
    refreshing = fetch("/api/auth/refresh", { method: "POST" })
      .then(readSession)
      .catch(() => null)
      .finally(() => {
        refreshing = null;
      });
  }
  return refreshing;
}

// on page load this brings back a session that is still alive
export function restoreSession(): Promise<Session | null> {
  return refresh();
}

export async function signIn(
  customerId: string,
  password: string,
): Promise<{ session?: Session; error?: string }> {
  let response: Response;
  try {
    response = await fetch("/api/auth/login", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ customer_id: customerId, password }),
    });
  } catch {
    return { error: "Could not reach the bank. Please try again." };
  }
  if (response.ok) return { session: (await readSession(response)) ?? undefined };
  if (response.status === 422) return { error: "Enter a customer id like CIF100001 and your password." };
  if (response.status === 401) return { error: "The customer id or password is not right." };
  const body = (await response.json().catch(() => ({}))) as { detail?: string };
  return { error: body.detail ?? "Sign in is not available right now." };
}

export async function signOut(): Promise<void> {
  accessToken = null;
  await fetch("/api/auth/logout", { method: "POST" }).catch(() => undefined);
}

// a fetch that adds the login token and when the token has run out gets a new one and tries once more
async function authFetch(url: string, init: RequestInit): Promise<Response> {
  const send = () =>
    fetch(url, {
      ...init,
      headers: { ...init.headers, ...(accessToken ? { Authorization: `Bearer ${accessToken}` } : {}) },
    });
  let response = await send();
  if (response.status === 401 && (await refresh())) {
    response = await send();
  }
  return response;
}

// post the chat then read the event stream
// fetch is used because EventSource cannot send a body
export async function streamChat(
  messages: ChatMessage[],
  handlers: Handlers,
  signal: AbortSignal,
): Promise<void> {
  const response = await authFetch("/api/chat", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ messages }),
    signal,
  });

  if (response.status === 401) {
    handlers.onSignedOut();
    return;
  }
  if (!response.ok || !response.body) {
    handlers.onError(
      response.status === 422
        ? "That message could not be sent."
        : "The assistant is unavailable right now.",
    );
    return;
  }

  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";

  const handleEvent = (raw: string) => {
    let event = "message";
    let data = "";
    for (const line of raw.split("\n")) {
      if (line.startsWith("event:")) event = line.slice(6).trim();
      else if (line.startsWith("data:")) data += line.slice(5).trim();
    }
    if (!data) return;
    const payload = JSON.parse(data) as { text?: string; message?: string };
    if (event === "delta" && payload.text) handlers.onDelta(payload.text);
    else if (event === "error") {
      handlers.onError(payload.message ?? "The assistant is unavailable right now.");
    }
  };

  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    // events end with a blank line
    let boundary = buffer.indexOf("\n\n");
    while (boundary !== -1) {
      handleEvent(buffer.slice(0, boundary));
      buffer = buffer.slice(boundary + 2);
      boundary = buffer.indexOf("\n\n");
    }
  }
}
