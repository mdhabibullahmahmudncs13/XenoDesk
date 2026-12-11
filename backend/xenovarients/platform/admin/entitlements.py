"""Entitlements: what a tenant may do, and how much of it is left.

The main app calls :func:`can` and :func:`remaining`. Both resolve in this
order:

1. A per-tenant **override** (``limit_overrides``) — the most specific, so an
   operator's override always wins.
2. The tenant's **plan limit** (``plan_limits``) via its active subscription.
3. Nothing — the tenant has no subscription, so the answer is "no" for
   features and "not available" for limits.

A change takes effect on the next call: nothing is cached, because a stale
entitlement is exactly the bug AD-T03 is about.
"""

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from xenovarients.models.platform_admin import (
    Feature,
    LimitOverride,
    LimitPeriod,
    Metric,
    PlanFeature,
    PlanLimit,
    Subscription,
    SubscriptionStatus,
)

#: A limit of -1 means "unlimited", which is not zero.
UNLIMITED = -1


@dataclass(frozen=True)
class Entitlement:
    """The resolved entitlement for one metric or feature."""

    allowed: bool
    limit: int | None = None
    used: int = 0
    source: str = "none"

    @property
    def remaining(self) -> int | None:
        """How much is left, or None when unlimited or unbounded."""
        if self.limit is None or self.limit == UNLIMITED:
            return None
        return max(0, self.limit - self.used)

    @property
    def exhausted(self) -> bool:
        """Whether the limit is reached."""
        return self.limit is not None and self.limit != UNLIMITED and self.used >= self.limit

    @property
    def percent_used(self) -> float | None:
        """How much of the limit is used, 0-100. None when unlimited."""
        if self.limit is None or self.limit == UNLIMITED or self.limit == 0:
            return None
        return min(100.0, round(self.used / self.limit * 100, 2))


def current_period_key(metric: Metric | str, *, at: datetime | None = None) -> str:
    """The period key a metric's usage is counted in.

    Monthly metrics count within the calendar month. Total counters use
    ``total``. The period key is stored in UTC — the tenant's local month
    boundary is a billing detail that the plan does not model.
    """
    now = at or datetime.now(UTC)
    period = _period_for(metric)
    if period == LimitPeriod.total.value:
        return "total"
    if period == LimitPeriod.year.value:
        return f"{now.year:04d}"
    return f"{now.year:04d}-{now.month:02d}"


def _period_for(metric: Metric | str) -> str:
    """The period a metric resets on.

    Seat counts and ad connections are standing quantities, not monthly
    allowances, so they count against a total rather than a calendar month.
    """
    if metric in (Metric.staff_seats, Metric.ad_connections):
        return LimitPeriod.total.value
    return LimitPeriod.month.value


async def active_plan_id(session: AsyncSession, business_id: uuid.UUID) -> uuid.UUID | None:
    """The plan a tenant is currently on."""
    sub = await session.scalar(
        select(Subscription).where(
            Subscription.business_id == business_id,
            Subscription.status.in_(
                [
                    SubscriptionStatus.trialing.value,
                    SubscriptionStatus.active.value,
                    SubscriptionStatus.past_due.value,
                    SubscriptionStatus.paused.value,
                ]
            ),
        )
    )
    if sub is None:
        return None
    return sub.plan_id


async def can(session: AsyncSession, business_id: uuid.UUID, feature: Feature | str) -> bool:
    """Whether a tenant may use a feature.

    ``feature`` is a :class:`Feature` value or its string form. A tenant with
    no subscription has no features.
    """
    key = feature.value if isinstance(feature, Feature) else str(feature)
    plan_id = await active_plan_id(session, business_id)
    if plan_id is None:
        return False
    found = await session.scalar(
        select(PlanFeature.id).where(PlanFeature.plan_id == plan_id, PlanFeature.feature == key)
    )
    return found is not None


async def remaining(
    session: AsyncSession, business_id: uuid.UUID, limit: Metric | str
) -> Entitlement:
    """How much of a metric a tenant has left this period."""
    key = limit.value if isinstance(limit, Metric) else str(limit)
    override = await session.scalar(
        select(LimitOverride).where(
            LimitOverride.business_id == business_id, LimitOverride.metric == key
        )
    )
    if override is not None:
        limit_value = override.limit_value
        source = "override"
    else:
        plan_id = await active_plan_id(session, business_id)
        if plan_id is None:
            return Entitlement(allowed=False, limit=None, used=0, source="no_subscription")
        plan_limit = await session.scalar(
            select(PlanLimit).where(PlanLimit.plan_id == plan_id, PlanLimit.metric == key)
        )
        if plan_limit is None:
            # No limit row means the metric is not metered for this plan.
            return Entitlement(allowed=True, limit=None, used=0, source="unmetered")
        limit_value = plan_limit.limit_value
        source = "plan"

    used = await current_usage(session, business_id, key)
    return Entitlement(
        allowed=True,
        limit=limit_value,
        used=used,
        source=source,
    )


