import asyncio
import json
import secrets
from contextlib import asynccontextmanager
from typing import Annotated, Literal
from urllib.parse import quote

from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, Request, Response, UploadFile
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from qdrant_client import AsyncQdrantClient

from .config import get_settings
from .db import Artifact, Conversation, Document, Message, engine, get_owned, owned, session
from .documents import UnreadableDocument, extract_text
from .orchestrator import ChatRefused, Orchestrator
from .providers.claude import ClaudeProvider
from .providers.gemini import GeminiProvider
from .providers.local import LocalProvider
from .rag import Embedder, KnowledgeBase, RetrievalError, visible_documents
from .routing import contains_sensitive_ids
from .runs import Run, Runs

CATEGORIES = ("report", "comparables", "standard", "regulation", "financial", "other")


@asynccontextmanager
async def lifespan(app: FastAPI):
    s = get_settings()
    engine()
    qdrant = AsyncQdrantClient(url=s.qdrant_url) if s.qdrant_url else AsyncQdrantClient(path=str(s.data_dir / "qdrant"))
    app.state.knowledge = KnowledgeBase(qdrant, Embedder(s.ollama_url, s.embed_model))
    app.state.orchestrator = Orchestrator(
        providers={
            "local": LocalProvider(s.ollama_url, s.local_model, s.local_context_tokens),
            "claude": ClaudeProvider(s.claude_model, s.claude_effort, s.cloud_context_tokens),
            "gemini": GeminiProvider(s.gemini_model, s.cloud_context_tokens),
        },
        knowledge=app.state.knowledge,
        sandbox_url=s.sandbox_url,
    )
    app.state.runs = Runs()
    yield
    await app.state.runs.close()
    await qdrant.close()


app = FastAPI(title="FrankLIN", lifespan=lifespan)


def current_tenant(authorization: Annotated[str, Header()] = "") -> str:
    """The one place that decides whose data a request sees.

    Phase 1 has a single tenant. Phase 3 replaces this body with a check of the
    Clerk/Auth0 token; everything below already works per tenant.
    """
    token = get_settings().api_token
    if token and not secrets.compare_digest(authorization.encode(), f"Bearer {token}".encode()):
        raise HTTPException(401, "Invalid or missing API token")
    return "personal"


Tenant = Annotated[str, Depends(current_tenant)]


def _found[T](row: T | None) -> T:
    if row is None:
        raise HTTPException(404, "Not found")
    return row


@app.get("/health")
async def health():
    return {"ok": True}


@app.get("/status")
async def status(request: Request, _: Tenant):
    o: Orchestrator = request.app.state.orchestrator
    up = await asyncio.gather(*(p.available() for p in o.providers.values()))
    return {
        "providers": {p.name: {"model": p.model, "available": ok} for p, ok in zip(o.providers.values(), up)},
        "sandbox": bool(o.sandbox_url),
        "categories": CATEGORIES,
    }


class NewConversation(BaseModel):
    framework: Literal["ghana", "global"] = "ghana"
    local_only: bool = False


class ConversationPatch(BaseModel):
    framework: Literal["ghana", "global"] | None = None
    local_only: bool | None = None


def _conversation_json(c: Conversation, request: Request) -> dict:
    return {
        "id": c.id,
        "title": c.title,
        "framework": c.framework,
        "local_only": c.local_only,
        "running": request.app.state.runs.active(c.id),
    }


@app.get("/conversations")
def list_conversations(request: Request, tenant: Tenant):
    with session() as db:
        rows = db.scalars(owned(Conversation, tenant).order_by(Conversation.created_at.desc()))
        return [_conversation_json(c, request) for c in rows]


@app.post("/conversations", status_code=201)
def create_conversation(body: NewConversation, request: Request, tenant: Tenant):
    with session() as db:
        c = Conversation(tenant_id=tenant, title="New conversation", **body.model_dump())
        db.add(c)
        db.commit()
        return _conversation_json(c, request)


@app.patch("/conversations/{conversation_id}")
def update_conversation(conversation_id: str, body: ConversationPatch, request: Request, tenant: Tenant):
    with session() as db:
        c = _found(get_owned(db, Conversation, tenant, conversation_id))
        if request.app.state.runs.active(conversation_id):
            raise HTTPException(409, "Wait for the reply to finish, or stop it first.")
        if body.local_only is False and c.local_only:
            raise HTTPException(409, "Local-Only cannot be turned off: earlier messages may be confidential. Start a new conversation.")
        c.local_only = c.local_only or bool(body.local_only)
        c.framework = body.framework or c.framework
        db.commit()
        return _conversation_json(c, request)


@app.delete("/conversations/{conversation_id}", status_code=204)
async def delete_conversation(conversation_id: str, request: Request, tenant: Tenant):
    with session() as db:
        _found(get_owned(db, Conversation, tenant, conversation_id))
    await request.app.state.runs.stop(conversation_id)
    with session() as db:
        db.delete(_found(get_owned(db, Conversation, tenant, conversation_id)))
        db.commit()


