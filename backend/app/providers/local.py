import json
import uuid

import httpx

from ..routing import estimate_tokens
from . import ProviderError, ToolCall, ToolResult, ToolSpec, Turn


class LocalProvider:
    """Open-weights models on the user's own hardware, served by Ollama."""

    name = "local"
    small = True

    def __init__(self, base_url: str, model: str, context_tokens: int, transport: httpx.AsyncBaseTransport | None = None):
        self.model, self.context_tokens = model, context_tokens
        # trust_env=False: never send local traffic through an HTTP proxy.
        self.client = httpx.AsyncClient(
            base_url=base_url, timeout=httpx.Timeout(600, connect=3), transport=transport, trust_env=False
        )

    async def available(self) -> bool:
        try:
            tags = (await self.client.get("/api/tags", timeout=2)).raise_for_status().json()
        except (httpx.HTTPError, ValueError):
            return False
        wanted = self.model if ":" in self.model else f"{self.model}:latest"
        return any(m.get("name") == wanted for m in tags.get("models", []))

    def open(self, system: str, history: list[tuple[str, str]], tools: list[ToolSpec]) -> "LocalSession":
        return LocalSession(self, system, history, tools)


class LocalSession:
    def __init__(self, provider: LocalProvider, system, history, tools):
        self.provider = provider
        self.messages = [{"role": "system", "content": system}]
        self.messages += [{"role": role, "content": text} for role, text in history]
        self.tools = [
            {"type": "function", "function": {"name": t.name, "description": t.description, "parameters": t.schema}}
            for t in tools
        ]

    async def step(self, results: list[ToolResult]):
        for r in results:
            content = f"ERROR: {r.content}" if r.is_error else r.content
            self.messages.append({"role": "tool", "tool_name": r.call.name, "content": content})
        size = estimate_tokens(json.dumps([self.messages, self.tools], ensure_ascii=False))
        if size > self.provider.context_tokens:  # Ollama would silently drop the start of the conversation
            raise ProviderError("This no longer fits in the local model's memory. Start a new conversation or use a smaller document.")
        body = {
            "model": self.provider.model,
            "messages": self.messages,
            "tools": self.tools,
            "stream": True,
            "keep_alive": "30m",  # reloading a model takes a laptop a long time
            # Ollama's default window is small and it truncates silently.
            "options": {"num_ctx": self.provider.context_tokens},
        }
        text, calls, last = "", [], {}
        try:
            async with self.provider.client.stream("POST", "/api/chat", json=body) as response:
                if response.status_code != 200:
                    detail = (await response.aread()).decode(errors="replace")[:300]
                    raise ProviderError(f"Local model error: {detail}")
                async for line in response.aiter_lines():
                    if not line:
                        continue
                    last = json.loads(line)
                    if "error" in last:
                        raise ProviderError(f"Local model error: {last['error']}")
                    message = last.get("message", {})
                    calls += message.get("tool_calls") or []
                    if delta := message.get("content"):
                        text += delta
                        yield delta
        except httpx.HTTPError as e:
            raise ProviderError("Could not reach the local model. Is Ollama running?") from e

        self.messages.append({"role": "assistant", "content": text, **({"tool_calls": calls} if calls else {})})
        turn = Turn(input_tokens=last.get("prompt_eval_count", 0), output_tokens=last.get("eval_count", 0))
        if last.get("done_reason") == "length":
            turn.note = "The reply is incomplete (the local model's context is full)."
        elif not last.get("done"):
            turn.note = "The reply is incomplete (the local model stopped early)."
        else:
            turn.tool_calls = [
                ToolCall(uuid.uuid4().hex, c["function"]["name"], c["function"].get("arguments", {})) for c in calls
            ]
        yield turn
