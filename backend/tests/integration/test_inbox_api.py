"""The unified inbox endpoints (``/api/v1/inbox``).

The platform layer is covered in ``test_bubbles.py``. These tests cover the HTTP
surface and the properties the inbox exists for:

- A first-time buyer — no customer row, no prior order — still gets a thread.
- The same person on two channels lands on **one** thread.
- A reply persists an ``outbound_messages`` row and a ``delivery_attempts`` row.
- The AI drafts and never sends: a draft creates no outbound row.
- Another tenant's thread is invisible.
"""

import json
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime

import pytest
from httpx import AsyncClient
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from xenovarients.models.customer import Customer
from xenovarients.models.messaging import AiMessageDraft, Conversation, InboundMessageEvent
from xenovarients.models.outbound import DeliveryAttempt, OutboundMessage
from xenovarients.platform.bubbles import process_inbound_event
from xenovarients.platform.identity import link
from xenovarients.platform.llm.client import ChatResult
from xenovarients.platform.source import StubSource
from xenovarients.platform.sync import sync_customers, sync_inventory, sync_orders

pytestmark = pytest.mark.integration


@asynccontextmanager
async def _tenant_session(factory, business_id) -> AsyncIterator[AsyncSession]:
    session = await factory(business_id)
    try:
        yield session
    finally:
        await session.close()


async def _login(client: AsyncClient) -> str:
    response = await client.post(
        "/api/v1/auth/login",
        json={"email": "owner@example.com", "password": "correct-horse-battery"},
    )
    assert response.status_code == 200, response.text
    token: str = response.json()["access_token"]
    return token


async def _seed_returning_customer(session: AsyncSession, business_id: uuid.UUID) -> Customer:
    """Sync the stub source so the customer has orders — a bubble needs those."""
    source = StubSource()
    await sync_inventory(session, business_id=business_id, source=source)
    await sync_customers(session, business_id=business_id, source=source)
    await sync_orders(session, business_id=business_id, source=source)

    result = await session.execute(select(Customer).where(Customer.source_customer_id == "cus-001"))
    customer = result.scalar_one()
    await session.commit()
    return customer


async def _seed_inbound(
    session: AsyncSession,
    business_id: uuid.UUID,
    *,
    channel: str = "messenger",
    channel_user_id: str = "sender-1",
    customer_id: uuid.UUID | None = None,
    content: str = "Hello there",
) -> Conversation:
    """Create an inbound event, run it through the bubble path, return the thread."""
    if customer_id is not None:
        await link(
            session,
            business_id=business_id,
            channel=channel,
            channel_user_id=channel_user_id,
            customer_id=customer_id,
        )

    event = InboundMessageEvent(
        business_id=business_id,
        provider_event_id=f"evt-{uuid.uuid4().hex[:12]}",
        channel=channel,
        channel_user_id=channel_user_id,
        conversation_id=f"conv-{uuid.uuid4().hex[:8]}",
        direction="inbound",
        content=content,
        received_at=datetime(2026, 12, 14, 9, 12, tzinfo=UTC),
    )
    session.add(event)
    await session.flush()

    await process_inbound_event(session, business_id=business_id, event=event)
    await session.commit()

    result = await session.execute(
        select(Conversation).where(Conversation.business_id == business_id)
    )
    conversations = list(result.scalars().all())
    assert conversations, "the inbound event produced no thread"
    return conversations[0]


async def _stub_reply_adapter(monkeypatch, *, ok: bool = True):
    """Replace the channel adapter with one that records the send instead of calling Meta."""
    sent: list[dict] = []

    class _StubAdapter:
        def __init__(self, **kwargs) -> None:
            self.kwargs = kwargs

        def send(self, *, to_address: str, body: str, reference: str):
            sent.append({"to_address": to_address, "body": body, "reference": reference})
            if not ok:
                from xenovarients.platform.outbound import SendResult

                return SendResult(
                    ok=False, error_code="provider_error", provider_message_id=None, response={}
                )
            from xenovarients.platform.outbound import SendResult

            return SendResult(
                ok=True, error_code=None, provider_message_id="provider-1", response={}
            )

    monkeypatch.setattr(
        "xenovarients.platform.inbox.build_reply_adapter",
        lambda channel, credentials: _StubAdapter(),
    )
    return sent


