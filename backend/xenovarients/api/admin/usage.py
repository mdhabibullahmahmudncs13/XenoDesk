"""Platform admin: usage, limits and entitlements.

**Two ways to read a tenant's allowance.** The *entitlement* view is what the
tenant's own application asks for: may this business use this feature, and how
much of this limit is left? The *usage* view is what an operator asks for:
which tenants are close to their limits, and who is over?

**Warnings at 80% and 100%.** A tenant that hits 80% of a limit will hit the
ceiling before anyone notices, so the usage list flags anything past 80%. At
100% the entitlement is exhausted and the tenant is effectively blocked.

**Overrides beat the plan.** A per-tenant override raises or lowers one limit
for one tenant, and takes precedence over the plan. It always carries a reason,
because it is a departure from what the customer paid for (AD-T10).
"""

import uuid
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, Header, Query, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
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
from xenovarients.api.errors import BadRequest, NotFound
from xenovarients.models.platform_admin import (
    AiCostCap,
    Feature,
    LimitOverride,
    LimitPeriod,
    Metric,
    UsageCounter,
)
from xenovarients.platform.admin.audit import PlatformAuditAction
from xenovarients.platform.admin.audit import record as record_audit
from xenovarients.platform.admin.entitlements import (
    UNLIMITED,
    all_entitlements,
    current_period_key,
    remaining,
)

router = APIRouter(prefix="/admin/api/v1/usage", tags=["admin-usage"])

#: The share of a limit at which a tenant is flagged as approaching it.
WARNING_THRESHOLD_PERCENT = 80


# --------------------------------------------------------------------------
# Schemas
# --------------------------------------------------------------------------


class UsageRow(AdminModel):
    """One metric's usage for one tenant."""

    business_id: uuid.UUID
    business_name: str | None = None
    metric: str
    period_key: str
    used: int
    cost_minor: int = 0
    limit_value: int | None = None
    source: str = "unmetered"
    remaining: int | None = None
    percent_used: float | None = None
    #: ``ok``, ``warning`` (past 80%) or ``exhausted`` (at 100%).
    state: str = "ok"


class EntitlementOut(AdminModel):
    """One entitlement, resolved for a tenant."""

    key: str
    allowed: bool
    limit: int | None = None
    used: int = 0
    remaining: int | None = None
    percent_used: float | None = None
    source: str = "none"
    state: str = "ok"


class TenantUsageSummary(AdminModel):
    """Every metric for one tenant, with its resolved entitlement."""

    business_id: uuid.UUID
    business_name: str | None = None
    period_key: str
    entitlements: list[EntitlementOut] = Field(default_factory=list)


class LimitOverrideOut(AdminModel):
    id: uuid.UUID
    business_id: uuid.UUID
    business_name: str | None = None
    metric: str
    limit_value: int
    period: str
    reason: str
    granted_by: uuid.UUID | None = None
    expires_at: datetime | None = None
    created_at: datetime


class LimitOverrideCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    business_id: uuid.UUID
    metric: str = Field(max_length=48)
    #: -1 means unlimited.
    limit_value: int = Field(ge=-1)
    period: str = Field(default=LimitPeriod.month.value, max_length=16)
    reason: str = Field(min_length=10, max_length=2000)
    expires_at: datetime | None = None


class AiCostCapOut(AdminModel):
    id: uuid.UUID
    business_id: uuid.UUID
    business_name: str | None = None
    period_key: str
    cap_minor: int
    spent_minor: int = 0
    reason: str | None = None
    granted_by: uuid.UUID | None = None
    created_at: datetime


class AiCostCapCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    business_id: uuid.UUID
    cap_minor: int = Field(ge=0)
    reason: str | None = Field(default=None, max_length=2000)


# --------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------


def _state_for(limit: int | None, used: int) -> str:
    """Where a metric sits against its limit.

    ``ok``, ``warning`` (past 80% of the limit) or ``exhausted``.
    """
    if limit is None or limit == UNLIMITED:
        return "ok"
    if used >= limit:
        return "exhausted"
    if limit > 0 and used * 100 >= limit * WARNING_THRESHOLD_PERCENT:
        return "warning"
    return "ok"


