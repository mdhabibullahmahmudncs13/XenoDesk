"""Customer Genome co-purchase insights (PostgreSQL aggregation + optional Neo4j projection)."""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from itertools import combinations
from typing import Any, Protocol

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from xenovarients.core.config import get_settings
from xenovarients.models.customer import Customer, CustomerOrder, OrderItem, Product, ProductVariant

logger = logging.getLogger("xenovarients.graph.copurchase")


class CypherExecutor(Protocol):
    async def run(
        self, statement: str, parameters: dict[str, Any] | None = None
    ) -> list[dict[str, Any]]: ...


@dataclass(frozen=True)
class CoPurchasePair:
    source_id: str
    source_label: str
    target_id: str
    target_label: str
    order_count: int


@dataclass(frozen=True)
class CoPurchaseResponse:
    available: bool
    source: str
    freshness: str | None
    pairs: list[CoPurchasePair]
    nodes: list[dict[str, Any]]
    reason: str | None = None


class HttpCypherExecutor:
    """Minimal Cypher HTTP transactional API client for Neo4j (optional service)."""

    def __init__(self, *, uri: str, user: str, password: str | None) -> None:
        base = uri.rstrip("/")
        if base.startswith("bolt://"):
            base = "http://" + base.removeprefix("bolt://").split(":")[0] + ":7474"
        self._endpoint = f"{base}/db/neo4j/tx/commit"
        self._auth = (user, password or "")

    async def run(
        self, statement: str, parameters: dict[str, Any] | None = None
    ) -> list[dict[str, Any]]:
        async with httpx.AsyncClient(timeout=5.0, auth=self._auth) as client:
            resp = await client.post(
                self._endpoint,
                json={"statements": [{"statement": statement, "parameters": parameters or {}}]},
            )
            resp.raise_for_status()
            body = resp.json()
        errors = body.get("errors") or []
        if errors:
            raise RuntimeError(str(errors[0].get("message") or "Neo4j Cypher error"))
        results = body.get("results") or []
        if not results:
            return []
        cols = results[0].get("columns") or []
        rows: list[dict[str, Any]] = []
        for item in results[0].get("data") or []:
            vals = item.get("row") or []
            rows.append(dict(zip(cols, vals, strict=False)))
        return rows


def _executor_from_settings() -> CypherExecutor | None:
    settings = get_settings()
    if not settings.neo4j_uri:
        return None
    return HttpCypherExecutor(
        uri=settings.neo4j_uri,
        user=settings.neo4j_user,
        password=settings.neo4j_password,
    )


