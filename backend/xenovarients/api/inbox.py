"""The unified inbox endpoints.

One list of threads across Facebook Messenger, Instagram and WhatsApp; one
message timeline per thread; and the AI draft that a staff member approves before
anything is sent.

**A draft never sends itself.** ``POST /draft`` writes an ``ai_message_drafts`` row
and stops there — the reply only goes out when a human posts to ``/reply``.
"""

import uuid
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from xenovarients.api.deps import Principal, get_principal, get_tenant_session
from xenovarients.api.errors import BadRequest, NotFound, Unavailable
from xenovarients.models.messaging import AiMessageDraft, Conversation, DraftStatus
from xenovarients.models.tenancy import Business
from xenovarients.platform.ai_drafts import draft_reply
from xenovarients.platform.inbox import (
    CHANNEL_LABELS,
    channel_credentials,
    conversation_messages,
    conversation_outbound,
    count_unread,
    customer_display,
    get_conversation,
    list_conversations,
    send_reply,
)
from xenovarients.platform.llm.client import LlmUnavailable

router = APIRouter(prefix="/api/v1/inbox", tags=["inbox"])


class ConversationCustomerOut(BaseModel):
    id: str | None = None
    name: str | None = None
    initials: str | None = None


class ConversationOut(BaseModel):
    """One thread, as the inbox list shows it."""

    id: str
    customer: ConversationCustomerOut
    is_returning_customer: bool
    order_count: int
    total_spend: str
    currency: str
    last_purchase_at: str | None = None
    channels: list[str]
    channel_user_ids: dict[str, str]
    last_message_at: str
    last_message_preview: str | None = None
    last_read_at: str | None = None
    state: str
    link_customer_offered: bool = False
    unread_count: int = 0


class ConversationListOut(BaseModel):
    items: list[ConversationOut]
    data_as_of: str


class InboxMessageOut(BaseModel):
    """One message in a thread's timeline."""

    id: str
    direction: str
    channel: str
    content: str | None = None
    received_at: str
    attachments: list[dict[str, Any]] = []
    status: str | None = None
    provider_message_id: str | None = None
    error_code: str | None = None


class DraftOut(BaseModel):
    """An AI-drafted reply awaiting a decision."""

    id: str
    conversation_id: str
    channel: str
    reply: str
    status: str
    grounded: bool
    outcome: str | None = None
    used_facts: list[str] = []
    model: str | None = None
    created_at: str


class ConversationDetailOut(BaseModel):
    conversation: ConversationOut
    messages: list[InboxMessageOut]
    draft: DraftOut | None = None


class ConversationStateIn(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="ignore")

    state: str = Field(pattern="^(read|closed)$")


class DraftRequestIn(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="ignore")

    inbound_event_id: uuid.UUID | None = None


class DraftUpdateIn(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="ignore")

    reply: str | None = Field(default=None, min_length=1, max_length=2000)
    status: str | None = Field(default=None, pattern="^(dismissed)$")


class InboxReplyIn(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="ignore")

    body: str = Field(min_length=1, max_length=2000)
    channel: str | None = Field(default=None)
    draft_id: uuid.UUID | None = None


class InboxReplyOut(BaseModel):
    ok: bool
    provider_message_id: str | None = None
    error_code: str | None = None
    outbound_message_id: str


class ChannelStatusOut(BaseModel):
    channel: str
    connected: bool
    label: str


def _initials(name: str | None) -> str | None:
    if not name:
        return None
    parts = [part for part in name.split() if part]
    if not parts:
        return None
    if len(parts) == 1:
        return parts[0][:1].upper()
    return (parts[0][:1] + parts[-1][:1]).upper()


async def _serialize(
    session: AsyncSession, *, business_id: uuid.UUID, conversation: Conversation
) -> ConversationOut:
    """One thread, in the shape the list shows."""
    name, _ = await customer_display(
        session, business_id=business_id, conversation=conversation
    )
    unread = await count_unread(
        session, business_id=business_id, conversation=conversation
    )
    return ConversationOut(
        id=str(conversation.id),
        customer=ConversationCustomerOut(
            id=str(conversation.customer_id) if conversation.customer_id else None,
            name=name,
            initials=_initials(name),
        ),
        is_returning_customer=conversation.is_returning_customer,
        order_count=conversation.order_count,
        total_spend=str(conversation.total_spend),
        currency=conversation.currency,
        last_purchase_at=(
            conversation.last_purchase_at.isoformat() if conversation.last_purchase_at else None
        ),
        channels=list(conversation.channels or []),
        channel_user_ids=dict(conversation.channel_user_ids or {}),
        last_message_at=conversation.last_message_at.isoformat(),
        last_message_preview=conversation.last_message_preview,
        last_read_at=conversation.last_read_at.isoformat() if conversation.last_read_at else None,
        state=conversation.state,
        link_customer_offered=conversation.link_customer_offered,
        unread_count=unread,
    )


