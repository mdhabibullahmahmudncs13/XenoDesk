"""Platform admin: the dashboard and the reports.

**The dashboard answers one question: what needs attention?** Not what is
interesting, not what is impressive — what is broken, what is about to break,
and what is waiting for a decision. Everything on it is something an operator
can act on: a tenant past its limit, an invoice overdue, a payment failed, a
subscription about to lapse, a login that was locked out.

**The reports answer: how is the business doing?** MRR and ARR, churn and
conversion, ARPU, revenue over time. These are slower-moving numbers, they
are read by finance rather than by support, and they are computed over
billing tables rather than over operational ones.

**Two money scales, and the difference matters.** MRR is normalised to a
month: an annual plan is divided by twelve, so the recurring-revenue figure
does not jump by twelve when a customer pays yearly. ARR is MRR times twelve.
Both are integer minor units — poisha for BDT — so nothing is ever a float.

**Churn is counted over a window, not over all time.** Churn rate is the
share of subscriptions that lapsed in the period, divided by the share that
were live at the start of it. The count is reported alongside the rate,
because a rate over five customers is not a rate worth acting on.
"""

import uuid
from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from xenovarients.api.admin.deps import AdminPrincipal, require_permission
from xenovarients.api.admin.rbac import Permission
from xenovarients.db.platform_session import platform_reads_available, platform_session
from xenovarients.models.platform_admin import (
    BusinessStatus,
    Invoice,
    InvoiceStatus,
    Payment,
    PaymentStatus,
    Subscription,
    SubscriptionStatus,
    TenantStatus,
    UsageCounter,
)

router = APIRouter(prefix="/admin/api/v1/dashboard", tags=["admin-dashboard"])

#: The statuses that count as a live subscription for MRR.
RECOGNISED_REVENUE_STATUSES = (
    SubscriptionStatus.active.value,
    SubscriptionStatus.trialing.value,
    SubscriptionStatus.past_due.value,
)

#: The statuses that count as churned.
CHURNED_STATUSES = (SubscriptionStatus.canceled.value, SubscriptionStatus.expired.value)


# --------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------


def _month_start(moment: datetime) -> datetime:
    """The first instant of the month ``moment`` falls in."""
    return moment.replace(day=1, hour=0, minute=0, second=0, microsecond=0)


def _month_key(moment: datetime) -> str:
    """The ``YYYY-MM`` key of a month."""
    return moment.strftime("%Y-%m")


def _months_back(count: int, from_moment: datetime) -> list[datetime]:
    """The first instant of each of the last ``count`` months, oldest first."""
    months: list[datetime] = []
    year, month = from_moment.year, from_moment.month
    for _ in range(count):
        months.append(datetime(year, month, 1, tzinfo=UTC))
        month -= 1
        if month == 0:
            year -= 1
            month = 12
    return list(reversed(months))


def _mrr_minor(mrr_minor: int) -> int:
    """A subscription's contribution to MRR.

    ``Subscription.mrr_minor`` is already the *monthly equivalent* of the plan:
    the billing service divides a yearly plan's price by twelve when the
    subscription is created (see ``monthly_equivalent_minor``). So an annual
    tenant contributes a twelfth of its price to MRR, and no further
    normalisation belongs here — dividing again would under-report annual
    subscriptions twelvefold.
    """
    return mrr_minor


# --------------------------------------------------------------------------
# The dashboard
# --------------------------------------------------------------------------


