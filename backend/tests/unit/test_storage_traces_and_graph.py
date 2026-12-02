"""Unit tests for MongoDB trace repository and Neo4j/Postgres co-purchase projections."""

import uuid
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from xenovarients.core.config import get_settings
from xenovarients.platform.documents.repository import DocumentRepository, failed_trace_write_count
from xenovarients.platform.graph.copurchase import project_business_to_neo4j, query_copurchases


class _FakeCollection:
    def __init__(self, *, fail: bool = False) -> None:
        self.docs: list[dict] = []
        self.indexes: list[tuple[list[tuple[str, int]], dict]] = []
        self.fail = fail

    async def create_index(self, keys, **kwargs):
        if self.fail:
            raise ConnectionError("mongo unavailable")
        self.indexes.append((keys, kwargs))

    async def insert_one(self, doc):
        if self.fail:
            raise ConnectionError("mongo unavailable")
        self.docs.append(doc)

    def find(self, query, projection=None):
        biz = query["business_id"]
        matched = [dict(d) for d in self.docs if d["business_id"] == biz]
        matched.sort(key=lambda d: d["created_at"], reverse=True)

        class _Cursor:
            def __init__(self, rows):
                self._rows = rows

            def sort(self, field, direction):
                return self

            def limit(self, n):
                self._rows = self._rows[:n]
                return self

            async def to_list(self, length):
                return self._rows[:length]

        return _Cursor(matched)


class _FakeMongoClient:
    def __init__(self, col: _FakeCollection) -> None:
        self._col = col

    def __getitem__(self, db_name: str):
        return {"agent_traces": self._col}

    def close(self) -> None:
        return None


@pytest.mark.asyncio
async def test_document_repository_creates_ttl_index_and_isolates_tenants(monkeypatch) -> None:
    monkeypatch.setenv("MONGO_TRACE_TTL_SECONDS", "3600")
    get_settings.cache_clear()
    import xenovarients.platform.documents.repository as repo_mod

    repo_mod._indexes_ensured = False
    col = _FakeCollection()
    repo = DocumentRepository(client=_FakeMongoClient(col))  # type: ignore[arg-type]

    biz_1 = uuid.uuid4()
    biz_2 = uuid.uuid4()
    ok = await repo.append_trace(
        business_id=biz_1,
        payload={
            "request_id": "req-1",
            "route": "faq",
            "outcome": "faq_match",
            "latency_ms": 4,
            "tools_invoked": [],
            "raw_prompt_should_be_stripped": "secret prompt",
        },
    )
    assert ok is True
    assert len(col.indexes) == 2
    assert col.indexes[1][1]["expireAfterSeconds"] == 3600
    assert "raw_prompt_should_be_stripped" not in col.docs[0]

    traces_1, avail_1 = await repo.list_traces(business_id=biz_1)
    traces_2, avail_2 = await repo.list_traces(business_id=biz_2)
    assert avail_1 and len(traces_1) == 1
    assert avail_2 and traces_2 == []
    get_settings.cache_clear()


@pytest.mark.asyncio
async def test_document_repository_counts_failures_without_raising() -> None:
    import xenovarients.platform.documents.repository as repo_mod

    repo_mod._indexes_ensured = False
    before = failed_trace_write_count()
    repo = DocumentRepository(client=_FakeMongoClient(_FakeCollection(fail=True)))  # type: ignore[arg-type]
    ok = await repo.append_trace(
        business_id=uuid.uuid4(),
        payload={"request_id": "req-2", "route": "ai", "outcome": "ai_grounded"},
    )
    assert ok is False
    assert failed_trace_write_count() == before + 1


class _FakeCypherExecutor:
    def __init__(self, *, fail: bool = False) -> None:
        self.fail = fail
        self.statements: list[tuple[str, dict]] = []
        self.projected_at: str | None = None

    async def run(self, statement: str, parameters: dict | None = None):
        if self.fail:
            raise ConnectionError("neo4j down")
        params = parameters or {}
        self.statements.append((statement, params))
        if "SET m.projected_at" in statement:
            self.projected_at = params.get("now_iso")
        if "RETURN m.projected_at" in statement:
            return [{"projected_at": self.projected_at}] if self.projected_at else []
        if "RETURN v1.id AS source_id" in statement:
            return [
                {
                    "source_id": "var-1",
                    "source_label": "Tea (250g)",
                    "target_id": "var-2",
                    "target_label": "Honey (500g)",
                    "order_count": 3,
                }
            ]
        return []


class _FakeSqlSession:
    def __init__(self, rows):
        self._rows = rows

    async def execute(self, stmt):
        return SimpleNamespace(all=lambda: self._rows)


@pytest.mark.asyncio
async def test_neo4j_projection_and_query_handles_idempotency_and_outage() -> None:
    biz = uuid.uuid4()
    cust = uuid.uuid4()
    order = uuid.uuid4()
    v1 = uuid.uuid4()
    now = datetime.now(UTC)
    fake_session = _FakeSqlSession(
        [(cust, order, now, v1, uuid.uuid4(), "Tea", "250g", "Green Tea")]
    )
    runner = _FakeCypherExecutor()

    missing = await query_copurchases(
        fake_session,  # type: ignore[arg-type]
        business_id=biz,
        executor=runner,
    )
    assert missing.available is False
    assert missing.reason == "projection_missing"

    proj = await project_business_to_neo4j(
        fake_session,  # type: ignore[arg-type]
        business_id=biz,
        executor=runner,
    )
    assert proj["projected"] is True
    assert proj["edges"] == 1
    assert any("DETACH DELETE o" in stmt for stmt, _ in runner.statements)

    res = await query_copurchases(
        fake_session,  # type: ignore[arg-type]
        business_id=biz,
        executor=runner,
    )
    assert res.available is True
    assert res.source == "neo4j"
    assert res.pairs[0].order_count == 3

    down = await query_copurchases(
        fake_session,  # type: ignore[arg-type]
        business_id=biz,
        executor=_FakeCypherExecutor(fail=True),
    )
    assert down.available is False
    assert down.reason == "neo4j_unavailable"