def _serialize_draft(draft: AiMessageDraft) -> DraftOut:
    return DraftOut(
        id=str(draft.id),
        conversation_id=str(draft.conversation_id),
        channel=draft.channel,
        reply=draft.reply,
        status=draft.status,
        grounded=draft.grounded,
        outcome=draft.outcome,
        used_facts=list(draft.used_facts or []),
        model=draft.model,
        created_at=draft.created_at.isoformat(),
    )


async def _require_conversation(
    session: AsyncSession, *, business_id: uuid.UUID, conversation_id: uuid.UUID
) -> Conversation:
    conversation = await get_conversation(
        session, business_id=business_id, conversation_id=conversation_id
    )
    if conversation is None:
        raise NotFound("No such conversation.")
    return conversation


@router.get("/conversations", response_model=ConversationListOut)
async def list_inbox_conversations(
    principal: Principal = Depends(get_principal),
    session: AsyncSession = Depends(get_tenant_session),
    channel: str | None = Query(default=None),
    state: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
) -> ConversationListOut:
    """The threads for this business, newest activity first."""
    conversations = await list_conversations(
        session,
        business_id=principal.business_id,
        channel=channel,
        state=state,
        limit=limit,
    )
    items = [
        await _serialize(session, business_id=principal.business_id, conversation=conversation)
        for conversation in conversations
    ]
    return ConversationListOut(items=items, data_as_of=datetime.now(UTC).isoformat())


@router.get("/conversations/{conversation_id}", response_model=ConversationDetailOut)
async def get_inbox_conversation(
    conversation_id: uuid.UUID,
    principal: Principal = Depends(get_principal),
    session: AsyncSession = Depends(get_tenant_session),
) -> ConversationDetailOut:
    """One thread, its messages and its pending draft."""
    conversation = await _require_conversation(
        session, business_id=principal.business_id, conversation_id=conversation_id
    )
    messages = await _timeline(
        session, business_id=principal.business_id, conversation=conversation
    )
    draft = await _pending_draft(
        session, business_id=principal.business_id, conversation_id=conversation.id
    )
    return ConversationDetailOut(
        conversation=await _serialize(
            session, business_id=principal.business_id, conversation=conversation
        ),
        messages=messages,
        draft=_serialize_draft(draft) if draft is not None else None,
    )


@router.get("/conversations/{conversation_id}/messages", response_model=list[InboxMessageOut])
async def list_inbox_messages(
    conversation_id: uuid.UUID,
    principal: Principal = Depends(get_principal),
    session: AsyncSession = Depends(get_tenant_session),
) -> list[InboxMessageOut]:
    """The thread's messages, inbound and outbound, oldest first."""
    conversation = await _require_conversation(
        session, business_id=principal.business_id, conversation_id=conversation_id
    )
    return await _timeline(
        session, business_id=principal.business_id, conversation=conversation
    )


@router.patch("/conversations/{conversation_id}", response_model=ConversationOut)
async def update_inbox_conversation(
    conversation_id: uuid.UUID,
    body: ConversationStateIn,
    principal: Principal = Depends(get_principal),
    session: AsyncSession = Depends(get_tenant_session),
) -> ConversationOut:
    """Mark the thread read, or close it."""
    conversation = await _require_conversation(
        session, business_id=principal.business_id, conversation_id=conversation_id
    )
    if body.state == "read":
        conversation.last_read_at = datetime.now(UTC)
    else:
        conversation.state = "closed"
    await session.commit()
    return await _serialize(session, business_id=principal.business_id, conversation=conversation)


@router.post("/conversations/{conversation_id}/draft", response_model=DraftOut)
async def create_inbox_draft(
    conversation_id: uuid.UUID,
    body: DraftRequestIn,
    principal: Principal = Depends(get_principal),
    session: AsyncSession = Depends(get_tenant_session),
) -> DraftOut:
    """Draft a reply with the AI. Staff approve before anything is sent."""
    conversation = await _require_conversation(
        session, business_id=principal.business_id, conversation_id=conversation_id
    )
    try:
        result = await draft_reply(
            session,
            business_id=principal.business_id,
            conversation=conversation,
            user_id=principal.user_id,
            inbound_event_id=body.inbound_event_id,
        )
    except LlmUnavailable as exc:
        raise Unavailable(str(exc)) from exc
    await session.commit()
    return _serialize_draft(result.draft)


