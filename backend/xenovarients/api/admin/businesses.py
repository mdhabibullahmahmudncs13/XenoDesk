"""Platform admin: businesses (tenants).

**What a platform admin can do to a tenant, and what they cannot.**

They can read and edit the tenant's platform-side state, suspend and
reactivate it, soft-delete and restore it, attach notes, and export the list.
They cannot see the tenant's operational data through these endpoints — the
logs and usage views are separate, permissioned, and audited.

**Soft delete, not hard delete.** ``DELETE /businesses/{id}`` sets
``tenant_status.deleted_at`` and ``purge_after``. The tenant stops appearing in
day-to-day lists but its data survives until the purge window closes, so a
mistake is recoverable. The purge itself is a separate, re-authenticated
operation.

**Deletion is reversible, suspension is not.** Both need a written reason; both
are audited with before/after hashes.
"""

import csv
import io
import uuid
from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Depends, Header, Query, Request, Response
from sqlalchemy import Select, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from xenovarients.api.admin.deps import (
    AdminPrincipal,
    admin_session,
    client_ip,
    client_user_agent,
    require_permission,
    require_reason,
)
from xenovarients.api.admin.rbac import Permission
from xenovarients.api.admin.schemas import (
    AdminNoteCreate,
    AdminNoteSummary,
    BusinessCreate,
    BusinessDetail,
    BusinessSummary,
    BusinessSuspend,
    BusinessUpdate,
    MemberSummary,
)
from xenovarients.api.errors import BadRequest, Conflict, NotFound
from xenovarients.models.platform_admin import (
    AdminNote,
    BusinessStatus,
    Invoice,
    Plan,
    Subscription,
    TenantStatus,
)
from xenovarients.models.tenancy import Business, BusinessMembership, User
from xenovarients.platform.admin.audit import PlatformAuditAction
from xenovarients.platform.admin.audit import record as record_audit
from xenovarients.platform.admin.entitlements import all_entitlements

router = APIRouter(prefix="/admin/api/v1/businesses", tags=["admin-businesses"])

#: How long a soft-deleted tenant is retained before it can be purged.
DEFAULT_PURGE_DAYS = 30


async def _tenant_status(session: AsyncSession, business_id: uuid.UUID) -> TenantStatus | None:
    return await session.scalar(
        select(TenantStatus).where(TenantStatus.business_id == business_id)
    )


async def _load_business(session: AsyncSession, business_id: uuid.UUID) -> Business:
    business = await session.get(Business, business_id)
    if business is None:
        raise NotFound(f"No business with id {business_id}.")
    return business


def _business_snapshot(business: Business, status: TenantStatus | None) -> dict:
    """The fields hashed into the audit entry. No secrets, no PII beyond the name."""
    return {
        "name": business.name,
        "country": status.country if status else None,
        "timezone": business.timezone,
        "currency": business.currency,
        "status": status.status if status else None,
        "modules": status.modules if status else [],
        "trial_ends_at": (
            status.trial_ends_at.isoformat() if status and status.trial_ends_at else None
        ),
    }


def _base_query() -> Select:
    """The businesses list query, joined with its platform-side state.

    The join is an outer join: a tenant with no ``tenant_status`` row yet is
    still a tenant and must still be listed.
    """
    return (
        select(
            Business,
            TenantStatus,
            User.email.label("owner_email"),
            User.name.label("owner_name"),
            func.count(BusinessMembership.user_id).label("member_count"),
        )
        .outerjoin(
            TenantStatus,
            TenantStatus.business_id == Business.id,
        )
        .outerjoin(
            BusinessMembership,
            (BusinessMembership.business_id == Business.id)
            & (BusinessMembership.role == "owner"),
        )
        .outerjoin(User, User.id == BusinessMembership.user_id)
        .group_by(Business.id, TenantStatus.id, User.id)
    )


def _subscription_status_subquery() -> Select:
    """The subscription status of each tenant, newest subscription wins.

    A scalar subquery rather than a join, because a tenant has at most one
    subscription row but the outer query aggregates over memberships.
    """
    return (
        select(Subscription.status)
        .where(Subscription.business_id == Business.id)
        .order_by(Subscription.created_at.desc())
        .limit(1)
        .correlate(Business)
        .scalar_subquery()
    )


