export type Framework = "ghana" | "global";
export type ModelChoice = "auto" | "local" | "claude" | "gemini";

export type Conversation = { id: string; title: string; framework: Framework; local_only: boolean; running: boolean };
export type Doc = { id: string; name: string; category: string; confidential: boolean };
export type Status = {
  providers: Record<"local" | "claude" | "gemini", { model: string; available: boolean }>;
  sandbox: boolean;
  categories: string[];
};

export type Activity =
  | { type: "tool"; name: string; input: unknown; output: string; is_error: boolean }
  | { type: "citation"; document_id: string; document: string; location: string }
  | { type: "artifact"; id: string; name: string }
  | { type: "note"; text: string };

export type StreamEvent =
  | Activity
  | { type: "route"; provider: string; model: string; reason: string }
  | { type: "text"; text: string }
  | { type: "tool_start"; name: string }
  | { type: "error"; message: string }
  | { type: "stopped" }
  | { type: "done"; input_tokens: number; cached_tokens: number; output_tokens: number };

export type Message = {
  id: string;
  role: "user" | "assistant";
  content: string;
  activity: Activity[];
  provider: string | null;
  model: string | null;
  reason?: string;
  running?: string;
  error?: string;
};

export class ApiError extends Error {
  constructor(message: string, readonly status: number) {
    super(message);
  }
}

async function check(response: Response): Promise<Response> {
  if (response.ok) return response;
  const body = await response.json().catch(() => null);
  const detail = body?.detail;
  throw new ApiError(typeof detail === "string" ? detail : `Request failed (${response.status})`, response.status);
}

export async function api<T>(path: string, method = "GET", body?: unknown): Promise<T> {
  const form = body instanceof FormData;
  const response = await check(
    await fetch(`/api/${path}`, {
      method,
      headers: body && !form ? { "content-type": "application/json" } : undefined,
      body: form ? body : body ? JSON.stringify(body) : undefined,
    }),
  );
  return response.status === 204 ? (undefined as T) : response.json();
}

async function* events(response: Response): AsyncGenerator<StreamEvent> {
  const reader = response.body!.pipeThrough(new TextDecoderStream()).getReader();
  let buffer = "";
  for (;;) {
    const { done, value } = await reader.read();
    if (done) return;
    buffer += value;
    const blocks = buffer.split("\n\n");
    buffer = blocks.pop()!;
    for (const block of blocks) if (block.startsWith("data: ")) yield JSON.parse(block.slice("data: ".length));
  }
}

export async function chat(
  conversation: string,
  body: { message: string; document_ids: string[]; model: ModelChoice },
  signal: AbortSignal,
) {
  const init = { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(body), signal };
  return events(await check(await fetch(`/api/conversations/${conversation}/chat`, init)));
}

/** Replays the current reply from its start and follows it. */
export async function rejoin(conversation: string, signal: AbortSignal) {
  return events(await check(await fetch(`/api/conversations/${conversation}/stream`, { signal })));
}
