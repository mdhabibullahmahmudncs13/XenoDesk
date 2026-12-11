"""Platform admin: plans, subscriptions, invoices and payments.

**Money is integer minor units.** BDT 199000 means 1,990.00. No floats, no
``Decimal`` in the database — a rounding error in a billing system is a bug
that compounds.

**The provider is behind an interface.** ``MockPaymentProvider`` signs and
verifies webhooks the same way a real gateway would, so the webhook path can
be exercised end to end before bKash or SSLCommerz is wired up. Swapping in a
real provider is one ``register_provider()`` call.

**Proration.** An immediate plan change credits the unused part of the old
plan and charges the remainder of the new one. A downgrade can also be
scheduled for the end of the current period, in which case the current plan
stays active until then (AD-T03).
"""

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import APIRouter, Depends, Header, Query, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from xenovarients.api.admin.deps import (
    AdminPrincipal,
    admin_session,
    client_ip,
    client_user_agent,
    require_all,
    require_permission,
    require_reason,
    require_reauth,
)
from xenovarients.api.admin.rbac import Permission
from xenovarients.api.admin.schemas import AdminModel
from xenovarients.api.errors import BadRequest, Conflict, NotFound
from xenovarients.core.config import get_settings
from xenovarients.models.platform_admin import (
    Coupon,
    Invoice,
    InvoiceStatus,
    Payment,
    PaymentStatus,
    Plan,
    PlanLimit,
    Subscription,
    SubscriptionEvent,
    SubscriptionStatus,
    WebhookReceipt,
)
from xenovarients.platform.admin.audit import PlatformAuditAction
from xenovarients.platform.admin.audit import record as record_audit
from xenovarients.platform.admin.billing import (
    apply_payment_outcome,
    change_plan_at_period_end,
    change_plan_now,
    create_invoice,
    create_subscription,
    record_payment,
    set_status,
)
from xenovarients.platform.admin.payments import PaymentProviderError, get_provider

router = APIRouter(prefix="/admin/api/v1/billing", tags=["admin-billing"])

#: The provider name for a payment an admin recorded by hand — a bank transfer
#: or a cash payment. There is no adapter behind it, because no gateway was
#: involved; the refund is a book-keeping entry and the money moves out of band.
MANUAL_PROVIDER = "manual"


# --------------------------------------------------------------------------
# Schemas
# --------------------------------------------------------------------------


class PlanOut(AdminModel):
    id: uuid.UUID
    code: str
    name: str
    description: str | None = None
    price_minor: int
    currency: str
    interval: str
    trial_days: int
    status: str
    is_public: bool
    sort_order: int


class PlanLimitOut(AdminModel):
    metric: str
    limit_value: int
    period: str


class PlanDetail(PlanOut):
    limits: list[PlanLimitOut] = Field(default_factory=list)


class PlanLimitIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    metric: str = Field(max_length=48)
    limit_value: int = Field(ge=-1)
    period: str = Field(default="month", max_length=16)


class PlanCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code: str = Field(min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=255)
    description: str | None = None
    price_minor: int = Field(ge=0)
    currency: str = Field(default="BDT", min_length=3, max_length=3)
    interval: str = Field(default="month", max_length=16)
    trial_days: int = Field(default=0, ge=0, le=365)
    is_public: bool = True
    sort_order: int = 0
    limits: list[PlanLimitIn] = Field(default_factory=list)


class PlanUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=255)
    description: str | None = None
    price_minor: int | None = Field(default=None, ge=0)
    trial_days: int | None = Field(default=None, ge=0, le=365)
    is_public: bool | None = None
    sort_order: int | None = None
    status: str | None = Field(default=None, max_length=16)
    limits: list[PlanLimitIn] | None = None


class SubscriptionOut(AdminModel):
    id: uuid.UUID
    business_id: uuid.UUID
    plan_id: uuid.UUID
    plan_code: str | None = None
    plan_name: str | None = None
    status: str
    mrr_minor: int
    currency: str = "BDT"
    period_start: datetime | None = None
    period_end: datetime | None = None
    trial_end: datetime | None = None
    cancel_at_period_end: bool = False
    pending_plan_id: uuid.UUID | None = None
    pending_plan_code: str | None = None
    discount_percent: int = 0
    coupon_code: str | None = None
    comp_amount_minor: int = 0
    created_at: datetime


class SubscriptionEventOut(AdminModel):
    id: uuid.UUID
    event_type: str
    from_status: str | None = None
    to_status: str | None = None
    reason: str | None = None
    metadata_json: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime


class InvoiceOut(AdminModel):
    id: uuid.UUID
    business_id: uuid.UUID
    subscription_id: uuid.UUID | None = None
    number: str
    status: str
    currency: str
    subtotal_minor: int
    discount_minor: int
    total_minor: int
    period_start: datetime | None = None
    period_end: datetime | None = None
    due_at: datetime | None = None
    paid_at: datetime | None = None
    created_at: datetime


class SubscriptionDetail(SubscriptionOut):
    events: list[SubscriptionEventOut] = Field(default_factory=list)
    invoices: list[InvoiceOut] = Field(default_factory=list)


class PaymentOut(AdminModel):
    id: uuid.UUID
    business_id: uuid.UUID
    invoice_id: uuid.UUID | None = None
    provider: str
    provider_event_id: str
    provider_payment_id: str | None = None
    status: str
    amount_minor: int
    refunded_minor: int = 0
    currency: str
    failure_code: str | None = None
    failure_message: str | None = None
    created_at: datetime


class CouponOut(AdminModel):
    id: uuid.UUID
    code: str
    description: str | None = None
    percent: int
    amount_minor: int
    max_redemptions: int | None = None
    redemption_count: int
    expires_at: datetime | None = None
    status: str


class CouponCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code: str = Field(min_length=1, max_length=64)
    description: str | None = None
    percent: int = Field(default=0, ge=0, le=100)
    amount_minor: int = Field(default=0, ge=0)
    max_redemptions: int | None = Field(default=None, ge=1)
    expires_at: datetime | None = None


class SubscriptionCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    business_id: uuid.UUID
    plan_id: uuid.UUID
    coupon_code: str | None = Field(default=None, max_length=64)
    discount_percent: int = Field(default=0, ge=0, le=100)
    comp_amount_minor: int = Field(default=0, ge=0)


class PlanChange(BaseModel):
    model_config = ConfigDict(extra="forbid")

    plan_id: uuid.UUID
    #: When true the change waits for the end of the current period.
    at_period_end: bool = False