@router.get("", response_model=list[BusinessSummary])
async def list_businesses(
    principal: AdminPrincipal = Depends(require_permission(Permission.business_view)),
    session: AsyncSession = Depends(admin_session),
    q: str | None = Query(default=None, max_length=255),
    status: str | None = Query(default=None, max_length=24),
    country: str | None = Query(default=None, max_length=2),
    plan_code: str | None = Query(default=None, max_length=64),
    include_deleted: bool = Query(default=False),
    limit: int = Query(default=50, ge=1, le=100),
) -> list[BusinessSummary]:
    """List tenants, newest first.

    Soft-deleted tenants are hidden unless ``include_deleted`` is set, so the
    default view matches what the business actually looks like.
    """
    stmt = _base_query()

    if q:
        pattern = f"%{q.strip()}%"
        stmt = stmt.where(
            or_(
                Business.name.ilike(pattern),
                User.email.ilike(pattern),
                User.name.ilike(pattern),
            )
        )
    if status:
        stmt = stmt.where(TenantStatus.status == status)
    if country:
        stmt = stmt.where(TenantStatus.country == country.upper())
    if not include_deleted:
        stmt = stmt.where(TenantStatus.deleted_at.is_(None))

    stmt = stmt.add_columns(_subscription_status_subquery().label("sub_status"))

    rows = (await session.execute(stmt.order_by(Business.created_at.desc()).limit(limit))).all()

    out: list[BusinessSummary] = []
    for row in rows:
        business = row[0]
        tenant_status = row[1]
        out.append(
            BusinessSummary(
                id=business.id,
                name=business.name,
                country=tenant_status.country if tenant_status else None,
                timezone=business.timezone,
                currency=business.currency,
                status=tenant_status.status if tenant_status else BusinessStatus.trial.value,
                created_at=business.created_at,
                trial_ends_at=tenant_status.trial_ends_at if tenant_status else None,
                deleted_at=tenant_status.deleted_at if tenant_status else None,
                suspended_reason=tenant_status.suspended_reason if tenant_status else None,
                owner_email=row[2],
                owner_name=row[3],
                user_count=int(row[4] or 0),
                module_count=len(tenant_status.modules) if tenant_status else 0,
                subscription_status=row[5] if len(row) > 5 else None,
            )
        )
    return out


@router.get("/export")
async def export_businesses(
    request: Request,
    principal: AdminPrincipal = Depends(require_permission(Permission.business_export)),
    session: AsyncSession = Depends(admin_session),
    q: str | None = Query(default=None, max_length=255),
    status: str | None = Query(default=None, max_length=24),
) -> Response:
    """Export tenants as CSV.

    The export is audited: a bulk read of every tenant's contact details is
    exactly the kind of action a support admin needs to be able to account for.
    """
    stmt = _base_query().where(TenantStatus.deleted_at.is_(None))
    if q:
        pattern = f"%{q.strip()}%"
        stmt = stmt.where(or_(Business.name.ilike(pattern), User.email.ilike(pattern)))
    if status:
        stmt = stmt.where(TenantStatus.status == status)

    rows = (await session.execute(stmt.order_by(Business.created_at.desc()))).all()

    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(
        [
            "business_id",
            "name",
            "country",
            "timezone",
            "currency",
            "status",
            "owner_email",
            "owner_name",
            "created_at",
        ]
    )
    for row in rows:
        business = row[0]
        tenant_status = row[1]
        writer.writerow(
            [
                business.id,
                business.name,
                tenant_status.country if tenant_status else "",
                business.timezone,
                business.currency,
                tenant_status.status if tenant_status else "",
                row[2] or "",
                row[3] or "",
                business.created_at.isoformat(),
            ]
        )

    await record_audit(
        session,
        action=PlatformAuditAction.business_exported,
        target_type="business",
        target_id="bulk",
        actor_admin_id=principal.admin_id,
        metadata={"rows": len(rows), "filters": {"q": q, "status": status}},
        ip_address=client_ip(request),
        user_agent=client_user_agent(request),
    )
    await session.commit()

    return Response(
        content=buffer.getvalue(),
        media_type="text/csv",
        headers={"Content-Disposition": 'attachment; filename="businesses.csv"'},
    )


