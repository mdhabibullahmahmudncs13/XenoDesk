"""Integration tests (Postgres + RLS + Redis) for future-implementation workflows."""

import struct
import zlib
from datetime import UTC, datetime
from decimal import Decimal

import pytest
from httpx import AsyncClient

from xenovarients.models.customer import Customer, CustomerOrder, OrderItem, Product, ProductVariant

pytestmark = pytest.mark.integration


async def _login(client: AsyncClient, email: str = "owner@example.com") -> dict[str, str]:
    resp = await client.post(
        "/api/v1/auth/login",
        json={"email": email, "password": "correct-horse-battery"},
    )
    assert resp.status_code == 200, resp.text
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


def _png_bytes(width: int = 8, height: int = 8) -> bytes:
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)

    def _chunk(tag: bytes, payload: bytes) -> bytes:
        crc = zlib.crc32(tag + payload) & 0xFFFFFFFF
        return struct.pack(">I", len(payload)) + tag + payload + struct.pack(">I", crc)

    scan = (b"\x00" + b"\xff\xff\xff" * width) * height
    return (
        b"\x89PNG\r\n\x1a\n"
        + _chunk(b"IHDR", ihdr)
        + _chunk(b"IDAT", zlib.compress(scan))
        + _chunk(b"IEND", b"")
    )


@pytest.mark.asyncio
async def test_supplier_quote_preview_confirm_and_isolation(
    client: AsyncClient,
    users_and_memberships,
    tmp_path,
    monkeypatch,
) -> None:
    monkeypatch.setenv("QUOTE_STORAGE_DIR", str(tmp_path))
    from xenovarients.core.config import get_settings

    get_settings.cache_clear()
    owner_headers = await _login(client, "owner@example.com")
    staff_headers = await _login(client, "staff@example.com")

    prev = await client.post(
        "/api/v1/sourcing/quotes/preview",
        headers=owner_headers,
        files={"file": ("quote.png", _png_bytes(), "image/png")},
        data={"keyword": "cotton tote"},
    )
    assert prev.status_code == 200, prev.text
    draft_id = prev.json()["draft_id"]

    cross = await client.post(
        f"/api/v1/sourcing/quotes/{draft_id}/confirm",
        headers=staff_headers,
        json={"supplier_name": "X", "items": [{"product": "Cotton Tote", "unit_price": "180"}]},
    )
    assert cross.status_code == 404

    payload = {
        "supplier_name": "Narayanganj Textiles",
        "keyword": "cotton tote",
        "source_reference": "WhatsApp #12",
        "items": [
            {
                "product": "Cotton Tote",
                "unit_price": "185.00",
                "currency": "BDT",
                "min_order_qty": 50,
                "lead_time": "7 days",
                "price_tiers": [{"min_qty": 100, "unit_price": "170.00", "currency": "BDT"}],
                "ocr_line_refs": [],
            }
        ],
    }
    conf_1 = await client.post(
        f"/api/v1/sourcing/quotes/{draft_id}/confirm",
        headers=owner_headers,
        json=payload,
    )
    assert conf_1.status_code == 200, conf_1.text
    conf_2 = await client.post(
        f"/api/v1/sourcing/quotes/{draft_id}/confirm",
        headers=owner_headers,
        json=payload,
    )
    assert conf_2.status_code == 200
    assert conf_2.json()["id"] == conf_1.json()["id"]

    listed = await client.get("/api/v1/sourcing/quotes", headers=owner_headers)
    assert listed.status_code == 200
    assert len(listed.json()) >= 1
    assert listed.json()[0]["supplier_name"] == "Narayanganj Textiles"
    get_settings.cache_clear()


@pytest.mark.asyncio
async def test_copurchase_aggregation_and_workspace_traces(
    client: AsyncClient,
    businesses,
    users_and_memberships,
    tenant_session_factory,
) -> None:
    s = await tenant_session_factory(businesses[0].id)
    try:
        p = Product(business_id=businesses[0].id, source_product_id="cp-p1", name="Tea")
        s.add(p)
        await s.flush()
        v1 = ProductVariant(
            business_id=businesses[0].id,
            product_id=p.id,
            source_variant_id="cp-v1",
            name="Green",
            is_available=True,
            stock_on_hand=10,
        )
        v2 = ProductVariant(
            business_id=businesses[0].id,
            product_id=p.id,
            source_variant_id="cp-v2",
            name="Black",
            is_available=True,
            stock_on_hand=10,
        )
        c = Customer(business_id=businesses[0].id, source_customer_id="cp-c1", name="Repeat Buyer")
        s.add_all([v1, v2, c])
        await s.flush()
        for idx in range(2):
            o = CustomerOrder(
                business_id=businesses[0].id,
                customer_id=c.id,
                source_order_id=f"cp-o-{idx}",
                ordered_at=datetime.now(UTC),
                status="completed",
                qualifying=True,
                total_amount=Decimal("200.00"),
                currency="BDT",
            )
            s.add(o)
            await s.flush()
            s.add_all(
                [
                    OrderItem(
                        business_id=businesses[0].id,
                        order_id=o.id,
                        product_id=p.id,
                        variant_id=v1.id,
                        product_name_snapshot="Tea",
                        quantity=1,
                        line_total=Decimal("100.00"),
                    ),
                    OrderItem(
                        business_id=businesses[0].id,
                        order_id=o.id,
                        product_id=p.id,
                        variant_id=v2.id,
                        product_name_snapshot="Tea",
                        quantity=1,
                        line_total=Decimal("100.00"),
                    ),
                ]
            )
        await s.commit()
    finally:
        await s.close()

    owner_headers = await _login(client, "owner@example.com")
    staff_headers = await _login(client, "staff@example.com")

    cp = await client.get(
        "/api/v1/customer-genome/co-purchases?min_count=2", headers=owner_headers
    )
    assert cp.status_code == 200, cp.text
    assert cp.json()["available"] is True
    assert len(cp.json()["pairs"]) >= 1
    assert cp.json()["pairs"][0]["order_count"] == 2

    cp_other = await client.get(
        "/api/v1/customer-genome/co-purchases?min_count=1", headers=staff_headers
    )
    assert cp_other.status_code == 200
    assert cp_other.json()["pairs"] == []

    sess = await client.post("/api/v1/agent-workspace/sessions", headers=owner_headers)
    assert sess.status_code == 200
    msg = await client.post(
        f"/api/v1/agent-workspace/sessions/{sess.json()['id']}/messages",
        headers=owner_headers,
        json={"content": "How many active ads?"},
    )
    assert msg.status_code == 200
    assert msg.json()["usage"]["outcome"] == "deterministic_lookup"

    traces = await client.get("/api/v1/agent-workspace/traces", headers=owner_headers)
    assert traces.status_code == 200
    if traces.json()["available"]:
        assert any(t["outcome"] == "deterministic_lookup" for t in traces.json()["items"])