async def query_postgres_copurchases(
    session: AsyncSession,
    *,
    business_id: uuid.UUID,
    since: datetime | None = None,
    until: datetime | None = None,
    min_count: int = 1,
    limit: int = 50,
) -> CoPurchaseResponse:
    """Compute repeat-buyer co-purchased variant pairs directly from PostgreSQL."""
    orders_stmt = select(
        CustomerOrder.id,
        CustomerOrder.customer_id,
        CustomerOrder.ordered_at,
    ).where(
        CustomerOrder.business_id == business_id,
        CustomerOrder.qualifying.is_(True),
    )
    order_rows = (await session.execute(orders_stmt)).all()
    orders_by_customer: dict[uuid.UUID, int] = {}
    for _, cust_id, _ in order_rows:
        orders_by_customer[cust_id] = orders_by_customer.get(cust_id, 0) + 1
    repeat_customer_ids = {cid for cid, cnt in orders_by_customer.items() if cnt >= 2}

    qualifying_order_ids: list[uuid.UUID] = []
    for order_id, cust_id, ordered_at in order_rows:
        if cust_id not in repeat_customer_ids:
            continue
        if since is not None and ordered_at < since:
            continue
        if until is not None and ordered_at > until:
            continue
        qualifying_order_ids.append(order_id)

    if not qualifying_order_ids:
        return CoPurchaseResponse(
            available=True,
            source="postgres",
            freshness=datetime.now(UTC).isoformat(),
            pairs=[],
            nodes=[],
        )

    item_rows = (
        await session.execute(
            select(
                OrderItem.order_id,
                OrderItem.variant_id,
                OrderItem.product_id,
                OrderItem.product_name_snapshot,
                ProductVariant.name,
                Product.name,
            )
            .outerjoin(ProductVariant, ProductVariant.id == OrderItem.variant_id)
            .outerjoin(Product, Product.id == OrderItem.product_id)
            .where(
                OrderItem.business_id == business_id,
                OrderItem.order_id.in_(qualifying_order_ids),
            )
        )
    ).all()

    labels: dict[str, str] = {}
    order_entities: dict[uuid.UUID, set[str]] = {}
    for order_id, variant_id, product_id, snap_name, variant_name, product_name in item_rows:
        node_id = str(variant_id or product_id)
        if variant_id is not None and product_name and variant_name:
            labels[node_id] = f"{product_name} ({variant_name})"
        else:
            labels[node_id] = product_name or snap_name
        order_entities.setdefault(order_id, set()).add(node_id)

    pair_counts: dict[tuple[str, str], int] = {}
    for entities in order_entities.values():
        if len(entities) < 2:
            continue
        for a, b in combinations(sorted(entities), 2):
            pair_counts[(a, b)] = pair_counts.get((a, b), 0) + 1

    filtered = [
        CoPurchasePair(
            source_id=a,
            source_label=labels.get(a, a),
            target_id=b,
            target_label=labels.get(b, b),
            order_count=cnt,
        )
        for (a, b), cnt in pair_counts.items()
        if cnt >= min_count
    ]
    filtered.sort(key=lambda p: (-p.order_count, p.source_label, p.target_label))
    bounded = filtered[:limit]

    node_totals: dict[str, int] = {}
    for p in bounded:
        node_totals[p.source_id] = node_totals.get(p.source_id, 0) + p.order_count
        node_totals[p.target_id] = node_totals.get(p.target_id, 0) + p.order_count
    nodes = [
        {"id": nid, "label": labels.get(nid, nid), "degree_weight": weight}
        for nid, weight in sorted(node_totals.items())
    ]

    return CoPurchaseResponse(
        available=True,
        source="postgres",
        freshness=datetime.now(UTC).isoformat(),
        pairs=bounded,
        nodes=nodes,
    )


async def project_business_to_neo4j(
    session: AsyncSession,
    *,
    business_id: uuid.UUID,
    executor: CypherExecutor | None = None,
) -> dict[str, Any]:
    """Idempotently project committed ``Customer -> Order -> ProductVariant`` rows to Neo4j."""
    runner = executor or _executor_from_settings()
    if runner is None:
        return {"projected": False, "reason": "neo4j_not_configured"}

    await runner.run(
        "CREATE CONSTRAINT customer_biz_id IF NOT EXISTS "
        "FOR (c:Customer) REQUIRE (c.business_id, c.id) IS UNIQUE"
    )
    await runner.run(
        "CREATE CONSTRAINT order_biz_id IF NOT EXISTS "
        "FOR (o:Order) REQUIRE (o.business_id, o.id) IS UNIQUE"
    )
    await runner.run(
        "CREATE CONSTRAINT variant_biz_id IF NOT EXISTS "
        "FOR (v:ProductVariant) REQUIRE (v.business_id, v.id) IS UNIQUE"
    )

    biz_str = str(business_id)
    now_iso = datetime.now(UTC).isoformat()

    await runner.run(
        "MATCH (o:Order {business_id: $business_id}) DETACH DELETE o",
        {"business_id": biz_str},
    )

    rows = (
        await session.execute(
            select(
                Customer.id,
                CustomerOrder.id,
                CustomerOrder.ordered_at,
                OrderItem.variant_id,
                OrderItem.product_id,
                OrderItem.product_name_snapshot,
                ProductVariant.name,
                Product.name,
            )
            .join(CustomerOrder, CustomerOrder.customer_id == Customer.id)
            .join(OrderItem, OrderItem.order_id == CustomerOrder.id)
            .outerjoin(ProductVariant, ProductVariant.id == OrderItem.variant_id)
            .outerjoin(Product, Product.id == OrderItem.product_id)
            .where(
                Customer.business_id == business_id,
                CustomerOrder.business_id == business_id,
                CustomerOrder.qualifying.is_(True),
            )
        )
    ).all()

    records = [
        {
            "customer_id": str(cust_id),
            "order_id": str(order_id),
            "ordered_at": ordered_at.isoformat(),
            "variant_id": str(variant_id or product_id),
            "variant_label": (
                f"{prod_name} ({var_name})"
                if variant_id is not None and prod_name and var_name
                else (prod_name or snap_name)
            ),
        }
        for (
            cust_id,
            order_id,
            ordered_at,
            variant_id,
            product_id,
            snap_name,
            var_name,
            prod_name,
        ) in rows
    ]

    if records:
        await runner.run(
            """
            UNWIND $rows AS row
            MERGE (c:Customer {business_id: $business_id, id: row.customer_id})
            MERGE (o:Order {business_id: $business_id, id: row.order_id})
            SET o.ordered_at = row.ordered_at
            MERGE (v:ProductVariant {business_id: $business_id, id: row.variant_id})
            SET v.label = row.variant_label
            MERGE (c)-[:PLACED]->(o)
            MERGE (o)-[:CONTAINS]->(v)
            """,
            {"business_id": biz_str, "rows": records},
        )

    await runner.run(
        "MERGE (m:ProjectionState {business_id: $business_id}) SET m.projected_at = $now_iso",
        {"business_id": biz_str, "now_iso": now_iso},
    )
    return {"projected": True, "edges": len(records), "projected_at": now_iso}