class CouponApply(BaseModel):
    model_config = ConfigDict(extra="forbid")

    coupon_code: str = Field(max_length=64)


class CompGrant(BaseModel):
    model_config = ConfigDict(extra="forbid")

    amount_minor: int = Field(ge=0)


class MarkPaid(BaseModel):
    model_config = ConfigDict(extra="forbid")

    provider: str = Field(default=MANUAL_PROVIDER, max_length=32)
    reference: str | None = Field(default=None, max_length=255)


class RefundRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    amount_minor: int | None = Field(default=None, ge=1)
    reason: str = Field(min_length=10, max_length=2000)


class IssueInvoice(BaseModel):
    """Create an invoice for a subscription's current period."""

    model_config = ConfigDict(extra="forbid")

    subscription_id: uuid.UUID
    due_in_days: int = Field(default=7, ge=0, le=90)


# --------------------------------------------------------------------------
# Plans
# --------------------------------------------------------------------------


async def _plan_limits(session: AsyncSession, plan_id: uuid.UUID) -> list[PlanLimit]:
    return (
        await session.scalars(
            select(PlanLimit).where(PlanLimit.plan_id == plan_id).order_by(PlanLimit.metric)
        )
    ).all()


@router.get("/plans", response_model=list[PlanOut])
async def list_plans(
    principal: AdminPrincipal = Depends(require_permission(Permission.billing_view)),
    session: AsyncSession = Depends(admin_session),
    include_archived: bool = Query(default=False),
) -> list[PlanOut]:
    """Every plan, active ones first."""
    stmt = select(Plan)
    if not include_archived:
        stmt = stmt.where(Plan.status == "active")
    plans = (
        await session.execute(stmt.order_by(Plan.sort_order, Plan.price_minor))
    ).scalars().all()
    return [PlanOut.model_validate(p) for p in plans]


@router.get("/plans/{plan_id}", response_model=PlanDetail)
async def get_plan(
    plan_id: uuid.UUID,
    principal: AdminPrincipal = Depends(require_permission(Permission.billing_view)),
    session: AsyncSession = Depends(admin_session),
) -> PlanDetail:
    """One plan and its limits."""
    plan = await session.get(Plan, plan_id)
    if plan is None:
        raise NotFound(f"No plan with id {plan_id}.")
    limits = await _plan_limits(session, plan.id)
    return PlanDetail(
        **PlanOut.model_validate(plan).model_dump(),
        limits=[PlanLimitOut.model_validate(limit) for limit in limits],
    )


@router.post("/plans", status_code=201)
async def create_plan(
    payload: PlanCreate,
    request: Request,
    principal: AdminPrincipal = Depends(
        require_reason(Permission.billing_plan_manage)
    ),
    session: AsyncSession = Depends(admin_session),
    x_admin_reason: str | None = Header(default=None, alias="X-Admin-Reason"),
) -> dict:
    """Create a plan and its limits."""
    existing = await session.scalar(select(Plan).where(Plan.code == payload.code))
    if existing is not None:
        raise Conflict(f"A plan with code {payload.code!r} already exists.")

    plan = Plan(
        code=payload.code,
        name=payload.name,
        description=payload.description,
        price_minor=payload.price_minor,
        currency=payload.currency.upper(),
        interval=payload.interval,
        trial_days=payload.trial_days,
        status="active",
        is_public=payload.is_public,
        sort_order=payload.sort_order,
    )
    session.add(plan)
    await session.flush()

    for limit in payload.limits:
        session.add(
            PlanLimit(
                plan_id=plan.id,
                metric=limit.metric,
                limit_value=limit.limit_value,
                period=limit.period,
            )
        )

    await record_audit(
        session,
        action=PlatformAuditAction.plan_created,
        target_type="plan",
        target_id=plan.id,
        actor_admin_id=principal.admin_id,
        reason=(x_admin_reason or "").strip(),
        after={"code": plan.code, "price_minor": plan.price_minor, "currency": plan.currency},
        ip_address=client_ip(request),
        user_agent=client_user_agent(request),
    )
    await session.commit()
    return {"id": str(plan.id), "code": plan.code}


@router.patch("/plans/{plan_id}")
async def update_plan(
    plan_id: uuid.UUID,
    payload: PlanUpdate,
    request: Request,
    principal: AdminPrincipal = Depends(
        require_reason(Permission.billing_plan_manage)
    ),
    session: AsyncSession = Depends(admin_session),
    x_admin_reason: str | None = Header(default=None, alias="X-Admin-Reason"),
) -> dict:
    """Edit a plan, including replacing its limits."""
    plan = await session.get(Plan, plan_id)
    if plan is None:
        raise NotFound(f"No plan with id {plan_id}.")

    before = {
        "name": plan.name,
        "price_minor": plan.price_minor,
        "trial_days": plan.trial_days,
        "is_public": plan.is_public,
        "status": plan.status,
    }

    if payload.name is not None:
        plan.name = payload.name
    if payload.description is not None:
        plan.description = payload.description
    if payload.price_minor is not None:
        plan.price_minor = payload.price_minor
    if payload.trial_days is not None:
        plan.trial_days = payload.trial_days
    if payload.is_public is not None:
        plan.is_public = payload.is_public
    if payload.sort_order is not None:
        plan.sort_order = payload.sort_order
    if payload.status is not None:
        plan.status = payload.status

    if payload.limits is not None:
        for existing in await _plan_limits(session, plan.id):
            await session.delete(existing)
        await session.flush()
        for limit in payload.limits:
            session.add(
                PlanLimit(
                    plan_id=plan.id,
                    metric=limit.metric,
                    limit_value=limit.limit_value,
                    period=limit.period,
                )
            )

    after = {
        "name": plan.name,
        "price_minor": plan.price_minor,
        "trial_days": plan.trial_days,
        "is_public": plan.is_public,
        "status": plan.status,
    }

    await record_audit(
        session,
        action=PlatformAuditAction.plan_updated,
        target_type="plan",
        target_id=plan.id,
        actor_admin_id=principal.admin_id,
        reason=(x_admin_reason or "").strip(),
        before=before,
        after=after,
        ip_address=client_ip(request),
        user_agent=client_user_agent(request),
    )
    await session.commit()
    return {"id": str(plan.id), "updated": True}


