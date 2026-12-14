"""The unified inbox: one thread per customer (or unresolved sender), any channel.

A conversation is the thread a staff member works in. It is keyed on ``thread_key``:
``customer:<id>`` when the identity resolved, and ``anon:<channel>:<channel_user_id>``
until it does. The second key is what lets a first-time buyer — who has no
``customers`` row and therefore no bubble — still appear in the inbox.

**The thread key changes once, when the identity resolves.** A staff link moves the
conversation from the anonymous key to the customer's key; the anonymous row is
merged into the customer's thread and removed. That is a merge, not a duplicate.

**A reply is not an unsolicited send.** The generic outbox (``enqueue`` →
``dispatch_one``) consults the eligibility rules, which require a verified identity
link and an enabled channel — so every reply to an unresolved sender would be
skipped. Answering someone who just wrote to us is exactly the case the inbox
exists for, so the reply path calls the adapter directly and writes the delivery
log itself.
"""

import asyncio
import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from xenovarients.core.security import decrypt_secret
from xenovarients.models.customer import Customer
from xenovarients.models.messaging import Conversation, InboundMessageEvent
from xenovarients.models.outbound import DeliveryAttempt, OutboundMessage, OutboundPurpose
from xenovarients.models.tenancy import Business
from xenovarients.platform.channels import MessengerAdapter, WhatsappAdapter
from xenovarients.platform.genome import customer_figures
from xenovarients.platform.outbound import SendResult

# The bubble's preview shows a short excerpt, not the whole message.
PREVIEW_LENGTH = 120

# The channels the inbox can send on, and the label the UI shows for each.
CHANNEL_LABELS: dict[str, str] = {
    "messenger": "Facebook Messenger",
    "instagram": "Instagram",
    "whatsapp": "WhatsApp",
}


def thread_key_for(
    *, customer_id: uuid.UUID | None, channel: str, channel_user_id: str
) -> str:
    """The stable key of a thread.

    A resolved customer's thread is keyed on the customer, so the same person
    writing on two channels lands on one thread. An unresolved sender is keyed on
    the channel identity, which is all we know.
    """
    if customer_id is not None:
        return f"customer:{customer_id}"
    return f"anon:{channel}:{channel_user_id}"


def _preview(content: str | None, attachments: list[dict[str, Any]] | None = None) -> str | None:
    """A short excerpt of the message or media attachment summary."""
    parts: list[str] = []
    if content and content.strip():
        parts.append(content.strip())
    for att in attachments or []:
        if not isinstance(att, dict):
            continue
        kind = str(att.get("type") or "file").capitalize()
        extracted = str(att.get("extracted_text") or "").strip()
        parts.append(f"[{kind}] {extracted}" if extracted else f"[{kind} attachment]")
    if not parts:
        return None
    text = " ".join(parts)
    if len(text) <= PREVIEW_LENGTH:
        return text
    return text[: PREVIEW_LENGTH - 1] + "…"


