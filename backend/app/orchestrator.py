"""Runs one user turn: route, stream, call tools, fall back, persist."""

import asyncio
import json
from collections.abc import AsyncIterator
from dataclasses import dataclass

from sqlalchemy import select

from .db import Conversation, Document, Message, get_owned, owned, session
from .prompts import system_prompt
from .providers import Provider, ProviderError, ToolSpec, Turn
from .rag import KnowledgeBase, visible_documents
from .routing import LOCAL, estimate_tokens, route
from .tools import ToolContext, run_tool, select_tools, tool_specs

MAX_ROUNDS = 20
REPLY_RESERVE = 0.15  # share of the context window kept free for the reply and tool results


class ChatRefused(Exception):
    """The request breaks a rule (e.g. confidentiality) and was not sent anywhere."""


@dataclass
class Orchestrator:
    providers: dict[str, Provider]
    knowledge: KnowledgeBase
    sandbox_url: str

    def begin(self, tenant_id: str, conversation_id: str, prompt: str, document_ids: list[str], choice: str) -> Conversation:
        """Check the request and store the user's message."""
        with session() as db:
            conversation = get_owned(db, Conversation, tenant_id, conversation_id)
            if conversation is None:
                raise LookupError("conversation")
            if conversation.local_only and choice not in ("auto", LOCAL):
                raise ChatRefused("This conversation is Local-Only and cannot use a cloud model.")
            for document_id in document_ids:
                doc = get_owned(db, Document, tenant_id, document_id)
                if doc is None:
                    raise LookupError("document")
                if doc.confidential and not conversation.local_only:
                    raise ChatRefused(f"“{doc.name}” is confidential. Use it in a Local-Only conversation.")
            db.add(
                Message(
                    tenant_id=tenant_id,
                    conversation_id=conversation_id,
                    role="user",
                    content=prompt,
                    document_ids=document_ids,
                )
            )
            db.commit()
            return conversation

    def _history(self, conversation: Conversation) -> tuple[list[tuple[str, str]], list[str]]:
        """The conversation as sent to a model, and the user's own words without attachments.

        Rebuilt identically every turn, so provider prompt caches keep hitting."""
        history, requests = [], []
        with session() as db:
            rows = db.scalars(
                owned(Message, conversation.tenant_id)
                .where(Message.conversation_id == conversation.id)
                .order_by(Message.created_at)
            )
            for m in rows:
                if m.role == "assistant":
                    history.append(("assistant", m.content))
                    continue
                requests.append(m.content)
                parts = []
                for document_id in m.document_ids:
                    doc = get_owned(db, Document, conversation.tenant_id, document_id)
                    if doc is None:
                        parts.append("[An attached document has since been deleted]")
                    elif doc.confidential and not conversation.local_only:
                        parts.append("[An attached document has since been marked confidential]")
                    else:
                        parts.append(f"<document id={doc.id} name={json.dumps(doc.name)}>\n{doc.text}\n</document>")
                parts.append(f"[Date: {m.created_at:%A %Y-%m-%d}]\n{m.content}")
                history.append(("user", "\n\n".join(parts)))
        return history, requests

    async def run(self, conversation: Conversation, prompt: str, choice: str) -> AsyncIterator[dict]:
        history, requests = self._history(conversation)
        has_documents = bool(visible_documents(conversation.tenant_id, conversation.local_only))
        full_context = "\n".join(text for _, text in history)

        def setup_for(p: Provider) -> tuple[str, list[ToolSpec], int]:
            system = system_prompt(conversation.framework, brief=p.small)
            only = select_tools(requests, has_documents=has_documents) if p.small else None
            specs = tool_specs(bool(self.sandbox_url), only)
            return system, specs, estimate_tokens(system + json.dumps([[s.description, s.schema] for s in specs]))

        def limit(p: Provider) -> int:
            return int(p.context_tokens * (1 - REPLY_RESERVE))

        decision = route(
            prompt,
            full_context,
            local_only=conversation.local_only,
            choice=choice,
            local_limit=limit(self.providers[LOCAL]) - setup_for(self.providers[LOCAL])[2],
        )
        problems = []
        for name in decision.providers:
            provider = self.providers[name]
            system, specs, overhead = setup_for(provider)
            if estimate_tokens(full_context) + overhead > limit(provider):
                problems.append(f"{name}: the conversation is too long for {provider.model}")
                continue
            if not await provider.available():
                problems.append(f"{name}: not set up or not running")
                continue
            reason = decision.reason + (f"; {problems[-1]}" if problems else "")
            yield {"type": "route", "provider": name, "model": provider.model, "reason": reason}
            started = False
            try:
                async for event in self._serve(conversation, provider, system, history, specs):
                    started = True
                    yield event
                return
            except ProviderError as e:
                problems.append(f"{name}: {e}")
                if started:  # part of an answer is already on screen; do not start over
                    break
        yield {"type": "error", "message": "No reply could be completed. " + "; ".join(problems)}

    async def _serve(self, conversation, provider: Provider, system, history, specs) -> AsyncIterator[dict]:
        ctx = ToolContext(
            conversation.tenant_id, conversation.id, conversation.local_only, self.knowledge, self.sandbox_url,
            page_chars=min(20_000, provider.context_tokens),
        )
        chat = provider.open(system, history, specs)
        text, activity, usage = "", [], Turn()
        results = []
        try:
            for _ in range(MAX_ROUNDS):
                turn = Turn()
                if text and not text.endswith("\n"):  # keep text from separate rounds apart
                    text += "\n\n"
                    yield {"type": "text", "text": "\n\n"}
                async for item in chat.step(results):
                    if isinstance(item, Turn):
                        turn = item
                    else:
                        text += item
                        yield {"type": "text", "text": item}
                usage.input_tokens += turn.input_tokens
                usage.cached_tokens += turn.cached_tokens
                usage.output_tokens += turn.output_tokens
                if turn.note:
                    activity.append({"type": "note", "text": turn.note})
                    yield activity[-1]
                if not turn.tool_calls:
                    break
                results = []
                for call in turn.tool_calls:
                    yield {"type": "tool_start", "name": call.name}
                    result = await run_tool(call, ctx)
                    results.append(result)
                    produced = [{"type": "tool", "name": call.name, "input": call.args, "output": result.content, "is_error": result.is_error}]
                    produced += [e for e in ctx.events if e not in activity]
                    ctx.events.clear()
                    for event in produced:
                        activity.append(event)
                        yield event
            else:
                activity.append({"type": "note", "text": f"Stopped after {MAX_ROUNDS} rounds of tool use."})
                yield activity[-1]
            yield {
                "type": "done",
                "input_tokens": usage.input_tokens,
                "cached_tokens": usage.cached_tokens,
                "output_tokens": usage.output_tokens,
            }
        except asyncio.CancelledError:
            activity.append({"type": "note", "text": "Stopped."})
            raise
        finally:  # also when the user stops the reply or the provider fails midway
            if text.strip() or activity:
                self._store_reply(conversation, provider, text.strip(), activity, usage)

    def _store_reply(self, conversation, provider, text, activity, usage: Turn) -> None:
        with session() as db:
            # The conversation may have been deleted while the reply was streaming.
            if db.scalar(select(Conversation.id).where(Conversation.id == conversation.id)) is None:
                return
            db.add(
                Message(
                    tenant_id=conversation.tenant_id,
                    conversation_id=conversation.id,
                    role="assistant",
                    content=text or "(No text reply.)",
                    activity=json.dumps(activity),
                    provider=provider.name,
                    model=provider.model,
                    input_tokens=usage.input_tokens,
                    cached_tokens=usage.cached_tokens,
                    output_tokens=usage.output_tokens,
                )
            )
            db.commit()
