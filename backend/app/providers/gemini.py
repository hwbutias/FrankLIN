import os
import uuid

import httpx
from google import genai
from google.genai import errors, types

from . import ProviderError, ToolCall, ToolResult, ToolSpec, Turn


class GeminiProvider:
    name = "gemini"
    small = False

    def __init__(self, model: str, context_tokens: int):
        self.model, self.context_tokens = model, context_tokens
        self._client: genai.Client | None = None

    @property
    def client(self) -> genai.Client:
        self._client = self._client or genai.Client()
        return self._client

    async def available(self) -> bool:
        return bool(os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY"))

    def open(self, system: str, history: list[tuple[str, str]], tools: list[ToolSpec]) -> "GeminiSession":
        return GeminiSession(self, system, history, tools)


class GeminiSession:
    def __init__(self, provider: GeminiProvider, system, history, tools):
        self.provider = provider
        self.contents = [
            types.Content(role="model" if role == "assistant" else "user", parts=[types.Part(text=text)])
            for role, text in history
        ]
        declarations = [
            types.FunctionDeclaration(name=t.name, description=t.description, parameters_json_schema=t.schema)
            for t in tools
        ]
        self.config = types.GenerateContentConfig(
            system_instruction=system,
            tools=[types.Tool(function_declarations=declarations)] if declarations else None,
            automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
        )

    async def step(self, results: list[ToolResult]):
        if results:
            self.contents.append(
                types.Content(
                    role="user",
                    parts=[
                        types.Part(
                            function_response=types.FunctionResponse(
                                id=r.call.id,
                                name=r.call.name,
                                response={"error" if r.is_error else "output": r.content},
                            )
                        )
                        for r in results
                    ],
                )
            )
        parts: list[types.Part] = []
        turn, finish = Turn(), None
        try:
            stream = await self.provider.client.aio.models.generate_content_stream(
                model=self.provider.model, contents=self.contents, config=self.config
            )
            async for chunk in stream:
                if chunk.usage_metadata:
                    u = chunk.usage_metadata
                    turn.input_tokens = u.prompt_token_count or 0
                    turn.cached_tokens = u.cached_content_token_count or 0
                    turn.output_tokens = (u.candidates_token_count or 0) + (u.thoughts_token_count or 0)
                if not chunk.candidates:
                    if chunk.prompt_feedback and chunk.prompt_feedback.block_reason:
                        finish = f"prompt blocked: {chunk.prompt_feedback.block_reason.value}"
                    continue
                candidate = chunk.candidates[0]
                if candidate.finish_reason:
                    finish = candidate.finish_reason.value
                for part in (candidate.content and candidate.content.parts) or []:
                    if part.function_call and not part.function_call.id:
                        part.function_call.id = uuid.uuid4().hex
                    parts.append(part)
                    if part.text and not part.thought:
                        yield part.text
        except errors.APIError as e:
            raise ProviderError(f"Gemini API error: {e.message}") from e
        except httpx.HTTPError as e:
            raise ProviderError("Could not reach the Gemini API.") from e

        if parts:
            self.contents.append(types.Content(role="model", parts=parts))
        if finish == "STOP":
            calls = [p.function_call for p in parts if p.function_call]
            turn.tool_calls = [ToolCall(c.id, c.name, c.args or {}) for c in calls]
        else:
            turn.note = f"The reply is incomplete (stopped by: {finish or 'connection'})."
        yield turn
