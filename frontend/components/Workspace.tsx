"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import {
  api, ApiError, chat, rejoin,
  type Conversation, type Doc, type Framework, type Message, type ModelChoice, type Status, type StreamEvent,
} from "@/lib/api";
import { Documents } from "./Documents";
import { MessageView } from "./MessageView";

const EXAMPLES = [
  "Value an office let at GHS 100,000 a year net, reverting to GHS 150,000 in 3 years. Term yield 7%, reversion 8%.",
  "Build a 5-year DCF workbook: cash flows 400, 450, 500, 550, 600 (GHS '000), 18% discount rate, 5% terminal growth.",
  "What are VAT, NHIL and GETFund on a GHS 250,000 invoice, and how current are those rates?",
];

const BLANK = { content: "", activity: [], provider: null, model: null, reason: undefined, error: undefined };
const wait = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms));

function apply(m: Message, event: StreamEvent): Message {
  switch (event.type) {
    case "route":
      return { ...m, provider: event.provider, model: event.model, reason: event.reason };
    case "text":
      return { ...m, content: m.content + event.text, running: undefined };
    case "tool_start":
      return { ...m, running: `Running ${event.name.replaceAll("_", " ")}…` };
    case "error":
      return { ...m, error: event.message };
    case "stopped":
      return { ...m, activity: [...m.activity, { type: "note", text: "Stopped." }] };
    case "done":
      return m;
    default:
      return { ...m, activity: [...m.activity, event], running: "Thinking…" };
  }
}

