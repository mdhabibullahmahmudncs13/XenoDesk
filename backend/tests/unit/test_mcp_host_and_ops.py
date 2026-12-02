"""Unit tests for MCP host allowlist/auth/SDK round-trip, MCP Redis quota, and Qdrant."""

import uuid
from types import SimpleNamespace

import pytest

from xenovarients.platform.mcp.client import (
    ALLOWED_HOST_TOOLS,
    call_workspace_tool,
    endpoint_url_for,
)
from xenovarients.platform.ratelimit import check_mcp_quota
from xenovarients.platform.vector.store import QdrantVectorStore


class _FakeRedis:
    def __init__(self, *, fail: bool = False) -> None:
        self.counts: dict[str, int] = {}
        self.fail = fail

    async def incr(self, key: str) -> int:
        if self.fail:
            raise ConnectionError("redis down")
        self.counts[key] = self.counts.get(key, 0) + 1
        return self.counts[key]

    async def expire(self, key: str, seconds: int) -> bool:
        return True


class _FakeQdrantClient:
    def __init__(self, points: list[object]) -> None:
        self.points = points
        self.last_filter = None

    async def query_points(self, **kwargs):
        self.last_filter = kwargs.get("query_filter")
        return SimpleNamespace(points=self.points)


@pytest.mark.asyncio
async def test_mcp_host_rejects_disallowed_tool_and_missing_auth() -> None:
    biz = uuid.uuid4()
    res = await call_workspace_tool(
        server="restock",
        tool="delete_everything",
        authorization="Bearer token",
        business_id=biz,
    )
    assert res.ok is False
    assert res.outcome == "tool_not_allowed"

    unauth = await call_workspace_tool(
        server="restock",
        tool="preview_batch",
        arguments={"event_id": str(uuid.uuid4())},
        authorization=None,
        business_id=biz,
    )
    assert unauth.ok is False
    assert unauth.outcome == "unauthenticated"
    assert endpoint_url_for("restock", base_url="http://127.0.0.1:8001/mcp").endswith(
        "/mcp/restock/"
    )
    assert ("restock", "preview_batch") in ALLOWED_HOST_TOOLS


@pytest.mark.mcp
@pytest.mark.asyncio
async def test_mcp_host_discovers_and_calls_mounted_server() -> None:
    from xenovarients.platform.mcp.restock.server import server as restock_server

    biz = uuid.uuid4()
    res = await call_workspace_tool(
        server="restock",
        tool="preview_batch",
        arguments={"event_id": "not-a-uuid"},
        authorization="Bearer dummy-token",
        business_id=biz,
        transport_override=restock_server,
    )
    assert res.ok is False
    assert res.outcome == "tool_refused"


@pytest.mark.asyncio
async def test_mcp_quota_enforces_limit_and_outage_policy() -> None:
    biz = uuid.uuid4()
    user = uuid.uuid4()
    redis = _FakeRedis()

    d1 = await check_mcp_quota(redis, business_id=biz, user_id=user, limit=2)
    d2 = await check_mcp_quota(redis, business_id=biz, user_id=user, limit=2)
    d3 = await check_mcp_quota(redis, business_id=biz, user_id=user, limit=2)
    assert d1.allowed and d1.remaining == 1
    assert d2.allowed and d2.remaining == 0
    assert not d3.allowed and d3.outcome == "rate_limited"

    down = _FakeRedis(fail=True)
    open_res = await check_mcp_quota(
        down, business_id=biz, user_id=user, limit=2, fail_closed=False
    )
    closed_res = await check_mcp_quota(
        down, business_id=biz, user_id=user, limit=2, fail_closed=True
    )
    assert open_res.allowed and open_res.outcome == "redis_unavailable_allowed"
    assert not closed_res.allowed and closed_res.outcome == "redis_unavailable_blocked"


@pytest.mark.asyncio
async def test_qdrant_vector_store_enforces_tenant_filter() -> None:
    biz_a = uuid.uuid4()
    biz_b = uuid.uuid4()
    chunk_a = uuid.uuid4()
    chunk_b = uuid.uuid4()
    fake = _FakeQdrantClient(
        [
            SimpleNamespace(
                id=str(chunk_a),
                score=0.92,
                payload={"business_id": str(biz_a), "chunk_id": str(chunk_a), "content": "A doc"},
            ),
            SimpleNamespace(
                id=str(chunk_b),
                score=0.99,
                payload={"business_id": str(biz_b), "chunk_id": str(chunk_b), "content": "B doc"},
            ),
        ]
    )
    store = QdrantVectorStore(client=fake, collection_name="test_col")
    hits = await store.search(None, business_id=biz_a, embedding=[0.1, 0.2], limit=5)  # type: ignore[arg-type]
    assert len(hits) == 1
    assert hits[0].chunk_id == chunk_a
    assert fake.last_filter is not None
    assert fake.last_filter.must[0].match.value == str(biz_a)
