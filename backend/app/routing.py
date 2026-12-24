"""Smart Router: decides which provider(s) may serve a turn, and in what order."""

import re
from dataclasses import dataclass

LOCAL, CLAUDE, GEMINI = "local", "claude", "gemini"
CHOICES = ("auto", LOCAL, CLAUDE, GEMINI)

LONG_CONTEXT_TOKENS = 200_000
LONG_PROMPT_CHARS = 1_500

# Ghana Card (GHA-000000000-0) and legacy SSNIT numbers (A000000000000).
SENSITIVE = re.compile(r"\bGHA-\d{9}-\d\b|\b[A-Z]\d{12}\b")

HEAVY = re.compile(
    r"\b(valu(e|ation|ing)|reconcil\w*|dcf|npv|irr|wacc|lbo|discounted|capitali[sz]ation|reversion|residual"
    r"|comparables?|drc|audit\w*|ifrs|gaap|tax\w*|vat|forecast\w*|regress\w*|arima|econometric\w*|model(l?ing)?"
    r"|code|debug\w*|refactor\w*|function|schema|api|architecture|kubernetes|docker|sql|python|typescript"
    r"|contract|lease|analy[sz]e|analysis|critical path|wbs|boq)\b",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class Route:
    providers: tuple[str, ...]  # try in order; later ones are fallbacks
    reason: str


def estimate_tokens(text: str) -> int:
    # Deliberately high, so size checks fail loudly instead of a model truncating.
    return len(text) // 3 + 1


def contains_sensitive_ids(text: str) -> bool:
    return bool(SENSITIVE.search(text))


def route(prompt: str, full_context: str, *, local_only: bool, choice: str, local_limit: int) -> Route:
    """`full_context` is everything that would be sent, including history and attachments."""
    if local_only:
        return Route((LOCAL,), "Local-Only conversation")
    if choice != "auto":
        return Route((choice,), "chosen by you")
    if contains_sensitive_ids(full_context):
        return Route((LOCAL,), "contains a personal ID number, kept on this machine")
    size = estimate_tokens(full_context)
    if size > LONG_CONTEXT_TOKENS:
        return Route((GEMINI, CLAUDE), "very long context")
    if size > local_limit:
        return Route((CLAUDE, GEMINI), "too long for the local model")
    if HEAVY.search(prompt) or len(prompt) > LONG_PROMPT_CHARS:
        return Route((CLAUDE, GEMINI, LOCAL), "complex or technical task")
    return Route((LOCAL, GEMINI, CLAUDE), "routine request")
