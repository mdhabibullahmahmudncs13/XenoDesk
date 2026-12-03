"""Integration tests for live order webhook, Meta Ads sync, and Messenger bubble media/reply."""

from __future__ import annotations

import hashlib
import hmac
import json
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path

import pytest
from httpx import AsyncClient

from xenovarients.core.config import get_settings
from xenovarients.core.security import create_access_token
from xenovarients.models.customer import Customer, CustomerOrder
from xenovarients.models.messaging import BubbleState, CustomerBubble, InboundMessageEvent
from xenovarients.models.tenancy import Business
from xenovarients.platform import channels, meta_ads_sync

pytestmark = pytest.mark.integration

SECRET = "webhook-secret-for-tests"


def _sign(body: bytes, secret: str = SECRET) -> dict[str, str]:
    ts = int(time.time())
    sig = hmac.new(secret.encode(), f"{ts}.{body.decode()}".encode(), hashlib.sha256).hexdigest()
    return {"X-Signature": f"sha256={sig}", "X-Timestamp": str(ts)}


def _auth(user, business, role: str) -> dict[str, str]:
    token = create_access_token(user_id=user.id, business_id=business.id, role=role)
    return {"Authorization": f"Bearer {token}"}


@pytest.mark.asyncio
async def test_live_order_webhook_creates_qualifying_order_and_review_request(
    client: AsyncClient, businesses
):
    business_one, _ = businesses
    order_id = f"fb-ord-{uuid.uuid4().hex[:8]}"
    payload = json.dumps(
        {
            "source_order_id": order_id,
            "status": "completed",
            "ordered_at": "2026-12-01T10:00:00+06:00",
            "delivered_at": "2026-12-02T10:00:00+06:00",
            "total_amount": "1450.00",
            "currency": "BDT",
            "customer": {
                "source_customer_id": f"fb-cust-{uuid.uuid4().hex[:8]}",
                "name": "Nadia Islam",
                "phone": "01712345679",
            },
            "items": [
                {
                    "product_id": "sku-kurta-1",
                    "product_name": "Cotton Kurta",
                    "quantity": 1,
                    "line_total": "1450.00",
                }
            ],
        }
    ).encode()

    bad = await client.post(
        f"/webhooks/orders/{business_one.id}",
        content=payload,
        headers={"X-Signature": "sha256=bad", "X-Timestamp": str(int(time.time()))},
    )
    assert bad.status_code == 401

    ok = await client.post(
        f"/webhooks/orders/{business_one.id}",
        content=payload,
        headers=_sign(payload),
    )
    assert ok.status_code == 202, ok.text
    body = ok.json()
    assert body["received"] is True
    assert body["qualifying"] is True
    assert body["review_request_scheduled"] is True


@pytest.mark.asyncio
async def test_meta_ads_connection_sync_and_token_encryption(
    client: AsyncClient, businesses, users_and_memberships, tenant_session_factory, monkeypatch
):
    business_one, _ = businesses
    owner, _, _, _ = users_and_memberships
    headers = _auth(owner, business_one, "owner")

    try:
        # Encrypted page token stored with enc: prefix in businesses.settings
        put = await client.put(
            "/api/v1/integrations/meta",
            headers=headers,
            json={"meta_page_access_token": "EAA-secret-page-token"},
        )
        assert put.status_code == 200
        s = await tenant_session_factory(business_one.id)
        try:
            biz = await s.get(Business, business_one.id)
            assert biz is not None
            stored_val = str(biz.settings.get("meta_page_access_token") or "")
            assert stored_val.startswith("enc:")
            assert "EAA-secret-page-token" not in stored_val
        finally:
            await s.close()

        # Connect Meta ad account + sync mocked Graph API insights
        conn = await client.post(
            "/api/v1/creator-commerce/ads/own/connections",
            headers=headers,
            json={
                "external_account_id": "998811",
                "account_name": "Main Ad Account",
                "access_token": "EAA-ads-read-tok",
            },
        )
        assert conn.status_code == 200, conn.text
        conn_id = conn.json()["id"]

        conns = await client.get("/api/v1/creator-commerce/ads/own/connections", headers=headers)
        assert conns.status_code == 200
        assert len(conns.json()) >= 1
        assert "access_token_encrypted" not in conns.text

        class FakeResp:
            status_code = 200

            def json(self):
                return {
                    "data": [
                        {
                            "ad_id": "ad-501",
                            "ad_name": "Winter Drop",
                            "objective": "OUTCOME_SALES",
                            "impressions": "2000",
                            "clicks": "80",
                            "spend": "25.00",
                            "actions": [{"action_type": "purchase", "value": "5"}],
                        }
                    ]
                }

        class FakeClient:
            def __init__(self, *args, **kwargs):
                pass

            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                return False

            async def get(self, url, params=None, headers=None):
                assert "/act_998811/insights" in url
                assert headers == {"Authorization": "Bearer EAA-ads-read-tok"}
                return FakeResp()

        monkeypatch.setattr(meta_ads_sync.httpx, "AsyncClient", FakeClient)
        sync = await client.post("/api/v1/creator-commerce/ads/own/sync", headers=headers)
        assert sync.status_code == 200, sync.text
        assert sync.json()["synced"] == 1

        perf = await client.get(
            "/api/v1/creator-commerce/ads/own/performance?objective=sales", headers=headers
        )
        assert perf.status_code == 200
        assert any(row["ad_id"] == "ad-501" for row in perf.json())

        del_conn = await client.delete(
            f"/api/v1/creator-commerce/ads/own/connections/{conn_id}", headers=headers
        )
        assert del_conn.status_code == 204
    finally:
        await client.delete("/api/v1/integrations/meta", headers=headers)
        await client.put(
            "/api/v1/integrations/meta",
            headers=headers,
            json={"meta_app_secret": SECRET},
        )


