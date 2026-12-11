"""Billing: the subscription state machine, invoices and payments.

The state machine is deliberately explicit. A subscription moves between a
fixed set of states and every move writes a ``subscription_events`` row, which
is what the dunning timeline and the subscription history read.

**The proration rule.** A mid-period upgrade charges the difference for the
remaining days of the current period and credits the unused part of the old
plan. A downgrade never refunds immediately: it is scheduled for the period
end and the current plan stays active until then (AD-T03).
"""

import calendar
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from xenovarients.models.platform_admin import (
    Invoice,
    InvoiceStatus,
    Payment,
    PaymentStatus,
    Plan,
    PlanInterval,
    Subscription,
    SubscriptionEvent,
    SubscriptionStatus,
)

#: The states a subscription can be in.
ACTIVE_STATES = (
    SubscriptionStatus.trialing.value,
    SubscriptionStatus.active.value,
    SubscriptionStatus.past_due.value,
    SubscriptionStatus.paused.value,
)

#: How many dunning steps a past-due subscription goes through before it is
#: cancelled. Each step is a scheduled reminder, recorded as an event.
DUNNING_STEPS = (3, 7, 14)


@dataclass(frozen=True)
class Proration:
    """What a plan change costs right now."""

    old_plan_code: str
    new_plan_code: str
    credit_minor: int
    charge_minor: int
    net_minor: int
    currency: str
    days_remaining: int

    @property
    def is_prorated(self) -> bool:
        """Whether the change is charged mid-period rather than at renewal."""
        return self.days_remaining > 0


def add_months(start: datetime, months: int) -> datetime:
    """``start`` plus ``months`` calendar months, clamping the day.

    January 31 plus one month is February 28 (or 29), not March 3.
    """
    month_index = start.month - 1 + months
    year = start.year + month_index // 12
    month = month_index % 12 + 1
    day = min(start.day, calendar.monthrange(year, month)[1])
    return start.replace(year=year, month=month, day=day)


def period_end_for(plan: Plan, start: datetime) -> datetime:
    """When a period started on ``start`` ends."""
    if plan.interval == PlanInterval.year.value:
        return add_months(start, 12)
    return add_months(start, 1)


def monthly_equivalent_minor(plan: Plan) -> int:
    """A yearly plan's price as a monthly figure, for MRR reporting."""
    if plan.interval == PlanInterval.year.value:
        return plan.price_minor // 12
    return plan.price_minor


def compute_proration(
    *,
    old_plan: Plan,
    new_plan: Plan,
    period_start: datetime,
    period_end: datetime,
    at: datetime | None = None,
) -> Proration:
    """The credit and charge for changing plan mid-period.

    Both sides are scaled by the fraction of the period remaining, so the
    customer is charged only for what they use.
    """
    now = at or datetime.now(UTC)
    currency = new_plan.currency or old_plan.currency
    total_seconds = max(1.0, (period_end - period_start).total_seconds())
    remaining_seconds = max(0.0, (period_end - now).total_seconds())
    fraction = min(1.0, remaining_seconds / total_seconds)

    old_monthly = monthly_equivalent_minor(old_plan)
    new_monthly = monthly_equivalent_minor(new_plan)

    credit = int(round(old_monthly * fraction))
    charge = int(round(new_monthly * fraction))

    days_remaining = max(0, (period_end - now).days)
    return Proration(
        old_plan_code=old_plan.code,
        new_plan_code=new_plan.code,
        credit_minor=credit,
        charge_minor=charge,
        net_minor=charge - credit,
        currency=currency,
        days_remaining=days_remaining,
    )


async def record_event(
    session: AsyncSession,
    *,
    subscription: Subscription,
    event_type: str,
    from_status: str | None = None,
    to_status: str | None = None,
    reason: str | None = None,
    metadata: dict | None = None,
) -> SubscriptionEvent:
    """Append a subscription state-change event."""
    event = SubscriptionEvent(
        subscription_id=subscription.id,
        business_id=subscription.business_id,
        event_type=event_type,
        from_status=from_status,
        to_status=to_status,
        reason=reason,
        metadata_json=metadata or {},
    )
    session.add(event)
    return event


async def set_status(
    session: AsyncSession,
    subscription: Subscription,
    new_status: str,
    *,
    reason: str | None = None,
    event_type: str | None = None,
    metadata: dict | None = None,
) -> SubscriptionEvent:
    """Move a subscription to a new status and record the move."""
    previous = subscription.status
    subscription.status = new_status
    return await record_event(
        session,
        subscription=subscription,
        event_type=event_type or f"status.{new_status}",
        from_status=previous,
        to_status=new_status,
        reason=reason,
        metadata=metadata,
    )