@router.get("/{business_id}", response_model=BusinessDetail)
async def get_business(
    business_id: uuid.UUID,
    principal: AdminPrincipal = Depends(require_permission(Permission.business_view)),
    session: AsyncSession = Depends(admin_session),
) -> BusinessDetail:
    """One tenant in full: members, subscription, invoices, usage and notes."""
    business = await _load_business(session, business_id)
    status = await _tenant_status(session, business_id)

    member_rows = (
        await session.execute(
            select(User, BusinessMembership)
            .join(BusinessMembership, BusinessMembership.user_id == User.id)
            .where(BusinessMembership.business_id == business_id)
            .order_by(BusinessMembership.role, User.name)
        )
    ).all()
    members = [
        MemberSummary(
            user_id=user.id,
            email=user.email,
            name=user.name,
            role=membership.role,
            is_active=user.is_active,
            joined_at=membership.created_at,
            last_login_at=user.last_login_at,
        )
        for user, membership in member_rows
    ]

    subscription_row = (
        await session.execute(
            select(Subscription, Plan)
            .outerjoin(Plan, Plan.id == Subscription.plan_id)
            .where(Subscription.business_id == business_id)
            .order_by(Subscription.created_at.desc())
            .limit(1)
        )
    ).first()
    subscription = subscription_row[0] if subscription_row else None
    plan = subscription_row[1] if subscription_row else None

    invoices = (
        await session.execute(
            select(Invoice)
            .where(Invoice.business_id == business_id)
            .order_by(Invoice.created_at.desc())
            .limit(10)
        )
    ).scalars().all()

    notes = (
        await session.execute(
            select(AdminNote)
            .where(AdminNote.business_id == business_id)
            .order_by(AdminNote.created_at.desc())
            .limit(20)
        )
    ).scalars().all()

    entitlements = await all_entitlements(session, business_id)

    from xenovarients.api.admin.schemas import InvoiceSummary, SubscriptionSummary

    subscription_summary = None
    if subscription is not None:
        subscription_summary = SubscriptionSummary(
            id=subscription.id,
            plan_id=subscription.plan_id,
            plan_code=plan.code if plan else None,
            plan_name=plan.name if plan else None,
            status=subscription.status,
            mrr_minor=subscription.mrr_minor,
            currency=plan.currency if plan else "BDT",
            interval=plan.interval if plan else None,
            period_start=subscription.period_start,
            period_end=subscription.period_end,
            trial_end=subscription.trial_end,
            cancel_at_period_end=subscription.cancel_at_period_end,
            pending_plan_id=subscription.pending_plan_id,
            discount_percent=subscription.discount_percent,
            coupon_code=subscription.coupon_code,
            comp_amount_minor=subscription.comp_amount_minor,
        )

    return BusinessDetail(
        id=business.id,
        name=business.name,
        country=status.country if status else None,
        timezone=business.timezone,
        currency=business.currency,
        status=status.status if status else BusinessStatus.trial.value,
        created_at=business.created_at,
        trial_ends_at=status.trial_ends_at if status else None,
        deleted_at=status.deleted_at if status else None,
        suspended_reason=status.suspended_reason if status else None,
        owner_email=members[0].email if members else None,
        owner_name=members[0].name if members else None,
        user_count=len(members),
        module_count=len(status.modules) if status else 0,
        webhook_secret_present=bool(business.webhook_secret),
        settings=business.settings or {},
        modules=status.modules if status else [],
        members=members,
        subscription=subscription_summary,
        latest_invoices=[InvoiceSummary.model_validate(i) for i in invoices],
        usage={
            key: {
                "allowed": ent.allowed,
                "limit": ent.limit,
                "used": ent.used,
                "remaining": ent.remaining,
                "source": ent.source,
            }
            for key, ent in entitlements.items()
        },
        notes=[AdminNoteSummary.model_validate(n) for n in notes],
    )


@router.post("", status_code=201)
async def create_business(
    payload: BusinessCreate,
    request: Request,
    principal: AdminPrincipal = Depends(require_permission(Permission.business_create)),
    session: AsyncSession = Depends(admin_session),
) -> dict:
    """Create a tenant from the platform side.

    This creates the business record and its platform-side status. It does not
    create a user or a subscription — those are separate, explicit steps, so
    that provisioning a tenant is never a side effect of something else.
    """
    if payload.status not in {s.value for s in BusinessStatus}:
        raise BadRequest(
            f"Unknown status {payload.status!r}. "
            f"Valid values: {', '.join(sorted(s.value for s in BusinessStatus))}."
        )

    business = Business(
        name=payload.name,
        timezone=payload.timezone,
        currency=payload.currency.upper(),
        webhook_secret=uuid.uuid4().hex,
    )
    session.add(business)
    await session.flush()

    status = TenantStatus(
        business_id=business.id,
        status=payload.status,
        country=payload.country.upper() if payload.country else None,
        modules=payload.modules,
        trial_ends_at=payload.trial_ends_at,
    )
    session.add(status)

    await record_audit(
        session,
        action=PlatformAuditAction.business_created,
        target_type="business",
        target_id=business.id,
        actor_admin_id=principal.admin_id,
        business_id=business.id,
        after={"name": business.name, "status": status.status},
        ip_address=client_ip(request),
        user_agent=client_user_agent(request),
    )
    await session.commit()

    return {"id": str(business.id), "status": status.status}


