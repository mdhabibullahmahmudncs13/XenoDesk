"""Restore Product: waiting lists, detection, preview, confirm, history (RP-02…RP-10).

**Detection never sends.** The polling worker writes ``restock_events`` and an owner
notification, and nothing else. The only path to ``outbound_messages`` is
``confirm_batch``, which a human triggers. That is the product's first rule: nothing
reaches a customer without a human decision.

**The waiting list is grouped by product *and* variant** (RP-03). Two variants of the
same product are two lists with two counts; they are never mixed.

**Eligibility at preview is a prediction, not a promise** (RP-06, RP-08). The preview
evaluates the channel rules and reports them per recipient; the dispatcher re-checks
at send time, because consent can be withdrawn in between.
"""

import hashlib
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, select, tuple_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from xenovarients.models.customer import Customer, Product, ProductVariant
from xenovarients.models.messaging import ContactPermission, MessagingIdentityLink
from xenovarients.models.outbound import (
    MessageTemplate,
    OutboundMessage,
    OutboundPurpose,
    OutboundStatus,
    SkipReason,
)
from xenovarients.models.platform import NotificationKind, ScheduledJob
from xenovarients.models.restock import (
    BatchState,
    ProductInterest,
    RestockBatch,
    RestockEvent,
)
from xenovarients.models.tenancy import Business, BusinessMembership, Role
from xenovarients.platform import audit, channels
from xenovarients.platform.eligibility import EligibilityDecision, load_rules
from xenovarients.platform.eligibility import check as check_eligibility
from xenovarients.platform.notifications import notify
from xenovarients.platform.outbound import enqueue, mark_skipped
from xenovarients.platform.source import CustomerOrderSource, SourceProduct
from xenovarients.platform.sync import apply_inventory, read_inventory

# Channel preference for a restock (RP-06): the two that reach anyone, then the two
# that only work while a provider window is open.
CHANNEL_ORDER = ("email", "sms", "messenger", "whatsapp")

# The merge fields a template may use (RP-05).
MERGE_FIELDS = ("customer_name", "request_date", "product_name", "business_name")

# RP-09: a restock message must never imply the stock is held for the reader. It is
# checked when a template is saved and again at preview.
RESERVATION_PHRASES = ("reserved", "reservation", "set aside", "held for you", "guaranteed")

# The template the batch uses until the owner writes their own (RP-05).
TEMPLATE_KEY = "restock"
DEFAULT_TEMPLATE_BODY = (
    "Hi {{customer_name}},\n\n"
    "You asked us about {{product_name}} on {{request_date}}. "
    "Good news: it is back in stock at {{business_name}}. "
    "Reply or visit us soon, as stock may be limited."
)

MAX_GROUPS = 100


class ReservationLanguageRejected(ValueError):
    """A template promises to reserve stock, which the platform cannot honour."""


@dataclass(frozen=True)
class WaitingEntry:
    """One customer waiting for one variant (RP-02)."""

    interest_id: uuid.UUID
    customer_id: uuid.UUID
    customer_name: str | None
    contact_channel: str
    contact_value: str
    requested_at: datetime
    quantity: int | None


@dataclass(frozen=True)
class WaitingGroup:
    """One variant's waiting list (RP-03)."""

    product_id: uuid.UUID
    product_name: str
    variant_id: uuid.UUID
    variant_name: str
    stock_on_hand: int
    is_available: bool
    waiting_count: int
    entries: tuple[WaitingEntry, ...]


@dataclass(frozen=True)
class PreviewRecipient:
    """One recipient as the owner sees them before confirming (RP-07)."""

    interest_id: uuid.UUID
    customer_id: uuid.UUID
    customer_name: str | None
    channel: str
    contact_value: str
    body: str
    eligible: bool
    skip_reason: str | None


@dataclass(frozen=True)
class BatchPreview:
    """What would happen if the owner confirmed now."""

    recipients: tuple[PreviewRecipient, ...]
    waiting_count: int
    stock_after: int
    stock_warning: dict[str, Any] | None

    @property
    def eligible_count(self) -> int:
        return sum(1 for recipient in self.recipients if recipient.eligible)

    @property
    def skipped_count(self) -> int:
        return len(self.recipients) - self.eligible_count


@dataclass(frozen=True)
class Confirmation:
    """The batch a confirmation created."""

    batch: RestockBatch
    queued: int
    duplicates: int
    skipped: tuple[tuple[uuid.UUID, str], ...]
    stock_warning: dict[str, Any] | None


