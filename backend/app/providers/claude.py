import os

import anthropic

from . import ProviderError, ToolCall, ToolResult, ToolSpec, Turn


class ClaudeProvider:
    name = "claude"
    small = False

    def __init__(self, model: str, effort: str, context_tokens: int):
        self.model, self.effort, self.context_tokens = model, effort, context_tokens
        self._client: anthropic.AsyncAnthropic | None = None

    @property
    def client(self) -> anthropic.AsyncAnthropic:
        self._client = self._client or anthropic.AsyncAnthropic()
        return self._client

    async def available(self) -> bool:
        return any(os.environ.get(k) for k in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_PROFILE"))

    def open(self, system: str, history: list[tuple[str, str]], tools: list[ToolSpec]) -> "ClaudeSession":
        return ClaudeSession(self, system, history, tools)


class ClaudeSession:
    def __init__(self, provider: ClaudeProvider, system, history, tools):
        self.provider = provider
        self.messages = [{"role": role, "content": text} for role, text in history]
        self.request = {
            "model": provider.model,
            "max_tokens": 64_000,
            "thinking": {"type": "adaptive"},
            "output_config": {"effort": provider.effort},
            # One breakpoint after tools+system (shared by every conversation) and
            # an automatic one that follows the growing message history.
            "system": [{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
            "cache_control": {"type": "ephemeral"},
            "tools": [
                {
                    "name": t.name,
                    "description": t.description,
                    "input_schema": t.schema,
                    "eager_input_streaming": True,
                }
                for t in tools
            ],
            "betas": ["server-side-fallback-2026-07-01"],
            "fallbacks": "default",
        }

    async def step(self, results: list[ToolResult]):
        if results:
            self.messages.append(
                {
                    "role": "user",
                    "content": [
                        {"type": "tool_result", "tool_use_id": r.call.id, "content": r.content, "is_error": r.is_error}
                        for r in results
                    ],
                }
            )
        try:
            async with self.provider.client.beta.messages.stream(**self.request, messages=self.messages) as stream:
                async for text in stream.text_stream:
                    yield text
                message = await stream.get_final_message()
        except anthropic.AuthenticationError as e:
            raise ProviderError("Claude rejected the API credentials.") from e
        except anthropic.RateLimitError as e:
            raise ProviderError("Claude is rate limited right now.") from e
        except anthropic.APIStatusError as e:
            raise ProviderError(f"Claude API error: {e.message}") from e
        except anthropic.APIConnectionError as e:
            raise ProviderError("Could not reach the Claude API.") from e
        except ValueError as e:  # tool input JSON the SDK could not parse at all
            raise ProviderError("Claude produced an unreadable tool call.") from e

        self.messages.append({"role": "assistant", "content": message.content})
        usage = message.usage
        cached = usage.cache_read_input_tokens or 0
        turn = Turn(
            input_tokens=usage.input_tokens + cached + (usage.cache_creation_input_tokens or 0),
            cached_tokens=cached,
            output_tokens=usage.output_tokens,
        )
        # Tool inputs are only complete when the model stopped *in order to* call.
        if message.stop_reason == "tool_use":
            turn.tool_calls = [ToolCall(b.id, b.name, b.input) for b in message.content if b.type == "tool_use"]
        elif message.stop_reason == "refusal":
            turn.note = "Claude declined this request."
        elif message.stop_reason != "end_turn":
            turn.note = f"The reply is incomplete (stopped by: {message.stop_reason})."
        yield turn