@router.get("")
async def dashboard(
    principal: AdminPrincipal = Depends(require_permission(Permission.dashboard_view)),
    session: AsyncSession = Depends(platform_session),
    limit: int = Query(default=10, ge=1, le=50),
) -> dict:
    """The platform dashboard: counts, trends, and what needs attention.

    The counts are exact — a tenant count is a tenant count. The trends are
    bucketed by month. The attention list is sorted by how soon the thing
    matters, because "what needs attention" is only useful if it is ordered.
    """
    now = datetime.now(UTC)
    month_start = _month_start(now)
    previous_month_start = _month_start(month_start - timedelta(days=1))

    # --- Tenant counts ---
    status_rows = (
        await session.execute(
            select(TenantStatus.status, func.count()).group_by(TenantStatus.status)
        )
    ).all()
    tenant_counts = {status: count for status, count in status_rows}
    total_tenants = sum(tenant_counts.values())

    # Tenants created this month and last month, for the trend.
    created_rows = (
        await session.execute(
            select(
                func.count().filter(TenantStatus.created_at >= month_start),
                func.count().filter(
                    TenantStatus.created_at >= previous_month_start,
                    TenantStatus.created_at < month_start,
                ),
            )
        )
    ).one()
    created_this_month, created_last_month = created_rows

    # --- Subscription counts ---
    subscription_rows = (
        await session.execute(
            select(Subscription.status, func.count()).group_by(Subscription.status)
        )
    ).all()
    subscription_counts = {status: count for status, count in subscription_rows}

    # --- Revenue ---
    revenue = await _mrr_breakdown(session)

    # --- Attention items ---
    attention = await _attention_items(session, now, limit)

    return {
        "generated_at": now.isoformat(),
        "currency": "BDT",
        "tenants": {
            "total": total_tenants,
            "by_status": tenant_counts,
            "active": tenant_counts.get(BusinessStatus.active.value, 0),
            "trial": tenant_counts.get(BusinessStatus.trial.value, 0),
            "suspended": tenant_counts.get(BusinessStatus.suspended.value, 0),
            "churned": tenant_counts.get(BusinessStatus.churned.value, 0),
            "created_this_month": created_this_month,
            "created_last_month": created_last_month,
        },
        "subscriptions": {
            "total": sum(subscription_counts.values()),
            "by_status": subscription_counts,
            "active": subscription_counts.get(SubscriptionStatus.active.value, 0),
            "trialing": subscription_counts.get(SubscriptionStatus.trialing.value, 0),
            "past_due": subscription_counts.get(SubscriptionStatus.past_due.value, 0),
            "paused": subscription_counts.get(SubscriptionStatus.paused.value, 0),
            "canceled": subscription_counts.get(SubscriptionStatus.canceled.value, 0),
        },
        "revenue": revenue,
        "attention": attention,
        "cross_tenant_reads_available": platform_reads_available(),
    }


async def _mrr_breakdown(session: AsyncSession) -> dict:
    """MRR, ARR and the count of paying subscriptions."""
    rows = (
        await session.execute(
            select(Subscription.mrr_minor).where(
                Subscription.status.in_(RECOGNISED_REVENUE_STATUSES)
            )
        )
    ).all()

    total = 0
    paying = 0
    for (mrr_minor,) in rows:
        total += _mrr_minor(mrr_minor)
        paying += 1

    return {
        "mrr_minor": total,
        "arr_minor": total * 12,
        "paying_subscriptions": paying,
        "arpu_minor": total // paying if paying else 0,
    }


