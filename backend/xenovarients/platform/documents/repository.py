"""MongoDB access kept behind one tenant-enforcing repository."""

import logging
import time
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from motor.motor_asyncio import AsyncIOMotorClient

from xenovarients.core.config import get_settings

logger = logging.getLogger("xenovarients.documents")

_shared_client: AsyncIOMotorClient[Any] | None = None
_indexes_ensured: bool = False
_failed_trace_writes: int = 0
_mongo_cooldown_until: float = 0.0
_COOLDOWN_SECONDS: float = 30.0

_ALLOWED_TRACE_KEYS = frozenset(
    {"request_id", "route", "outcome", "latency_ms", "tools_invoked"}
)


def init_mongo_client() -> AsyncIOMotorClient[Any]:
    """Create or return the application-managed MongoDB client."""
    global _shared_client, _mongo_cooldown_until
    if _shared_client is None:
        settings = get_settings()
        _mongo_cooldown_until = 0.0
        _shared_client = AsyncIOMotorClient(
            settings.mongo_uri,
            serverSelectionTimeoutMS=250,
            socketTimeoutMS=1500,
        )
    return _shared_client


async def close_mongo_client() -> None:
    """Close the shared MongoDB client on application shutdown."""
    global _shared_client, _indexes_ensured, _mongo_cooldown_until
    if _shared_client is not None:
        _shared_client.close()
        _shared_client = None
        _indexes_ensured = False
        _mongo_cooldown_until = 0.0


def failed_trace_write_count() -> int:
    """Return total failed MongoDB trace write attempts in this process."""
    return _failed_trace_writes


class DocumentRepository:
    def __init__(self, client: AsyncIOMotorClient[Any] | None = None) -> None:
        settings = get_settings()
        self._custom_client = client is not None
        self._owns_client = client is None and _shared_client is None
        self._client: AsyncIOMotorClient[Any] = client or init_mongo_client()
        self._collection = self._client[settings.mongo_db_name]["agent_traces"]
        self._ttl_seconds = max(60, settings.mongo_trace_ttl_seconds)

    async def ensure_indexes(self) -> None:
        global _indexes_ensured
        if _indexes_ensured:
            return
        await self._collection.create_index([("business_id", 1), ("created_at", -1)])
        await self._collection.create_index(
            [("created_at", 1)],
            expireAfterSeconds=self._ttl_seconds,
        )
        _indexes_ensured = True

    async def append_trace(self, *, business_id: UUID, payload: dict[str, Any]) -> bool:
        """Persist a minimal, PII-free Workspace trace. Never raises on Mongo outages."""
        global _failed_trace_writes, _mongo_cooldown_until
        if not self._custom_client and time.monotonic() < _mongo_cooldown_until:
            _failed_trace_writes += 1
            return False
        safe_payload = {k: payload[k] for k in _ALLOWED_TRACE_KEYS if k in payload}
        try:
            await self.ensure_indexes()
            await self._collection.insert_one(
                {
                    "business_id": str(business_id),
                    **safe_payload,
                    "created_at": datetime.now(UTC),
                }
            )
            return True
        except Exception as exc:  # noqa: BLE001
            _failed_trace_writes += 1
            if not self._custom_client:
                _mongo_cooldown_until = time.monotonic() + _COOLDOWN_SECONDS
            logger.warning("Failed to append Workspace Mongo trace: %s", type(exc).__name__)
            return False

    async def list_traces(
        self, *, business_id: UUID, limit: int = 50
    ) -> tuple[list[dict[str, Any]], bool]:
        """Return recent traces scoped to ``business_id``; returns ``([], False)`` if down."""
        capped = min(max(limit, 1), 200)
        try:
            cursor = (
                self._collection.find(
                    {"business_id": str(business_id)},
                    {"_id": 0},
                )
                .sort("created_at", -1)
                .limit(capped)
            )
            rows = await cursor.to_list(length=capped)
            return rows, True
        except Exception as exc:  # noqa: BLE001
            logger.warning("Failed to query Workspace Mongo traces: %s", type(exc).__name__)
            return [], False

    async def close(self) -> None:
        if self._owns_client:
            self._client.close()