@dataclass(frozen=True)
class DetectionReport:
    """What one detection poll did."""

    transitions: int = 0
    events_created: int = 0
    notifications_created: int = 0


async def waiting_list(
    session: AsyncSession,
    *,
    business_id: uuid.UUID,
    product_id: uuid.UUID | None = None,
    variant_id: uuid.UUID | None = None,
    limit: int = 25,
    offset: int = 0,
) -> tuple[list[WaitingGroup], bool]:
    """The waiting lists, grouped by product and variant, newest request first.

    The page is taken over groups, not over customers: groups are (product, variant)
    pairs, a bounded set. ``has_more`` says whether another page exists.
    """
    capped = min(max(limit, 1), MAX_GROUPS)

    conditions = [ProductInterest.business_id == business_id]
    if product_id is not None:
        conditions.append(ProductInterest.product_id == product_id)
    if variant_id is not None:
        conditions.append(ProductInterest.variant_id == variant_id)

    groups_result = await session.execute(
        select(
            ProductInterest.product_id,
            ProductInterest.variant_id,
            func.max(ProductInterest.requested_at).label("latest"),
            func.count(ProductInterest.id).label("waiting_count"),
        )
        .where(*conditions)
        .group_by(ProductInterest.product_id, ProductInterest.variant_id)
        .order_by(func.max(ProductInterest.requested_at).desc(), ProductInterest.variant_id)
        .offset(offset)
        .limit(capped + 1)
    )
    group_rows = list(groups_result.all())
    has_more = len(group_rows) > capped
    page_rows = group_rows[:capped]
    if not page_rows:
        return [], False

    pairs = [(row.product_id, row.variant_id) for row in page_rows]
    entries_result = await session.execute(
        select(
            ProductInterest,
            Customer.name,
            Product.name,
            ProductVariant.name,
            ProductVariant.stock_on_hand,
            ProductVariant.is_available,
        )
        .join(Customer, Customer.id == ProductInterest.customer_id)
        .join(Product, Product.id == ProductInterest.product_id)
        .join(ProductVariant, ProductVariant.id == ProductInterest.variant_id)
        .where(
            ProductInterest.business_id == business_id,
            tuple_(ProductInterest.product_id, ProductInterest.variant_id).in_(pairs),
        )
        .order_by(ProductInterest.requested_at)
    )

    by_group: dict[tuple[uuid.UUID, uuid.UUID], list[WaitingEntry]] = {}
    details: dict[tuple[uuid.UUID, uuid.UUID], tuple[str, str, int, bool]] = {}
    for row in entries_result.all():
        interest: ProductInterest = row[0]
        key = (interest.product_id, interest.variant_id)
        details[key] = (row[2], row[3], row[4], row[5])
        by_group.setdefault(key, []).append(
            WaitingEntry(
                interest_id=interest.id,
                customer_id=interest.customer_id,
                customer_name=row[1],
                contact_channel=interest.contact_channel,
                contact_value=interest.contact_value,
                requested_at=interest.requested_at,
                quantity=interest.quantity,
            )
        )

    groups = [
        WaitingGroup(
            product_id=row.product_id,
            product_name=details[(row.product_id, row.variant_id)][0],
            variant_id=row.variant_id,
            variant_name=details[(row.product_id, row.variant_id)][1],
            stock_on_hand=details[(row.product_id, row.variant_id)][2],
            is_available=details[(row.product_id, row.variant_id)][3],
            waiting_count=row.waiting_count,
            entries=tuple(by_group.get((row.product_id, row.variant_id), [])),
        )
        for row in page_rows
    ]
    return groups, has_more


async def add_interest(
    session: AsyncSession,
    *,
    business_id: uuid.UUID,
    customer_id: uuid.UUID,
    product_id: uuid.UUID,
    variant_id: uuid.UUID,
    contact_channel: str,
    contact_value: str,
    requested_at: datetime | None = None,
    quantity: int | None = None,
    created_by_user_id: uuid.UUID | None = None,
    source: str = "staff",
) -> ProductInterest:
    """Record one "Add to waiting list" (RP-02). The caller validates the ids."""
    existing = await session.scalar(
        select(ProductInterest)
        .where(
            ProductInterest.business_id == business_id,
            ProductInterest.variant_id == variant_id,
            ProductInterest.customer_id == customer_id,
        )
        .order_by(ProductInterest.requested_at, ProductInterest.id)
        .limit(1)
    )
    if existing is not None:
        existing.contact_channel = contact_channel
        existing.contact_value = contact_value
        if quantity is not None:
            existing.quantity = quantity
        return existing
    row = ProductInterest(
        business_id=business_id,
        customer_id=customer_id,
        product_id=product_id,
        variant_id=variant_id,
        requested_at=requested_at or datetime.now(UTC),
        quantity=quantity,
        contact_channel=contact_channel,
        contact_value=contact_value,
        source=source,
        created_by_user_id=created_by_user_id,
    )
    session.add(row)
    await session.flush()
    return row


