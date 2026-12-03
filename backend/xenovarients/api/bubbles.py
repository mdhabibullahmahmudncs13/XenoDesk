"""The Returning Customer Bubbles endpoints.

A bubble is one customer's conversation that is worth an owner's attention. The list
carries the figures; the ``seen`` and ``dismiss`` actions move the bubble through
its states.

**A bubble with no confident identity match carries no figures at all** (CG-10) —
no name, no order count, no spend — and says that "Link customer" is offered.
"""

import asyncio
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, Query
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from xenovarients.api.deps import Principal, get_principal, get_tenant_session
from xenovarients.api.errors import BadRequest, NotFound
from xenovarients.core.config import get_settings
from xenovarients.core.security import decrypt_secret
from xenovarients.models.customer import Customer
from xenovarients.models.messaging import (
    CustomerBubble,
    InboundMessageEvent,
    MessagingIdentityLink,
)
from xenovarients.models.tenancy import Business
from xenovarients.platform.bubbles import dismiss, list_bubbles, mark_seen
from xenovarients.platform.channels import MessengerAdapter

router = APIRouter(prefix="/api/v1/customer-genome", tags=["customer-genome"])


class BubbleCustomerOut(BaseModel):
    id: str
    name: str | None = None
    initials: str | None = None


class BubbleOut(BaseModel):
    """One bubble, as the dashboard card shows it."""

    id: str
    customer: BubbleCustomerOut
    is_returning_customer: bool
    conversation_id: str
    channel: str
    state: str
    previous_order_count: int
    total_purchase_amount: str
    currency: str
    last_purchase_at: str | None = None
    last_purchase_date: str | None = None
    last_message_at: str
    last_message_preview: str | None = None
    data_as_of: str
    link_customer_offered: bool = False
    history_url: str | None = None


class BubblesOut(BaseModel):
    items: list[BubbleOut]
    data_as_of: str


def _initials(name: str | None) -> str | None:
    """The customer's initials, for the bubble's avatar."""
    if not name:
        return None
    parts = [part for part in name.split() if part]
    if not parts:
        return None
    if len(parts) == 1:
        return parts[0][:1].upper()
    return (parts[0][:1] + parts[-1][:1]).upper()


def _serialize(bubble: CustomerBubble, customer: Customer | None) -> BubbleOut:
    name = customer.name if customer is not None else None
    return BubbleOut(
        id=str(bubble.id),
        customer=BubbleCustomerOut(
            id=str(bubble.customer_id),
            name=name,
            initials=_initials(name),
        ),
        is_returning_customer=bubble.is_returning_customer,
        conversation_id=bubble.conversation_id,
        channel=bubble.channel,
        state=bubble.state,
        previous_order_count=bubble.order_count,
        total_purchase_amount=str(bubble.total_spend),
        currency=bubble.currency,
        last_purchase_at=(bubble.last_purchase_at.isoformat() if bubble.last_purchase_at else None),
        last_purchase_date=(
            bubble.last_purchase_at.date().isoformat() if bubble.last_purchase_at else None
        ),
        last_message_at=bubble.last_message_at.isoformat(),
        last_message_preview=bubble.last_message_preview,
        data_as_of=bubble.data_as_of.isoformat(),
        link_customer_offered=bubble.link_customer_offered,
        history_url=(
            f"/customers/{bubble.customer_id}/history" if bubble.is_returning_customer else None
        ),
    )


@router.get("/returning-bubbles")
async def list_returning_bubbles(
    principal: Principal = Depends(get_principal),
    session: AsyncSession = Depends(get_tenant_session),
    state: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=100),
) -> BubblesOut:
    """The bubbles for this business, newest activity first."""
    bubbles = await list_bubbles(
        session,
        business_id=principal.business_id,
        state=state,
        limit=limit,
    )

    items: list[BubbleOut] = []
    for bubble in bubbles:
        customer = await session.scalar(
            select(Customer).where(
                Customer.business_id == principal.business_id,
                Customer.id == bubble.customer_id,
            )
        )
        items.append(_serialize(bubble, customer))

    return BubblesOut(
        items=items,
        data_as_of=datetime.now(UTC).isoformat(),
    )


