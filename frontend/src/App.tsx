import { useEffect, useRef, useState } from "react";
import {
  decideAction,
  loadConversation,
  resetConversation,
  restoreSession,
  signIn,
  signOut,
  streamChat,
  type ChatMessage,
  type Limits,
  type PendingAction,
  type Role,
  type Tone,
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
          <p className="text-xs text-slate-500">Sign in to chat with our AI assistant. Mock customers and mock data only.</p>
        </div>
        {notice && <p className="rounded-lg bg-amber-50 px-3 py-2 text-sm text-amber-800">{notice}</p>}
        <label className="block text-sm text-slate-700">
          Customer id
          <input
            value={customerId}
            onChange={(e) => setCustomerId(e.target.value)}
            maxLength={9}
            autoComplete="username"
            placeholder="Your customer id"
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
  // prepared changes that wait for the customer to press confirm or cancel
  const [pending, setPending] = useState<PendingAction[]>([]);
  // how much of the allowance is used and the server counts it and the page only shows it
  const [limits, setLimits] = useState<Limits | null>(null);
  // the assistant can be switched off by the bank and then the box stays closed and a banner says so
  const [chatOn, setChatOn] = useState(true);
  // a sentence from the server such as the one that says a number was removed from the message
  const [notice, setNotice] = useState<string | null>(null);
  const abortRef = useRef<AbortController | null>(null);
  const bottomRef = useRef<HTMLDivElement | null>(null);

  // the server keeps the chat and the waiting changes so a reload shows them again
  useEffect(() => {
    void loadConversation().then((saved) => {
      setMessages(saved.messages);
      setPending(saved.pending);
      setLimits(saved.limits);
      setChatOn(saved.chat_enabled);
    });
  }, []);

  // keep the newest message in view
  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages, error, pending]);

  // the server closes the chat while a change waits so the box is closed here too
  const waiting = pending.length > 0;

  // a card is finished so it goes away and a line is added to the chat
  function closeCard(id: string, line?: string, tone?: Tone) {
    setPending((prev) => prev.filter((p) => p.id !== id));
    if (line) setMessages((prev) => [...prev, { role: "assistant", content: line, tone }]);
  }

  async function decide(action: PendingAction, decision: "confirm" | "cancel", documentNumber?: string): Promise<string | null> {
    const result = await decideAction(action.id, decision, documentNumber);
    if (result.signedOut) {
      onSignedOut(result.message);
      return null;
    }
    if (result.closed) closeCard(action.id, result.message, result.tone);
    // a failure to reach the bank keeps the card so the customer can press again
    return result.closed ? null : result.message;
  }

  async function send() {
    const text = input.trim();
    if (!text || busy) return;

    // empty reply fills in as tokens arrive
    setMessages([...messages, { role: "user", content: text }, { role: "assistant", content: "" }]);
    setInput("");
    setError(null);
    setNotice(null);
    setBusy(true);

    const controller = new AbortController();
    abortRef.current = controller;

    try {
      await streamChat(
        text,
        {
          onDelta: (delta) =>
            setMessages((prev) => {
              const next = [...prev];
              const last = next[next.length - 1];
              next[next.length - 1] = { ...last, content: last.content + delta };
              return next;
            }),
          onConfirm: (action) => setPending((prev) => (prev.some((p) => p.id === action.id) ? prev : [...prev, action])),
          onInputCleaned: (cleaned, why) => {
            setNotice(why);
            // the customer sees the message the way it was sent and not the way it was typed
            setMessages((prev) => {
              const next = [...prev];
              const at = next.length - 2;
              if (at >= 0 && next[at].role === "user") next[at] = { ...next[at], content: cleaned };
              return next;
            });
          },
          onReplace: (text) =>
            setMessages((prev) => {
              const next = [...prev];
              const last = next[next.length - 1];
              if (last && last.role === "assistant") next[next.length - 1] = { ...last, content: text };
              return next;
            }),
          onError: (message) => {
            setError(message);
            if (message.includes("switched off")) setChatOn(false);
          },
          onSignedOut: () => onSignedOut("Your session ended. Please sign in again."),
          onLimits: setLimits,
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

  async function reset() {
    // the server may refuse and then nothing is cleared
    const result = await resetConversation();
    if (!result.ok) {
      setError(result.message ?? "The conversation could not be reset.");
      return;
    }
    abortRef.current?.abort();
    // a change still waiting is cancelled so it cannot come back after the page is opened again
    pending.forEach((p) => void decideAction(p.id, "cancel"));
    setPending([]);
    setMessages([]);
    setError(null);
    setInput("");
    if (result.limits) setLimits(result.limits);
  }

  // what the allowance allows now
  const noConversationsLeft = !!limits && limits.conversations_today >= limits.conversations_max;
  const conversationFull = !!limits && limits.messages >= limits.messages_max;
  const closedByLimit = conversationFull || !chatOn;
  const hint = !chatOn
    ? "The assistant is switched off for now"
    : waiting
    ? "Confirm or cancel the request above first"
    : conversationFull
      ? noConversationsLeft
        ? "Daily limit reached. Please try again tomorrow."
        : `This conversation reached ${limits?.messages_max} messages. Press Reset conversation to start a new one.`
      : "Type your message...";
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
              onClick={() => void reset()}
              disabled={!!limits && limits.has_conversation && noConversationsLeft}
              title={limits && limits.has_conversation && noConversationsLeft ? "You have used all conversations for today" : undefined}
              className="rounded-lg border border-slate-600 px-3 py-1.5 text-xs text-slate-200 hover:bg-slate-800 disabled:opacity-40"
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

        {/* the customer is told they talk to an AI and how to reach a person */}
        <p className="bg-slate-100 px-5 py-1.5 text-center text-xs text-slate-600">
          You are chatting with an AI assistant. To speak to a person, contact your nearest branch.
        </p>
        {!chatOn && (
          <p role="alert" className="bg-amber-100 px-5 py-2 text-center text-sm text-amber-900">
            The assistant is switched off for now. Please contact your branch.
          </p>
        )}

        <main className="flex-1 space-y-3 overflow-y-auto bg-slate-50 p-4" aria-live="polite">
          <Bubble role="assistant" text={WELCOME} />
          {messages.map((m, i) => (
            <Bubble key={i} role={m.role} text={m.content} tone={m.tone} />
          ))}
          {pending.map((p) => (
            <ActionCard
              key={p.id}
              action={p}
              onDecide={(decision) => decide(p, decision)}
              onExpire={() => closeCard(p.id, "That request ran out of time. Nothing was changed. Please ask again.", "cancelled")}
            />
          ))}
          {notice && <p className="rounded-xl border border-sky-300 bg-sky-50 px-3 py-2 text-center text-sm text-sky-900">{notice}</p>}
          {error && (
            <p role="alert" className="text-center text-sm text-red-600">
              {error}
            </p>
          )}
          <div ref={bottomRef} />
        </main>

        {limits && (
          <p className="border-t border-slate-200 bg-white px-4 pt-2 text-center text-xs text-slate-500">
            Messages {limits.messages} of {limits.messages_max} in this conversation · Conversations today {limits.conversations_today} of{" "}
            {limits.conversations_max}
          </p>
        )}
        <form
          className="flex gap-2 p-3"
          onSubmit={(e) => {
            e.preventDefault();
            void send();
          }}
        >
          <input
            value={input}
            onChange={(e) => setInput(e.target.value)}
            maxLength={4000}
            disabled={waiting || closedByLimit}
            placeholder={hint}
            aria-label="Message"
            className="flex-1 rounded-xl border border-slate-300 px-4 py-2.5 text-sm outline-none focus:border-slate-900 disabled:bg-slate-100"
          />
          <button
            type="submit"
            disabled={busy || waiting || closedByLimit || !input.trim()}
            className="rounded-xl bg-slate-900 px-5 py-2.5 text-sm font-medium text-white disabled:opacity-40"
          >
            Send
          </button>
        </form>
      </div>
    </div>
  );
}

const TITLES: Record<string, string> = {
  change_of_address: "Change of address",
  cheque_book: "Cheque book order",
  kyc_update: "KYC document update",
};

// turns a key like delivery_address into a label like Delivery address
function label(key: string): string {
  const text = key.replace(/_/g, " ");
  return text.charAt(0).toUpperCase() + text.slice(1);
}

// what pressing each button does and the words are fixed here and match what the server really does
function effects(kind: string, s: Record<string, string | number>): { confirm: string; cancel: string } {
  if (kind === "change_of_address") {
    return {
      confirm: `Your address on file changes to ${s.new_address} straight away and a request reference is created.`,
      cancel: "Nothing changes and your current address stays.",
    };
  }
  if (kind === "cheque_book") {
    return {
      confirm: `A cheque book of ${s.leaves} leaves is ordered for account ${s.account} and sent to ${s.delivery_address}. You cannot order another for this account until this one is delivered.`,
      cancel: "Nothing is ordered.",
    };
  }
  return {
    confirm: `The ${s.document_type} number you type in the field below is saved on file and replaces the number of that type that is there now. The number is sent only now and is never part of the chat.`,
    cancel: "Nothing changes and the number on file stays.",
  };
}

// the card for one prepared change with the exact details and the two buttons
// the countdown runs on this page and the server enforces the real time limit
function ActionCard({
  action,
  onDecide,
  onExpire,
}: {
  action: PendingAction;
  onDecide: (decision: "confirm" | "cancel", documentNumber?: string) => Promise<string | null>;
  onExpire: () => void;
}) {
  // one second more than the server said so this page never closes the card before the server has
  const [left, setLeft] = useState(action.expires_in + 1);
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  // the document number is typed here and stays in this box and goes only with the confirm click
  const [documentNumber, setDocumentNumber] = useState("");
  const needsNumber = action.kind === "kyc_update";
  const what = effects(action.kind, action.summary);

  useEffect(() => {
    const timer = setInterval(() => setLeft((s) => s - 1), 1000);
    return () => clearInterval(timer);
  }, []);

  // when the time is up the card goes away and the chat opens again
  useEffect(() => {
    if (left <= 0) onExpire();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [left <= 0]);

  async function press(decision: "confirm" | "cancel") {
    setBusy(true);
    const message = await onDecide(decision, decision === "confirm" && needsNumber ? documentNumber.trim() : undefined);
    setProblem(message);
    setBusy(false);
    // a wrong number stays in the box so it can be fixed but a finished card takes it away with it
  }

  const shown = Math.max(0, left);
  return (
    <div className="rounded-2xl border border-amber-300 bg-amber-50 p-4 text-sm text-slate-900">
      <p className="font-semibold">{TITLES[action.kind] ?? "Request"}</p>
      <p className="mb-2 text-xs text-slate-600">Check the details. Nothing changes until you press Confirm.</p>
      <dl className="mb-3 space-y-1">
        {Object.entries(action.summary).map(([key, value]) => (
          <div key={key} className="flex gap-2">
            <dt className="w-40 shrink-0 text-slate-600">{label(key)}</dt>
            <dd className="break-words font-medium">{String(value)}</dd>
          </div>
        ))}
      </dl>
      {needsNumber && (
        <label className="mb-3 block text-xs text-slate-700">
          {String(action.summary.document_type)} number
          {/* a password box shows dots so the number is not shown on the screen and the browser is told not to remember it */}
          <input
            type="password"
            value={documentNumber}
            onChange={(e) => setDocumentNumber(e.target.value)}
            maxLength={30}
            autoComplete="off"
            spellCheck={false}
            placeholder="Type it here, not in the chat"
            className="mt-1 w-full rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm outline-none focus:border-slate-900"
          />
        </label>
      )}
      <details className="mb-3 rounded-xl bg-white/70 px-3 py-2 text-xs">
        <summary className="cursor-pointer font-medium text-slate-800">What will happen?</summary>
        <ul className="mt-2 space-y-1.5 text-slate-700">
          <li>
            <span className="font-semibold">If you press Confirm:</span> {what.confirm}
          </li>
          <li>
            <span className="font-semibold">If you press Cancel:</span> {what.cancel}
          </li>
          <li>
            <span className="font-semibold">If you do nothing:</span> when the timer runs out the request expires and nothing changes.
          </li>
        </ul>
      </details>
      {problem && (
        <p role="alert" className="mb-2 text-red-600">
          {problem}
        </p>
      )}
      <div className="flex items-center gap-2">
        <button
          onClick={() => void press("confirm")}
          disabled={busy || left <= 0 || (needsNumber && !documentNumber.trim())}
          className="rounded-xl bg-slate-900 px-4 py-2 text-xs font-medium text-white disabled:opacity-40"
        >
          Confirm
        </button>
        <button
          onClick={() => void press("cancel")}
          disabled={busy || left <= 0}
          className="rounded-xl border border-slate-400 px-4 py-2 text-xs font-medium text-slate-800 disabled:opacity-40"
        >
          Cancel
        </button>
        <span className="ml-auto text-xs text-slate-600">
          Expires in {Math.floor(shown / 60)}:{String(shown % 60).padStart(2, "0")}
        </span>
      </div>
    </div>
  );
}

// the colour of a line written after a button press and a normal answer has none
const TONES: Record<Tone, string> = {
  done: "border border-emerald-300 bg-emerald-50 text-emerald-900",
  cancelled: "border border-sky-300 bg-sky-50 text-sky-900",
  failed: "border border-red-300 bg-red-50 text-red-900",
};

function Bubble({ role, text, tone }: { role: Role; text: string; tone?: Tone }) {
  const isUser = role === "user";
  const look = tone ? TONES[tone] : isUser ? "bg-slate-900 text-white" : "bg-slate-200 text-slate-900";
  return (
    <div className={`flex ${isUser ? "justify-end" : "justify-start"}`}>
      {/* plain text only, react escapes it */}
      <div className={`max-w-[80%] whitespace-pre-wrap rounded-2xl px-4 py-2.5 text-sm ${look}`}>{text}</div>
    </div>
  );
}