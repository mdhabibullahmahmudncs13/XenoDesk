"""Vector-store boundary used by retrieval code (pgvector default + optional Qdrant)."""

from dataclasses import dataclass
from typing import Protocol
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from xenovarients.core.config import get_settings
from xenovarients.models.embedding import EmbeddingChunk


@dataclass(frozen=True)
class VectorHit:
    chunk_id: UUID
    score: float
    content: str


class VectorStore(Protocol):
    async def search(
        self, session: AsyncSession, *, business_id: UUID, embedding: list[float], limit: int
    ) -> list[VectorHit]: ...


class PgVectorStore:
    """Default vector implementation; the session's RLS enforces tenant isolation."""

    async def search(
        self, session: AsyncSession, *, business_id: UUID, embedding: list[float], limit: int
    ) -> list[VectorHit]:
        distance = EmbeddingChunk.embedding.cosine_distance(embedding)
        rows = await session.execute(
            select(EmbeddingChunk, distance.label("distance"))
            .where(EmbeddingChunk.business_id == business_id)
            .order_by(distance)
            .limit(limit)
        )
        return [
            VectorHit(chunk_id=chunk.id, score=1.0 - float(distance_value), content=chunk.content)
            for chunk, distance_value in rows.all()
        ]


class QdrantVectorStore:
    """Optional Qdrant vector adapter enforcing server-derived ``business_id`` filtering."""

    def __init__(self, client: object | None = None, *, collection_name: str | None = None) -> None:
        settings = get_settings()
        self._url = settings.qdrant_url
        self._collection = collection_name or settings.qdrant_collection_name
        self._dim = settings.embedding_dim
        self._client = client

    def _get_client(self) -> object:
        if self._client is not None:
            return self._client
        from qdrant_client import AsyncQdrantClient

        self._client = AsyncQdrantClient(url=self._url, timeout=5)
        return self._client

    async def ensure_collection(self) -> None:
        from qdrant_client.models import Distance, PayloadSchemaType, VectorParams

        client = self._get_client()
        exists = await client.collection_exists(self._collection)  # type: ignore[attr-defined]
        if not exists:
            await client.create_collection(  # type: ignore[attr-defined]
                collection_name=self._collection,
                vectors_config=VectorParams(size=self._dim, distance=Distance.COSINE),
            )
            await client.create_payload_index(  # type: ignore[attr-defined]
                collection_name=self._collection,
                field_name="business_id",
                field_schema=PayloadSchemaType.KEYWORD,
            )

    async def upsert_chunks(
        self,
        *,
        business_id: UUID,
        chunks: list[tuple[UUID, list[float], str, UUID | None]],
    ) -> None:
        if not chunks:
            return
        from qdrant_client.models import PointStruct

        await self.ensure_collection()
        client = self._get_client()
        points = [
            PointStruct(
                id=str(chunk_id),
                vector=embedding,
                payload={
                    "business_id": str(business_id),
                    "chunk_id": str(chunk_id),
                    "document_id": str(doc_id) if doc_id is not None else None,
                    "content": content,
                },
            )
            for chunk_id, embedding, content, doc_id in chunks
        ]
        await client.upsert(collection_name=self._collection, points=points)  # type: ignore[attr-defined]

    async def search(
        self,
        session: AsyncSession,  # noqa: ARG002 - matches VectorStore protocol
        *,
        business_id: UUID,
        embedding: list[float],
        limit: int,
    ) -> list[VectorHit]:
        from qdrant_client.models import FieldCondition, Filter, MatchValue

        client = self._get_client()
        tenant_filter = Filter(
            must=[FieldCondition(key="business_id", match=MatchValue(value=str(business_id)))]
        )
        response = await client.query_points(  # type: ignore[attr-defined]
            collection_name=self._collection,
            query=embedding,
            query_filter=tenant_filter,
            limit=limit,
            with_payload=True,
        )
        hits: list[VectorHit] = []
        for point in getattr(response, "points", []):
            payload = getattr(point, "payload", None) or {}
            if payload.get("business_id") != str(business_id):
                continue
            chunk_raw = payload.get("chunk_id") or getattr(point, "id", None)
            content = payload.get("content")
            if chunk_raw is None or not isinstance(content, str):
                continue
            hits.append(
                VectorHit(
                    chunk_id=UUID(str(chunk_raw)),
                    score=float(getattr(point, "score", 0.0)),
                    content=content,
                )
            )
        return hits


def get_vector_store() -> VectorStore:
    """Return the configured vector store (``pgvector`` by default)."""
    backend = get_settings().vector_backend.strip().lower()
    if backend == "qdrant":
        return QdrantVectorStore()
    return PgVectorStore()