@router.delete("/plans/{plan_id}")
async def archive_plan(
    plan_id: uuid.UUID,
    request: Request,
    principal: AdminPrincipal = Depends(
        require_reason(Permission.billing_plan_manage)
    ),
    session: AsyncSession = Depends(admin_session),
    x_admin_reason: str | None = Header(default=None, alias="X-Admin-Reason"),
) -> dict:
    """Archive a plan.

    Archiving hides the plan from new subscriptions but leaves existing ones
    running — a plan that is deleted out from under a paying tenant is a
    support incident.
    """
    plan = await session.get(Plan, plan_id)
    if plan is None:
        raise NotFound(f"No plan with id {plan_id}.")

    active = await session.scalar(
        select(func.count())
        .select_from(Subscription)
        .where(
            Subscription.plan_id == plan.id,
            Subscription.status.in_(
                [SubscriptionStatus.active.value, SubscriptionStatus.trialing.value]
            ),
        )
    )
    if active:
        raise Conflict(
            f"This plan still has {active} active subscription(s). "
            "Move them to another plan first."
        )

    plan.status = "archived"
    plan.is_public = False

    await record_audit(
        session,
        action=PlatformAuditAction.plan_archived,
        target_type="plan",
        target_id=plan.id,
        actor_admin_id=principal.admin_id,
        reason=(x_admin_reason or "").strip(),
        before={"status": "active"},
        after={"status": "archived"},
        ip_address=client_ip(request),
        user_agent=client_user_agent(request),
    )
    await session.commit()
    return {"id": str(plan.id), "status": "archived"}


# --------------------------------------------------------------------------
# Subscriptions
# --------------------------------------------------------------------------


async def _subscription_out(
    session: AsyncSession, subscription: Subscription
) -> SubscriptionOut:
    plan = await session.get(Plan, subscription.plan_id)
    pending = (
        await session.get(Plan, subscription.pending_plan_id)
        if subscription.pending_plan_id
        else None
    )
    return SubscriptionOut(
        id=subscription.id,
        business_id=subscription.business_id,
        plan_id=subscription.plan_id,
        plan_code=plan.code if plan else None,
        plan_name=plan.name if plan else None,
        status=subscription.status,
        mrr_minor=subscription.mrr_minor,
        currency=plan.currency if plan else "BDT",
        period_start=subscription.period_start,
        period_end=subscription.period_end,
        trial_end=subscription.trial_end,
        cancel_at_period_end=subscription.cancel_at_period_end,
        pending_plan_id=subscription.pending_plan_id,
        pending_plan_code=pending.code if pending else None,
        discount_percent=subscription.discount_percent,
        coupon_code=subscription.coupon_code,
        comp_amount_minor=subscription.comp_amount_minor,
        created_at=subscription.created_at,
    )


@router.get("/subscriptions", response_model=list[SubscriptionOut])
async def list_subscriptions(
    principal: AdminPrincipal = Depends(require_permission(Permission.billing_view)),
    session: AsyncSession = Depends(admin_session),
    status: str | None = Query(default=None, max_length=24),
    business_id: uuid.UUID | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=100),
) -> list[SubscriptionOut]:
    """Subscriptions, newest first."""
    stmt = select(Subscription)
    if status:
        stmt = stmt.where(Subscription.status == status)
    if business_id is not None:
        stmt = stmt.where(Subscription.business_id == business_id)
    subs = (
        await session.execute(stmt.order_by(Subscription.created_at.desc()).limit(limit))
    ).scalars().all()
    return [await _subscription_out(session, s) for s in subs]


@router.get("/subscriptions/{subscription_id}", response_model=SubscriptionDetail)
async def get_subscription(
    subscription_id: uuid.UUID,
    principal: AdminPrincipal = Depends(require_permission(Permission.billing_view)),
    session: AsyncSession = Depends(admin_session),
) -> SubscriptionDetail:
    """One subscription, with its state history and invoices."""
    subscription = await session.get(Subscription, subscription_id)
    if subscription is None:
        raise NotFound(f"No subscription with id {subscription_id}.")

    events = (
        await session.execute(
            select(SubscriptionEvent)
            .where(SubscriptionEvent.subscription_id == subscription_id)
            .order_by(SubscriptionEvent.created_at.desc())
            .limit(100)
        )
    ).scalars().all()

    invoices = (
        await session.execute(
            select(Invoice)
            .where(Invoice.subscription_id == subscription_id)
            .order_by(Invoice.created_at.desc())
            .limit(50)
        )
    ).scalars().all()

    base = await _subscription_out(session, subscription)
    return SubscriptionDetail(
        **base.model_dump(),
        events=[SubscriptionEventOut.model_validate(e) for e in events],
        invoices=[InvoiceOut.model_validate(i) for i in invoices],
    )


@router.post("/subscriptions", status_code=201)
async def create_subscription_endpoint(
    payload: SubscriptionCreate,
    request: Request,
    principal: AdminPrincipal = Depends(
        require_reason(Permission.billing_subscription_manage)
    ),
    session: AsyncSession = Depends(admin_session),
    x_admin_reason: str | None = Header(default=None, alias="X-Admin-Reason"),
) -> dict:
    """Start a subscription for a tenant."""
    plan = await session.get(Plan, payload.plan_id)
    if plan is None:
        raise NotFound(f"No plan with id {payload.plan_id}.")

    existing = await session.scalar(
        select(Subscription).where(Subscription.business_id == payload.business_id)
    )
    if existing is not None:
        raise Conflict("This business already has a subscription.")

    discount_percent = payload.discount_percent
    if payload.coupon_code:
        coupon = await session.scalar(
            select(Coupon).where(Coupon.code == payload.coupon_code.upper())
        )
        if coupon is None:
            raise NotFound(f"No coupon with code {payload.coupon_code!r}.")
        if discount_percent == 0:
            discount_percent = coupon.percent

    subscription = await create_subscription(
        session, business_id=payload.business_id, plan=plan
    )
    subscription.discount_percent = discount_percent
    subscription.coupon_code = payload.coupon_code.upper() if payload.coupon_code else None
    subscription.comp_amount_minor = payload.comp_amount_minor

    await record_audit(
        session,
        action=PlatformAuditAction.subscription_created,
        target_type="subscription",
        target_id=subscription.id,
        actor_admin_id=principal.admin_id,
        business_id=payload.business_id,
        reason=(x_admin_reason or "").strip(),
        after={
            "plan_code": plan.code,
            "status": subscription.status,
            "mrr_minor": subscription.mrr_minor,
        },
        ip_address=client_ip(request),
        user_agent=client_user_agent(request),
    )
    await session.commit()
    return {"id": str(subscription.id), "status": subscription.status}