export function Workspace() {
  const [status, setStatus] = useState<Status | null>(null);
  const [conversations, setConversations] = useState<Conversation[]>([]);
  const [docs, setDocs] = useState<Doc[]>([]);
  const [current, setCurrent] = useState<Conversation | null>(null);
  const [draft, setDraft] = useState<{ framework: Framework; local_only: boolean }>({ framework: "ghana", local_only: false });
  const [messages, setMessages] = useState<Message[]>([]);
  const [attached, setAttached] = useState<string[]>([]);
  const [model, setModel] = useState<ModelChoice>("auto");
  const [input, setInput] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [panel, setPanel] = useState<"chats" | "documents" | null>(null); // slide-out menu on small screens
  const connection = useRef<AbortController | null>(null);
  const log = useRef<HTMLDivElement>(null);
  const settings = current ?? draft;

  const report = (e: unknown) => {
    if (e instanceof ApiError && e.status === 401) location.reload(); // signed out: shows the login page
    else setError((e as Error).message);
  };
  const refreshDocs = useCallback(async () => setDocs(await api<Doc[]>("documents")), []);
  const refreshConversations = useCallback(async () => setConversations(await api<Conversation[]>("conversations")), []);

  useEffect(() => {
    Promise.all([api<Status>("status").then(setStatus), refreshDocs(), refreshConversations()]).catch(report);
  }, [refreshDocs, refreshConversations]);

  // A phone suspends connections while locked. On return, drop the stale one so
  // that `receive` rejoins the reply straight away.
  useEffect(() => {
    const onVisible = () => document.visibilityState === "visible" && connection.current?.abort();
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && setPanel(null);
    document.addEventListener("visibilitychange", onVisible);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("visibilitychange", onVisible);
      document.removeEventListener("keydown", onKey);
    };
  }, []);

  // Follow the reply only while the reader is already at the bottom.
  useEffect(() => {
    const el = log.current;
    if (el && messages.length && el.scrollHeight - el.scrollTop - el.clientHeight < 160) el.scrollTop = el.scrollHeight;
  }, [messages]);

  function startNew() {
    setCurrent(null);
    setMessages([]);
    setAttached([]);
    setError("");
    setPanel(null);
  }

  async function open(c: Conversation) {
    setError("");
    setPanel(null);
    try {
      const all = await api<Conversation[]>("conversations");
      const loaded = await api<Message[]>(`conversations/${c.id}/messages`);
      const fresh = all.find((x) => x.id === c.id) ?? c;
      setConversations(all);
      setMessages(loaded);
      setCurrent(fresh);
      setAttached([]);
      requestAnimationFrame(() => log.current && (log.current.scrollTop = log.current.scrollHeight));
      if (fresh.running && loaded.at(-1)?.role === "user") {
        setBusy(true);
        const id = addReply();
        try {
          await receive(c.id, id, null);
        } finally {
          setBusy(false);
          refreshConversations().catch(report);
        }
      }
    } catch (e) {
      report(e);
    }
  }

  async function remove(c: Conversation) {
    if (!confirm(`Delete “${c.title}” and its files?`)) return;
    try {
      await api(`conversations/${c.id}`, "DELETE");
      if (current?.id === c.id) startNew();
      await refreshConversations();
    } catch (e) {
      report(e);
    }
  }

  async function configure(patch: Partial<typeof draft>) {
    if (patch.local_only) setModel((m) => (m === "claude" || m === "gemini" ? "auto" : m));
    if (!current) return setDraft({ ...draft, ...patch });
    try {
      setCurrent(await api<Conversation>(`conversations/${current.id}`, "PATCH", patch));
    } catch (e) {
      report(e);
    }
  }

  function addReply(): string {
    const id = `reply-${Date.now()}`;
    setMessages((all) => [...all, { ...BLANK, id, role: "assistant", running: "Thinking…" }]);
    return id;
  }

  /** Shows a reply until it ends, rejoining as often as the connection drops. */
  async function receive(conversation: string, id: string, stream: AsyncGenerator<StreamEvent> | null) {
    const update = (fn: (m: Message) => Message) => setMessages((all) => all.map((m) => (m.id === id ? fn(m) : m)));
    for (let attempt = 0; ; attempt++) {
      try {
        if (!stream) {
          connection.current = new AbortController();
          stream = await rejoin(conversation, connection.current.signal);
          update((m) => ({ ...m, ...BLANK, running: "Thinking…" })); // the replay starts from the beginning
        }
        for await (const event of stream) {
          attempt = 0;
          update((m) => apply(m, event));
          if (event.type === "done" || event.type === "error" || event.type === "stopped") {
            update((m) => ({ ...m, running: undefined }));
            return;
          }
        }
      } catch (e) {
        if (e instanceof ApiError && e.status === 401) return location.reload();
        if (e instanceof ApiError && e.status === 404) {
          // Finished a while ago: the saved copy is all there is.
          setMessages(await api<Message[]>(`conversations/${conversation}/messages`));
          return;
        }
      }
      stream = null;
      if (attempt > 0) {
        update((m) => ({ ...m, running: "Connection lost. Reconnecting…" }));
        await wait(Math.min(attempt * 1000, 5000));
      }
    }
  }

  async function send() {
    const text = input.trim();
    if (!text || busy) return;
    setBusy(true);
    setError("");
    try {
      let conversation = current;
      if (!conversation) {
        conversation = await api<Conversation>("conversations", "POST", draft);
        setCurrent(conversation);
      }
      const controller = new AbortController();
      const stream = await chat(conversation.id, { message: text, document_ids: attached, model }, controller.signal);
      connection.current = controller; // only once accepted, so that waking the phone cannot cancel sending
      setInput("");
      setAttached([]);
      setMessages((all) => [...all, { ...BLANK, id: `user-${Date.now()}`, role: "user", content: text }]);
      await receive(conversation.id, addReply(), stream);
    } catch (e) {
      report(e);
    } finally {
      connection.current = null;
      setBusy(false);
      refreshConversations().catch(report);
    }
  }

  async function signOut() {
    await api("session", "DELETE").catch(report);
    location.reload();
  }

  const providers = status?.providers;
  const noModel = providers && !Object.entries(providers).some(([k, p]) => p.available && (k === "local" || !settings.local_only));

  return (
    <div className={settings.local_only ? "workspace sealed" : "workspace"} data-panel={panel ?? undefined}>
      {panel && <button className="backdrop" aria-label="Close menu" onClick={() => setPanel(null)} />}
      <nav aria-label="Conversations">
        <h1>FrankLIN</h1>
        <button onClick={startNew} disabled={busy}>New conversation</button>
        <ul>
          {conversations.map((c) => (
            <li key={c.id} className={c.id === current?.id ? "active" : undefined}>
              <button className="quiet title" disabled={busy} onClick={() => open(c)}>
                {c.title}
                {(c.local_only || c.running) && <small>{[c.local_only && "Local-Only", c.running && "replying"].filter(Boolean).join(", ")}</small>}
              </button>
              <button className="quiet" disabled={busy} onClick={() => remove(c)} aria-label={`Delete ${c.title}`}>×</button>
            </li>
          ))}
        </ul>
        <button className="quiet signout" onClick={signOut}>Sign out</button>
      </nav>

      <main>
        <header>
          <button className="menu" aria-expanded={panel === "chats"} onClick={() => setPanel("chats")}>Chats</button>
          <button className="menu last" aria-expanded={panel === "documents"} onClick={() => setPanel("documents")}>
            Documents{attached.length > 0 && ` (${attached.length})`}
          </button>
          <div className="segments" role="group" aria-label="Framework">
            {(["ghana", "global"] as const).map((f) => (
              <button
                key={f}
                aria-pressed={settings.framework === f}
                disabled={busy}
                title={f === "ghana" ? "GhIS, GRA, Lands Commission, GHS" : "IVSC, RICS, IFRS/GAAP, USD"}
                onClick={() => configure({ framework: f })}
              >
                {f === "ghana" ? "Ghana" : "Global"}
              </button>
            ))}
          </div>
          <label className="check">
            <input
              type="checkbox"
              checked={settings.local_only}
              disabled={busy || (!!current && current.local_only)}
              onChange={(e) => configure({ local_only: e.target.checked })}
            />
            Local-Only
          </label>
          <span className="seal">
            {settings.local_only
              ? "Nothing here leaves your machine. This stays on for the whole conversation."
              : "Prompts may go to a cloud model."}
          </span>
        </header>

        <div className="log" ref={log}>
          {messages.length === 0 && (
            <section className="empty">
              <h2>What are you working on?</h2>
              <ul>
                {EXAMPLES.map((x) => (
                  <li key={x}><button className="example" onClick={() => setInput(x)}>{x}</button></li>
                ))}
              </ul>
            </section>
          )}
          {messages.map((m) => <MessageView key={m.id} message={m} />)}
        </div>

        <form onSubmit={(e) => { e.preventDefault(); send(); }}>
          {error && <p className="error" role="alert">{error}</p>}
          {noModel && (
            <p className="error">
              No model is available{settings.local_only ? " for Local-Only work" : ""}. Start Ollama with {providers.local.model}
              {settings.local_only ? "." : ", or set a cloud API key."}
            </p>
          )}
          <textarea
            value={input}
            onChange={(e) => setInput(e.target.value)}
            onKeyDown={(e) => {
              // On a touch keyboard Enter makes a new line, since there is no Shift+Enter.
              const touch = matchMedia("(pointer: coarse)").matches;
              if (e.key === "Enter" && !e.shiftKey && !touch && !e.nativeEvent.isComposing) {
                e.preventDefault();
                send();
              }
            }}
            rows={3}
            placeholder="Ask a question or describe the job"
            aria-label="Message"
          />
          <div className="actions">
            <select value={model} onChange={(e) => setModel(e.target.value as ModelChoice)} aria-label="Model">
              <option value="auto">Choose model for me</option>
              {(["local", "claude", "gemini"] as const).map((k) => (
                <option key={k} value={k} disabled={!providers?.[k].available || (settings.local_only && k !== "local")}>
                  {k === "local" ? "Local" : k === "claude" ? "Claude" : "Gemini"}
                  {providers && !providers[k].available ? " (not set up)" : ""}
                </option>
              ))}
            </select>
            {attached.length > 0 && <span className="hint">{attached.length} document{attached.length > 1 && "s"} attached</span>}
            {busy ? (
              <button type="button" onClick={() => current && api(`conversations/${current.id}/stop`, "POST").catch(report)}>Stop</button>
            ) : (
              <button className="primary" disabled={!input.trim()}>Send</button>
            )}
          </div>
        </form>
      </main>

      <Documents
        docs={docs}
        categories={status?.categories ?? ["other"]}
        attached={attached}
        localOnly={settings.local_only}
        onAttach={setAttached}
        onChange={() => refreshDocs().catch(report)}
      />
    </div>
  );
}
