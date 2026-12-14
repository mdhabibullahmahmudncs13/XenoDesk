"""AI-drafted replies for the unified inbox.

The AI **drafts**; a human sends. Nothing here reaches a customer: the draft is a
row a staff member reads, edits and approves.

**The draft is grounded on the customer genome, not on the document RAG.** A reply
needs this customer's facts — their order count, their last order, whether it
shipped — and the genome already computes those from the authoritative history
(:func:`xenovarients.platform.genome.customer_figures`). The Agent Workspace's
vector search answers a different question (a policy or a product question), and
reaching for it here would ground the reply in the wrong evidence.

**The output rule is narrower than the workspace's.** The workspace blocks any
answer containing a phone number or an email address, because it answers questions
*about* the business. A reply *to* a customer may legitimately repeat that
customer's own number, so the rule here is "no identifier the thread does not
already contain", not "no identifier at all".
"""

import asyncio
import hashlib
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from xenovarients.models.customer import Customer
from xenovarients.models.messaging import AiMessageDraft, Conversation, DraftStatus
from xenovarients.models.workspace import AiUsageEvent
from xenovarients.platform.genome import customer_figures, customer_history
from xenovarients.platform.llm.client import ChatResult, LlmUnavailable, OllamaClient
from xenovarients.platform.llm.guard import (
    ReplyDraft,
    build_prompt,
    identifiers_in,
    validate_reply_draft,
)
from xenovarients.platform.workspace import match_faq

DRAFT_SYSTEM_PROMPT = (
    "You draft a reply to a customer message for a shop's support inbox. "
    "Use only the retrieved customer facts and the message thread. Never invent "
    "an order, a price, a date or a policy that is not in the retrieved data. "
    "If the retrieved data does not answer the question, set `grounded` to false. "
    "Respond as JSON with keys `reply` (string), `grounded` (boolean) and "
    "`used_facts` (list of short fact labels)."
)

# A draft is staff-initiated and one at a time. The cap bounds how long a slow
# model holds the request; the staff member gets an answer, never a hang.
DRAFT_TIMEOUT_SECONDS = 20.0

# How much of the thread and the customer's history the model sees.
THREAD_MESSAGE_LIMIT = 5
HISTORY_ORDER_LIMIT = 3


@dataclass(frozen=True)
class DraftResult:
    """The drafted reply and why the draft came out the way it did."""

    draft: AiMessageDraft
    outcome: str


async def _customer_card(
    session: AsyncSession, *, business_id: uuid.UUID, conversation: Conversation
) -> tuple[list[str], frozenset[str]]:
    """The customer's facts, and the identifiers the thread may legitimately contain."""
    facts: list[str] = []
    identifiers: set[str] = set()

    if conversation.customer_id is None:
        return facts, frozenset(identifiers)

    customer = await session.get(Customer, conversation.customer_id)
    if customer is not None:
        if customer.name:
            facts.append(f"Customer name: {customer.name}")
        if customer.phone_e164:
            identifiers.add(customer.phone_e164)
        if customer.email_normalised:
            identifiers.add(customer.email_normalised)

    figures = await customer_figures(
        session, business_id=business_id, customer_id=conversation.customer_id
    )
    facts.append(f"Qualifying orders: {figures.order_count}")
    facts.append(f"Total spend: {figures.total_spend} {figures.currency}")
    if figures.last_purchase_at is not None:
        facts.append(f"Last purchase: {figures.last_purchase_at.date().isoformat()}")

    history = await customer_history(
        session,
        business_id=business_id,
        customer_id=conversation.customer_id,
        limit=HISTORY_ORDER_LIMIT,
    )
    for entry in history.entries:
        facts.append(
            f"Order {entry.source_order_id}: {entry.status}, "
            f"{entry.ordered_at.date().isoformat()}, "
            f"{entry.total_amount - entry.refund_amount} {entry.currency}"
        )
    return facts, frozenset(identifiers)


