export type Role = "user" | "assistant";

export interface ChatMessage {
  role: Role;
  content: string;
}

interface Handlers {
  onDelta: (text: string) => void;
  onError: (message: string) => void;
}

// post the chat then read the event stream
// fetch is used because EventSource cannot send a body
export async function streamChat(
  messages: ChatMessage[],
  handlers: Handlers,
  signal: AbortSignal,
): Promise<void> {
  const response = await fetch("/api/chat", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ messages }),
    signal,
  });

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