async def detect_restocks(
    session: AsyncSession,
    *,
    business_id: uuid.UUID,
    source: CustomerOrderSource,
    fetched_at: datetime | None = None,
) -> DetectionReport:
    """Find variants that moved from unavailable to available (RP-04).

    Compares the source against the mirror *before* it is refreshed, so the transition
    is the one the platform last saw. Writes a ``restock_events`` row and an owner
    notification; writes no message, and has no route to one.

    Run it before ``sync_inventory``, never after — the sync overwrites the state this
    comparison depends on.
    """
    inventory = await read_inventory(source)
    return await _detect_inventory(session, business_id, inventory, fetched_at or datetime.now(UTC))


async def refresh_inventory(
    session: AsyncSession, *, business_id: uuid.UUID, source: CustomerOrderSource
) -> DetectionReport:
    """Detect transitions and apply the same inventory observation atomically."""
    await session.scalar(
        select(Business.id).where(Business.id == business_id).with_for_update(key_share=True)
    )
    inventory = await read_inventory(source)
    report = await _detect_inventory(session, business_id, inventory, datetime.now(UTC))
    await apply_inventory(session, business_id=business_id, inventory=inventory)
    return report


async def _detect_inventory(
    session: AsyncSession,
    business_id: uuid.UUID,
    inventory: list[SourceProduct],
    moment: datetime,
) -> DetectionReport:
    stored_result = await session.execute(
        select(ProductVariant).where(ProductVariant.business_id == business_id)
    )
    stored = {
        variant.source_variant_id: variant
        for variant in stored_result.scalars().all()
        if variant.source_variant_id is not None
    }

    transitions = events = notifications = 0
    for record in inventory:
        for source_variant in record.variants:
            previous = stored.get(source_variant.source_variant_id)
            if (
                previous is None
                or previous.is_available
                or not source_variant.is_available
                or source_variant.stock_on_hand <= 0
            ):
                continue
            transitions += 1

            event, notified = await record_restock(
                session,
                variant=previous,
                product_name=source_variant.product_name,
                stock=source_variant.stock_on_hand,
                moment=moment,
                source="poll",
                source_ref=f"{source_variant.source_variant_id}@{moment.isoformat()}",
            )
            events += event is not None
            notifications += notified

    return DetectionReport(
        transitions=transitions,
        events_created=events,
        notifications_created=notifications,
    )


async def record_restock(
    session: AsyncSession,
    *,
    variant: ProductVariant,
    product_name: str,
    stock: int,
    moment: datetime,
    source: str,
    source_ref: str,
) -> tuple[RestockEvent | None, int]:
    event = RestockEvent(
        business_id=variant.business_id,
        product_id=variant.product_id,
        variant_id=variant.id,
        detected_at=moment,
        stock_after=stock,
        source=source,
        source_ref=source_ref,
    )
    try:
        async with session.begin_nested():
            session.add(event)
            await session.flush()
    except IntegrityError:
        return None, 0
    owners = list(
        await session.scalars(
            select(BusinessMembership.user_id).where(
                BusinessMembership.business_id == variant.business_id,
                BusinessMembership.role == Role.owner,
            )
        )
    )
    for owner_id in owners:
        await notify(
            session,
            business_id=variant.business_id,
            user_id=owner_id,
            kind=NotificationKind.restock,
            title=f"{product_name} ? {variant.name} is back",
            body=f"{stock} in stock.",
            payload={
                "restock_event_id": str(event.id),
                "product_id": str(variant.product_id),
                "variant_id": str(variant.id),
                "stock_after": stock,
            },
        )
    if owners:
        event.notified_owner_at = moment
    return event, len(owners)


