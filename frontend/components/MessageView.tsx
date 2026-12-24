import { memo } from "react";
import Markdown from "react-markdown";
import remarkGfm from "remark-gfm";
import type { Activity, Message } from "@/lib/api";

const label = (tool: string) => tool.replaceAll("_", " ");

function pretty(output: string): string {
  try {
    const value = JSON.parse(output);
    return Array.isArray(value.steps) ? value.steps.join("\n") : JSON.stringify(value, null, 2);
  } catch {
    return output;
  }
}

function Extras({ activity }: { activity: Activity[] }) {
  const tools = activity.filter((a) => a.type === "tool");
  const files = activity.filter((a) => a.type === "artifact");
  const notes = activity.filter((a) => a.type === "note");
  const sources = [
    ...new Set(activity.flatMap((a) => (a.type === "citation" ? [a.location ? `${a.document}, ${a.location}` : a.document] : []))),
  ];
  return (
    <>
      {files.map((f) => (
        <a key={f.id} className="file" href={`/api/artifacts/${f.id}`} download={f.name}>
          Download {f.name}
        </a>
      ))}
      {notes.map((n, i) => (
        <p key={i} className="note">{n.text}</p>
      ))}
      {sources.length > 0 && <p className="sources">Searched: {sources.join("; ")}</p>}
      {tools.map((t, i) => (
        <details key={i} className="working">
          <summary>
            {label(t.name)}
            {t.is_error && " (failed)"}
          </summary>
          <pre>{pretty(t.output)}</pre>
        </details>
      ))}
    </>
  );
}

export const MessageView = memo(function MessageView({ message: m }: { message: Message }) {
  if (m.role === "user") return <article className="user">{m.content}</article>;
  return (
    <article className="assistant">
      <Markdown
        remarkPlugins={[remarkGfm]}
        // Images are dropped: a remote image URL can carry conversation data out.
        disallowedElements={["img"]}
        components={{ a: ({ href, children }) => <a href={href} target="_blank" rel="noreferrer">{children}</a> }}
      >
        {m.content}
      </Markdown>
      {m.running && <p className="running" role="status">{m.running}</p>}
      {m.error && <p className="error" role="alert">{m.error}</p>}
      <Extras activity={m.activity} />
      {m.model && (
        <footer>
          {m.provider === "local" ? "On this machine" : "Cloud"}: {m.model}
          {m.reason && ` (${m.reason})`}
        </footer>
      )}
    </article>
  );
});