def _entitlement_out(key: str, entitlement: Any) -> EntitlementOut:
    """Shape one resolved entitlement for the API."""
    return EntitlementOut(
        key=key,
        allowed=entitlement.allowed,
        limit=entitlement.limit,
        used=entitlement.used,
        remaining=entitlement.remaining,
        percent_used=entitlement.percent_used,
        source=entitlement.source,
        state=_state_for(entitlement.limit, entitlement.used),
    )


async def _business_names(
    session: AsyncSession, business_ids: list[uuid.UUID]
) -> dict[uuid.UUID, str]:
    """The names of the given tenants, so a list is readable."""
    from xenovarients.models.tenancy import Business

    if not business_ids:
        return {}
    rows = await session.execute(
        select(Business.id, Business.name).where(Business.id.in_(business_ids))
    )
    return {row[0]: row[1] for row in rows.all()}


# --------------------------------------------------------------------------
# Usage
# --------------------------------------------------------------------------


@router.get("", response_model=list[UsageRow])
async def list_usage(
    principal: AdminPrincipal = Depends(require_permission(Permission.usage_view)),
    session: AsyncSession = Depends(admin_session),
    business_id: uuid.UUID | None = Query(default=None),
    metric: str | None = Query(default=None, max_length=48),
    period_key: str | None = Query(default=None, max_length=16),
    #: Only return tenants at or past this share of their limit.
    at_least_percent: int | None = Query(default=None, ge=0, le=100),
    limit: int = Query(default=100, ge=1, le=500),
) -> list[UsageRow]:
    """Usage across tenants, with each tenant's limit resolved.

    ``at_least_percent`` is the operator's "who is close to the ceiling"
    filter: pass 80 to see only the tenants worth warning.
    """
    stmt = select(UsageCounter)
    if business_id is not None:
        stmt = stmt.where(UsageCounter.business_id == business_id)
    if metric:
        stmt = stmt.where(UsageCounter.metric == metric)
    if period_key:
        stmt = stmt.where(UsageCounter.period_key == period_key)

    counters = (
        await session.execute(stmt.order_by(UsageCounter.quantity.desc()).limit(limit * 4))
    ).scalars().all()

    # Resolve each counter's limit the same way the tenant's own application
    # would, so the number on this screen is the number they will hit.
    rows: list[UsageRow] = []
    names: dict[uuid.UUID, str] = {}
    business_ids = {counter.business_id for counter in counters}
    names = await _business_names(session, list(business_ids))

    for counter in counters:
        entitlement = await remaining(session, counter.business_id, counter.metric)
        row = UsageRow(
            business_id=counter.business_id,
            business_name=names.get(counter.business_id),
            metric=counter.metric,
            period_key=counter.period_key,
            used=counter.quantity,
            cost_minor=counter.cost_minor,
            limit_value=entitlement.limit,
            source=entitlement.source,
            remaining=entitlement.remaining,
            percent_used=entitlement.percent_used,
            state=_state_for(entitlement.limit, counter.quantity),
        )
        if at_least_percent is not None:
            percent = row.percent_used
            if percent is None or percent < at_least_percent:
                continue
        rows.append(row)
        if len(rows) >= limit:
            break

    return rows


@router.get("/tenants/{business_id}", response_model=TenantUsageSummary)
async def tenant_usage(
    business_id: uuid.UUID,
    principal: AdminPrincipal = Depends(require_permission(Permission.usage_view)),
    session: AsyncSession = Depends(admin_session),
) -> TenantUsageSummary:
    """Every entitlement for one tenant, with this period's usage."""
    from xenovarients.models.tenancy import Business

    business = await session.get(Business, business_id)
    if business is None:
        raise NotFound(f"No business with id {business_id}.")

    entitlements = await all_entitlements(session, business_id)
    return TenantUsageSummary(
        business_id=business_id,
        business_name=business.name,
        period_key=current_period_key(Metric.messages.value),
        entitlements=[
            _entitlement_out(key, entitlement)
            for key, entitlement in sorted(entitlements.items())
        ],
    )