async def preview(
    session: AsyncSession,
    *,
    business_id: uuid.UUID,
    event: RestockEvent,
    template: MessageTemplate,
    channel_overrides: dict[str, str] | None = None,
    rules: dict[str, Any] | None = None,
) -> BatchPreview:
    """What confirming this event would send (RP-05…RP-07, RP-09). Nothing is written."""
    validate_template(template.body)
    active_rules = rules or load_rules()
    provider_reasons = {
        name: adapter.eligibility() for name, adapter in channels.restock_adapters().items()
    }

    entries = await _entries_for_variant(
        session,
        business_id=business_id,
        product_id=event.product_id,
        variant_id=event.variant_id,
    )
    business = await session.scalar(select(Business).where(Business.id == business_id))
    product_name = (
        await session.scalar(select(Product.name).where(Product.id == event.product_id))
    ) or ""
    permissions = await _permissions(session, business_id=business_id)
    links = await _identity_links(session, business_id=business_id)

    recipients: list[PreviewRecipient] = []
    seen: set[uuid.UUID] = set()
    for entry in entries:
        if entry.customer_id in seen:
            continue
        seen.add(entry.customer_id)
        channel, value, decision = _choose_channel(
            active_rules,
            entry=entry,
            permissions=permissions,
            links=links,
            overrides=channel_overrides or {},
            provider_reasons=provider_reasons,
        )
        recipients.append(
            PreviewRecipient(
                interest_id=entry.interest_id,
                customer_id=entry.customer_id,
                customer_name=entry.customer_name,
                channel=channel,
                contact_value=value or "",
                body=render(
                    template.body,
                    {
                        "customer_name": entry.customer_name or "",
                        "request_date": entry.requested_at.date().isoformat(),
                        "product_name": product_name,
                        "business_name": business.name if business is not None else "",
                    },
                ),
                eligible=decision.eligible,
                skip_reason=decision.reason,
            )
        )

    stock = await current_stock(session, event)
    eligible = sum(1 for recipient in recipients if recipient.eligible)
    warning = None
    if stock < eligible:
        # RP-09: the numbers, and no promise that any of it is reserved.
        warning = {
            "stock_after": stock,
            "waiting_demand": eligible,
            "message": (
                f"{stock} available for {eligible} customers waiting. Stock is not reserved."
            ),
        }

    return BatchPreview(
        recipients=tuple(recipients),
        waiting_count=len(recipients),
        stock_after=stock,
        stock_warning=warning,
    )


async def current_stock(session: AsyncSession, event: RestockEvent) -> int:
    variant = await session.get(ProductVariant, event.variant_id)
    # Source modification times and event detection times use different clocks.
    return variant.stock_on_hand if variant is not None and variant.is_available else 0


async def confirm_batch(
    session: AsyncSession,
    *,
    business_id: uuid.UUID,
    event: RestockEvent,
    template: MessageTemplate,
    batch_preview: BatchPreview,
    approved_by_user_id: uuid.UUID,
    idempotency_key: str,
) -> Confirmation:
    """Queue the batch an owner confirmed (RP-07, RP-08).

    An ineligible recipient gets a ``skipped`` message row with the reason, so the
    reason survives in the delivery log. A recipient already queued by an earlier
    confirmation of this event is a duplicate and is not queued twice.
    """
    batch = RestockBatch(
        business_id=business_id,
        restock_event_id=event.id,
        approved_by_user_id=approved_by_user_id,
        approved_at=datetime.now(UTC),
        template_id=template.id,
        template_version=str(template.version),
        state=BatchState.queued.value,
        idempotency_key=idempotency_key,
    )
    session.add(batch)
    await session.flush()

    queued = 0
    duplicates = 0
    skipped: list[tuple[uuid.UUID, str]] = []

    for recipient in batch_preview.recipients:
        key = outbound_key(
            business_id=business_id,
            restock_event_id=event.id,
            interest_id=recipient.interest_id,
            channel=recipient.channel,
        )
        existing = await session.scalar(
            select(OutboundMessage).where(OutboundMessage.idempotency_key == key).with_for_update()
        )
        if existing is not None:
            # Approval must be explicit to recover an old, unscheduled or skipped send.
            if recipient.eligible and existing.attempt_count == 0:
                original_job = await session.scalar(
                    select(ScheduledJob.id).where(
                        ScheduledJob.business_id == business_id,
                        ScheduledJob.idempotency_key == f"restock:{existing.ref_id}:0",
                    )
                )
                if existing.status == OutboundStatus.skipped or (
                    existing.status == OutboundStatus.pending and original_job is None
                ):
                    existing.ref_id = batch.id
                    existing.to_address = recipient.contact_value
                    existing.body = recipient.body
                    existing.status = OutboundStatus.pending
                    existing.next_attempt_at = existing.skip_reason = existing.error_code = None
                    queued += 1
                    continue
            duplicates += 1
            skipped.append((recipient.customer_id, "duplicate"))
            continue

        message = await enqueue(
            session,
            business_id=business_id,
            purpose=OutboundPurpose.restock.value,
            ref_id=batch.id,
            customer_id=recipient.customer_id,
            channel=recipient.channel,
            to_address=recipient.contact_value,
            body=recipient.body,
            idempotency_key=key,
        )
        if recipient.eligible:
            queued += 1
        else:
            reason = _skip_reason(recipient.skip_reason)
            await mark_skipped(session, message=message, reason=reason)
            skipped.append((recipient.customer_id, reason.value))

    batch.recipient_count = queued
    batch.skipped_count = len(skipped)
    if not queued:
        batch.state = BatchState.completed
    await audit.record(
        session,
        business_id=business_id,
        action=audit.AuditAction.batch_approved,
        target_type="restock_batch",
        target_id=str(batch.id),
        actor_user_id=approved_by_user_id,
        metadata={
            "restock_event_id": str(event.id),
            "queued": queued,
            "skipped": len(skipped),
            "duplicates": duplicates,
            "stock_warning": batch_preview.stock_warning is not None,
        },
    )
    await session.flush()

    return Confirmation(
        batch=batch,
        queued=queued,
        duplicates=duplicates,
        skipped=tuple(skipped),
        stock_warning=batch_preview.stock_warning,
    )