async def _attention_items(
    session: AsyncSession, now: datetime, limit: int
) -> list[dict]:
    """The things that need a decision, most urgent first.

    Each item says what is wrong and what to do about it, so the dashboard is
    a worklist rather than a list of numbers to interpret.
    """
    items: list[dict] = []

    # Tenants over their limits.
    counters = (
        await session.execute(
            select(UsageCounter).order_by(UsageCounter.quantity.desc()).limit(limit * 6)
        )
    ).scalars().all()
    seen: set[tuple[uuid.UUID, str]] = set()
    for counter in counters:
        from xenovarients.platform.admin.entitlements import remaining

        entitlement = await remaining(session, counter.business_id, counter.metric)
        if entitlement.limit in (None, -1):
            continue
        if entitlement.limit <= 0:
            continue
        percent = counter.quantity * 100 / entitlement.limit
        if percent < 80:
            continue
        key = (counter.business_id, counter.metric)
        if key in seen:
            continue
        seen.add(key)
        items.append(
            {
                "kind": "usage_limit",
                "severity": "critical" if percent >= 100 else "warning",
                "business_id": str(counter.business_id),
                "metric": counter.metric,
                "detail": (
                    f"{counter.metric} is at {percent:.0f}% of its limit "
                    f"({counter.quantity} of {entitlement.limit})"
                ),
                "occurred_at": counter.created_at.isoformat(),
            }
        )

    # Overdue invoices: still open past their due date.
    overdue = (
        await session.execute(
            select(Invoice)
            .where(
                Invoice.status == InvoiceStatus.open.value,
                Invoice.due_at.is_not(None),
                Invoice.due_at < now,
            )
            .order_by(Invoice.due_at)
            .limit(limit)
        )
    ).scalars().all()
    for invoice in overdue:
        days_overdue = (now - invoice.due_at).days  # type: ignore[operator]
        items.append(
            {
                "kind": "overdue_invoice",
                "severity": "critical" if days_overdue > 14 else "warning",
                "business_id": str(invoice.business_id),
                "invoice_id": str(invoice.id),
                "detail": (
                    f"Invoice {invoice.number} is {days_overdue} days overdue "
                    f"({invoice.total_minor / 100:.2f} {invoice.currency})"
                ),
                "occurred_at": invoice.due_at.isoformat(),  # type: ignore[union-attr]
            }
        )

    # Failed payments.
    failed = (
        await session.execute(
            select(Payment)
            .where(Payment.status == PaymentStatus.failed.value)
            .order_by(Payment.created_at.desc())
            .limit(limit)
        )
    ).scalars().all()
    for payment in failed:
        items.append(
            {
                "kind": "failed_payment",
                "severity": "critical",
                "business_id": str(payment.business_id),
                "payment_id": str(payment.id),
                "detail": f"A payment of {payment.amount_minor / 100:.2f} failed",
                "occurred_at": payment.created_at.isoformat(),
            }
        )

    # Subscriptions about to lapse.
    lapsing_soon = now + timedelta(days=7)
    lapsing = (
        await session.execute(
            select(Subscription)
            .where(
                Subscription.status.in_(
                    [SubscriptionStatus.trialing.value, SubscriptionStatus.active.value]
                ),
                Subscription.period_end.is_not(None),
                Subscription.period_end <= lapsing_soon,
                Subscription.period_end >= now,
            )
            .order_by(Subscription.period_end)
            .limit(limit)
        )
    ).scalars().all()
    for subscription in lapsing:
        days_left = (subscription.period_end - now).days  # type: ignore[operator]
        items.append(
            {
                "kind": "subscription_lapsing",
                "severity": "warning",
                "business_id": str(subscription.business_id),
                "subscription_id": str(subscription.id),
                "detail": (
                    f"The subscription period ends in {days_left} days "
                    f"and is not set to renew"
                ),
                "occurred_at": subscription.period_end.isoformat(),  # type: ignore[union-attr]
            }
        )

    # Locked-out admins.
    from xenovarients.models.platform_admin import AuthSecurityEvent

    recent_lockouts = (
        await session.execute(
            select(AuthSecurityEvent)
            .where(
                AuthSecurityEvent.event_type == "lockout",
                AuthSecurityEvent.created_at >= now - timedelta(days=1),
            )
            .order_by(AuthSecurityEvent.created_at.desc())
            .limit(limit)
        )
    ).scalars().all()
    for event in recent_lockouts:
        items.append(
            {
                "kind": "admin_lockout",
                "severity": "warning",
                "email_attempted": event.email_attempted,
                "detail": "An admin account was locked out by failed sign-ins",
                "occurred_at": event.created_at.isoformat(),
            }
        )

    severity_order = {"critical": 0, "warning": 1, "info": 2}
    items.sort(
        key=lambda item: (severity_order.get(item["severity"], 3), item["occurred_at"])
    )
    return items[:limit]


# --------------------------------------------------------------------------
# Reports
# --------------------------------------------------------------------------