async def query_copurchases(
    session: AsyncSession,
    *,
    business_id: uuid.UUID,
    since: datetime | None = None,
    until: datetime | None = None,
    min_count: int = 1,
    limit: int = 50,
    executor: CypherExecutor | None = None,
) -> CoPurchaseResponse:
    """Query Neo4j projection if configured, falling back or reporting missing projection."""
    runner = executor or _executor_from_settings()
    if runner is None:
        return await query_postgres_copurchases(
            session,
            business_id=business_id,
            since=since,
            until=until,
            min_count=min_count,
            limit=limit,
        )

    biz_str = str(business_id)
    try:
        state_rows = await runner.run(
            "MATCH (m:ProjectionState {business_id: $business_id}) "
            "RETURN m.projected_at AS projected_at",
            {"business_id": biz_str},
        )
        if not state_rows:
            return CoPurchaseResponse(
                available=False,
                source="neo4j",
                freshness=None,
                pairs=[],
                nodes=[],
                reason="projection_missing",
            )
        freshness = state_rows[0].get("projected_at")
        rows = await runner.run(
            """
            MATCH (c:Customer {business_id: $business_id})
                  -[:PLACED]->(all_o:Order {business_id: $business_id})
            WITH c, count(DISTINCT all_o) AS total_orders
            WHERE total_orders >= 2
            MATCH (c)-[:PLACED]->(o:Order {business_id: $business_id})
                  -[:CONTAINS]->(v1:ProductVariant {business_id: $business_id})
            MATCH (o)-[:CONTAINS]->(v2:ProductVariant {business_id: $business_id})
            WHERE v1.id < v2.id
              AND ($since IS NULL OR o.ordered_at >= $since)
              AND ($until IS NULL OR o.ordered_at <= $until)
            WITH v1, v2, count(DISTINCT o) AS cnt
            WHERE cnt >= $min_count
            RETURN v1.id AS source_id, v1.label AS source_label,
                   v2.id AS target_id, v2.label AS target_label,
                   cnt AS order_count
            ORDER BY order_count DESC, source_label ASC, target_label ASC
            LIMIT $limit
            """,
            {
                "business_id": biz_str,
                "since": since.isoformat() if since else None,
                "until": until.isoformat() if until else None,
                "min_count": min_count,
                "limit": limit,
            },
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("Neo4j query unavailable: %s", type(exc).__name__)
        return CoPurchaseResponse(
            available=False,
            source="neo4j",
            freshness=None,
            pairs=[],
            nodes=[],
            reason="neo4j_unavailable",
        )

    pairs = [
        CoPurchasePair(
            source_id=str(r["source_id"]),
            source_label=str(r["source_label"]),
            target_id=str(r["target_id"]),
            target_label=str(r["target_label"]),
            order_count=int(r["order_count"]),
        )
        for r in rows
    ]
    node_map: dict[str, dict[str, Any]] = {}
    for p in pairs:
        for nid, label in ((p.source_id, p.source_label), (p.target_id, p.target_label)):
            entry = node_map.setdefault(nid, {"id": nid, "label": label, "degree_weight": 0})
            entry["degree_weight"] += p.order_count
    return CoPurchaseResponse(
        available=True,
        source="neo4j",
        freshness=str(freshness) if freshness else None,
        pairs=pairs,
        nodes=list(node_map.values()),
    )
