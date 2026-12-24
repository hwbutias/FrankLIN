"""Vector retrieval. Embeddings are always computed locally, and Qdrant holds only
offsets: passages are cut from the encrypted document text at query time."""

import re
import uuid

import httpx
from qdrant_client import AsyncQdrantClient, models

from .db import Document, get_owned, owned, session

COLLECTION = "passages"
CHUNK, OVERLAP = 1500, 200
_MARKER = re.compile(r"\[(Page \d+|Sheet [^\]]+)\]")


class RetrievalError(Exception):
    pass


def chunk(text: str) -> list[tuple[int, int]]:
    """Offsets of overlapping passages, preferring to end at a line or sentence."""
    spans, start = [], 0
    while start < len(text):
        end = min(start + CHUNK, len(text))
        if end < len(text):
            floor = start + CHUNK // 2
            cut = max(text.rfind("\n", floor, end), text.rfind(". ", floor, end))
            end = cut + 1 if cut > 0 else end
        if text[start:end].strip():
            spans.append((start, end))
        if end == len(text):
            break
        start = end - OVERLAP
    return spans


def locator(text: str, offset: int) -> str:
    """The page or sheet marker in force at offset (or the first one, before any)."""
    current = ""
    for match in _MARKER.finditer(text):
        if match.start() > offset and current:
            break
        current = match.group(1)
        if match.start() > offset:
            break
    return current


class Embedder:
    def __init__(self, base_url: str, model: str):
        self.model = model
        self.client = httpx.AsyncClient(base_url=base_url, timeout=300, trust_env=False)

    async def __call__(self, texts: list[str], kind: str) -> list[list[float]]:
        # nomic-embed-text is trained with these task prefixes.
        prefix = f"search_{kind}: " if self.model.startswith("nomic-embed") else ""
        vectors = []
        try:
            for i in range(0, len(texts), 32):
                body = {"model": self.model, "input": [prefix + t for t in texts[i : i + 32]]}
                response = (await self.client.post("/api/embed", json=body)).raise_for_status()
                vectors += response.json()["embeddings"]
        except httpx.HTTPError as e:
            raise RetrievalError(f"The local embedding model ({self.model}) is not reachable in Ollama.") from e
        return vectors


class KnowledgeBase:
    def __init__(self, qdrant: AsyncQdrantClient, embed):
        self.qdrant, self.embed = qdrant, embed

    async def add(self, doc: Document) -> int:
        spans = chunk(doc.text)
        vectors = await self.embed([doc.text[a:b] for a, b in spans], "document")
        if not await self.qdrant.collection_exists(COLLECTION):
            await self.qdrant.create_collection(
                COLLECTION,
                vectors_config=models.VectorParams(size=len(vectors[0]), distance=models.Distance.COSINE),
            )
        points = [
            models.PointStruct(
                id=str(uuid.uuid4()),
                vector=vector,
                payload={
                    "tenant_id": doc.tenant_id,
                    "document_id": doc.id,
                    "category": doc.category,
                    "confidential": doc.confidential,
                    "start": a,
                    "end": b,
                },
            )
            for (a, b), vector in zip(spans, vectors, strict=True)
        ]
        for i in range(0, len(points), 256):
            await self.qdrant.upsert(COLLECTION, points[i : i + 256])
        return len(points)

    async def remove(self, tenant_id: str, document_id: str) -> None:
        if await self.qdrant.collection_exists(COLLECTION):
            await self.qdrant.delete(COLLECTION, models.Filter(must=[_eq("tenant_id", tenant_id), _eq("document_id", document_id)]))

    async def search(
        self, tenant_id: str, query: str, *, allow_confidential: bool, category: str | None = None, limit: int = 6
    ) -> list[dict]:
        if not await self.qdrant.collection_exists(COLLECTION):
            return []
        must = [_eq("tenant_id", tenant_id)]
        if not allow_confidential:
            must.append(_eq("confidential", False))
        if category:
            must.append(_eq("category", category))
        [vector] = await self.embed([query], "query")
        hits = await self.qdrant.query_points(COLLECTION, query=vector, query_filter=models.Filter(must=must), limit=limit)
        results = []
        with session() as db:
            for hit in hits.points:
                p = hit.payload
                doc = get_owned(db, Document, tenant_id, p["document_id"])
                # The database row, not the index, has the final say on access.
                if doc is None or (doc.confidential and not allow_confidential):
                    continue
                results.append(
                    {
                        "document_id": doc.id,
                        "document": doc.name,
                        "location": locator(doc.text, p["start"]),
                        "score": round(hit.score, 3),
                        "passage": doc.text[p["start"] : p["end"]],
                    }
                )
        return results


def _eq(key: str, value) -> models.FieldCondition:
    return models.FieldCondition(key=key, match=models.MatchValue(value=value))


def visible_documents(tenant_id: str, allow_confidential: bool) -> list[Document]:
    query = owned(Document, tenant_id).order_by(Document.created_at.desc())
    if not allow_confidential:
        query = query.where(Document.confidential.is_(False))
    with session() as db:
        return list(db.scalars(query))