async def current_usage(session: AsyncSession, business_id: uuid.UUID, metric: str) -> int:
    """Usage of a metric for a tenant in the current period."""
    from xenovarients.models.platform_admin import UsageCounter

    period_key = current_period_key(metric)
    counter = await session.scalar(
        select(UsageCounter).where(
            UsageCounter.business_id == business_id,
            UsageCounter.metric == metric,
            UsageCounter.period_key == period_key,
        )
    )
    return counter.quantity if counter is not None else 0


async def all_entitlements(session: AsyncSession, business_id: uuid.UUID) -> dict[str, Entitlement]:
    """Every metered metric and feature for a tenant, for the usage screen."""
    from xenovarients.models.platform_admin import UsageCounter

    result: dict[str, Entitlement] = {}

    overrides = {
        o.metric: o for o in (await session.scalars(
            select(LimitOverride).where(LimitOverride.business_id == business_id)
        )).all()
    }
    plan_id = await active_plan_id(session, business_id)

    counters = {
        (c.metric, c.period_key): c.quantity
        for c in (await session.scalars(
            select(UsageCounter).where(UsageCounter.business_id == business_id)
        )).all()
    }

    metrics = [m.value for m in Metric]
    if plan_id is not None:
        for pl in (await session.scalars(
            select(PlanLimit).where(PlanLimit.plan_id == plan_id)
        )).all():
            if pl.metric not in metrics:
                metrics.append(pl.metric)

    for metric in metrics:
        override = overrides.get(metric)
        if override is not None:
            limit_value: int | None = override.limit_value
            source = "override"
        else:
            limit_value = None
            source = "unmetered"
            if plan_id is not None:
                pl = await session.scalar(
                    select(PlanLimit).where(
                        PlanLimit.plan_id == plan_id, PlanLimit.metric == metric
                    )
                )
                if pl is not None:
                    limit_value = pl.limit_value
                    source = "plan"
        if limit_value is None and override is None:
            result[metric] = Entitlement(allowed=True, limit=None, used=0, source="unmetered")
            continue
        period_key = current_period_key(metric)
        used = counters.get((metric, period_key), 0)
        result[metric] = Entitlement(
            allowed=True, limit=limit_value, used=used, source=source
        )

    plan_features: set[str] = set()
    if plan_id is not None:
        plan_features = {
            f.feature
            for f in (await session.scalars(
                select(PlanFeature).where(PlanFeature.plan_id == plan_id)
            )).all()
        }
    for feature in Feature:
        result[f"feature:{feature.value}"] = Entitlement(
            allowed=feature.value in plan_features,
            source="plan" if plan_id is not None else "no_subscription",
        )

    return result


async def record_usage(
    session: AsyncSession,
    business_id: uuid.UUID,
    metric: Metric | str,
    quantity: int = 1,
    *,
    cost_minor: int = 0,
    at: datetime | None = None,
) -> None:
    """Add to a tenant's usage counter for the current period."""
    from xenovarients.models.platform_admin import UsageCounter

    key = metric.value if isinstance(metric, Metric) else str(metric)
    period_key = current_period_key(key, at=at)
    counter = await session.scalar(
        select(UsageCounter).where(
            UsageCounter.business_id == business_id,
            UsageCounter.metric == key,
            UsageCounter.period_key == period_key,
        )
    )
    if counter is None:
        counter = UsageCounter(
            business_id=business_id, metric=key, period_key=period_key, quantity=0, cost_minor=0
        )
        session.add(counter)
    counter.quantity += quantity
    counter.cost_minor += cost_minor
    await session.flush()


async def ai_cost_cap_exceeded(
    session: AsyncSession, business_id: uuid.UUID, *, at: datetime | None = None
) -> bool:
    """Whether a tenant has hit its AI cost cap for the period."""
    from xenovarients.models.platform_admin import AiCostCap, UsageCounter

    period_key = current_period_key(Metric.ai_chat_requests, at=at)
    cap = await session.scalar(
        select(AiCostCap).where(
            AiCostCap.business_id == business_id, AiCostCap.period_key == period_key
        )
    )
    if cap is None:
        return False
    counter = await session.scalar(
        select(UsageCounter).where(
            UsageCounter.business_id == business_id,
            UsageCounter.metric == Metric.ai_chat_requests.value,
            UsageCounter.period_key == period_key,
        )
    )
    spent = counter.cost_minor if counter is not None else 0
    return spent >= cap.cap_minor