@router.get("/alerts")
async def usage_alerts(
    principal: AdminPrincipal = Depends(require_permission(Permission.usage_view)),
    session: AsyncSession = Depends(admin_session),
    limit: int = Query(default=100, ge=1, le=500),
) -> dict:
    """Tenants that are close to, or past, a limit.

    This is the "needs attention" list for usage: a tenant past 80% of a limit
    will hit the ceiling, and one at 100% is already blocked.
    """
    counters = (
        await session.execute(
            select(UsageCounter).order_by(UsageCounter.quantity.desc()).limit(limit * 4)
        )
    ).scalars().all()

    names = await _business_names(session, list({c.business_id for c in counters}))
    warnings: list[dict] = []
    exhausted: list[dict] = []

    for counter in counters:
        entitlement = await remaining(session, counter.business_id, counter.metric)
        state = _state_for(entitlement.limit, counter.quantity)
        if state == "ok":
            continue
        entry = {
            "business_id": str(counter.business_id),
            "business_name": names.get(counter.business_id),
            "metric": counter.metric,
            "used": counter.quantity,
            "limit": entitlement.limit,
            "remaining": entitlement.remaining,
            "percent_used": entitlement.percent_used,
            "source": entitlement.source,
            "state": state,
        }
        if state == "exhausted":
            exhausted.append(entry)
        else:
            warnings.append(entry)
        if len(warnings) + len(exhausted) >= limit:
            break

    return {
        "warning_threshold_percent": WARNING_THRESHOLD_PERCENT,
        "warnings": warnings,
        "exhausted": exhausted,
        "counts": {"warning": len(warnings), "exhausted": len(exhausted)},
    }


@router.get("/metrics")
async def list_metrics(
    principal: AdminPrincipal = Depends(require_permission(Permission.usage_view)),
) -> dict:
    """The metrics and features the portal meters."""
    return {
        "metrics": [
            {"value": metric.value, "resets_on": _resets_on(metric)}
            for metric in Metric
        ],
        "features": [feature.value for feature in Feature],
    }


def _resets_on(metric: Metric) -> str:
    """The period a metric resets on."""
    from xenovarients.platform.admin.entitlements import _period_for

    return _period_for(metric)


# --------------------------------------------------------------------------
# Limit overrides
# --------------------------------------------------------------------------


@router.get("/overrides", response_model=list[LimitOverrideOut])
async def list_overrides(
    principal: AdminPrincipal = Depends(require_permission(Permission.usage_view)),
    session: AsyncSession = Depends(admin_session),
    business_id: uuid.UUID | None = Query(default=None),
) -> list[LimitOverrideOut]:
    """Every per-tenant limit override."""
    stmt = select(LimitOverride)
    if business_id is not None:
        stmt = stmt.where(LimitOverride.business_id == business_id)
    overrides = (
        await session.execute(stmt.order_by(LimitOverride.created_at.desc()))
    ).scalars().all()
    names = await _business_names(session, list({o.business_id for o in overrides}))

    out: list[LimitOverrideOut] = []
    for override in overrides:
        item = LimitOverrideOut.model_validate(override)
        item.business_name = names.get(override.business_id)
        out.append(item)
    return out