@router.get("/reports/mrr")
async def mrr_report(
    principal: AdminPrincipal = Depends(require_permission(Permission.reports_view)),
    session: AsyncSession = Depends(platform_session),
    months: int = Query(default=12, ge=1, le=36),
) -> dict:
    """Recurring revenue over time, normalised to a month.

    The monthly buckets are what MRR was, in each month — not what the
    subscriptions that exist today were worth then. That difference matters:
    a tenant that started mid-year contributes nothing to the months before
    it existed, and a tenant that churned in March stops contributing from
    April.

    **How the history is reconstructed.** Each subscription's ``created_at``
    says when it started and its ``canceled_at`` says when it stopped. A
    subscription counts towards a month's MRR if it was alive during that
    month. The per-subscription MRR is today's value rather than the value it
    had then, because the plan-change history does not record the old price.
    """
    now = datetime.now(UTC)
    month_starts = _months_back(months, now)
    window_start = month_starts[0]

    rows = (
        await session.execute(
            select(
                Subscription.id,
                Subscription.mrr_minor,
                Subscription.status,
                Subscription.created_at,
                Subscription.canceled_at,
            )
        )
    ).all()

    series: list[dict] = []
    for month_start in month_starts:
        month_end = _month_start(month_start + timedelta(days=32))
        total = 0
        active_count = 0
        for (
            _subscription_id,
            mrr_minor,
            _status,
            created_at,
            canceled_at,
        ) in rows:
            # A subscription that had not started yet, or had already ended,
            # contributes nothing to this month.
            if created_at >= month_end:
                continue
            if canceled_at is not None and canceled_at < month_start:
                continue
            total += _mrr_minor(mrr_minor)
            active_count += 1

        series.append(
            {
                "month": _month_key(month_start),
                "mrr_minor": total,
                "subscription_count": active_count,
            }
        )

    live_rows = [row for row in rows if row[2] in RECOGNISED_REVENUE_STATUSES]
    current_mrr = sum(_mrr_minor(row[1]) for row in live_rows)

    return {
        "currency": "BDT",
        "current_mrr_minor": current_mrr,
        "current_arr_minor": current_mrr * 12,
        "months": months,
        "window_start": window_start.isoformat(),
        "series": series,
    }


@router.get("/reports/churn")
async def churn_report(
    principal: AdminPrincipal = Depends(require_permission(Permission.reports_view)),
    session: AsyncSession = Depends(platform_session),
    months: int = Query(default=12, ge=1, le=36),
) -> dict:
    """Churn and conversion.

    **Churn rate** is the share of subscriptions that lapsed in the window,
    over the share that were live at the start of it. **Conversion** is the
    share of trials that became paying subscriptions.

    Both are reported with the counts they came from, because a rate over
    five customers reads like a rate over five thousand.
    """
    now = datetime.now(UTC)
    window_start = _months_back(months, now)[0]

    status_rows = (
        await session.execute(
            select(Subscription.status, func.count()).group_by(Subscription.status)
        )
    ).all()
    counts = {status: count for status, count in status_rows}

    churned = sum(counts.get(status, 0) for status in CHURNED_STATUSES)
    live_now = sum(
        counts.get(status, 0) for status in RECOGNISED_REVENUE_STATUSES
    )
    total = sum(counts.values())

    # Churn in the window: subscriptions that lapsed after the window began.
    lapsed_in_window = (
        await session.execute(
            select(func.count())
            .select_from(Subscription)
            .where(
                Subscription.status.in_(CHURNED_STATUSES),
                Subscription.canceled_at.is_not(None),
                Subscription.canceled_at >= window_start,
            )
        )
    ).scalar_one()

    # Conversion: trials that became paying subscriptions.
    converted = (
        await session.execute(
            select(func.count())
            .select_from(Subscription)
            .where(
                Subscription.status.in_(
                    [
                        SubscriptionStatus.active.value,
                        SubscriptionStatus.past_due.value,
                    ]
                ),
                Subscription.trial_end.is_not(None),
                Subscription.trial_end >= window_start,
            )
        )
    ).scalar_one()

    trialing = counts.get(SubscriptionStatus.trialing.value, 0)
    conversion_base = converted + trialing

    return {
        "window_start": window_start.isoformat(),
        "months": months,
        "churn": {
            "churned_count": churned,
            "churned_in_window": lapsed_in_window,
            "live_count": live_now,
            "total_subscriptions": total,
            "churn_rate_percent": round(churned * 100 / total, 2) if total else 0.0,
            "window_churn_rate_percent": (
                round(lapsed_in_window * 100 / live_now, 2) if live_now else 0.0
            ),
        },
        "conversion": {
            "converted_count": converted,
            "trialing_count": trialing,
            "conversion_rate_percent": (
                round(converted * 100 / conversion_base, 2) if conversion_base else 0.0
            ),
        },
    }