@router.post("/subscriptions/{subscription_id}/change-plan")
async def change_plan(
    subscription_id: uuid.UUID,
    payload: PlanChange,
    request: Request,
    principal: AdminPrincipal = Depends(
        require_reason(Permission.billing_subscription_manage)
    ),
    session: AsyncSession = Depends(admin_session),
    x_admin_reason: str | None = Header(default=None, alias="X-Admin-Reason"),
) -> dict:
    """Change a tenant's plan, now or at the end of the period."""
    subscription = await session.get(Subscription, subscription_id)
    if subscription is None:
        raise NotFound(f"No subscription with id {subscription_id}.")

    new_plan = await session.get(Plan, payload.plan_id)
    if new_plan is None:
        raise NotFound(f"No plan with id {payload.plan_id}.")
    if new_plan.id == subscription.plan_id:
        raise Conflict("The tenant is already on that plan.")

    reason = (x_admin_reason or "").strip()

    if payload.at_period_end:
        await change_plan_at_period_end(
            session, subscription=subscription, new_plan=new_plan
        )
        await record_audit(
            session,
            action=PlatformAuditAction.subscription_downgraded,
            target_type="subscription",
            target_id=subscription.id,
            actor_admin_id=principal.admin_id,
            business_id=subscription.business_id,
            reason=reason,
            metadata={
                "to_plan": new_plan.code,
                "effective_at": (
                    subscription.period_end.isoformat() if subscription.period_end else None
                ),
                "scheduled": True,
            },
            ip_address=client_ip(request),
            user_agent=client_user_agent(request),
        )
        await session.commit()
        return {
            "id": str(subscription.id),
            "scheduled_for": (
                subscription.period_end.isoformat() if subscription.period_end else None
            ),
            "pending_plan": new_plan.code,
        }

    proration = await change_plan_now(
        session, subscription=subscription, new_plan=new_plan
    )
    await record_audit(
        session,
        action=(
            PlatformAuditAction.subscription_upgraded
            if proration.net_minor >= 0
            else PlatformAuditAction.subscription_downgraded
        ),
        target_type="subscription",
        target_id=subscription.id,
        actor_admin_id=principal.admin_id,
        business_id=subscription.business_id,
        reason=reason,
        metadata={
            "from_plan": proration.old_plan_code,
            "to_plan": proration.new_plan_code,
            "credit_minor": proration.credit_minor,
            "charge_minor": proration.charge_minor,
            "net_minor": proration.net_minor,
            "currency": proration.currency,
        },
        ip_address=client_ip(request),
        user_agent=client_user_agent(request),
    )
    await session.commit()
    return {
        "id": str(subscription.id),
        "plan": new_plan.code,
        "credit_minor": proration.credit_minor,
        "charge_minor": proration.charge_minor,
        "net_minor": proration.net_minor,
        "currency": proration.currency,
    }


@router.post("/subscriptions/{subscription_id}/pause")
async def pause_subscription(
    subscription_id: uuid.UUID,
    request: Request,
    principal: AdminPrincipal = Depends(
        require_reason(Permission.billing_subscription_manage)
    ),
    session: AsyncSession = Depends(admin_session),
    x_admin_reason: str | None = Header(default=None, alias="X-Admin-Reason"),
) -> dict:
    """Pause a subscription. The tenant keeps its data but loses access."""
    subscription = await session.get(Subscription, subscription_id)
    if subscription is None:
        raise NotFound(f"No subscription with id {subscription_id}.")
    if subscription.status == SubscriptionStatus.paused.value:
        raise Conflict("This subscription is already paused.")

    await set_status(
        session,
        subscription,
        SubscriptionStatus.paused.value,
        reason=(x_admin_reason or "").strip() or "Paused by a platform admin",
    )
    await record_audit(
        session,
        action=PlatformAuditAction.subscription_paused,
        target_type="subscription",
        target_id=subscription.id,
        actor_admin_id=principal.admin_id,
        business_id=subscription.business_id,
        reason=(x_admin_reason or "").strip(),
        ip_address=client_ip(request),
        user_agent=client_user_agent(request),
    )
    await session.commit()
    return {"id": str(subscription.id), "status": subscription.status}


@router.post("/subscriptions/{subscription_id}/resume")
async def resume_subscription(
    subscription_id: uuid.UUID,
    request: Request,
    principal: AdminPrincipal = Depends(
        require_reason(Permission.billing_subscription_manage)
    ),
    session: AsyncSession = Depends(admin_session),
    x_admin_reason: str | None = Header(default=None, alias="X-Admin-Reason"),
) -> dict:
    """Resume a paused subscription."""
    subscription = await session.get(Subscription, subscription_id)
    if subscription is None:
        raise NotFound(f"No subscription with id {subscription_id}.")
    if subscription.status != SubscriptionStatus.paused.value:
        raise Conflict("This subscription is not paused.")

    await set_status(
        session,
        subscription,
        SubscriptionStatus.active.value,
        reason=(x_admin_reason or "").strip() or "Resumed by a platform admin",
    )
    await record_audit(
        session,
        action=PlatformAuditAction.subscription_resumed,
        target_type="subscription",
        target_id=subscription.id,
        actor_admin_id=principal.admin_id,
        business_id=subscription.business_id,
        reason=(x_admin_reason or "").strip(),
        ip_address=client_ip(request),
        user_agent=client_user_agent(request),
    )
    await session.commit()
    return {"id": str(subscription.id), "status": subscription.status}


@router.post("/subscriptions/{subscription_id}/cancel")
async def cancel_subscription(
    subscription_id: uuid.UUID,
    request: Request,
    principal: AdminPrincipal = Depends(
        require_reason(Permission.billing_subscription_manage)
    ),
    session: AsyncSession = Depends(admin_session),
    at_period_end: bool = Query(default=False),
    x_admin_reason: str | None = Header(default=None, alias="X-Admin-Reason"),
) -> dict:
    """Cancel a subscription.

    ``at_period_end`` keeps the tenant live until the period it has paid for
    runs out; otherwise it ends immediately.
    """
    subscription = await session.get(Subscription, subscription_id)
    if subscription is None:
        raise NotFound(f"No subscription with id {subscription_id}.")

    reason = (x_admin_reason or "").strip()

    if at_period_end:
        subscription.cancel_at_period_end = True
        await set_status(
            session,
            subscription,
            subscription.status,
            reason=reason or "Cancellation scheduled for period end",
            event_type="subscription.cancel_scheduled",
        )
    else:
        subscription.cancel_at_period_end = False
        subscription.canceled_at = datetime.now(UTC)
        await set_status(
            session,
            subscription,
            SubscriptionStatus.canceled.value,
            reason=reason or "Canceled by a platform admin",
        )

    await record_audit(
        session,
        action=PlatformAuditAction.subscription_canceled,
        target_type="subscription",
        target_id=subscription.id,
        actor_admin_id=principal.admin_id,
        business_id=subscription.business_id,
        reason=reason,
        metadata={"at_period_end": at_period_end},
        ip_address=client_ip(request),
        user_agent=client_user_agent(request),
    )
    await session.commit()
    return {"id": str(subscription.id), "status": subscription.status}