@router.get("/returning-bubbles/{bubble_id}")
async def get_returning_bubble(
    bubble_id: uuid.UUID,
    principal: Principal = Depends(get_principal),
    session: AsyncSession = Depends(get_tenant_session),
) -> BubbleOut:
    """One bubble's detail."""
    bubble = await session.scalar(
        select(CustomerBubble).where(
            CustomerBubble.business_id == principal.business_id,
            CustomerBubble.id == bubble_id,
        )
    )
    if bubble is None:
        raise NotFound("No such bubble.")

    customer = await session.scalar(
        select(Customer).where(
            Customer.business_id == principal.business_id,
            Customer.id == bubble.customer_id,
        )
    )
    return _serialize(bubble, customer)


class BubbleStateIn(BaseModel):
    """The state change a client is asking for."""

    state: str


@router.patch("/returning-bubbles/{bubble_id}")
async def update_returning_bubble(
    bubble_id: uuid.UUID,
    body: BubbleStateIn,
    principal: Principal = Depends(get_principal),
    session: AsyncSession = Depends(get_tenant_session),
) -> BubbleOut:
    """Move a bubble to ``seen`` or ``dismissed``.

    A dismissed bubble re-opens on the next message from that customer.
    """
    if body.state not in {"seen", "dismissed", "new"}:
        raise NotFound(f"Unknown bubble state '{body.state}'.")

    if body.state == "dismissed":
        bubble = await dismiss(session, business_id=principal.business_id, bubble_id=bubble_id)
    else:
        bubble = await mark_seen(session, business_id=principal.business_id, bubble_id=bubble_id)
    if bubble is None:
        raise NotFound("No such bubble.")
    await session.commit()

    customer = await session.scalar(
        select(Customer).where(
            Customer.business_id == principal.business_id,
            Customer.id == bubble.customer_id,
        )
    )
    return _serialize(bubble, customer)


class BubbleAttachmentOut(BaseModel):
    index: int
    type: str
    mime_type: str | None = None
    status: str
    extracted_text: str | None = None
    media_url: str | None = None


class BubbleMessageOut(BaseModel):
    id: str
    channel: str
    content: str | None = None
    received_at: str
    attachments: list[BubbleAttachmentOut] = []