async def _thread_context(
    session: AsyncSession, *, business_id: uuid.UUID, conversation: Conversation
) -> tuple[list[str], frozenset[str]]:
    """The recent messages, and the identifiers they already contain."""
    from xenovarients.platform.inbox import conversation_messages

    events = await conversation_messages(
        session,
        business_id=business_id,
        conversation_id=conversation.id,
        limit=THREAD_MESSAGE_LIMIT,
    )
    lines: list[str] = []
    identifiers: set[str] = set()
    for event in events[-THREAD_MESSAGE_LIMIT:]:
        lines.append(f"[{event.channel}] {event.content or '[attachment]'}")
        if event.content:
            identifiers.update(_identifiers_in(event.content))
    return lines, frozenset(identifiers)


def _identifiers_in(text: str) -> set[str]:
    """The email addresses and phone numbers a piece of text already contains."""
    return identifiers_in(text)



async def draft_reply(
    session: AsyncSession,
    *,
    business_id: uuid.UUID,
    conversation: Conversation,
    user_id: uuid.UUID,
    inbound_event_id: uuid.UUID | None = None,
    redis: Any | None = None,
) -> DraftResult:
    """Draft a reply to the latest inbound message in a thread.

    Raises ``LlmUnavailable`` when the model cannot be reached or does not answer
    in time — the caller turns that into a 503 rather than showing an empty draft.
    """
    facts, customer_identifiers = await _customer_card(
        session, business_id=business_id, conversation=conversation
    )
    thread, thread_identifiers = await _thread_context(
        session, business_id=business_id, conversation=conversation
    )

    latest = thread[-1] if thread else ""
    retrieved: list[str] = [*facts, *thread]

    faq = await match_faq(session, business_id=business_id, question=latest)
    if faq is not None:
        retrieved.append(f"Shop FAQ answer: {faq.answer}")

    prompt = build_prompt(DRAFT_SYSTEM_PROMPT, latest, retrieved)

    client = OllamaClient()
    started = datetime.now(UTC)
    try:
        result: ChatResult = await asyncio.wait_for(
            client.chat_with_usage(prompt, format_schema=ReplyDraft.model_json_schema()),
            timeout=DRAFT_TIMEOUT_SECONDS,
        )
    except (LlmUnavailable, TimeoutError) as exc:
        raise LlmUnavailable("The AI could not draft a reply right now.") from exc

    latency_ms = int((datetime.now(UTC) - started).total_seconds() * 1000)
    validated = validate_reply_draft(
        result.content,
        allowed_identifiers=frozenset(customer_identifiers | thread_identifiers),
    )

    draft = AiMessageDraft(
        business_id=business_id,
        conversation_id=conversation.id,
        channel=_channel_for(conversation),
        inbound_event_id=inbound_event_id,
        reply=validated.reply,
        status=(
            DraftStatus.pending.value
            if validated.grounded
            else DraftStatus.needs_attention.value
        ),
        outcome=validated.outcome,
        grounded=validated.grounded,
        used_facts=validated.used_facts,
        model=result.model,
        input_tokens=result.input_tokens,
        output_tokens=result.output_tokens,
        created_by_user_id=user_id,
    )
    session.add(draft)

    session.add(
        AiUsageEvent(
            business_id=business_id,
            user_id=user_id,
            chat_session_id=None,
            route="ai",
            input_tokens=result.input_tokens,
            output_tokens=result.output_tokens,
            estimated_cost=Decimal("0"),
            latency_ms=latency_ms,
            model=result.model,
            outcome=validated.outcome,
            tools_invoked=[],
            prompt_hash=hashlib.sha256(latest.encode()).hexdigest(),
            created_at=datetime.now(UTC),
        )
    )
    await session.flush()

    if redis is not None:
        from xenovarients.platform.realtime import Event, publish

        await publish(
            redis,
            business_id,
            Event(
                type="ai_draft.ready",
                data={
                    "conversation_id": str(conversation.id),
                    "draft_id": str(draft.id),
                    "grounded": draft.grounded,
                },
            ),
        )

    return DraftResult(draft=draft, outcome=validated.outcome)


def _channel_for(conversation: Conversation) -> str:
    """The channel a reply to this thread would go out on — the most recent one."""
    channels = conversation.channels or []
    return channels[-1] if channels else "messenger"


__all__ = [
    "DRAFT_SYSTEM_PROMPT",
    "DRAFT_TIMEOUT_SECONDS",
    "DraftResult",
    "draft_reply",
]