async def upsert_conversation(
    session: AsyncSession,
    *,
    business_id: uuid.UUID,
    event: InboundMessageEvent,
    resolution_customer_id: uuid.UUID | None,
) -> Conversation:
    """Find or create the thread this inbound event belongs to.

    A customer known from one channel who now writes on another lands on the
    *existing* thread rather than a second one — that is the cross-channel
    grouping, and it is the only place the two-key scheme has to be reconciled.
    """
    channel = event.channel
    channel_user_id = event.channel_user_id or ""
    key = thread_key_for(
        customer_id=resolution_customer_id,
        channel=channel,
        channel_user_id=channel_user_id,
    )

    result = await session.execute(
        select(Conversation).where(
            Conversation.business_id == business_id,
            Conversation.thread_key == key,
        )
    )
    conversation = result.scalar_one_or_none()

    if conversation is None and resolution_customer_id is not None:
        # The customer already has a thread on another channel — reuse it.
        result = await session.execute(
            select(Conversation).where(
                Conversation.business_id == business_id,
                Conversation.customer_id == resolution_customer_id,
            )
        )
        conversation = result.scalar_one_or_none()

    if conversation is None:
        conversation = Conversation(
            business_id=business_id,
            customer_id=resolution_customer_id,
            thread_key=key,
            channels=[],
            channel_user_ids={},
            last_message_at=event.received_at,
        )
        session.add(conversation)
        if resolution_customer_id is not None:
            figures = await customer_figures(
                session,
                business_id=business_id,
                customer_id=resolution_customer_id,
                as_of=event.received_at,
            )
            conversation.order_count = figures.order_count
            conversation.total_spend = figures.total_spend
            conversation.currency = figures.currency
            conversation.last_purchase_at = figures.last_purchase_at
            conversation.is_returning_customer = figures.order_count > 0

    if channel not in conversation.channels:
        conversation.channels = [*conversation.channels, channel]
    conversation.channel_user_ids = {
        **(conversation.channel_user_ids or {}),
        channel: channel_user_id,
    }
    conversation.last_message_at = event.received_at
    conversation.last_message_preview = _preview(event.content, getattr(event, "attachments", None))
    if resolution_customer_id is not None:
        conversation.customer_id = resolution_customer_id
    await session.flush()
    return conversation


async def merge_conversation_into_customer(
    session: AsyncSession,
    *,
    business_id: uuid.UUID,
    conversation_id: uuid.UUID,
    customer_id: uuid.UUID,
) -> Conversation | None:
    """Re-key an anonymous thread onto its customer.

    When the customer already has a thread of their own the anonymous one is folded
    into it and removed; otherwise the anonymous row simply takes the customer's
    key. The target is found before the source is removed, so the unique constraint
    on ``thread_key`` never fires.
    """
    result = await session.execute(
        select(Conversation).where(
            Conversation.business_id == business_id,
            Conversation.id == conversation_id,
        )
    )
    source = result.scalar_one_or_none()
    if source is None:
        return None

    target_key = f"customer:{customer_id}"
    result = await session.execute(
        select(Conversation).where(
            Conversation.business_id == business_id,
            Conversation.thread_key == target_key,
        )
    )
    target = result.scalar_one_or_none()

    if target is None or target.id == source.id:
        source.thread_key = target_key
        source.customer_id = customer_id
        source.link_customer_offered = False
        await session.flush()
        return source

    # Fold the anonymous thread into the customer's one.
    for channel in source.channels or []:
        if channel not in (target.channels or []):
            target.channels = [*target.channels, channel]
    target.channel_user_ids = {
        **(target.channel_user_ids or {}),
        **(source.channel_user_ids or {}),
    }
    if source.last_message_at and (
        target.last_message_at is None or source.last_message_at > target.last_message_at
    ):
        target.last_message_at = source.last_message_at
        target.last_message_preview = source.last_message_preview
    target.customer_id = customer_id
    target.link_customer_offered = False

    await session.flush()
    await session.delete(source)
    await session.flush()
    return target


async def list_conversations(
    session: AsyncSession,
    *,
    business_id: uuid.UUID,
    channel: str | None = None,
    state: str | None = None,
    limit: int = 50,
) -> list[Conversation]:
    """The threads for one business, newest activity first."""
    conditions = [Conversation.business_id == business_id]
    if channel is not None:
        conditions.append(Conversation.channels.contains([channel]))
    if state is not None:
        conditions.append(Conversation.state == state)

    result = await session.execute(
        select(Conversation)
        .where(*conditions)
        .order_by(Conversation.last_message_at.desc())
        .limit(limit)
    )
    return list(result.scalars().all())


async def get_conversation(
    session: AsyncSession, *, business_id: uuid.UUID, conversation_id: uuid.UUID
) -> Conversation | None:
    """One thread."""
    result = await session.execute(
        select(Conversation).where(
            Conversation.business_id == business_id,
            Conversation.id == conversation_id,
        )
    )
    return result.scalar_one_or_none()


