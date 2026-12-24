import { useRef, useState } from "react";
import { api, type Doc } from "@/lib/api";

type Props = {
  docs: Doc[];
  categories: string[];
  attached: string[];
  localOnly: boolean;
  onAttach: (ids: string[]) => void;
  onChange: () => Promise<void>;
};

export function Documents({ docs, categories, attached, localOnly, onAttach, onChange }: Props) {
  const file = useRef<HTMLInputElement>(null);
  const [category, setCategory] = useState("other");
  const [confidential, setConfidential] = useState(false);
  const [status, setStatus] = useState("");

  async function upload(files: FileList) {
    const messages: string[] = [];
    for (const f of files) {
      setStatus(`Reading ${f.name}…`);
      const form = new FormData();
      form.set("file", f);
      form.set("category", category);
      form.set("confidential", String(confidential));
      try {
        const doc = await api<Doc & { marked_confidential_automatically: boolean }>("documents", "POST", form);
        if (doc.marked_confidential_automatically) {
          messages.push(`${doc.name} contains personal ID numbers, so it was marked confidential.`);
        }
      } catch (e) {
        messages.push(`${f.name}: ${(e as Error).message}`);
      }
    }
    if (file.current) file.current.value = "";
    setStatus(messages.join(" "));
    await onChange();
  }

  async function remove(doc: Doc) {
    if (!confirm(`Delete “${doc.name}”? This cannot be undone.`)) return;
    try {
      await api(`documents/${doc.id}`, "DELETE");
      onAttach(attached.filter((id) => id !== doc.id));
      await onChange();
    } catch (e) {
      setStatus((e as Error).message);
    }
  }

  return (
    <aside className="documents" aria-label="Documents">
      <h2>Documents</h2>
      <p className="hint">FrankLIN searches these when it needs to. Tick one to include it in full with your next message.</p>
      <ul>
        {docs.map((d) => {
          const blocked = d.confidential && !localOnly;
          return (
            <li key={d.id}>
              <label title={blocked ? "Confidential: only usable in a Local-Only conversation" : d.name}>
                <input
                  type="checkbox"
                  disabled={blocked}
                  checked={attached.includes(d.id)}
                  onChange={(e) => onAttach(e.target.checked ? [...attached, d.id] : attached.filter((id) => id !== d.id))}
                />
                <span>
                  {d.name}
                  <small>{d.confidential ? `${d.category}, confidential` : d.category}</small>
                </span>
              </label>
              <button className="quiet" onClick={() => remove(d)} aria-label={`Delete ${d.name}`}>×</button>
            </li>
          );
        })}
      </ul>
      <fieldset>
        <legend>Add documents</legend>
        <label className="field">
          Category
          <select value={category} onChange={(e) => setCategory(e.target.value)}>
            {categories.map((c) => (
              <option key={c}>{c}</option>
            ))}
          </select>
        </label>
        <label className="check">
          <input type="checkbox" checked={confidential} onChange={(e) => setConfidential(e.target.checked)} />
          Confidential (never sent to the cloud)
        </label>
        <input
          ref={file}
          type="file"
          multiple
          accept=".pdf,.docx,.xlsx,.txt,.md,.csv"
          aria-label="Choose files"
          onChange={(e) => e.target.files?.length && upload(e.target.files)}
        />
        {status && <p className="hint" role="status">{status}</p>}
      </fieldset>
    </aside>
  );
}