async def delivery_history(
    session: AsyncSession,
    *,
    business_id: uuid.UUID,
    event_id: uuid.UUID,
) -> list[OutboundMessage]:
    """Every message queued for an event, with its state and skip reason (RP-10)."""
    batch_ids = list(
        (
            await session.execute(
                select(RestockBatch.id).where(
                    RestockBatch.business_id == business_id,
                    RestockBatch.restock_event_id == event_id,
                )
            )
        )
        .scalars()
        .all()
    )
    if not batch_ids:
        return []
    result = await session.execute(
        select(OutboundMessage)
        .where(
            OutboundMessage.business_id == business_id,
            OutboundMessage.purpose == OutboundPurpose.restock.value,
            OutboundMessage.ref_id.in_(batch_ids),
        )
        .order_by(OutboundMessage.created_at)
    )
    return list(result.scalars().all())


def render(body: str, fields: dict[str, str]) -> str:
    """Fill the merge fields. An unknown placeholder is left as it is, visibly."""
    for key in MERGE_FIELDS:
        body = body.replace("{{" + key + "}}", fields.get(key, ""))
    return body


def validate_template(body: str) -> None:
    """Reject a template that promises to reserve stock (RP-09)."""
    lowered = body.lower()
    for phrase in RESERVATION_PHRASES:
        if phrase in lowered:
            raise ReservationLanguageRejected(
                f"A restock message must not promise stock: it contains '{phrase}'."
            )


def outbound_key(
    *,
    business_id: uuid.UUID,
    restock_event_id: uuid.UUID,
    interest_id: uuid.UUID,
    channel: str,
) -> str:
    """The RP-08 idempotency key: business + event + interest + channel."""
    raw = f"{business_id}|{restock_event_id}|{interest_id}|{channel}"
    return hashlib.sha256(raw.encode()).hexdigest()


def batch_key(*, business_id: uuid.UUID, request_key: str) -> str:
    """The batch's key: the client's header, scoped to the tenant and hashed to fit."""
    return hashlib.sha256(f"{business_id}|{request_key}".encode()).hexdigest()


def _skip_reason(reason: str | None) -> SkipReason:
    """Map an eligibility code onto the delivery log's skip reasons."""
    if reason == "opted_out":
        return SkipReason.opted_out
    if reason in {"no_consent", "no_verified_identity"}:
        return SkipReason.no_permission
    if reason == "no_valid_contact_value":
        return SkipReason.invalid_address
    return SkipReason.channel_ineligible