@router.post("/subscriptions/{subscription_id}/reactivate")
async def reactivate_subscription(
    subscription_id: uuid.UUID,
    request: Request,
    principal: AdminPrincipal = Depends(
        require_reason(Permission.billing_subscription_manage)
    ),
    session: AsyncSession = Depends(admin_session),
    x_admin_reason: str | None = Header(default=None, alias="X-Admin-Reason"),
) -> dict:
    """Bring a canceled subscription back."""
    subscription = await session.get(Subscription, subscription_id)
    if subscription is None:
        raise NotFound(f"No subscription with id {subscription_id}.")
    if subscription.status not in (
        SubscriptionStatus.canceled.value,
        SubscriptionStatus.expired.value,
    ):
        raise Conflict("This subscription is not canceled.")

    subscription.canceled_at = None
    subscription.cancel_at_period_end = False
    await set_status(
        session,
        subscription,
        SubscriptionStatus.active.value,
        reason=(x_admin_reason or "").strip() or "Reactivated by a platform admin",
    )
    await record_audit(
        session,
        action=PlatformAuditAction.subscription_reactivated,
        target_type="subscription",
        target_id=subscription.id,
        actor_admin_id=principal.admin_id,
        business_id=subscription.business_id,
        reason=(x_admin_reason or "").strip(),
        ip_address=client_ip(request),
        user_agent=client_user_agent(request),
    )
    await session.commit()
    return {"id": str(subscription.id), "status": subscription.status}


@router.post("/subscriptions/{subscription_id}/extend-trial")
async def extend_trial(
    subscription_id: uuid.UUID,
    request: Request,
    principal: AdminPrincipal = Depends(
        require_reason(Permission.billing_subscription_manage)
    ),
    session: AsyncSession = Depends(admin_session),
    days: int = Query(..., ge=1, le=90),
    x_admin_reason: str | None = Header(default=None, alias="X-Admin-Reason"),
) -> dict:
    """Extend a trial by a number of days."""
    subscription = await session.get(Subscription, subscription_id)
    if subscription is None:
        raise NotFound(f"No subscription with id {subscription_id}.")
    if subscription.trial_end is None:
        raise Conflict("This subscription is not on trial.")

    subscription.trial_end = subscription.trial_end + timedelta(days=days)

    await record_audit(
        session,
        action=PlatformAuditAction.subscription_trial_extended,
        target_type="subscription",
        target_id=subscription.id,
        actor_admin_id=principal.admin_id,
        business_id=subscription.business_id,
        reason=(x_admin_reason or "").strip(),
        metadata={
            "days": days,
            "trial_end": subscription.trial_end.isoformat(),
        },
        ip_address=client_ip(request),
        user_agent=client_user_agent(request),
    )
    await session.commit()
    return {"id": str(subscription.id), "trial_end": subscription.trial_end.isoformat()}


@router.post("/subscriptions/{subscription_id}/coupon")
async def apply_coupon(
    subscription_id: uuid.UUID,
    payload: CouponApply,
    request: Request,
    principal: AdminPrincipal = Depends(
        require_reason(Permission.billing_coupon_manage)
    ),
    session: AsyncSession = Depends(admin_session),
    x_admin_reason: str | None = Header(default=None, alias="X-Admin-Reason"),
) -> dict:
    """Apply a coupon to a subscription."""
    subscription = await session.get(Subscription, subscription_id)
    if subscription is None:
        raise NotFound(f"No subscription with id {subscription_id}.")

    coupon = await session.scalar(
        select(Coupon).where(Coupon.code == payload.coupon_code.upper())
    )
    if coupon is None:
        raise NotFound(f"No coupon with code {payload.coupon_code!r}.")
    if coupon.status != "active":
        raise Conflict("That coupon is not active.")
    if coupon.expires_at is not None and coupon.expires_at < datetime.now(UTC):
        raise Conflict("That coupon has expired.")
    if (
        coupon.max_redemptions is not None
        and coupon.redemption_count >= coupon.max_redemptions
    ):
        raise Conflict("That coupon has reached its redemption limit.")

    subscription.coupon_code = coupon.code
    subscription.discount_percent = coupon.percent
    coupon.redemption_count += 1

    await record_audit(
        session,
        action=PlatformAuditAction.coupon_applied,
        target_type="subscription",
        target_id=subscription.id,
        actor_admin_id=principal.admin_id,
        business_id=subscription.business_id,
        reason=(x_admin_reason or "").strip(),
        metadata={"coupon_code": coupon.code, "percent": coupon.percent},
        ip_address=client_ip(request),
        user_agent=client_user_agent(request),
    )
    await session.commit()
    return {
        "id": str(subscription.id),
        "coupon_code": coupon.code,
        "discount_percent": subscription.discount_percent,
    }


@router.delete("/subscriptions/{subscription_id}/coupon")
async def remove_coupon(
    subscription_id: uuid.UUID,
    request: Request,
    principal: AdminPrincipal = Depends(
        require_reason(Permission.billing_coupon_manage)
    ),
    session: AsyncSession = Depends(admin_session),
    x_admin_reason: str | None = Header(default=None, alias="X-Admin-Reason"),
) -> dict:
    """Remove a coupon from a subscription."""
    subscription = await session.get(Subscription, subscription_id)
    if subscription is None:
        raise NotFound(f"No subscription with id {subscription_id}.")
    if subscription.coupon_code is None:
        raise Conflict("This subscription has no coupon.")

    before = subscription.coupon_code
    subscription.coupon_code = None
    subscription.discount_percent = 0

    await record_audit(
        session,
        action=PlatformAuditAction.coupon_removed,
        target_type="subscription",
        target_id=subscription.id,
        actor_admin_id=principal.admin_id,
        business_id=subscription.business_id,
        reason=(x_admin_reason or "").strip(),
        before={"coupon_code": before},
        after={"coupon_code": None},
        ip_address=client_ip(request),
        user_agent=client_user_agent(request),
    )
    await session.commit()
    return {"id": str(subscription.id), "coupon_code": None}