@router.patch("/{business_id}")
async def update_business(
    business_id: uuid.UUID,
    payload: BusinessUpdate,
    request: Request,
    principal: AdminPrincipal = Depends(require_permission(Permission.business_edit)),
    session: AsyncSession = Depends(admin_session),
) -> dict:
    """Edit a tenant's platform-side fields."""
    business = await _load_business(session, business_id)
    status = await _tenant_status(session, business_id)
    if status is None:
        status = TenantStatus(business_id=business_id, status=BusinessStatus.trial.value)
        session.add(status)
        await session.flush()

    before = _business_snapshot(business, status)

    if payload.name is not None:
        business.name = payload.name
    if payload.timezone is not None:
        business.timezone = payload.timezone
    if payload.currency is not None:
        business.currency = payload.currency.upper()
    if payload.country is not None:
        status.country = payload.country.upper()
    if payload.modules is not None:
        status.modules = payload.modules
    if payload.trial_ends_at is not None:
        status.trial_ends_at = payload.trial_ends_at

    await record_audit(
        session,
        action=PlatformAuditAction.business_updated,
        target_type="business",
        target_id=business.id,
        actor_admin_id=principal.admin_id,
        business_id=business.id,
        before=before,
        after=_business_snapshot(business, status),
        ip_address=client_ip(request),
        user_agent=client_user_agent(request),
    )
    await session.commit()
    return {"id": str(business.id), "updated": True}


@router.post("/{business_id}/suspend")
async def suspend_business(
    business_id: uuid.UUID,
    payload: BusinessSuspend,
    request: Request,
    principal: AdminPrincipal = Depends(require_permission(Permission.business_suspend)),
    session: AsyncSession = Depends(admin_session),
) -> dict:
    """Suspend a tenant.

    Suspension stops the tenant's API access but keeps the data. The reason is
    recorded on the tenant and in the audit log.
    """
    business = await _load_business(session, business_id)
    status = await _tenant_status(session, business_id)
    if status is None:
        status = TenantStatus(business_id=business_id, status=BusinessStatus.trial.value)
        session.add(status)
        await session.flush()

    if status.deleted_at is not None:
        raise Conflict("This tenant is deleted. Restore it before suspending.")

    status.status = BusinessStatus.suspended.value
    status.suspended_reason = payload.reason

    await record_audit(
        session,
        action=PlatformAuditAction.business_suspended,
        target_type="business",
        target_id=business.id,
        actor_admin_id=principal.admin_id,
        business_id=business.id,
        reason=payload.reason,
        before={"status": BusinessStatus.trial.value},
        after={"status": status.status},
        ip_address=client_ip(request),
        user_agent=client_user_agent(request),
    )
    await session.commit()
    return {"id": str(business.id), "status": status.status}


@router.post("/{business_id}/reactivate")
async def reactivate_business(
    business_id: uuid.UUID,
    request: Request,
    principal: AdminPrincipal = Depends(require_permission(Permission.business_suspend)),
    session: AsyncSession = Depends(admin_session),
) -> dict:
    """Lift a suspension and put the tenant back on its plan."""
    business = await _load_business(session, business_id)
    status = await _tenant_status(session, business_id)
    if status is None:
        raise NotFound("This tenant has no platform status record.")

    if status.status != BusinessStatus.suspended.value:
        raise Conflict("This tenant is not suspended.")

    status.status = BusinessStatus.active.value
    status.suspended_reason = None

    await record_audit(
        session,
        action=PlatformAuditAction.business_reactivated,
        target_type="business",
        target_id=business.id,
        actor_admin_id=principal.admin_id,
        business_id=business.id,
        before={"status": BusinessStatus.suspended.value},
        after={"status": status.status},
        ip_address=client_ip(request),
        user_agent=client_user_agent(request),
    )
    await session.commit()
    return {"id": str(business.id), "status": status.status}


