export type Role = "user" | "assistant";

// tone is set only on the lines the server writes after a button press and it decides the colour
export type Tone = "done" | "cancelled" | "failed";

export interface ChatMessage {
  role: Role;
  content: string;
  tone?: Tone;
}

export interface Session {
  customerId: string;
}

// how much of the daily and the per conversation allowance is used and the server counts and enforces it
export interface Limits {
  conversations_today: number;
  conversations_max: number;
  messages: number;
  messages_max: number;
  // true when this login already has a conversation and a reset would end it
  has_conversation: boolean;
}

// a change that a write tool prepared and that waits for the customer to press confirm or cancel
// summary is the card text and expires_in is the seconds left when the server sent it
export interface PendingAction {
  id: string;
  kind: string;
  summary: Record<string, string | number>;
  expires_in: number;
}

interface Handlers {
  onDelta: (text: string) => void;
  onConfirm: (action: PendingAction) => void;
  onError: (message: string) => void;
  // the session is over and the customer must sign in again
  onSignedOut: () => void;
  onLimits: (limits: Limits) => void;
  // the server hid some personal numbers in the typed message and sends the cleaned text and a sentence that says why
  onInputCleaned: (text: string, notice: string) => void;
  // the server hid an identifier in the reply and sends the whole reply again
  onReplace: (text: string) => void;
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
  // a badly written id and a wrong password get the same words so the page tells nothing about which ids exist
  if (response.status === 422 || response.status === 401) return { error: "The customer id or password is not right." };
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

// the chat the server saved for this login and the changes still waiting for a click so a reload can show both again
export async function loadConversation(): Promise<{
  messages: ChatMessage[];
  pending: PendingAction[];
  limits: Limits | null;
  chat_enabled: boolean;
}> {
  try {
    const response = await authFetch("/api/conversation", { method: "GET" });
    if (!response.ok) return { messages: [], pending: [], limits: null, chat_enabled: true };
    return (await response.json()) as { messages: ChatMessage[]; pending: PendingAction[]; limits: Limits; chat_enabled: boolean };
  } catch {
    return { messages: [], pending: [], limits: null, chat_enabled: true };
  }
}

export interface Decision {
  ok: boolean;
  message: string;
  tone: Tone;
  // the card is finished and must go away whether or not it worked
  closed: boolean;
  signedOut?: boolean;
}

// the customer pressed confirm or cancel on a card and the server decides what happens
// nothing the model writes can do this because only this button calls it
// a document number is sent only with the confirm click of a document update and goes to the server and never into the chat
export async function decideAction(id: string, decision: "confirm" | "cancel", documentNumber?: string): Promise<Decision> {
  let response: Response;
  try {
    response = await authFetch(`/api/actions/${id}/${decision}`, {
      method: "POST",
      ...(documentNumber
        ? { headers: { "Content-Type": "application/json" }, body: JSON.stringify({ document_number: documentNumber }) }
        : {}),
    });
  } catch {
    return { ok: false, message: "Could not reach the bank. Please try again.", tone: "failed", closed: false };
  }
  const body = (await response.json().catch(() => ({}))) as { message?: string; detail?: string; status?: string };
  // the server says how it ended and that decides the colour of the line
  if (response.ok) {
    const tone: Tone = body.status === "done" ? "done" : body.status === "cancelled" ? "cancelled" : "failed";
    return { ok: true, message: body.message ?? "Done.", tone, closed: true };
  }
  if (response.status === 401) return { ok: false, message: "Your session ended. Please sign in again.", tone: "failed", closed: false, signedOut: true };
  // not found and already decided and expired are final and a failure to reach the bank can be tried again
  const final = [404, 409, 410].includes(response.status);
  return { ok: false, message: body.detail ?? "That could not be done.", tone: final ? "cancelled" : "failed", closed: final };
}

// asks the server to forget the chat so the next message starts a new one
// the server refuses a reset when it would end the chat and leave no conversation for today and then says why
export async function resetConversation(): Promise<{ ok: boolean; message?: string; limits?: Limits }> {
  try {
    const response = await authFetch("/api/conversation/reset", { method: "POST" });
    const body = (await response.json().catch(() => ({}))) as { detail?: unknown; limits?: Limits };
    if (response.ok) return { ok: true, limits: body.limits };
    return { ok: false, message: typeof body.detail === "string" ? body.detail : "The conversation could not be reset." };
  } catch {
    return { ok: false, message: "Could not reach the assistant. Please try again." };
  }
}

// what the customer sees for a refused request
const REFUSED: Record<number, string> = {
  409: "Please wait for the last answer to finish.",
  422: "That message could not be sent.",
  429: "You are sending messages too fast. Please wait a moment.",
};

// post the new message then read the event stream
// the server keeps the history so only the new message goes up
// fetch is used because EventSource cannot send a body
export async function streamChat(
  message: string,
  handlers: Handlers,
  signal: AbortSignal,
): Promise<void> {
  const response = await authFetch("/api/chat", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ message }),
    signal,
  });

  if (response.status === 401) {
    handlers.onSignedOut();
    return;
  }
  if (!response.ok || !response.body) {
    // the server says why when it refuses and the text is plain such as the one that asks to decide the waiting request first
    const body = (await response.json().catch(() => ({}))) as { detail?: unknown };
    const detail = typeof body.detail === "string" ? body.detail : undefined;
    handlers.onError(detail ?? REFUSED[response.status] ?? "The assistant is unavailable right now.");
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
    const payload = JSON.parse(data) as { text?: string; message?: string; limits?: Limits; notice?: string };
    if (event === "delta" && payload.text) handlers.onDelta(payload.text);
    else if (event === "input_cleaned") handlers.onInputCleaned(payload.text ?? "", payload.notice ?? "");
    else if (event === "replace" && payload.text !== undefined) handlers.onReplace(payload.text);
    else if (event === "done" && payload.limits) handlers.onLimits(payload.limits);
    else if (event === "confirm") handlers.onConfirm(JSON.parse(data) as PendingAction);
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