class BubbleReplyIn(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    body: str = Field(min_length=1, max_length=2000)
    attachment_type: str | None = Field(default=None, max_length=16)
    attachment_url: str | None = Field(default=None, max_length=2048)


class BubbleReplyOut(BaseModel):
    ok: bool
    provider_message_id: str | None = None
    error_code: str | None = None


@router.get("/returning-bubbles/{bubble_id}/messages", response_model=list[BubbleMessageOut])
async def list_bubble_messages(
    bubble_id: uuid.UUID,
    principal: Principal = Depends(get_principal),
    session: AsyncSession = Depends(get_tenant_session),
) -> list[BubbleMessageOut]:
    """Return recent inbound messages and safe attachment descriptors for a bubble."""
    bubble = await session.scalar(
        select(CustomerBubble).where(
            CustomerBubble.business_id == principal.business_id,
            CustomerBubble.id == bubble_id,
        )
    )
    if bubble is None:
        raise NotFound("No such bubble.")

    events = list(
        (
            await session.execute(
                select(InboundMessageEvent)
                .where(
                    InboundMessageEvent.business_id == principal.business_id,
                    or_(
                        InboundMessageEvent.resolved_customer_id == bubble.customer_id,
                        InboundMessageEvent.conversation_id == bubble.conversation_id,
                        InboundMessageEvent.channel_user_id == bubble.conversation_id,
                    ),
                )
                .order_by(InboundMessageEvent.received_at.desc())
                .limit(10)
            )
        )
        .scalars()
        .all()
    )
    output: list[BubbleMessageOut] = []
    for event in reversed(events):
        atts: list[BubbleAttachmentOut] = []
        for idx, raw in enumerate(getattr(event, "attachments", None) or []):
            if not isinstance(raw, dict):
                continue
            has_file = bool(raw.get("stored_path"))
            atts.append(
                BubbleAttachmentOut(
                    index=idx,
                    type=str(raw.get("type") or "file"),
                    mime_type=raw.get("mime_type"),
                    status=str(raw.get("status") or "pending"),
                    extracted_text=raw.get("extracted_text"),
                    media_url=(
                        f"/api/v1/customer-genome/inbound-events/{event.id}/media/{idx}"
                        if has_file
                        else None
                    ),
                )
            )
        output.append(
            BubbleMessageOut(
                id=str(event.id),
                channel=event.channel,
                content=event.content,
                received_at=event.received_at.isoformat(),
                attachments=atts,
            )
        )
    return output


@router.get("/inbound-events/{event_id}/media/{attachment_index}")
async def get_inbound_media(
    event_id: uuid.UUID,
    attachment_index: int,
    principal: Principal = Depends(get_principal),
    session: AsyncSession = Depends(get_tenant_session),
) -> FileResponse:
    """Serve stored inbound attachment bytes safely within the business media directory."""
    event = await session.scalar(
        select(InboundMessageEvent).where(
            InboundMessageEvent.business_id == principal.business_id,
            InboundMessageEvent.id == event_id,
        )
    )
    if event is None:
        raise NotFound("No such inbound event.")
    attachments = getattr(event, "attachments", None) or []
    if attachment_index < 0 or attachment_index >= len(attachments):
        raise NotFound("No such attachment.")
    att: Any = attachments[attachment_index]
    stored = att.get("stored_path") if isinstance(att, dict) else None
    if not isinstance(stored, str) or not stored:
        raise NotFound("Attachment media is not stored locally.")

    settings = get_settings()
    base_dir = Path(settings.inbound_media_storage_dir).resolve()
    file_path = Path(stored).resolve()
    try:
        file_path.relative_to(base_dir)
    except ValueError as exc:
        raise NotFound("Invalid attachment path.") from exc
    if not file_path.is_file():
        raise NotFound("Stored attachment file missing.")
    return FileResponse(
        path=file_path,
        media_type=str(att.get("mime_type") or "application/octet-stream"),
    )


@router.post("/returning-bubbles/{bubble_id}/reply", response_model=BubbleReplyOut)
async def reply_to_bubble(
    bubble_id: uuid.UUID,
    body: BubbleReplyIn,
    principal: Principal = Depends(get_principal),
    session: AsyncSession = Depends(get_tenant_session),
) -> BubbleReplyOut:
    """Send an explicit manual reply from staff/owner back to a Messenger bubble."""
    bubble = await session.scalar(
        select(CustomerBubble).where(
            CustomerBubble.business_id == principal.business_id,
            CustomerBubble.id == bubble_id,
        )
    )
    if bubble is None:
        raise NotFound("No such bubble.")
    if bubble.channel != "messenger":
        raise BadRequest("Direct bubble reply is currently supported for Messenger only.")

    link = await session.scalar(
        select(MessagingIdentityLink).where(
            MessagingIdentityLink.business_id == principal.business_id,
            MessagingIdentityLink.customer_id == bubble.customer_id,
            MessagingIdentityLink.channel == "messenger",
        )
    )
    recipient_id = link.channel_user_id if link is not None else bubble.conversation_id
    business = await session.get(Business, principal.business_id)
    cfg = business.settings if business is not None and isinstance(business.settings, dict) else {}
    page_token = decrypt_secret(cfg.get("meta_page_access_token")) or (
        get_settings().meta_page_access_token or ""
    )
    adapter = MessengerAdapter(page_access_token=page_token or None)
    result = await asyncio.to_thread(
        adapter.send,
        to_address=recipient_id,
        body=body.body,
        reference=f"bubble:{bubble.id}",
        attachment_type=body.attachment_type,
        attachment_url=body.attachment_url,
    )
    return BubbleReplyOut(
        ok=result.ok,
        provider_message_id=result.provider_message_id,
        error_code=result.error_code,
    )