@pytest.mark.asyncio
async def test_a_first_time_sender_gets_a_thread(
    client: AsyncClient, businesses, users_and_memberships, tenant_session_factory
):
    """No customer row, no order — the sender is still visible in the inbox."""
    business_one, _ = businesses
    async with _tenant_session(tenant_session_factory, business_one.id) as session:
        conversation = await _seed_inbound(session, business_one.id)
        assert conversation.customer_id is None
        assert conversation.thread_key == "anon:messenger:sender-1"

    token = await _login(client)
    response = await client.get(
        "/api/v1/inbox/conversations", headers={"Authorization": f"Bearer {token}"}
    )
    assert response.status_code == 200, response.text
    items = response.json()["items"]
    assert len(items) == 1
    assert items[0]["customer"]["id"] is None
    assert items[0]["is_returning_customer"] is False
    assert items[0]["channels"] == ["messenger"]
    assert items[0]["channel_user_ids"] == {"messenger": "sender-1"}
    assert items[0]["last_message_preview"] == "Hello there"


@pytest.mark.asyncio
async def test_a_returning_customer_gets_both_a_thread_and_a_bubble(
    client: AsyncClient, businesses, users_and_memberships, tenant_session_factory
):
    """The bubble flow is unbroken — the thread is added, not substituted."""
    business_one, _ = businesses
    async with _tenant_session(tenant_session_factory, business_one.id) as session:
        customer = await _seed_returning_customer(session, business_one.id)
        await _seed_inbound(
            session, business_one.id, customer_id=customer.id, channel_user_id="messenger-nadia"
        )

    token = await _login(client)
    headers = {"Authorization": f"Bearer {token}"}

    threads = await client.get("/api/v1/inbox/conversations", headers=headers)
    assert len(threads.json()["items"]) == 1

    bubbles = await client.get("/api/v1/customer-genome/returning-bubbles", headers=headers)
    assert bubbles.status_code == 200, bubbles.text
    assert len(bubbles.json()["items"]) == 1


@pytest.mark.asyncio
async def test_the_same_customer_on_two_channels_gets_one_thread(
    client: AsyncClient, businesses, users_and_memberships, tenant_session_factory
):
    """Cross-channel grouping: one person, one thread."""
    business_one, _ = businesses
    async with _tenant_session(tenant_session_factory, business_one.id) as session:
        customer = await _seed_returning_customer(session, business_one.id)
        await _seed_inbound(
            session,
            business_one.id,
            channel="messenger",
            channel_user_id="messenger-nadia",
            customer_id=customer.id,
        )
        await _seed_inbound(
            session,
            business_one.id,
            channel="instagram",
            channel_user_id="instagram-nadia",
            customer_id=customer.id,
        )

    token = await _login(client)
    response = await client.get(
        "/api/v1/inbox/conversations", headers={"Authorization": f"Bearer {token}"}
    )
    items = response.json()["items"]
    assert len(items) == 1
    assert set(items[0]["channels"]) == {"messenger", "instagram"}


@pytest.mark.asyncio
async def test_linking_a_customer_merges_the_anonymous_thread(
    client: AsyncClient, businesses, users_and_memberships, tenant_session_factory
):
    """The existing "Link customer" action re-keys the anonymous thread."""
    business_one, _ = businesses
    async with _tenant_session(tenant_session_factory, business_one.id) as session:
        conversation = await _seed_inbound(session, business_one.id)
        customer = Customer(
            business_id=business_one.id,
            source_customer_id=f"src-{uuid.uuid4().hex[:8]}",
            name="Linked Customer",
        )
        session.add(customer)
        await session.flush()
        customer_id = customer.id
        await session.commit()

    token = await _login(client)
    headers = {"Authorization": f"Bearer {token}"}

    linked = await client.post(
        f"/api/v1/customers/{customer_id}/link-identity",
        json={"channel": "messenger", "channel_user_id": "sender-1"},
        headers=headers,
    )
    assert linked.status_code == 201, linked.text

    async with _tenant_session(tenant_session_factory, business_one.id) as session:
        merged = await session.get(Conversation, conversation.id)
        assert merged is not None
        assert merged.thread_key == f"customer:{customer_id}"
        assert merged.customer_id == customer_id