async def conversation_messages(
    session: AsyncSession,
    *,
    business_id: uuid.UUID,
    conversation_id: uuid.UUID,
    limit: int = 50,
) -> list[InboundMessageEvent]:
    """The inbound events for one thread, oldest first.

    The thread is matched by the resolved customer *or* by any of the channel
    identities it carries — the second is what catches the messages that arrived
    before the identity was resolved.
    """
    result = await session.execute(
        select(Conversation).where(
            Conversation.business_id == business_id,
            Conversation.id == conversation_id,
        )
    )
    conversation = result.scalar_one_or_none()
    if conversation is None:
        return []

    conditions = []
    if conversation.customer_id is not None:
        conditions.append(InboundMessageEvent.resolved_customer_id == conversation.customer_id)
    for channel, channel_user_id in (conversation.channel_user_ids or {}).items():
        conditions.append(
            (InboundMessageEvent.channel == channel)
            & (InboundMessageEvent.channel_user_id == channel_user_id)
        )
    if not conditions:
        return []

    result = await session.execute(
        select(InboundMessageEvent)
        .where(
            InboundMessageEvent.business_id == business_id,
            or_(*conditions),
        )
        .order_by(InboundMessageEvent.received_at.asc())
        .limit(limit)
    )
    return list(result.scalars().all())


async def conversation_outbound(
    session: AsyncSession,
    *,
    business_id: uuid.UUID,
    conversation_id: uuid.UUID,
    limit: int = 50,
) -> list[OutboundMessage]:
    """The replies sent from one thread, oldest first."""
    result = await session.execute(
        select(OutboundMessage)
        .where(
            OutboundMessage.business_id == business_id,
            OutboundMessage.conversation_id == conversation_id,
        )
        .order_by(OutboundMessage.created_at.asc())
        .limit(limit)
    )
    return list(result.scalars().all())


async def count_unread(
    session: AsyncSession,
    *,
    business_id: uuid.UUID,
    conversation: Conversation,
) -> int:
    """How many inbound messages arrived since the thread was last read."""
    since = conversation.last_read_at or datetime.fromtimestamp(0, tz=UTC)
    result = await session.execute(
        select(InboundMessageEvent.id).where(
            InboundMessageEvent.business_id == business_id,
            InboundMessageEvent.received_at > since,
            or_(
                *(
                    (InboundMessageEvent.channel == channel)
                    & (InboundMessageEvent.channel_user_id == channel_user_id)
                    for channel, channel_user_id in (
                        conversation.channel_user_ids or {}
                    ).items()
                )
            ),
        )
    )
    return len(list(result.scalars().all()))


def channel_credentials(business: Business | None) -> dict[str, str]:
    """The tenant's provider credentials, decrypted.

    The keys mirror ``business.settings``: the page token serves Messenger and
    Instagram, the WhatsApp token and phone number id serve WhatsApp.
    """
    settings = (
        business.settings if business is not None and isinstance(business.settings, dict) else {}
    )
    page_token = decrypt_secret(settings.get("meta_page_access_token")) or ""
    instagram_token = decrypt_secret(settings.get("meta_instagram_access_token")) or page_token
    return {
        "messenger_token": page_token,
        "instagram_token": instagram_token,
        "whatsapp_token": decrypt_secret(settings.get("meta_whatsapp_access_token")) or "",
        "whatsapp_phone_number_id": str(settings.get("meta_whatsapp_phone_number_id") or ""),
    }


def build_reply_adapter(channel: str, credentials: dict[str, str]) -> Any:
    """The adapter that sends a reply on one channel.

    Raises ``ValueError`` for a channel the inbox cannot send on.
    """
    if channel in ("messenger", "instagram"):
        token = credentials.get(f"{channel}_token") or None
        return MessengerAdapter(page_access_token=token, channel=channel)
    if channel == "whatsapp":
        return WhatsappAdapter(
            access_token=credentials.get("whatsapp_token") or None,
            phone_number_id=credentials.get("whatsapp_phone_number_id") or None,
            reply_mode=True,
        )
    raise ValueError(f"The inbox cannot send on channel '{channel}'.")