@router.post("/subscriptions/{subscription_id}/comp")
async def grant_comp(
    subscription_id: uuid.UUID,
    payload: CompGrant,
    request: Request,
    principal: AdminPrincipal = Depends(
        require_reason(Permission.billing_subscription_manage)
    ),
    session: AsyncSession = Depends(admin_session),
    x_admin_reason: str | None = Header(default=None, alias="X-Admin-Reason"),
) -> dict:
    """Grant a complimentary credit against a subscription."""
    subscription = await session.get(Subscription, subscription_id)
    if subscription is None:
        raise NotFound(f"No subscription with id {subscription_id}.")

    before = subscription.comp_amount_minor
    subscription.comp_amount_minor += payload.amount_minor

    await record_audit(
        session,
        action=PlatformAuditAction.comp_granted,
        target_type="subscription",
        target_id=subscription.id,
        actor_admin_id=principal.admin_id,
        business_id=subscription.business_id,
        reason=(x_admin_reason or "").strip(),
        before={"comp_amount_minor": before},
        after={"comp_amount_minor": subscription.comp_amount_minor},
        ip_address=client_ip(request),
        user_agent=client_user_agent(request),
    )
    await session.commit()
    return {"id": str(subscription.id), "comp_amount_minor": subscription.comp_amount_minor}


@router.delete("/subscriptions/{subscription_id}/comp")
async def remove_comp(
    subscription_id: uuid.UUID,
    request: Request,
    principal: AdminPrincipal = Depends(
        require_reason(Permission.billing_subscription_manage)
    ),
    session: AsyncSession = Depends(admin_session),
    x_admin_reason: str | None = Header(default=None, alias="X-Admin-Reason"),
) -> dict:
    """Remove a complimentary credit."""
    subscription = await session.get(Subscription, subscription_id)
    if subscription is None:
        raise NotFound(f"No subscription with id {subscription_id}.")
    if subscription.comp_amount_minor == 0:
        raise Conflict("This subscription has no credit.")

    before = subscription.comp_amount_minor
    subscription.comp_amount_minor = 0

    await record_audit(
        session,
        action=PlatformAuditAction.comp_removed,
        target_type="subscription",
        target_id=subscription.id,
        actor_admin_id=principal.admin_id,
        business_id=subscription.business_id,
        reason=(x_admin_reason or "").strip(),
        before={"comp_amount_minor": before},
        after={"comp_amount_minor": 0},
        ip_address=client_ip(request),
        user_agent=client_user_agent(request),
    )
    await session.commit()
    return {"id": str(subscription.id), "comp_amount_minor": 0}


# --------------------------------------------------------------------------
# Invoices and payments
# --------------------------------------------------------------------------


@router.get("/invoices", response_model=list[InvoiceOut])
async def list_invoices(
    principal: AdminPrincipal = Depends(require_permission(Permission.billing_view)),
    session: AsyncSession = Depends(admin_session),
    business_id: uuid.UUID | None = Query(default=None),
    status: str | None = Query(default=None, max_length=24),
    limit: int = Query(default=50, ge=1, le=100),
) -> list[InvoiceOut]:
    """Invoices, newest first."""
    stmt = select(Invoice)
    if business_id is not None:
        stmt = stmt.where(Invoice.business_id == business_id)
    if status:
        stmt = stmt.where(Invoice.status == status)
    invoices = (
        await session.execute(stmt.order_by(Invoice.created_at.desc()).limit(limit))
    ).scalars().all()
    return [InvoiceOut.model_validate(i) for i in invoices]


@router.get("/invoices/{invoice_id}", response_model=InvoiceOut)
async def get_invoice(
    invoice_id: uuid.UUID,
    principal: AdminPrincipal = Depends(require_permission(Permission.billing_view)),
    session: AsyncSession = Depends(admin_session),
) -> InvoiceOut:
    """One invoice."""
    invoice = await session.get(Invoice, invoice_id)
    if invoice is None:
        raise NotFound(f"No invoice with id {invoice_id}.")
    return InvoiceOut.model_validate(invoice)


@router.post("/invoices", status_code=201)
async def issue_invoice(
    payload: IssueInvoice,
    request: Request,
    principal: AdminPrincipal = Depends(
        require_reason(Permission.billing_invoice_manage)
    ),
    session: AsyncSession = Depends(admin_session),
    x_admin_reason: str | None = Header(default=None, alias="X-Admin-Reason"),
) -> dict:
    """Raise an invoice for a subscription's current period."""
    subscription = await session.get(Subscription, payload.subscription_id)
    if subscription is None:
        raise NotFound(f"No subscription with id {payload.subscription_id}.")

    plan = await session.get(Plan, subscription.plan_id)
    if plan is None:
        raise NotFound("The subscription's plan no longer exists.")

    now = datetime.now(UTC)
    period_start = subscription.period_start or now
    period_end = subscription.period_end or (period_start + timedelta(days=30))

    # The discount a coupon gives is a percentage of the plan price; the comp
    # is a flat credit. Both reduce the amount owed.
    discount_minor = 0
    if subscription.discount_percent > 0:
        discount_minor = plan.price_minor * subscription.discount_percent // 100

    invoice = await create_invoice(
        session,
        subscription=subscription,
        plan=plan,
        period_start=period_start,
        period_end=period_end,
        discount_minor=discount_minor,
        comp_minor=subscription.comp_amount_minor,
        due_at=now + timedelta(days=payload.due_in_days),
    )

    await record_audit(
        session,
        action=PlatformAuditAction.invoice_created,
        target_type="invoice",
        target_id=invoice.id,
        actor_admin_id=principal.admin_id,
        business_id=invoice.business_id,
        reason=(x_admin_reason or "").strip(),
        metadata={
            "number": invoice.number,
            "total_minor": invoice.total_minor,
            "currency": invoice.currency,
        },
        ip_address=client_ip(request),
        user_agent=client_user_agent(request),
    )
    await session.commit()
    return {
        "id": str(invoice.id),
        "number": invoice.number,
        "status": invoice.status,
        "total_minor": invoice.total_minor,
        "currency": invoice.currency,
    }