@router.delete("/{business_id}")
async def delete_business(
    business_id: uuid.UUID,
    request: Request,
    principal: AdminPrincipal = Depends(
        require_reason(Permission.business_delete)
    ),
    session: AsyncSession = Depends(admin_session),
    x_admin_reason: str | None = Header(default=None, alias="X-Admin-Reason"),
) -> dict:
    """Soft-delete a tenant.

    The tenant is hidden from day-to-day lists and its purge window starts.
    The data survives until then, so this is recoverable with
    ``POST /businesses/{id}/restore``.
    """
    business = await _load_business(session, business_id)
    status = await _tenant_status(session, business_id)
    if status is None:
        status = TenantStatus(business_id=business_id, status=BusinessStatus.trial.value)
        session.add(status)
        await session.flush()

    if status.deleted_at is not None:
        raise Conflict("This tenant is already deleted.")

    status.deleted_at = datetime.now(UTC)
    status.purge_after = datetime.now(UTC) + timedelta(days=DEFAULT_PURGE_DAYS)

    await record_audit(
        session,
        action=PlatformAuditAction.business_deleted,
        target_type="business",
        target_id=business.id,
        actor_admin_id=principal.admin_id,
        business_id=business.id,
        reason=(x_admin_reason or "").strip(),
        before={"deleted_at": None},
        after={"deleted_at": status.deleted_at.isoformat()},
        ip_address=client_ip(request),
        user_agent=client_user_agent(request),
    )
    await session.commit()
    return {
        "id": str(business.id),
        "deleted_at": status.deleted_at.isoformat(),
        "purge_after": status.purge_after.isoformat(),
    }


@router.post("/{business_id}/restore")
async def restore_business(
    business_id: uuid.UUID,
    request: Request,
    principal: AdminPrincipal = Depends(
        require_reason(Permission.business_delete)
    ),
    session: AsyncSession = Depends(admin_session),
    x_admin_reason: str | None = Header(default=None, alias="X-Admin-Reason"),
) -> dict:
    """Undo a soft delete."""
    business = await _load_business(session, business_id)
    status = await _tenant_status(session, business_id)
    if status is None or status.deleted_at is None:
        raise Conflict("This tenant is not deleted.")

    status.deleted_at = None
    status.purge_after = None

    await record_audit(
        session,
        action=PlatformAuditAction.business_restored,
        target_type="business",
        target_id=business.id,
        actor_admin_id=principal.admin_id,
        business_id=business.id,
        reason=(x_admin_reason or "").strip(),
        before={"deleted_at": "set"},
        after={"deleted_at": None},
        ip_address=client_ip(request),
        user_agent=client_user_agent(request),
    )
    await session.commit()
    return {"id": str(business.id), "restored": True}


@router.post("/{business_id}/notes", status_code=201)
async def add_business_note(
    business_id: uuid.UUID,
    payload: AdminNoteCreate,
    request: Request,
    principal: AdminPrincipal = Depends(require_permission(Permission.business_note)),
    session: AsyncSession = Depends(admin_session),
) -> dict:
    """Attach an internal note to a tenant.

    Notes are visible only inside the admin portal. They are never returned by
    the tenant API.
    """
    await _load_business(session, business_id)
    note = AdminNote(business_id=business_id, body=payload.body, author_admin_id=principal.admin_id)
    session.add(note)
    await session.flush()

    await record_audit(
        session,
        action=PlatformAuditAction.business_note_added,
        target_type="business",
        target_id=business_id,
        actor_admin_id=principal.admin_id,
        business_id=business_id,
        metadata={"note_id": str(note.id)},
        ip_address=client_ip(request),
        user_agent=client_user_agent(request),
    )
    await session.commit()
    return {"id": str(note.id)}


@router.get("/{business_id}/notes", response_model=list[AdminNoteSummary])
async def list_business_notes(
    business_id: uuid.UUID,
    principal: AdminPrincipal = Depends(require_permission(Permission.business_note)),
    session: AsyncSession = Depends(admin_session),
    limit: int = Query(default=50, ge=1, le=100),
) -> list[AdminNoteSummary]:
    """The internal notes on a tenant, newest first."""
    notes = (
        await session.execute(
            select(AdminNote)
            .where(AdminNote.business_id == business_id)
            .order_by(AdminNote.created_at.desc())
            .limit(limit)
        )
    ).scalars().all()
    return [AdminNoteSummary.model_validate(n) for n in notes]