async def create_subscription(
    session: AsyncSession,
    *,
    business_id: uuid.UUID,
    plan: Plan,
    at: datetime | None = None,
) -> Subscription:
    """Create a subscription and start its first period."""
    now = at or datetime.now(UTC)
    trial_end = now + timedelta(days=plan.trial_days) if plan.trial_days > 0 else None
    status = SubscriptionStatus.trialing.value if trial_end else SubscriptionStatus.active.value
    period_start = now
    period_end = period_end_for(plan, now)

    subscription = Subscription(
        business_id=business_id,
        plan_id=plan.id,
        status=status,
        period_start=period_start,
        period_end=period_end,
        trial_end=trial_end,
        mrr_minor=monthly_equivalent_minor(plan),
    )
    session.add(subscription)
    await session.flush()

    await record_event(
        session,
        subscription=subscription,
        event_type="subscription.created",
        to_status=status,
        reason=f"Started on plan {plan.code}",
        metadata={"plan_code": plan.code, "trial_days": plan.trial_days},
    )
    return subscription


async def change_plan_now(
    session: AsyncSession,
    *,
    subscription: Subscription,
    new_plan: Plan,
    at: datetime | None = None,
) -> Proration:
    """Change plan immediately, with proration.

    The unused part of the old plan is credited and the remainder of the new
    plan is charged. The period dates do not move.
    """
    now = at or datetime.now(UTC)
    old_plan = await session.get(Plan, subscription.plan_id)
    if old_plan is None:
        raise ValueError("The subscription's current plan no longer exists.")

    proration = compute_proration(
        old_plan=old_plan,
        new_plan=new_plan,
        period_start=subscription.period_start or now,
        period_end=subscription.period_end or now,
        at=now,
    )

    subscription.plan_id = new_plan.id
    subscription.pending_plan_id = None
    subscription.mrr_minor = monthly_equivalent_minor(new_plan)

    await record_event(
        session,
        subscription=subscription,
        event_type="subscription.upgraded"
        if proration.net_minor >= 0
        else "subscription.downgraded",
        reason="Immediate plan change",
        metadata={
            "from_plan": proration.old_plan_code,
            "to_plan": proration.new_plan_code,
            "credit_minor": proration.credit_minor,
            "charge_minor": proration.charge_minor,
            "net_minor": proration.net_minor,
            "currency": proration.currency,
        },
    )
    return proration


async def change_plan_at_period_end(
    session: AsyncSession, *, subscription: Subscription, new_plan: Plan
) -> None:
    """Schedule a plan change for the end of the current period.

    The current plan stays active until then — that is what AD-T03 checks.
    """
    subscription.pending_plan_id = new_plan.id
    await record_event(
        session,
        subscription=subscription,
        event_type="subscription.downgrade_scheduled",
        reason="Plan change scheduled for period end",
        metadata={
            "from_plan_id": str(subscription.plan_id),
            "to_plan": new_plan.code,
            "effective_at": (
                subscription.period_end.isoformat() if subscription.period_end else None
            ),
        },
    )


async def apply_scheduled_plan_change(session: AsyncSession, subscription: Subscription) -> bool:
    """Apply a scheduled plan change if the period has ended.

    Returns whether a change was applied.
    """
    if subscription.pending_plan_id is None:
        return False
    now = datetime.now(UTC)
    if subscription.period_end is not None and now < subscription.period_end:
        return False
    new_plan = await session.get(Plan, subscription.pending_plan_id)
    if new_plan is None:
        subscription.pending_plan_id = None
        return False
    old_code = (await session.get(Plan, subscription.plan_id)).code  # type: ignore[union-attr]
    subscription.plan_id = new_plan.id
    subscription.pending_plan_id = None
    subscription.mrr_minor = monthly_equivalent_minor(new_plan)
    await record_event(
        session,
        subscription=subscription,
        event_type="subscription.plan_changed",
        reason="Scheduled plan change applied at period end",
        metadata={"from_plan": old_code, "to_plan": new_plan.code},
    )
    return True