@router.post("/invoices/{invoice_id}/mark-paid")
async def mark_invoice_paid(
    invoice_id: uuid.UUID,
    payload: MarkPaid,
    request: Request,
    principal: AdminPrincipal = Depends(
        require_reason(Permission.billing_invoice_manage)
    ),
    session: AsyncSession = Depends(admin_session),
    x_admin_reason: str | None = Header(default=None, alias="X-Admin-Reason"),
) -> dict:
    """Mark an invoice paid by hand.

    This is how a bank transfer or a cash payment gets recorded. It creates a
    payment row with a manual provider so the money still shows up in the
    payments list and the reconciliation still adds up.
    """
    invoice = await session.get(Invoice, invoice_id)
    if invoice is None:
        raise NotFound(f"No invoice with id {invoice_id}.")
    if invoice.status == InvoiceStatus.paid.value:
        raise Conflict("This invoice is already paid.")

    payment, created = await record_payment(
        session,
        business_id=invoice.business_id,
        invoice_id=invoice.id,
        subscription_id=invoice.subscription_id,
        provider=payload.provider,
        provider_event_id=payload.reference or f"manual-{invoice.id}",
        status=PaymentStatus.succeeded.value,
        amount_minor=invoice.total_minor,
        currency=invoice.currency,
    )

    if created:
        await apply_payment_outcome(
            session, payment=payment, status=PaymentStatus.succeeded.value
        )

    await record_audit(
        session,
        action=PlatformAuditAction.invoice_marked_paid,
        target_type="invoice",
        target_id=invoice.id,
        actor_admin_id=principal.admin_id,
        business_id=invoice.business_id,
        reason=(x_admin_reason or "").strip(),
        metadata={
            "amount_minor": invoice.total_minor,
            "currency": invoice.currency,
            "provider": payload.provider,
            "reference": payload.reference,
        },
        ip_address=client_ip(request),
        user_agent=client_user_agent(request),
    )
    await session.commit()
    subscription = (
        await session.get(Subscription, invoice.subscription_id)
        if invoice.subscription_id
        else None
    )
    return {
        "id": str(invoice.id),
        "status": invoice.status,
        "payment_id": str(payment.id),
        "payment_created": created,
        "subscription_status": subscription.status if subscription else None,
    }


@router.post("/invoices/{invoice_id}/void")
async def void_invoice(
    invoice_id: uuid.UUID,
    request: Request,
    principal: AdminPrincipal = Depends(
        require_reason(Permission.billing_invoice_manage)
    ),
    session: AsyncSession = Depends(admin_session),
    x_admin_reason: str | None = Header(default=None, alias="X-Admin-Reason"),
) -> dict:
    """Void an invoice that should never have been issued."""
    invoice = await session.get(Invoice, invoice_id)
    if invoice is None:
        raise NotFound(f"No invoice with id {invoice_id}.")
    if invoice.status == InvoiceStatus.paid.value:
        raise Conflict("A paid invoice cannot be voided. Refund it instead.")

    before = invoice.status
    invoice.status = InvoiceStatus.void.value

    await record_audit(
        session,
        action=PlatformAuditAction.invoice_voided,
        target_type="invoice",
        target_id=invoice.id,
        actor_admin_id=principal.admin_id,
        business_id=invoice.business_id,
        reason=(x_admin_reason or "").strip(),
        before={"status": before},
        after={"status": InvoiceStatus.void.value},
        ip_address=client_ip(request),
        user_agent=client_user_agent(request),
    )
    await session.commit()
    return {"id": str(invoice.id), "status": invoice.status}


@router.get("/payments", response_model=list[PaymentOut])
async def list_payments(
    principal: AdminPrincipal = Depends(require_permission(Permission.billing_view)),
    session: AsyncSession = Depends(admin_session),
    business_id: uuid.UUID | None = Query(default=None),
    status: str | None = Query(default=None, max_length=24),
    provider: str | None = Query(default=None, max_length=32),
    limit: int = Query(default=50, ge=1, le=100),
) -> list[PaymentOut]:
    """Payments, newest first."""
    stmt = select(Payment)
    if business_id is not None:
        stmt = stmt.where(Payment.business_id == business_id)
    if status:
        stmt = stmt.where(Payment.status == status)
    if provider:
        stmt = stmt.where(Payment.provider == provider)
    payments = (
        await session.execute(stmt.order_by(Payment.created_at.desc()).limit(limit))
    ).scalars().all()
    return [PaymentOut.model_validate(p) for p in payments]


@router.post("/payments/{payment_id}/refund")
async def refund_payment(
    payment_id: uuid.UUID,
    payload: RefundRequest,
    request: Request,
    principal: AdminPrincipal = Depends(
        require_all(
            require_permission(Permission.billing_refund),
            require_reason(Permission.billing_refund),
            require_reauth(Permission.billing_refund),
        )
    ),
    session: AsyncSession = Depends(admin_session),
    x_admin_reason: str | None = Header(default=None, alias="X-Admin-Reason"),
) -> dict:
    """Refund a payment, in full or in part."""
    payment = await session.get(Payment, payment_id)
    if payment is None:
        raise NotFound(f"No payment with id {payment_id}.")
    if payment.status != PaymentStatus.succeeded.value:
        raise Conflict("Only a successful payment can be refunded.")

    already_refunded = payment.refunded_minor
    refundable = payment.amount_minor - already_refunded
    if refundable <= 0:
        raise Conflict("This payment has already been refunded in full.")

    amount = payload.amount_minor or refundable
    if amount > refundable:
        raise BadRequest(
            f"The refund is larger than the remaining refundable amount "
            f"({refundable} {payment.currency})."
        )

    # A payment recorded by hand — a bank transfer, a cash payment — was never
    # charged through a gateway, so there is nothing to call. The refund is
    # recorded as a book-keeping entry and the money is returned out of band.
    provider_reference = f"manual-{payment.id}"
    try:
        provider = get_provider(payment.provider)
        result = await provider.refund(
            provider_payment_id=payment.provider_payment_id or payment.id,
            amount_minor=amount,
            reason=payload.reason,
        )
        provider_reference = result.provider_refund_id
    except PaymentProviderError as exc:
        if payment.provider != MANUAL_PROVIDER:
            raise BadRequest(f"The payment provider refused the refund: {exc}") from exc

    payment.refunded_minor = already_refunded + amount
    if payment.refunded_minor >= payment.amount_minor:
        payment.status = PaymentStatus.refunded.value

    if payment.invoice_id is not None:
        invoice = await session.get(Invoice, payment.invoice_id)
        if invoice is not None and payment.status == PaymentStatus.refunded.value:
            # A fully refunded invoice is void: it is no longer collectable.
            invoice.status = InvoiceStatus.void.value
            invoice.paid_at = None

    await record_audit(
        session,
        action=PlatformAuditAction.payment_refunded,
        target_type="payment",
        target_id=payment.id,
        actor_admin_id=principal.admin_id,
        business_id=payment.business_id,
        reason=payload.reason,
        metadata={
            "amount_minor": amount,
            "refunded_minor": payment.refunded_minor,
            "original_minor": payment.amount_minor,
            "currency": payment.currency,
            "provider": payment.provider,
            "provider_reference": provider_reference,
        },
        ip_address=client_ip(request),
        user_agent=client_user_agent(request),
    )
    await session.commit()
    return {
        "id": str(payment.id),
        "status": payment.status,
        "refunded_minor": payment.refunded_minor,
        "reference": provider_reference,
    }


