import { useEffect, useRef, useState } from "react";
import {
  restoreSession,
  signIn,
  signOut,
  streamChat,
  type ChatMessage,
  type Role,
  type Session,
} from "./api";

const WELCOME = "Welcome! How can I help you today?";

export default function App() {
  const [session, setSession] = useState<Session | null>(null);
  // true while the page asks whether an earlier session is still alive
  const [checking, setChecking] = useState(true);
  const [notice, setNotice] = useState<string | null>(null);

  // a reload keeps the customer signed in as long as the session is alive
  useEffect(() => {
    restoreSession()
      .then(setSession)
      .finally(() => setChecking(false));
  }, []);

  if (checking) {
    return <div className="flex h-full items-center justify-center text-sm text-slate-500">Loading...</div>;
  }
  if (!session) {
    return (
      <Login
        notice={notice}
        onSignedIn={(s) => {
          setNotice(null);
          setSession(s);
        }}
      />
    );
  }
  return (
    <Chat
      session={session}
      onSignedOut={(message) => {
        setNotice(message ?? null);
        setSession(null);
      }}
    />
  );
}

// the sign in form
function Login({ notice, onSignedIn }: { notice: string | null; onSignedIn: (s: Session) => void }) {
  const [customerId, setCustomerId] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit() {
    if (busy) return;
    setBusy(true);
    setError(null);
    const result = await signIn(customerId.trim().toUpperCase(), password);
    setBusy(false);
    if (result.session) onSignedIn(result.session);
    else setError(result.error ?? "Sign in is not available right now.");
  }

  return (
    <div className="flex h-full items-center justify-center p-4">
      <form
        className="w-full max-w-sm space-y-4 rounded-2xl bg-white p-6 shadow-lg"
        onSubmit={(e) => {
          e.preventDefault();
          void submit();
        }}
      >
        <div>
          <h1 className="text-lg font-semibold text-slate-900">Fictional Bank</h1>
          <p className="text-xs text-slate-500">Sign in to chat with us. Mock customers and mock data only.</p>
        </div>
        {notice && <p className="rounded-lg bg-amber-50 px-3 py-2 text-sm text-amber-800">{notice}</p>}
        <label className="block text-sm text-slate-700">
          Customer id
          <input
            value={customerId}
            onChange={(e) => setCustomerId(e.target.value)}
            maxLength={9}
            autoComplete="username"
            placeholder="CIF100001"
            className="mt-1 w-full rounded-xl border border-slate-300 px-4 py-2.5 text-sm outline-none focus:border-slate-900"
          />
        </label>
        <label className="block text-sm text-slate-700">
          Password
          <input
            type="password"
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            maxLength={128}
            autoComplete="current-password"
            className="mt-1 w-full rounded-xl border border-slate-300 px-4 py-2.5 text-sm outline-none focus:border-slate-900"
          />
        </label>
        {error && (
          <p role="alert" className="text-sm text-red-600">
            {error}
          </p>
        )}
        <button
          type="submit"
          disabled={busy || !customerId.trim() || !password}
          className="w-full rounded-xl bg-slate-900 px-5 py-2.5 text-sm font-medium text-white disabled:opacity-40"
        >
          {busy ? "Signing in..." : "Sign in"}
        </button>
      </form>
    </div>
  );
}

// the chat for a signed in customer
function Chat({ session, onSignedOut }: { session: Session; onSignedOut: (message?: string) => void }) {
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [input, setInput] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const abortRef = useRef<AbortController | null>(null);
  const bottomRef = useRef<HTMLDivElement | null>(null);

  // keep the newest message in view
  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages, error]);

  async function send() {
    const text = input.trim();
    if (!text || busy) return;

    const history: ChatMessage[] = [...messages, { role: "user", content: text }];
    // empty reply fills in as tokens arrive
    setMessages([...history, { role: "assistant", content: "" }]);
    setInput("");
    setError(null);
    setBusy(true);

    const controller = new AbortController();
    abortRef.current = controller;

    try {
      await streamChat(
        history,
        {
          onDelta: (delta) =>
            setMessages((prev) => {
              const next = [...prev];
              const last = next[next.length - 1];
              next[next.length - 1] = { ...last, content: last.content + delta };
              return next;
            }),
          onError: (message) => setError(message),
          onSignedOut: () => onSignedOut("Your session ended. Please sign in again."),
        },
        controller.signal,
      );
    } catch (e) {
      if ((e as Error).name !== "AbortError") {
        setError("Could not reach the assistant. Please try again.");
      }
    } finally {
      // drop a reply that never got text
      setMessages((prev) =>
        prev.length && prev[prev.length - 1].content === "" ? prev.slice(0, -1) : prev,
      );
      setBusy(false);
      abortRef.current = null;
    }
  }

  function reset() {
    abortRef.current?.abort();
    setMessages([]);
    setError(null);
    setInput("");
  }

  async function leave() {
    abortRef.current?.abort();
    await signOut();
    onSignedOut();
  }

  return (
    <div className="flex h-full items-center justify-center p-4">
      <div className="flex h-[85vh] w-full max-w-xl flex-col overflow-hidden rounded-2xl bg-white shadow-lg">
        <header className="flex items-center justify-between bg-slate-900 px-5 py-4 text-white">
          <div>
            <h1 className="text-base font-semibold">Fictional Bank</h1>
            <p className="flex items-center gap-1.5 text-xs text-slate-300">
              <span className="inline-block h-2 w-2 rounded-full bg-emerald-400" />
              Signed in as {session.customerId}
            </p>
          </div>
          <div className="flex gap-2">
            <button
              onClick={reset}
              className="rounded-lg border border-slate-600 px-3 py-1.5 text-xs text-slate-200 hover:bg-slate-800"
            >
              Reset conversation
            </button>
            <button
              onClick={() => void leave()}
              className="rounded-lg border border-slate-600 px-3 py-1.5 text-xs text-slate-200 hover:bg-slate-800"
            >
              Sign out
            </button>
          </div>
        </header>

        <main className="flex-1 space-y-3 overflow-y-auto bg-slate-50 p-4" aria-live="polite">
          <Bubble role="assistant" text={WELCOME} />
          {messages.map((m, i) => (
            <Bubble key={i} role={m.role} text={m.content} />
          ))}
          {error && (
            <p role="alert" className="text-center text-sm text-red-600">
              {error}
            </p>
          )}
          <div ref={bottomRef} />
        </main>

        <form
          className="flex gap-2 border-t border-slate-200 p-3"
          onSubmit={(e) => {
            e.preventDefault();
            void send();
          }}
        >
          <input
            value={input}
            onChange={(e) => setInput(e.target.value)}
            maxLength={4000}
            placeholder="Type your message..."
            aria-label="Message"
            className="flex-1 rounded-xl border border-slate-300 px-4 py-2.5 text-sm outline-none focus:border-slate-900"
          />
          <button
            type="submit"
            disabled={busy || !input.trim()}
            className="rounded-xl bg-slate-900 px-5 py-2.5 text-sm font-medium text-white disabled:opacity-40"
          >
            Send
          </button>
        </form>
      </div>
    </div>
  );
}

function Bubble({ role, text }: { role: Role; text: string }) {
  const isUser = role === "user";
  return (
    <div className={`flex ${isUser ? "justify-end" : "justify-start"}`}>
      {/* plain text only, react escapes it */}
      <div
        className={`max-w-[80%] whitespace-pre-wrap rounded-2xl px-4 py-2.5 text-sm ${
          isUser ? "bg-slate-900 text-white" : "bg-slate-200 text-slate-900"
        }`}
      >
        {text}
      </div>
    </div>
  );
}