async def send_reply(
    session: AsyncSession,
    *,
    business_id: uuid.UUID,
    conversation: Conversation,
    channel: str,
    to_address: str,
    body: str,
) -> OutboundMessage:
    """Send an approved reply and record it in the delivery log.

    The row is written **before** the provider call so the reply is in the log even
    if the provider hangs, and it is updated with the provider's answer afterwards.
    The eligibility machinery is deliberately not consulted: this is a direct
    answer to someone who wrote to us, not an unsolicited send.
    """
    business = await session.get(Business, business_id)
    credentials = channel_credentials(business)
    adapter = build_reply_adapter(channel, credentials)

    message = OutboundMessage(
        business_id=business_id,
        purpose=OutboundPurpose.inbox_reply.value,
        ref_id=conversation.id,
        conversation_id=conversation.id,
        customer_id=conversation.customer_id,
        channel=channel,
        to_address=to_address,
        body=body,
        idempotency_key=f"inbox:{conversation.id}:{uuid.uuid4().hex[:16]}",
        status="pending",
    )
    session.add(message)
    await session.flush()

    result: SendResult = await _send(
        adapter, to_address=to_address, body=body, reference=str(message.id)
    )

    message.status = "sent" if result.ok else "failed"
    message.provider_message_id = result.provider_message_id
    message.error_code = result.error_code
    message.attempt_count = 1
    if result.ok:
        message.sent_at = datetime.now(UTC)

    session.add(
        DeliveryAttempt(
            outbound_message_id=message.id,
            attempt_number=1,
            started_at=datetime.now(UTC),
            finished_at=datetime.now(UTC),
            outcome="sent" if result.ok else "failed",
            provider_response=result.response,
            error_code=result.error_code,
        )
    )
    await session.flush()
    return message


async def _send(adapter: Any, *, to_address: str, body: str, reference: str) -> SendResult:
    """Call the adapter off the event loop — the provider call is synchronous."""
    return await asyncio.to_thread(
        adapter.send, to_address=to_address, body=body, reference=reference
    )


async def customer_display(
    session: AsyncSession, *, business_id: uuid.UUID, conversation: Conversation
) -> tuple[str | None, str | None]:
    """The customer's name and initials, for the thread list."""
    if conversation.customer_id is None:
        return None, None
    result = await session.execute(
        select(Customer).where(
            Customer.business_id == business_id,
            Customer.id == conversation.customer_id,
        )
    )
    customer = result.scalar_one_or_none()
    if customer is None:
        return None, None
    name = customer.name
    initials = None
    if name:
        initials = "".join(part[0] for part in name.split()[:2]).upper() or None
    return name, initials


async def publish_conversation(
    session: AsyncSession,
    *,
    business_id: uuid.UUID,
    conversation: Conversation,
    redis: Any | None,
) -> None:
    """Publish the thread update to the business's subscribers."""
    if redis is None:
        return
    from xenovarients.platform.realtime import Event, publish

    await publish(
        redis,
        business_id,
        Event(
            type="conversation.updated",
            data={
                "conversation_id": str(conversation.id),
                "customer_id": str(conversation.customer_id) if conversation.customer_id else None,
                "channels": conversation.channels,
                "last_message_at": conversation.last_message_at.isoformat(),
                "last_message_preview": conversation.last_message_preview,
            },
        ),
    )


__all__ = [
    "CHANNEL_LABELS",
    "build_reply_adapter",
    "channel_credentials",
    "conversation_messages",
    "conversation_outbound",
    "count_unread",
    "customer_display",
    "get_conversation",
    "list_conversations",
    "merge_conversation_into_customer",
    "publish_conversation",
    "send_reply",
    "thread_key_for",
    "upsert_conversation",
]