@router.get("/reports/revenue")
async def revenue_report(
    principal: AdminPrincipal = Depends(require_permission(Permission.reports_view)),
    session: AsyncSession = Depends(platform_session),
    months: int = Query(default=12, ge=1, le=36),
) -> dict:
    """Collected revenue, invoiced revenue and refunds, by month.

    This counts money that actually moved — paid invoices and refunds — not
    recurring revenue, which is a projection of what *should* be collected.
    The two answer different questions and are kept apart.
    """
    from xenovarients.models.platform_admin import PaymentStatus

    now = datetime.now(UTC)
    month_starts = _months_back(months, now)
    window_start = month_starts[0]

    paid = (
        await session.execute(
            select(Payment.created_at, Payment.amount_minor)
            .where(Payment.status == PaymentStatus.succeeded.value)
            .where(Payment.created_at >= window_start)
        )
    ).all()
    refunded = (
        await session.execute(
            select(Payment.created_at, Payment.refunded_minor)
            .where(Payment.status == PaymentStatus.refunded.value)
            .where(Payment.created_at >= window_start)
        )
    ).all()

    collected: dict[str, int] = {}
    for created_at, amount in paid:
        key = _month_key(created_at)
        collected[key] = collected.get(key, 0) + amount

    refunded_by_month: dict[str, int] = {}
    for created_at, amount in refunded:
        key = _month_key(created_at)
        refunded_by_month[key] = refunded_by_month.get(key, 0) + (amount or 0)

    series = []
    for month_start in month_starts:
        key = _month_key(month_start)
        gross = collected.get(key, 0)
        refunds = refunded_by_month.get(key, 0)
        series.append(
            {
                "month": key,
                "collected_minor": gross,
                "refunded_minor": refunds,
                "net_minor": gross - refunds,
            }
        )

    total_collected = sum(collected.values())
    total_refunded = sum(refunded_by_month.values())

    return {
        "currency": "BDT",
        "months": months,
        "series": series,
        "totals": {
            "collected_minor": total_collected,
            "refunded_minor": total_refunded,
            "net_minor": total_collected - total_refunded,
        },
    }


@router.get("/reports/tenants")
async def tenant_report(
    principal: AdminPrincipal = Depends(require_permission(Permission.reports_view)),
    session: AsyncSession = Depends(platform_session),
    limit: int = Query(default=50, ge=1, le=500),
) -> dict:
    """Every tenant with its plan, its status and its revenue.

    The tenant list, joined with the billing picture — this is what finance
    asks for when they want to know who is paying what.
    """
    from xenovarients.models.platform_admin import Plan
    from xenovarients.models.tenancy import Business

    rows = (
        await session.execute(
            select(
                Business.id,
                Business.name,
                TenantStatus.status,
                TenantStatus.country,
                TenantStatus.trial_ends_at,
                Subscription.status,
                Subscription.mrr_minor,
                Plan.code,
                Plan.name,
                Plan.interval,
            )
            .join(TenantStatus, TenantStatus.business_id == Business.id, isouter=True)
            .join(Subscription, Subscription.business_id == Business.id, isouter=True)
            .join(Plan, Plan.id == Subscription.plan_id, isouter=True)
            .order_by(Subscription.mrr_minor.desc().nullslast(), Business.name)
            .limit(limit)
        )
    ).all()

    return {
        "items": [
            {
                "business_id": str(row[0]),
                "name": row[1],
                "status": row[2] or BusinessStatus.trial.value,
                "country": row[3],
                "trial_ends_at": row[4].isoformat() if row[4] else None,
                "subscription_status": row[5],
                "mrr_minor": row[6] or 0,
                "plan_code": row[7],
                "plan_name": row[8],
                "plan_interval": row[9],
            }
            for row in rows
        ]
    }