def _choose_channel(
    rules: dict[str, Any],
    *,
    entry: WaitingEntry,
    permissions: dict[tuple[uuid.UUID, str], ContactPermission],
    links: dict[tuple[uuid.UUID, str], str],
    overrides: dict[str, str],
    provider_reasons: dict[str, str | None],
) -> tuple[str, str | None, EligibilityDecision]:
    """The first channel this customer can actually be reached on.

    When none is eligible, returns the first channel's decision, so the preview says
    *why* rather than leaving the reason blank.
    """
    override = overrides.get(str(entry.customer_id))
    candidates = (override,) if override in CHANNEL_ORDER else CHANNEL_ORDER

    first: tuple[str, str | None, EligibilityDecision] | None = None
    unavailable: tuple[str, str | None, EligibilityDecision] | None = None
    for channel in candidates:
        permission = permissions.get((entry.customer_id, channel))
        value = _contact_value(entry, permission, links.get((entry.customer_id, channel)), channel)
        decision = check_eligibility(
            rules,
            channel=channel,
            has_consent=_has_consent(permission),
            has_verified_identity=(entry.customer_id, channel) in links,
            opted_out=permission is not None and permission.opted_out_at is not None,
            has_contact_value=bool(value),
            channel_enabled=bool(rules.get("defaults", {}).get(channel, False)),
            # No approved business-initiated template is stored yet, so a channel that
            # needs one stays ineligible until template approval exists.
            has_approved_template=False,
        )
        if decision.eligible:
            provider_reason = provider_reasons.get(channel, "channel_provider_not_configured")
            if provider_reason is None:
                return channel, value, decision
            if unavailable is None:
                unavailable = (
                    channel, value, EligibilityDecision(eligible=False, reason=provider_reason)
                )
        if first is None:
            first = (channel, value, decision)

    if unavailable is not None:
        return unavailable
    if first is not None:
        return first
    return "email", None, EligibilityDecision(eligible=False, reason="channel_not_enabled")


def _has_consent(permission: ContactPermission | None) -> bool:
    """A permission row counts only when it covers the restock purpose."""
    if permission is None or not permission.eligible:
        return False
    purposes = permission.purposes or []
    return not purposes or OutboundPurpose.restock.value in purposes


def _contact_value(
    entry: WaitingEntry,
    permission: ContactPermission | None,
    link_value: str | None,
    channel: str,
) -> str | None:
    """The address to send to on this channel, from the most specific source."""
    if link_value:
        return link_value
    if permission is not None and permission.contact_value:
        return permission.contact_value
    if entry.contact_channel == channel and entry.contact_value:
        return entry.contact_value
    return None


async def _entries_for_variant(
    session: AsyncSession,
    *,
    business_id: uuid.UUID,
    product_id: uuid.UUID,
    variant_id: uuid.UUID,
) -> list[WaitingEntry]:
    """Every waiting customer for one product+variant, oldest request first."""
    result = await session.execute(
        select(ProductInterest, Customer.name)
        .join(Customer, Customer.id == ProductInterest.customer_id)
        .where(
            ProductInterest.business_id == business_id,
            ProductInterest.product_id == product_id,
            ProductInterest.variant_id == variant_id,
        )
        .order_by(ProductInterest.requested_at, ProductInterest.id)
    )
    return [
        WaitingEntry(
            interest_id=interest.id,
            customer_id=interest.customer_id,
            customer_name=name,
            contact_channel=interest.contact_channel,
            contact_value=interest.contact_value,
            requested_at=interest.requested_at,
            quantity=interest.quantity,
        )
        for interest, name in result.all()
    ]


async def _permissions(
    session: AsyncSession, *, business_id: uuid.UUID
) -> dict[tuple[uuid.UUID, str], ContactPermission]:
    """The consent rows for this business, keyed by (customer, channel)."""
    result = await session.execute(
        select(ContactPermission).where(ContactPermission.business_id == business_id)
    )
    return {(row.customer_id, row.channel): row for row in result.scalars().all()}


async def _identity_links(
    session: AsyncSession, *, business_id: uuid.UUID
) -> dict[tuple[uuid.UUID, str], str]:
    """Every platform link, keyed by (customer, channel) → channel_user_id."""
    result = await session.execute(
        select(MessagingIdentityLink).where(MessagingIdentityLink.business_id == business_id)
    )
    return {(row.customer_id, row.channel): row.channel_user_id for row in result.scalars().all()}


@dataclass(frozen=True)
class RestockEventSummary:
    """One restock event as the owner's list shows it."""

    event_id: uuid.UUID
    product_id: uuid.UUID
    product_name: str
    variant_id: uuid.UUID
    variant_name: str
    detected_at: datetime
    stock_after: int
    waiting_count: int
    batch_count: int
    last_batch_at: datetime | None