@pytest.mark.asyncio
async def test_another_tenants_thread_is_not_visible(
    client: AsyncClient, businesses, users_and_memberships, tenant_session_factory
):
    """Business two's thread is invisible to business one's owner."""
    business_one, business_two = businesses
    async with _tenant_session(tenant_session_factory, business_two.id) as session:
        conversation = await _seed_inbound(session, business_two.id)

    token = await _login(client)
    headers = {"Authorization": f"Bearer {token}"}

    listed = await client.get("/api/v1/inbox/conversations", headers=headers)
    assert listed.json()["items"] == []

    fetched = await client.get(
        f"/api/v1/inbox/conversations/{conversation.id}", headers=headers
    )
    assert fetched.status_code == 404, fetched.text


@pytest.mark.asyncio
async def test_a_reply_is_persisted_with_a_delivery_attempt(
    client: AsyncClient, businesses, users_and_memberships, tenant_session_factory, monkeypatch
):
    """A sent reply leaves an outbound row and a delivery attempt behind."""
    business_one, _ = businesses
    async with _tenant_session(tenant_session_factory, business_one.id) as session:
        conversation = await _seed_inbound(session, business_one.id)

    sent = await _stub_reply_adapter(monkeypatch)

    token = await _login(client)
    response = await client.post(
        f"/api/v1/inbox/conversations/{conversation.id}/reply",
        json={"body": "We have it in stock."},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert response.status_code == 200, response.text
    assert response.json()["ok"] is True
    assert sent and sent[0]["body"] == "We have it in stock."

    async with _tenant_session(tenant_session_factory, business_one.id) as session:
        outbound = await session.execute(
            select(OutboundMessage).where(OutboundMessage.conversation_id == conversation.id)
        )
        rows = list(outbound.scalars().all())
        assert len(rows) == 1
        assert rows[0].purpose == "inbox_reply"
        assert rows[0].status == "sent"
        assert rows[0].customer_id is None

        attempts = await session.execute(
            select(DeliveryAttempt).where(
                DeliveryAttempt.outbound_message_id == rows[0].id
            )
        )
        assert len(list(attempts.scalars().all())) == 1


@pytest.mark.asyncio
async def test_the_ai_drafts_but_never_sends(
    client: AsyncClient, businesses, users_and_memberships, tenant_session_factory, monkeypatch
):
    """The draft endpoint stores a draft and creates no outbound row."""
    business_one, _ = businesses
    async with _tenant_session(tenant_session_factory, business_one.id) as session:
        conversation = await _seed_inbound(session, business_one.id)

    class _StubClient:
        async def chat_with_usage(self, messages, *, format_schema=None, model=None):
            return ChatResult(
                content=json.dumps(
                    {"reply": "Yes, we have it in stock.", "grounded": True, "used_facts": []}
                ),
                input_tokens=10,
                output_tokens=5,
                model="qwen2.5:7b",
            )

    monkeypatch.setattr("xenovarients.platform.ai_drafts.OllamaClient", _StubClient)

    token = await _login(client)
    headers = {"Authorization": f"Bearer {token}"}

    response = await client.post(
        f"/api/v1/inbox/conversations/{conversation.id}/draft", json={}, headers=headers
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["reply"] == "Yes, we have it in stock."
    assert body["grounded"] is True
    assert body["status"] == "pending"

    async with _tenant_session(tenant_session_factory, business_one.id) as session:
        outbound = await session.execute(
            select(func.count()).select_from(OutboundMessage).where(
                OutboundMessage.conversation_id == conversation.id
            )
        )
        assert outbound.scalar_one() == 0

        drafts = await session.execute(
            select(AiMessageDraft).where(AiMessageDraft.conversation_id == conversation.id)
        )
        assert len(list(drafts.scalars().all())) == 1


@pytest.mark.asyncio
async def test_an_invented_identifier_is_redacted_from_the_draft(
    client: AsyncClient, businesses, users_and_memberships, tenant_session_factory, monkeypatch
):
    """A number the thread never contained is replaced, and the draft is flagged."""
    business_one, _ = businesses
    async with _tenant_session(tenant_session_factory, business_one.id) as session:
        conversation = await _seed_inbound(session, business_one.id)

    class _StubClient:
        async def chat_with_usage(self, messages, *, format_schema=None, model=None):
            return ChatResult(
                content=json.dumps(
                    {
                        "reply": "Call +999123456789 for stock.",
                        "grounded": True,
                        "used_facts": [],
                    }
                ),
                input_tokens=10,
                output_tokens=5,
                model="qwen2.5:7b",
            )

    monkeypatch.setattr("xenovarients.platform.ai_drafts.OllamaClient", _StubClient)

    token = await _login(client)
    response = await client.post(
        f"/api/v1/inbox/conversations/{conversation.id}/draft",
        json={},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert "+999123456789" not in body["reply"]
    assert "[REDACTED]" in body["reply"]
    assert body["grounded"] is False
    assert body["status"] == "needs_attention"


@pytest.mark.asyncio
async def test_approving_a_draft_sends_it_exactly_once(
    client: AsyncClient, businesses, users_and_memberships, tenant_session_factory, monkeypatch
):
    """The draft becomes an outbound row only when staff approves it."""
    business_one, _ = businesses
    async with _tenant_session(tenant_session_factory, business_one.id) as session:
        conversation = await _seed_inbound(session, business_one.id)

    class _StubClient:
        async def chat_with_usage(self, messages, *, format_schema=None, model=None):
            return ChatResult(
                content=json.dumps(
                    {"reply": "Yes, we have it in stock.", "grounded": True, "used_facts": []}
                ),
                input_tokens=10,
                output_tokens=5,
                model="qwen2.5:7b",
            )

    monkeypatch.setattr("xenovarients.platform.ai_drafts.OllamaClient", _StubClient)
    sent = await _stub_reply_adapter(monkeypatch)

    token = await _login(client)
    headers = {"Authorization": f"Bearer {token}"}

    draft = await client.post(
        f"/api/v1/inbox/conversations/{conversation.id}/draft", json={}, headers=headers
    )
    draft_id = draft.json()["id"]

    reply = await client.post(
        f"/api/v1/inbox/conversations/{conversation.id}/reply",
        json={"body": "Yes, we have it in stock.", "draft_id": draft_id},
        headers=headers,
    )
    assert reply.status_code == 200, reply.text
    assert reply.json()["ok"] is True
    assert len(sent) == 1

    async with _tenant_session(tenant_session_factory, business_one.id) as session:
        rows = await session.execute(
            select(OutboundMessage).where(OutboundMessage.conversation_id == conversation.id)
        )
        assert len(list(rows.scalars().all())) == 1

        stored = await session.get(AiMessageDraft, uuid.UUID(draft_id))
        assert stored is not None
        assert stored.status == "sent"


@pytest.mark.asyncio
async def test_the_channel_status_endpoint_lists_the_channels(
    client: AsyncClient, businesses, users_and_memberships
):
    """The three channels the inbox can send on, and whether they are connected."""
    token = await _login(client)
    response = await client.get(
        "/api/v1/inbox/channels", headers={"Authorization": f"Bearer {token}"}
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert {item["channel"] for item in body} == {"messenger", "instagram", "whatsapp"}
    assert all(item["connected"] is False for item in body)


@pytest.mark.asyncio
async def test_an_unauthenticated_caller_gets_no_conversations(
    client: AsyncClient, businesses, users_and_memberships
):
    """No token, no threads."""
    response = await client.get("/api/v1/inbox/conversations")
    assert response.status_code == 401