@router.post("/conversations/{conversation_id}/reply", response_model=InboxReplyOut)
async def send_inbox_reply(
    conversation_id: uuid.UUID,
    body: InboxReplyIn,
    principal: Principal = Depends(get_principal),
    session: AsyncSession = Depends(get_tenant_session),
) -> InboxReplyOut:
    """Send an approved reply on the thread's channel."""
    conversation = await _require_conversation(
        session, business_id=principal.business_id, conversation_id=conversation_id
    )

    channel = body.channel or (conversation.channels or ["messenger"])[-1]
    channel_user_ids = conversation.channel_user_ids or {}
    to_address = channel_user_ids.get(channel)
    if not to_address:
        raise BadRequest(f"No {channel} identity is known for this conversation.")

    try:
        message = await send_reply(
            session,
            business_id=principal.business_id,
            conversation=conversation,
            channel=channel,
            to_address=to_address,
            body=body.body,
        )
    except ValueError as exc:
        raise BadRequest(str(exc)) from exc

    if body.draft_id is not None:
        draft = await session.scalar(
            select(AiMessageDraft).where(
                AiMessageDraft.business_id == principal.business_id,
                AiMessageDraft.id == body.draft_id,
                AiMessageDraft.conversation_id == conversation.id,
            )
        )
        if draft is not None:
            draft.status = DraftStatus.sent.value
            draft.approved_by_user_id = principal.user_id
            draft.outbound_message_id = message.id

    await session.commit()
    return InboxReplyOut(
        ok=message.status == "sent",
        provider_message_id=message.provider_message_id,
        error_code=message.error_code,
        outbound_message_id=str(message.id),
    )


@router.patch("/drafts/{draft_id}", response_model=DraftOut)
async def update_inbox_draft(
    draft_id: uuid.UUID,
    body: DraftUpdateIn,
    principal: Principal = Depends(get_principal),
    session: AsyncSession = Depends(get_tenant_session),
) -> DraftOut:
    """Edit a draft, or dismiss it."""
    draft = await session.scalar(
        select(AiMessageDraft).where(
            AiMessageDraft.business_id == principal.business_id,
            AiMessageDraft.id == draft_id,
        )
    )
    if draft is None:
        raise NotFound("No such draft.")
    if body.reply is not None:
        draft.reply = body.reply
        draft.status = DraftStatus.edited.value
    if body.status is not None:
        draft.status = body.status
    await session.commit()
    return _serialize_draft(draft)


@router.get("/channels", response_model=list[ChannelStatusOut])
async def list_inbox_channels(
    principal: Principal = Depends(get_principal),
    session: AsyncSession = Depends(get_tenant_session),
) -> list[ChannelStatusOut]:
    """Which channels this business has connected."""
    business = await session.get(Business, principal.business_id)
    credentials = channel_credentials(business)
    connected = {
        "messenger": bool(credentials["messenger_token"]),
        "instagram": bool(credentials["instagram_token"]),
        "whatsapp": bool(credentials["whatsapp_token"])
        and bool(credentials["whatsapp_phone_number_id"]),
    }
    return [
        ChannelStatusOut(
            channel=channel,
            connected=connected.get(channel, False),
            label=label,
        )
        for channel, label in CHANNEL_LABELS.items()
    ]


async def _timeline(
    session: AsyncSession, *, business_id: uuid.UUID, conversation: Conversation
) -> list[InboxMessageOut]:
    """The inbound and outbound messages of one thread, merged oldest first."""
    inbound = await conversation_messages(
        session, business_id=business_id, conversation_id=conversation.id
    )
    outbound = await conversation_outbound(
        session, business_id=business_id, conversation_id=conversation.id
    )

    timeline: list[InboxMessageOut] = [
        InboxMessageOut(
            id=str(event.id),
            direction="inbound",
            channel=event.channel,
            content=event.content,
            received_at=event.received_at.isoformat(),
            attachments=list(event.attachments or []),
        )
        for event in inbound
    ]
    timeline.extend(
        InboxMessageOut(
            id=str(message.id),
            direction="outbound",
            channel=message.channel,
            content=message.body,
            received_at=(message.sent_at or message.created_at).isoformat(),
            status=message.status,
            provider_message_id=message.provider_message_id,
            error_code=message.error_code,
        )
        for message in outbound
    )
    timeline.sort(key=lambda item: item.received_at)
    return timeline


async def _pending_draft(
    session: AsyncSession, *, business_id: uuid.UUID, conversation_id: uuid.UUID
) -> AiMessageDraft | None:
    """The newest draft that is still waiting for a decision."""
    result = await session.execute(
        select(AiMessageDraft)
        .where(
            AiMessageDraft.business_id == business_id,
            AiMessageDraft.conversation_id == conversation_id,
            AiMessageDraft.status.in_(
                [DraftStatus.pending.value, DraftStatus.needs_attention.value]
            ),
        )
        .order_by(AiMessageDraft.created_at.desc())
        .limit(1)
    )
    return result.scalar_one_or_none()


__all__ = ["router"]
