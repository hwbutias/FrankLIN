"""Common interface over the model backends.

A provider opens a ChatSession per user turn. The session keeps the
conversation in the provider's native format, so opaque blocks (Claude thinking,
Gemini thought signatures) are replayed untouched during the tool loop.
"""

from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Protocol


@dataclass
class ToolCall:
    id: str
    name: str
    args: object  # unvalidated model output


@dataclass
class ToolResult:
    call: ToolCall
    content: str
    is_error: bool = False


@dataclass
class ToolSpec:
    name: str
    description: str
    schema: dict


@dataclass
class Turn:
    """What one model call ended with."""

    tool_calls: list[ToolCall] = field(default_factory=list)
    input_tokens: int = 0  # includes cached_tokens
    cached_tokens: int = 0
    output_tokens: int = 0
    note: str = ""  # shown to the user, e.g. truncation


class ProviderError(Exception):
    """A failure safe to show the user; triggers fallback if nothing was streamed."""


class ChatSession(Protocol):
    def step(self, results: list[ToolResult]) -> AsyncIterator[str | Turn]:
        """Stream text deltas, then exactly one Turn."""
        ...


class Provider(Protocol):
    name: str
    model: str
    context_tokens: int
    small: bool  # slow or limited: gets only the tools a request calls for

    async def available(self) -> bool: ...

    def open(self, system: str, history: list[tuple[str, str]], tools: list[ToolSpec]) -> ChatSession: ...
