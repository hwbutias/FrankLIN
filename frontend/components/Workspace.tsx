"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { api, chat, type Conversation, type Doc, type Framework, type Message, type ModelChoice, type Status } from "@/lib/api";
import { Documents } from "./Documents";
import { MessageView } from "./MessageView";

const EXAMPLES = [
  "Value an office let at GHS 100,000 a year net, reverting to GHS 150,000 in 3 years. Term yield 7%, reversion 8%.",
  "Build a 5-year DCF workbook: cash flows 400, 450, 500, 550, 600 (GHS '000), 18% discount rate, 5% terminal growth.",
  "What are VAT, NHIL and GETFund on a GHS 250,000 invoice, and how current are those rates?",
];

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
  const abort = useRef<AbortController | null>(null);
  const log = useRef<HTMLDivElement>(null);
  const settings = current ?? draft;

  const report = (e: unknown) => setError((e as Error).message);
  const refreshDocs = useCallback(async () => setDocs(await api<Doc[]>("documents")), []);
  const refreshConversations = useCallback(async () => setConversations(await api<Conversation[]>("conversations")), []);

  useEffect(() => {
    Promise.all([api<Status>("status").then(setStatus), refreshDocs(), refreshConversations()]).catch(report);
  }, [refreshDocs, refreshConversations]);

  // Follow the reply only while the reader is already at the bottom.
  useEffect(() => {
    const el = log.current;
    if (el && el.scrollHeight - el.scrollTop - el.clientHeight < 160) el.scrollTop = el.scrollHeight;
  }, [messages]);

  function startNew() {
    setCurrent(null);
    setMessages([]);
    setAttached([]);
    setError("");
  }

  async function open(c: Conversation) {
    setError("");
    try {
      setMessages(await api<Message[]>(`conversations/${c.id}/messages`));
      setCurrent(c);
      setAttached([]);
      requestAnimationFrame(() => log.current && (log.current.scrollTop = log.current.scrollHeight));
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

  async function send() {
    const text = input.trim();
    if (!text || busy) return;
    setBusy(true);
    setError("");
    const controller = (abort.current = new AbortController());
    const id = crypto.randomUUID();
    const update = (fn: (m: Message) => Message) => setMessages((all) => all.map((m) => (m.id === id ? fn(m) : m)));
    let accepted = false;
    try {
      let conversation = current;
      if (!conversation) {
        conversation = await api<Conversation>("conversations", "POST", draft);
        setCurrent(conversation);
      }
      const blank = { activity: [], provider: null, model: null };
      for await (const event of chat(conversation.id, { message: text, document_ids: attached, model }, controller.signal)) {
        if (!accepted) {
          accepted = true;
          setInput("");
          setAttached([]);
          setMessages((all) => [
            ...all,
            { ...blank, id: `${id}-user`, role: "user", content: text },
            { ...blank, id, role: "assistant", content: "", running: "Thinking…" },
          ]);
        }
        switch (event.type) {
          case "route":
            update((m) => ({ ...m, provider: event.provider, model: event.model, reason: event.reason }));
            break;
          case "text":
            update((m) => ({ ...m, content: m.content + event.text, running: undefined }));
            break;
          case "tool_start":
            update((m) => ({ ...m, running: `Running ${event.name.replaceAll("_", " ")}…` }));
            break;
          case "error":
            update((m) => ({ ...m, error: event.message }));
            break;
          case "done":
            break;
          default:
            update((m) => ({ ...m, activity: [...m.activity, event], running: "Thinking…" }));
        }
      }
    } catch (e) {
      if (controller.signal.aborted) update((m) => ({ ...m, activity: [...m.activity, { type: "note", text: "Stopped." }] }));
      else if (accepted) update((m) => ({ ...m, error: (e as Error).message }));
      else report(e);
    } finally {
      update((m) => ({ ...m, running: undefined }));
      setBusy(false);
      refreshConversations().catch(report);
    }
  }

  const providers = status?.providers;
  const noModel = providers && !Object.entries(providers).some(([k, p]) => p.available && (k === "local" || !settings.local_only));

  return (
    <div className={settings.local_only ? "workspace sealed" : "workspace"}>
      <nav aria-label="Conversations">
        <h1>FrankLIN</h1>
        <button onClick={startNew} disabled={busy}>New conversation</button>
        <ul>
          {conversations.map((c) => (
            <li key={c.id} className={c.id === current?.id ? "active" : undefined}>
              <button className="quiet title" disabled={busy} onClick={() => open(c)}>
                {c.title}
                {c.local_only && <small>Local-Only</small>}
              </button>
              <button className="quiet" disabled={busy} onClick={() => remove(c)} aria-label={`Delete ${c.title}`}>×</button>
            </li>
          ))}
        </ul>
      </nav>

      <main>
        <header>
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
              if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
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
              <button type="button" onClick={() => abort.current?.abort()}>Stop</button>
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