# --------------------------------------------------------------------------
# Coupons
# --------------------------------------------------------------------------


@router.get("/coupons", response_model=list[CouponOut])
async def list_coupons(
    principal: AdminPrincipal = Depends(require_permission(Permission.billing_view)),
    session: AsyncSession = Depends(admin_session),
    status: str | None = Query(default=None, max_length=16),
) -> list[CouponOut]:
    """Every coupon."""
    stmt = select(Coupon)
    if status:
        stmt = stmt.where(Coupon.status == status)
    coupons = (await session.execute(stmt.order_by(Coupon.created_at.desc()))).scalars().all()
    return [CouponOut.model_validate(c) for c in coupons]


@router.post("/coupons", status_code=201)
async def create_coupon(
    payload: CouponCreate,
    request: Request,
    principal: AdminPrincipal = Depends(
        require_reason(Permission.billing_coupon_manage)
    ),
    session: AsyncSession = Depends(admin_session),
    x_admin_reason: str | None = Header(default=None, alias="X-Admin-Reason"),
) -> dict:
    """Create a coupon."""
    code = payload.code.upper()
    existing = await session.scalar(select(Coupon).where(Coupon.code == code))
    if existing is not None:
        raise Conflict(f"A coupon with code {code!r} already exists.")

    coupon = Coupon(
        code=code,
        description=payload.description,
        percent=payload.percent,
        amount_minor=payload.amount_minor,
        max_redemptions=payload.max_redemptions,
        expires_at=payload.expires_at,
        status="active",
    )
    session.add(coupon)

    await record_audit(
        session,
        action=PlatformAuditAction.plan_updated,
        target_type="coupon",
        target_id=coupon.id,
        actor_admin_id=principal.admin_id,
        reason=(x_admin_reason or "").strip(),
        after={"code": coupon.code, "percent": coupon.percent},
        ip_address=client_ip(request),
        user_agent=client_user_agent(request),
    )
    await session.commit()
    return {"id": str(coupon.id), "code": coupon.code}


# --------------------------------------------------------------------------
# Webhooks
# --------------------------------------------------------------------------


@router.post("/webhooks/{provider}")
async def payment_webhook(
    provider: str,
    request: Request,
    session: AsyncSession = Depends(admin_session),
) -> dict:
    """Receive a payment provider webhook.

    The signature is verified before anything is trusted, and the provider's
    event id is the idempotency key: the same event delivered twice creates
    one payment (AD-T04).

    A webhook carries no business id of its own — the provider names an
    invoice, and the invoice names the tenant. A provider that sends neither
    is rejected, because a payment that cannot be attributed to a tenant is
    worse than no payment at all.
    """
    body = await request.body()
    signature = request.headers.get("x-signature") or request.headers.get("x-hub-signature")
    settings = get_settings()

    try:
        adapter = get_provider(provider)
        event = adapter.verify_webhook(
            body=body,
            signature=signature or "",
            secret=settings.payment_webhook_secret_value,
        )
    except PaymentProviderError as exc:
        await _record_rejected_webhook(
            session,
            provider=provider,
            error=str(exc),
            request=request,
        )
        await session.commit()
        raise BadRequest(f"The webhook signature is not valid: {exc}") from exc

    invoice_id = _uuid_or_none(event.raw.get("invoice_id"))
    subscription_id = _uuid_or_none(event.raw.get("subscription_id"))
    business_id = _uuid_or_none(event.raw.get("business_id"))

    invoice = await session.get(Invoice, invoice_id) if invoice_id else None
    if invoice is not None:
        business_id = invoice.business_id
        subscription_id = invoice.subscription_id
    elif business_id is None:
        await _record_rejected_webhook(
            session,
            provider=provider,
            event_id=event.event_id,
            error="The webhook names no invoice and no business.",
            request=request,
        )
        await session.commit()
        raise BadRequest("The webhook event does not name a business.")

    payment, created = await record_payment(
        session,
        business_id=business_id,
        invoice_id=invoice.id if invoice else None,
        subscription_id=subscription_id,
        provider=provider,
        provider_event_id=event.event_id,
        status=event.status,
        amount_minor=event.amount_minor,
        currency=event.currency,
        provider_payment_id=event.provider_payment_id,
        failure_code=event.failure_code,
        failure_message=event.failure_message,
    )

    if created:
        await apply_payment_outcome(
            session, payment=payment, status=event.status, reason="Payment webhook"
        )
        await record_audit(
            session,
            action=(
                PlatformAuditAction.payment_succeeded
                if event.status == PaymentStatus.succeeded.value
                else PlatformAuditAction.payment_failed
            ),
            target_type="payment",
            target_id=payment.id,
            actor_admin_id=None,
            business_id=business_id,
            metadata={
                "provider": provider,
                "event_id": event.event_id,
                "amount_minor": event.amount_minor,
                "currency": event.currency,
            },
            ip_address=client_ip(request),
            user_agent=client_user_agent(request),
        )

    await _record_rejected_webhook(
        session,
        provider=provider,
        event_id=event.event_id,
        business_id=business_id,
        error=None,
        request=request,
        outcome="processed" if created else "duplicate",
        signature_valid=True,
        event_type=event.event_type,
    )
    await session.commit()
    return {"received": True, "payment_id": str(payment.id), "created": created}


def _uuid_or_none(value: Any) -> uuid.UUID | None:
    """Parse a UUID out of a webhook payload, tolerating junk."""
    if value is None:
        return None
    try:
        return uuid.UUID(str(value))
    except (ValueError, AttributeError, TypeError):
        return None


async def _record_rejected_webhook(
    session: AsyncSession,
    *,
    provider: str,
    error: str | None,
    request: Request,
    event_id: str | None = None,
    business_id: uuid.UUID | None = None,
    outcome: str = "signature_failed",
    signature_valid: bool = False,
    event_type: str | None = None,
) -> None:
    """Keep a receipt of every inbound webhook, accepted or not.

    The provider will not tell us which events it sent and which we dropped,
    so the portal has to remember for itself.
    """
    session.add(
        WebhookReceipt(
            business_id=business_id,
            provider=provider,
            event_id=event_id,
            event_type=event_type,
            outcome=outcome,
            signature_valid=signature_valid,
            error_message=error,
            ip_address=client_ip(request),
        )
    )