async def create_invoice(
    session: AsyncSession,
    *,
    subscription: Subscription,
    plan: Plan,
    period_start: datetime,
    period_end: datetime,
    discount_minor: int = 0,
    comp_minor: int = 0,
    due_at: datetime | None = None,
) -> Invoice:
    """Create an invoice for a period."""
    subtotal = monthly_equivalent_minor(plan)
    total = max(0, subtotal - discount_minor - comp_minor)
    number = await _next_invoice_number(session)

    invoice = Invoice(
        business_id=subscription.business_id,
        subscription_id=subscription.id,
        number=number,
        status=InvoiceStatus.open.value,
        currency=plan.currency,
        subtotal_minor=subtotal,
        discount_minor=discount_minor + comp_minor,
        total_minor=total,
        period_start=period_start,
        period_end=period_end,
        due_at=due_at or period_end,
    )
    session.add(invoice)
    await session.flush()
    await record_event(
        session,
        subscription=subscription,
        event_type="invoice.created",
        metadata={"invoice_number": number, "total_minor": total},
    )
    return invoice


async def _next_invoice_number(session: AsyncSession) -> str:
    """A sequential, human-readable invoice number.

    The count is taken inside the caller's transaction, so two concurrent
    invoices could theoretically collide. The unique constraint on ``number``
    turns that into a retryable error rather than a duplicate invoice.
    """
    year = datetime.now(UTC).year
    prefix = f"INV-{year}-"
    count = await session.scalar(
        select(func.count()).select_from(Invoice).where(Invoice.number.like(f"{prefix}%"))
    )
    return f"{prefix}{(count or 0) + 1:05d}"


async def record_payment(
    session: AsyncSession,
    *,
    business_id: uuid.UUID,
    invoice_id: uuid.UUID | None,
    subscription_id: uuid.UUID | None,
    provider: str,
    provider_event_id: str,
    status: str,
    amount_minor: int,
    currency: str = "BDT",
    provider_payment_id: str | None = None,
    failure_code: str | None = None,
    failure_message: str | None = None,
) -> tuple[Payment, bool]:
    """Record a payment, ignoring a duplicate provider event.

    Returns ``(payment, created)``. ``created`` is False when the provider
    event was already seen, which is how AD-T04's "delivered twice creates one
    payment" is satisfied.
    """
    existing = await session.scalar(
        select(Payment).where(
            Payment.provider == provider, Payment.provider_event_id == provider_event_id
        )
    )
    if existing is not None:
        return existing, False

    payment = Payment(
        business_id=business_id,
        invoice_id=invoice_id,
        subscription_id=subscription_id,
        provider=provider,
        provider_event_id=provider_event_id,
        provider_payment_id=provider_payment_id,
        status=status,
        amount_minor=amount_minor,
        currency=currency,
        failure_code=failure_code,
        failure_message=failure_message,
    )
    session.add(payment)
    await session.flush()
    return payment, True


async def apply_payment_outcome(
    session: AsyncSession,
    *,
    payment: Payment,
    status: str,
    reason: str | None = None,
) -> None:
    """Move the subscription according to a payment's outcome.

    A failure moves the subscription to ``past_due`` and starts the dunning
    timeline (AD-T05). A success marks the invoice paid and returns the
    subscription to ``active``.
    """
    if payment.invoice_id is not None:
        invoice = await session.get(Invoice, payment.invoice_id)
        if invoice is not None:
            if status == PaymentStatus.succeeded.value:
                invoice.status = InvoiceStatus.paid.value
                invoice.paid_at = datetime.now(UTC)
            elif (
                status == PaymentStatus.failed.value
                and invoice.status == InvoiceStatus.open.value
            ):
                invoice.status = InvoiceStatus.open.value

    if payment.subscription_id is None:
        return

    subscription = await session.get(Subscription, payment.subscription_id)
    if subscription is None:
        return

    if status == PaymentStatus.succeeded.value:
        if subscription.status != SubscriptionStatus.active.value:
            await set_status(
                session,
                subscription,
                SubscriptionStatus.active.value,
                reason=reason or "Payment received",
                event_type="subscription.activated",
            )
        return

    if status == PaymentStatus.failed.value:
        if subscription.status == SubscriptionStatus.active.value:
            await set_status(
                session,
                subscription,
                SubscriptionStatus.past_due.value,
                reason=reason or payment.failure_message or "Payment failed",
                event_type="subscription.past_due",
                metadata={
                    "payment_id": str(payment.id),
                    "dunning_steps_days": list(DUNNING_STEPS),
                },
            )
        else:
            await record_event(
                session,
                subscription=subscription,
                event_type="payment.failed",
                reason=reason or payment.failure_message,
                metadata={"payment_id": str(payment.id)},
            )


def mrr_minor_to_decimal(minor: int, currency: str = "BDT") -> Decimal:
    """Convert minor units to a decimal amount for reporting."""
    return Decimal(minor) / Decimal(100)
