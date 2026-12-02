"""Inbound webhook security: signatures, replay, and tenant routing.

A webhook is the one endpoint where a request arrives without an auth header, so the
signature check *is* the authentication. These tests pin down that it cannot be
bypassed, and that a replayed webhook produces no second event.
"""

import hashlib
import hmac
import json
import time
import uuid

import pytest
from httpx import AsyncClient

pytestmark = pytest.mark.integration

SECRET = "webhook-secret-for-tests"


def _sign(body: bytes, secret: str = SECRET, timestamp: int | None = None) -> dict[str, str]:
    ts = timestamp if timestamp is not None else int(time.time())
    signature = hmac.new(
        secret.encode(),
        f"{ts}.{body.decode()}".encode(),
        hashlib.sha256,
    ).hexdigest()
    return {"X-Signature": f"sha256={signature}", "X-Timestamp": str(ts)}


def _payload(event_id: str = "evt-1", content: str = "hello") -> bytes:
    return json.dumps(
        {
            "event_id": event_id,
            "channel_user_id": "+8801712345678",
            "content": content,
            "received_at": "2026-11-16T09:12:00+00:00",
        }
    ).encode()


@pytest.mark.asyncio
async def test_webhook_rejects_a_bad_signature(client: AsyncClient, businesses):
    business_one, _ = businesses
    body = _payload()
    response = await client.post(
        f"/webhooks/messaging/generic/{business_one.id}",
        content=body,
        headers={"X-Signature": "sha256=deadbeef", "X-Timestamp": str(int(time.time()))},
    )
    assert response.status_code == 401
    assert response.json()["code"] == "unauthorized"


@pytest.mark.asyncio
async def test_webhook_rejects_a_missing_signature(client: AsyncClient, businesses):
    business_one, _ = businesses
    response = await client.post(
        f"/webhooks/messaging/generic/{business_one.id}",
        content=_payload(),
        headers={"X-Timestamp": str(int(time.time()))},
    )
    assert response.status_code == 401


@pytest.mark.asyncio
async def test_webhook_rejects_a_stale_timestamp(client: AsyncClient, businesses):
    """A captured signature must not be replayable outside the window."""
    business_one, _ = businesses
    body = _payload()
    stale = int(time.time()) - 3600
    response = await client.post(
        f"/webhooks/messaging/generic/{business_one.id}",
        content=body,
        headers=_sign(body, timestamp=stale),
    )
    assert response.status_code == 401


@pytest.mark.asyncio
async def test_webhook_accepts_a_valid_signature(client: AsyncClient, businesses, session):
    business_one, _ = businesses
    body = _payload(event_id=f"evt-{uuid.uuid4().hex[:8]}")
    response = await client.post(
        f"/webhooks/messaging/generic/{business_one.id}",
        content=body,
        headers=_sign(body),
    )
    assert response.status_code == 202, response.text
    body_json = response.json()
    assert body_json["received"] is True
    assert body_json["duplicate"] is False


@pytest.mark.asyncio
async def test_replayed_webhook_produces_no_second_event(client: AsyncClient, businesses, session):
    """The provider_event_id unique constraint is what makes a retry safe."""
    business_one, _ = businesses
    body = _payload(event_id=f"evt-{uuid.uuid4().hex[:8]}")
    headers = _sign(body)

    first = await client.post(
        f"/webhooks/messaging/generic/{business_one.id}", content=body, headers=headers
    )
    assert first.status_code == 202
    assert first.json()["duplicate"] is False

    second = await client.post(
        f"/webhooks/messaging/generic/{business_one.id}", content=body, headers=headers
    )
    assert second.status_code == 202
    assert second.json()["duplicate"] is True


@pytest.mark.asyncio
async def test_webhook_for_an_unknown_business_is_not_found(client: AsyncClient):
    response = await client.post(
        f"/webhooks/messaging/generic/{uuid.uuid4()}",
        content=_payload(),
        headers=_sign(_payload()),
    )
    assert response.status_code == 404


@pytest.mark.asyncio
async def test_webhook_challenge_is_echoed(client: AsyncClient, businesses):
    """The provider handshake: echo the challenge so it can verify the URL."""
    business_one, _ = businesses
    response = await client.get(
        f"/webhooks/messaging/generic/{business_one.id}?hub.challenge=abc123"
    )
    assert response.status_code == 200
    assert response.text == "abc123"


@pytest.mark.asyncio
async def test_unknown_channel_is_not_found(client: AsyncClient, businesses):
    business_one, _ = businesses
    response = await client.post(
        f"/webhooks/messaging/telegram/{business_one.id}",
        content=_payload(),
        headers=_sign(_payload()),
    )
    assert response.status_code == 404


@pytest.mark.asyncio
async def test_meta_webhook_verify_token_and_multimedia_ingest(
    client: AsyncClient, businesses, tenant_session_factory, monkeypatch
):
    from sqlalchemy import select

    from xenovarients.core.config import get_settings
    from xenovarients.models.messaging import InboundMessageEvent
    from xenovarients.models.platform import JobType, ScheduledJob

    business_one, _ = businesses
    monkeypatch.setenv("META_VERIFY_TOKEN", "my-verify-tok")
    get_settings.cache_clear()
    try:
        bad_verify = await client.get(
            f"/webhooks/messaging/messenger/{business_one.id}"
            "?hub.challenge=chal123&hub.verify_token=wrong"
        )
        assert bad_verify.status_code == 401

        ok_verify = await client.get(
            f"/webhooks/messaging/messenger/{business_one.id}"
            "?hub.challenge=chal123&hub.verify_token=my-verify-tok"
        )
        assert ok_verify.status_code == 200
        assert ok_verify.text == "chal123"
    finally:
        monkeypatch.delenv("META_VERIFY_TOKEN", raising=False)
        get_settings.cache_clear()

    meta_body = json.dumps(
        {
            "object": "page",
            "entry": [
                {
                    "id": "page-1",
                    "messaging": [
                        {
                            "sender": {"id": "psid-777"},
                            "timestamp": 1760000005000,
                            "message": {
                                "mid": f"mid-{uuid.uuid4().hex[:8]}",
                                "text": "Sent voice & photo",
                                "attachments": [
                                    {
                                        "type": "image",
                                        "payload": {"url": "https://cdn.fbsbx.com/a.png"},
                                    },
                                    {
                                        "type": "video",
                                        "payload": {"url": "https://cdn.fbsbx.com/b.mp4"},
                                    },
                                ],
                            },
                        }
                    ],
                }
            ],
        }
    ).encode()
    sig = hmac.new(SECRET.encode(), meta_body, hashlib.sha256).hexdigest()
    resp = await client.post(
        f"/webhooks/messaging/messenger/{business_one.id}",
        content=meta_body,
        headers={"X-Hub-Signature-256": f"sha256={sig}"},
    )
    assert resp.status_code == 202, resp.text
    assert resp.json()["stored"] == 1

    s = await tenant_session_factory(business_one.id)
    try:
        events = list(
            (
                await s.execute(
                    select(InboundMessageEvent).where(
                        InboundMessageEvent.business_id == business_one.id,
                        InboundMessageEvent.channel == "messenger",
                    )
                )
            ).scalars()
        )
        assert len(events) >= 1
        latest = events[-1]
        assert [a["type"] for a in latest.attachments] == ["image", "video"]
        jobs = list(
            (
                await s.execute(
                    select(ScheduledJob).where(
                        ScheduledJob.business_id == business_one.id,
                        ScheduledJob.job_type == JobType.process_inbound.value,
                    )
                )
            ).scalars()
        )
        assert len(jobs) >= 1
    finally:
        await s.close()