@pytest.mark.asyncio
async def test_bubble_messages_media_serving_and_direct_reply(
    client: AsyncClient,
    businesses,
    users_and_memberships,
    tenant_session_factory,
    monkeypatch,
    tmp_path: Path,
):
    business_one, _ = businesses
    owner, _, _, _ = users_and_memberships
    headers = _auth(owner, business_one, "owner")

    media_root = tmp_path / "inbound_media"
    biz_dir = media_root / str(business_one.id)
    biz_dir.mkdir(parents=True, exist_ok=True)
    img_path = biz_dir / "sample.png"
    img_path.write_bytes(b"\x89PNG\r\n\x1a\nhello")

    monkeypatch.setenv("INBOUND_MEDIA_STORAGE_DIR", str(media_root))
    get_settings.cache_clear()
    try:
        s = await tenant_session_factory(business_one.id)
        try:
            cust = Customer(
                business_id=business_one.id,
                source_customer_id=f"c-{uuid.uuid4().hex[:8]}",
                name="Rafiq",
                phone_e164="+8801711112222",
            )
            s.add(cust)
            await s.flush()
            ord_row = CustomerOrder(
                business_id=business_one.id,
                customer_id=cust.id,
                source_order_id=f"o-{uuid.uuid4().hex[:8]}",
                ordered_at=datetime.now(UTC),
                status="completed",
                qualifying=True,
                total_amount="500.00",
                currency="BDT",
            )
            s.add(ord_row)
            bubble = CustomerBubble(
                business_id=business_one.id,
                customer_id=cust.id,
                conversation_id="psid-rafiq",
                channel="messenger",
                is_returning_customer=True,
                order_count=1,
                total_spend="500.00",
                currency="BDT",
                data_as_of=datetime.now(UTC),
                last_message_at=datetime.now(UTC),
                state=BubbleState.new.value,
            )
            event = InboundMessageEvent(
                business_id=business_one.id,
                provider_event_id=f"ev-{uuid.uuid4().hex[:8]}",
                channel="messenger",
                channel_user_id="psid-rafiq",
                conversation_id="psid-rafiq",
                content="Check photo",
                attachments=[
                    {
                        "type": "image",
                        "mime_type": "image/png",
                        "status": "ready",
                        "stored_path": str(img_path),
                        "extracted_text": "Receipt 500",
                    }
                ],
                resolved_customer_id=cust.id,
                received_at=datetime.now(UTC),
            )
            s.add_all([bubble, event])
            await s.commit()
            bubble_id = str(bubble.id)
            event_id = str(event.id)
        finally:
            await s.close()

        msgs = await client.get(
            f"/api/v1/customer-genome/returning-bubbles/{bubble_id}/messages", headers=headers
        )
        assert msgs.status_code == 200, msgs.text
        data = msgs.json()
        assert len(data) == 1
        media_url = data[0]["attachments"][0]["media_url"]
        assert media_url == f"/api/v1/customer-genome/inbound-events/{event_id}/media/0"

        media_res = await client.get(media_url, headers=headers)
        assert media_res.status_code == 200
        assert media_res.content.startswith(b"\x89PNG")

        def fake_post(*_a, **_kw):
            return 200, {"message_id": "mid-reply"}

        monkeypatch.setattr(channels, "_post", fake_post)
        monkeypatch.setenv("META_PAGE_ACCESS_TOKEN", "EAA-test")
        get_settings.cache_clear()
        reply = await client.post(
            f"/api/v1/customer-genome/returning-bubbles/{bubble_id}/reply",
            headers=headers,
            json={"body": "Received, thank you!"},
        )
        assert reply.status_code == 200, reply.text
        assert reply.json()["ok"] is True
        assert reply.json()["provider_message_id"] == "mid-reply"
    finally:
        monkeypatch.delenv("INBOUND_MEDIA_STORAGE_DIR", raising=False)
        monkeypatch.delenv("META_PAGE_ACCESS_TOKEN", raising=False)
        get_settings.cache_clear()