@app.get("/conversations/{conversation_id}/messages")
def list_messages(conversation_id: str, tenant: Tenant):
    with session() as db:
        _found(get_owned(db, Conversation, tenant, conversation_id))
        rows = db.scalars(
            owned(Message, tenant).where(Message.conversation_id == conversation_id).order_by(Message.created_at)
        )
        return [
            {
                "id": m.id,
                "role": m.role,
                "content": m.content,
                "activity": json.loads(m.activity),
                "provider": m.provider,
                "model": m.model,
            }
            for m in rows
        ]


class ChatBody(BaseModel):
    message: str = Field(min_length=1, max_length=2_000_000)
    document_ids: list[str] = Field([], max_length=20)
    model: Literal["auto", "local", "claude", "gemini"] = "auto"


@app.post("/conversations/{conversation_id}/chat")
async def chat(conversation_id: str, body: ChatBody, request: Request, tenant: Tenant):
    o: Orchestrator = request.app.state.orchestrator
    runs: Runs = request.app.state.runs
    if runs.active(conversation_id):
        with session() as db:
            _found(get_owned(db, Conversation, tenant, conversation_id))
        raise HTTPException(409, "FrankLIN is still replying in this conversation.")
    try:
        conversation = o.begin(tenant, conversation_id, body.message, body.document_ids, body.model)
    except LookupError as e:
        raise HTTPException(404, f"No such {e}") from e
    except ChatRefused as e:
        raise HTTPException(409, str(e)) from e
    if conversation.title == "New conversation":
        with session() as db:
            row = get_owned(db, Conversation, tenant, conversation_id)
            row.title = " ".join(body.message.split())[:70]
            db.commit()

    return _stream(runs.start(conversation_id, o.run(conversation, body.message, body.model)))


def _stream(run: Run) -> StreamingResponse:
    return StreamingResponse(run.follow(), media_type="text/event-stream", headers={"Cache-Control": "no-store"})


@app.get("/conversations/{conversation_id}/stream")
async def rejoin(conversation_id: str, request: Request, tenant: Tenant):
    """Replay the current or just-finished reply from its start, then follow it."""
    with session() as db:
        _found(get_owned(db, Conversation, tenant, conversation_id))
    return _stream(_found(request.app.state.runs.get(conversation_id)))


@app.post("/conversations/{conversation_id}/stop", status_code=204)
async def stop(conversation_id: str, request: Request, tenant: Tenant):
    with session() as db:
        _found(get_owned(db, Conversation, tenant, conversation_id))
    await request.app.state.runs.stop(conversation_id)


def _document_json(d: Document) -> dict:
    return {"id": d.id, "name": d.name, "category": d.category, "confidential": d.confidential}


@app.get("/documents")
def list_documents(tenant: Tenant):
    return [_document_json(d) for d in visible_documents(tenant, allow_confidential=True)]


@app.post("/documents", status_code=201)
async def upload_document(
    request: Request,
    tenant: Tenant,
    file: Annotated[UploadFile, File()],
    category: Annotated[Literal[CATEGORIES], Form()] = "other",
    confidential: Annotated[bool, Form()] = False,
):
    limit = get_settings().max_upload_mb * 1024 * 1024
    data = await file.read(limit + 1)
    if len(data) > limit:
        raise HTTPException(413, f"Files can be up to {get_settings().max_upload_mb} MB")
    name = (file.filename or "document").replace("\\", "/").rsplit("/", 1)[-1][:200]
    try:
        text = await asyncio.to_thread(extract_text, name, data)
    except UnreadableDocument as e:
        raise HTTPException(422, str(e)) from e
    detected = contains_sensitive_ids(text)
    doc = Document(
        tenant_id=tenant, name=name, category=category, confidential=confidential or detected, text=text, blob=data
    )
    with session() as db:
        db.add(doc)
        db.commit()
        doc_json = _document_json(doc)
        try:
            await request.app.state.knowledge.add(doc)
        except RetrievalError as e:
            db.delete(doc)
            db.commit()
            raise HTTPException(503, str(e)) from e
    return {**doc_json, "marked_confidential_automatically": detected and not confidential}


@app.delete("/documents/{document_id}", status_code=204)
async def delete_document(document_id: str, request: Request, tenant: Tenant):
    with session() as db:
        doc = _found(get_owned(db, Document, tenant, document_id))
        await request.app.state.knowledge.remove(tenant, document_id)
        db.delete(doc)
        db.commit()


@app.get("/artifacts/{artifact_id}")
def download_artifact(artifact_id: str, tenant: Tenant):
    with session() as db:
        a = _found(get_owned(db, Artifact, tenant, artifact_id))
        # Always a download: generated HTML must never run on the app's origin.
        return Response(
            a.blob,
            media_type="application/octet-stream",
            headers={
                "Content-Disposition": f"attachment; filename*=UTF-8''{quote(a.name)}",
                "X-Content-Type-Options": "nosniff",
            },
        )