async def restock_events(
    session: AsyncSession,
    *,
    business_id: uuid.UUID,
    limit: int = 25,
    product_id: uuid.UUID | None = None,
    event_id: uuid.UUID | None = None,
) -> list[RestockEventSummary]:
    """The detected restocks, newest first, with their waiting demand.

    A restock event means nothing was sent (RP-04). ``batch_count`` says whether an
    owner has already confirmed a batch for it, so the list can show that honestly.
    """
    conditions = [RestockEvent.business_id == business_id]
    if product_id is not None:
        conditions.append(RestockEvent.product_id == product_id)
    if event_id is not None:
        conditions.append(RestockEvent.id == event_id)

    rows = (
        await session.execute(
            select(RestockEvent, Product.name, ProductVariant.name)
            .join(Product, Product.id == RestockEvent.product_id)
            .join(ProductVariant, ProductVariant.id == RestockEvent.variant_id)
            .where(*conditions)
            .order_by(RestockEvent.detected_at.desc())
            .limit(limit)
        )
    ).all()
    if not rows:
        return []

    event_ids = [row[0].id for row in rows]
    variant_ids = [row[0].variant_id for row in rows]

    counts = dict(
        (
            await session.execute(
                select(ProductInterest.variant_id, func.count(ProductInterest.id))
                .where(
                    ProductInterest.business_id == business_id,
                    ProductInterest.variant_id.in_(variant_ids),
                )
                .group_by(ProductInterest.variant_id)
            )
        ).all()
    )
    batches = {
        row[0]: (int(row[1]), row[2])
        for row in (
            await session.execute(
                select(
                    RestockBatch.restock_event_id,
                    func.count(RestockBatch.id),
                    func.max(RestockBatch.approved_at),
                )
                .where(
                    RestockBatch.business_id == business_id,
                    RestockBatch.restock_event_id.in_(event_ids),
                )
                .group_by(RestockBatch.restock_event_id)
            )
        ).all()
    }

    return [
        RestockEventSummary(
            event_id=event.id,
            product_id=event.product_id,
            product_name=product_name,
            variant_id=event.variant_id,
            variant_name=variant_name,
            detected_at=event.detected_at,
            stock_after=event.stock_after,
            waiting_count=int(counts.get(event.variant_id, 0)),
            batch_count=batches.get(event.id, (0, None))[0],
            last_batch_at=batches.get(event.id, (0, None))[1],
        )
        for event, product_name, variant_name in rows
    ]


async def active_template(
    session: AsyncSession, *, business_id: uuid.UUID
) -> MessageTemplate | None:
    """The business's active restock template, if it has one."""
    return await session.scalar(
        select(MessageTemplate)
        .where(
            MessageTemplate.business_id == business_id,
            MessageTemplate.key == TEMPLATE_KEY,
            MessageTemplate.is_active.is_(True),
        )
        .order_by(MessageTemplate.version.desc())
    )


async def set_template(
    session: AsyncSession, *, business_id: uuid.UUID, body: str
) -> MessageTemplate:
    """Store a new version of the restock template (RP-05).

    The previous version is deactivated, never edited: a batch records the version it
    sent, so changing the words later must not rewrite history. Saving the same body
    again is a no-op rather than a new version.
    """
    validate_template(body)
    current = await active_template(session, business_id=business_id)
    if current is not None and current.body == body:
        return current

    if current is not None:
        current.is_active = False

    row = MessageTemplate(
        business_id=business_id,
        key=TEMPLATE_KEY,
        locale="en",
        body=body,
        version=(current.version + 1) if current is not None else 1,
        is_active=True,
    )
    session.add(row)
    await session.flush()
    return row


async def template_for_preview(session: AsyncSession, *, business_id: uuid.UUID) -> MessageTemplate:
    """The template a preview renders with, without writing anything.

    When no template has been saved, a transient row carrying the default body is
    returned; it is never added to the session, so previewing cannot create a
    template as a side effect.
    """
    current = await active_template(session, business_id=business_id)
    if current is not None:
        return current
    return MessageTemplate(
        business_id=business_id,
        key=TEMPLATE_KEY,
        locale="en",
        body=DEFAULT_TEMPLATE_BODY,
        version=1,
        is_active=True,
    )