@router.post("/overrides", status_code=201)
async def create_override(
    payload: LimitOverrideCreate,
    request: Request,
    principal: AdminPrincipal = Depends(
        require_all(
            require_permission(Permission.limit_override),
            require_reason(Permission.limit_override),
            require_reauth(Permission.limit_override),
        )
    ),
    session: AsyncSession = Depends(admin_session),
    x_admin_reason: str | None = Header(default=None, alias="X-Admin-Reason"),
) -> dict:
    """Set a per-tenant limit override.

    The override wins over the plan, so it is the thing that makes AD-T10's
    "a limit override lifts it" true. An override for the same metric is
    replaced rather than duplicated, because two overrides for one metric
    would have no defined winner.
    """
    from xenovarients.models.tenancy import Business

    business = await session.get(Business, payload.business_id)
    if business is None:
        raise NotFound(f"No business with id {payload.business_id}.")

    known = {metric.value for metric in Metric}
    if payload.metric not in known:
        raise BadRequest(
            f"Unknown metric {payload.metric!r}. "
            f"Valid values: {', '.join(sorted(known))}."
        )

    existing = await session.scalar(
        select(LimitOverride).where(
            LimitOverride.business_id == payload.business_id,
            LimitOverride.metric == payload.metric,
        )
    )

    if existing is not None:
        before = existing.limit_value
        existing.limit_value = payload.limit_value
        existing.period = payload.period
        existing.reason = payload.reason
        existing.expires_at = payload.expires_at
        existing.granted_by = principal.admin_id
        override = existing
        replaced = True
    else:
        override = LimitOverride(
            business_id=payload.business_id,
            metric=payload.metric,
            limit_value=payload.limit_value,
            period=payload.period,
            reason=payload.reason,
            granted_by=principal.admin_id,
            expires_at=payload.expires_at,
        )
        session.add(override)
        replaced = False

    await session.flush()

    await record_audit(
        session,
        action=PlatformAuditAction.limit_override_set,
        target_type="limit_override",
        target_id=override.id,
        actor_admin_id=principal.admin_id,
        business_id=payload.business_id,
        reason=payload.reason,
        before={"limit_value": before} if replaced else None,
        after={"metric": payload.metric, "limit_value": payload.limit_value},
        metadata={"metric": payload.metric, "replaced": replaced},
        ip_address=client_ip(request),
        user_agent=client_user_agent(request),
    )
    await session.commit()
    return {
        "id": str(override.id),
        "business_id": str(payload.business_id),
        "metric": payload.metric,
        "limit_value": payload.limit_value,
        "replaced": replaced,
    }


@router.delete("/overrides/{override_id}")
async def delete_override(
    override_id: uuid.UUID,
    request: Request,
    principal: AdminPrincipal = Depends(
        require_all(
            require_permission(Permission.limit_override),
            require_reason(Permission.limit_override),
            require_reauth(Permission.limit_override),
        )
    ),
    session: AsyncSession = Depends(admin_session),
    x_admin_reason: str | None = Header(default=None, alias="X-Admin-Reason"),
) -> dict:
    """Remove a limit override, returning the tenant to its plan limit."""
    override = await session.get(LimitOverride, override_id)
    if override is None:
        raise NotFound(f"No limit override with id {override_id}.")

    await session.delete(override)

    await record_audit(
        session,
        action=PlatformAuditAction.limit_override_removed,
        target_type="limit_override",
        target_id=override_id,
        actor_admin_id=principal.admin_id,
        business_id=override.business_id,
        reason=(x_admin_reason or "").strip(),
        before={"metric": override.metric, "limit_value": override.limit_value},
        ip_address=client_ip(request),
        user_agent=client_user_agent(request),
    )
    await session.commit()
    return {"id": str(override_id), "removed": True}


# --------------------------------------------------------------------------
# AI cost caps
# --------------------------------------------------------------------------


@router.get("/ai-caps", response_model=list[AiCostCapOut])
async def list_ai_caps(
    principal: AdminPrincipal = Depends(require_permission(Permission.usage_view)),
    session: AsyncSession = Depends(admin_session),
    business_id: uuid.UUID | None = Query(default=None),
    period_key: str | None = Query(default=None, max_length=16),
) -> list[AiCostCapOut]:
    """Every AI spend cap, with what has been spent against it."""
    stmt = select(AiCostCap)
    if business_id is not None:
        stmt = stmt.where(AiCostCap.business_id == business_id)
    if period_key:
        stmt = stmt.where(AiCostCap.period_key == period_key)
    caps = (await session.execute(stmt.order_by(AiCostCap.created_at.desc()))).scalars().all()
    names = await _business_names(session, list({c.business_id for c in caps}))

    out: list[AiCostCapOut] = []
    for cap in caps:
        counter = await session.scalar(
            select(UsageCounter).where(
                UsageCounter.business_id == cap.business_id,
                UsageCounter.metric == Metric.ai_chat_requests.value,
                UsageCounter.period_key == cap.period_key,
            )
        )
        item = AiCostCapOut.model_validate(cap)
        item.business_name = names.get(cap.business_id)
        item.spent_minor = counter.cost_minor if counter is not None else 0
        out.append(item)
    return out


