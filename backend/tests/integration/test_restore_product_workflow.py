"""Manual inventory through owner approval and a consent-aware worker."""

import uuid

import pytest
from sqlalchemy import select

from xenovarients.core.config import get_settings
from xenovarients.db.session import SessionLocal
from xenovarients.db.tenant import bind_tenant, reset_tenant
from xenovarients.jobs import handlers, runner
from xenovarients.models.customer import Customer
from xenovarients.models.outbound import OutboundMessage
from xenovarients.models.platform import Notification, ScheduledJob
from xenovarients.models.restock import RestockBatch
from xenovarients.platform import channels
from xenovarients.platform.outbound import StubAdapter

pytestmark = pytest.mark.integration
BASE = "/api/v1/customer-genome"


async def test_manual_restore_product_requires_approval_and_checks_consent_at_send(
    client, schema, monkeypatch
):
    email = StubAdapter("email")
    monkeypatch.setattr(channels, "restock_adapters", lambda: {"email": email})
    signup = await client.post(
        "/api/v1/auth/signup",
        json={
            "email": f"restore-{uuid.uuid4().hex[:12]}@example.com",
            "password": uuid.uuid4().hex,
            "name": "Restore owner",
            "business_name": "Restore workflow test",
        },
    )
    assert signup.status_code == 201, signup.text
    owner = signup.json()
    business_id = uuid.UUID(owner["business_id"])
    headers = {"Authorization": f"Bearer {owner['access_token']}"}

    async with SessionLocal() as session:
        await bind_tenant(session, str(business_id))
        customers = [
            Customer(
                business_id=business_id,
                source_customer_id=f"test-{i}",
                name=f"Customer {i}",
                email_normalised=f"recipient{i}@example.com",
            )
            for i in range(2)
        ]
        session.add_all(customers)
        await session.commit()
        customer_ids = [str(customer.id) for customer in customers]
        reset_tenant()

    stock = BASE + "/inventory/stock"
    created = await client.post(
        stock,
        headers=headers,
        json={
            "product_name": "Kurta",
            "variant_name": "Red / M",
            "stock_on_hand": 0,
        },
    )
    assert created.status_code == 200, created.text
    assert created.json()["restock_event_id"] is None
    variant = {key: created.json()[key] for key in ("product_id", "variant_id")}

    interests = []
    for customer_id in customer_ids:
        body = {**variant, "customer_id": customer_id, "consent_confirmed": True}
        added = await client.post(BASE + "/product-interests", headers=headers, json=body)
        assert added.status_code == 201, added.text
        duplicate = await client.post(BASE + "/product-interests", headers=headers, json=body)
        assert duplicate.json()["interest_id"] == added.json()["interest_id"]
        interests.append(added.json()["interest_id"])

    listing = await client.get(BASE + "/product-interests", headers=headers)
    assert listing.json()["items"][0]["waiting_count"] == 2
    update = await client.post(stock, headers=headers, json={**variant, "stock_on_hand": 1})
    assert update.status_code == 200, update.text
    event_id = update.json()["restock_event_id"]
    duplicate_stock = await client.post(
        stock, headers=headers, json={**variant, "stock_on_hand": 1}
    )
    assert not duplicate_stock.json()["restock_event_id"]

    async with SessionLocal() as session:
        await bind_tenant(session, str(business_id))
        alert = await session.scalar(select(Notification))
        assert alert is not None and str(alert.user_id) == owner["user_id"]
        assert await session.scalar(select(OutboundMessage.id)) is None
        reset_tenant()

    event = BASE + f"/restocks/{event_id}"
    event_details = await client.get(event, headers=headers)
    assert event_details.status_code == 200, event_details.text
    assert event_details.json()["variant_id"] == variant["variant_id"]

    async def preview():
        result = await client.get(event + "/preview", headers=headers)
        assert result.status_code == 200, result.text
        return result.json()

    monkeypatch.setattr(channels, "restock_adapters", dict)
    unavailable = await preview()
    assert unavailable["eligible_count"] == 0
    assert unavailable["recipients"][0]["skip_reason"] == "channel_provider_not_configured"
    monkeypatch.setattr(channels, "restock_adapters", lambda: {"email": email})
    details = await preview()
    assert details["eligible_count"] == 2 and details["stock_warning"]
    assert details["template_id"] is None
    template = await client.get(BASE + "/restock-template", headers=headers)
    assert template.json()["is_default"] and template.json()["id"] is None
    await client.post(stock, headers=headers, json={**variant, "stock_on_hand": 2})
    approval = {**headers, "Idempotency-Key": str(uuid.uuid4())}
    missing_revision = await client.post(event + "/notifications", headers=approval, json={})
    assert missing_revision.status_code == 400
    rejected = await client.post(
        event + "/notifications",
        headers=approval,
        json={
            "preview_revision": details["revision"],
        },
    )
    assert rejected.status_code == 409
    details = await preview()
    assert details["stock_warning"] is None
    approval["Idempotency-Key"] = str(uuid.uuid4())
    request = {"preview_revision": details["revision"]}
    confirmed = await client.post(event + "/notifications", headers=approval, json=request)
    assert confirmed.status_code == 201, confirmed.text
    assert confirmed.json()["queued"] == 2
    retry = await client.post(event + "/notifications", headers=approval, json=request)
    assert retry.json()["batch_id"] == confirmed.json()["batch_id"]

    revoke = await client.post(
        BASE + f"/product-interests/{interests[1]}/withdraw-consent", headers=headers
    )
    assert revoke.status_code == 200
    email.fail = True
    monkeypatch.setattr(handlers, "_redis", lambda: None)
    monkeypatch.setattr(get_settings(), "delivery_retry_base_seconds", 0)
    assert await runner.run_due(business_id) == {"done": 1, "failed": 0}
    interim = (await client.get(event + "/notifications", headers=headers)).json()["items"]
    assert {row["status"] for row in interim} == {"pending", "skipped"}
    assert next(row for row in interim if row["status"] == "pending")["attempt_count"] == 1
    email.fail = False
    assert await runner.run_due(business_id) == {"done": 1, "failed": 0}
    assert len(email.sent) == 1 and email.sent[0][0] == "recipient0@example.com"
    history = (await client.get(event + "/notifications", headers=headers)).json()["items"]
    assert {row["status"] for row in history} == {"sent", "skipped"}
    assert next(row for row in history if row["status"] == "skipped")["error_code"] == "no_consent"
    async with SessionLocal() as session:
        await bind_tenant(session, str(business_id))
        assert await session.scalar(select(RestockBatch.state)) == "completed"
        assert list(await session.scalars(select(ScheduledJob.state))) == ["done", "done"]
        reset_tenant()