@router.post("/ai-caps", status_code=201)
async def create_ai_cap(
    payload: AiCostCapCreate,
    request: Request,
    principal: AdminPrincipal = Depends(
        require_all(
            require_permission(Permission.limit_override),
            require_reason(Permission.limit_override),
            require_reauth(Permission.limit_override),
        )
    ),
    session: AsyncSession = Depends(admin_session),
    x_admin_reason: str | None = Header(default=None, alias="X-Admin-Reason"),
) -> dict:
    """Set a tenant's AI spend cap for the current period."""
    from xenovarients.models.tenancy import Business

    business = await session.get(Business, payload.business_id)
    if business is None:
        raise NotFound(f"No business with id {payload.business_id}.")

    period_key = current_period_key(Metric.ai_chat_requests)
    existing = await session.scalar(
        select(AiCostCap).where(
            AiCostCap.business_id == payload.business_id,
            AiCostCap.period_key == period_key,
        )
    )

    if existing is not None:
        before = existing.cap_minor
        existing.cap_minor = payload.cap_minor
        existing.reason = payload.reason
        existing.granted_by = principal.admin_id
        cap = existing
        replaced = True
    else:
        cap = AiCostCap(
            business_id=payload.business_id,
            period_key=period_key,
            cap_minor=payload.cap_minor,
            reason=payload.reason,
            granted_by=principal.admin_id,
        )
        session.add(cap)
        replaced = False

    await session.flush()

    await record_audit(
        session,
        action=PlatformAuditAction.ai_cost_cap_set,
        target_type="ai_cost_cap",
        target_id=cap.id,
        actor_admin_id=principal.admin_id,
        business_id=payload.business_id,
        reason=payload.reason,
        before={"cap_minor": before} if replaced else None,
        after={"cap_minor": payload.cap_minor, "period_key": period_key},
        ip_address=client_ip(request),
        user_agent=client_user_agent(request),
    )
    await session.commit()
    return {
        "id": str(cap.id),
        "business_id": str(payload.business_id),
        "period_key": period_key,
        "cap_minor": payload.cap_minor,
        "replaced": replaced,
    }


@router.delete("/ai-caps/{cap_id}")
async def delete_ai_cap(
    cap_id: uuid.UUID,
    request: Request,
    principal: AdminPrincipal = Depends(
        require_all(
            require_permission(Permission.limit_override),
            require_reason(Permission.limit_override),
            require_reauth(Permission.limit_override),
        )
    ),
    session: AsyncSession = Depends(admin_session),
    x_admin_reason: str | None = Header(default=None, alias="X-Admin-Reason"),
) -> dict:
    """Remove an AI spend cap."""
    cap = await session.get(AiCostCap, cap_id)
    if cap is None:
        raise NotFound(f"No AI cost cap with id {cap_id}.")

    await session.delete(cap)

    await record_audit(
        session,
        action=PlatformAuditAction.limit_override_removed,
        target_type="ai_cost_cap",
        target_id=cap_id,
        actor_admin_id=principal.admin_id,
        business_id=cap.business_id,
        reason=(x_admin_reason or "").strip(),
        before={"cap_minor": cap.cap_minor, "period_key": cap.period_key},
        ip_address=client_ip(request),
        user_agent=client_user_agent(request),
    )
    await session.commit()
    return {"id": str(cap_id), "removed": True}
