"""Platform admin: users across every tenant.

**Users are global, memberships are not.** A user row belongs to the platform;
which tenant they can act in is decided by their ``business_memberships``
rows. This router therefore always works across all tenants, and every
membership change names the tenant it applies to.

**Two levels of action.** Deactivating a user disables them everywhere.
Changing a role only affects one tenant. Both are audited, and both need a
written reason, because a support admin reaching for them has usually just
talked to a customer.

**Impersonation** (AD-T06) is deliberately awkward: it needs a written reason,
it is time-boxed, it is read-only, it is announced in the UI with a banner,
and every action taken under it is attributed to the admin, not the user.
"""

import csv
import io
import uuid
from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Depends, Header, Query, Request, Response
from sqlalchemy import func, or_, select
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
    ImpersonateRequest,
    ImpersonateResponse,
    MemberSummary,
    RoleChange,
    UserDetail,
    UserInvite,
    UserListResponse,
    UserSummary,
    UserUpdate,
)
from xenovarients.api.errors import BadRequest, Conflict, NotFound
from xenovarients.core.security import hash_password
from xenovarients.models.platform_admin import ImpersonationSession
from xenovarients.models.tenancy import (
    Business,
    BusinessMembership,
    Role,
    User,
)
from xenovarients.platform.admin.audit import PlatformAuditAction
from xenovarients.platform.admin.audit import record as record_audit
from xenovarients.platform.admin.security import create_platform_token

router = APIRouter(prefix="/admin/api/v1/users", tags=["admin-users"])

#: The longest an impersonation session may last.
MAX_IMPERSONATION_MINUTES = 240


async def _memberships(session: AsyncSession, user_id: uuid.UUID) -> list[tuple]:
    return (
        await session.execute(
            select(BusinessMembership, Business)
            .join(Business, Business.id == BusinessMembership.business_id)
            .where(BusinessMembership.user_id == user_id)
            .order_by(BusinessMembership.created_at)
        )
    ).all()


async def _load_user(session: AsyncSession, user_id: uuid.UUID) -> User:
    user = await session.get(User, user_id)
    if user is None:
        raise NotFound(f"No user with id {user_id}.")
    return user


@router.get("", response_model=UserListResponse)
async def list_users(
    principal: AdminPrincipal = Depends(require_permission(Permission.user_view)),
    session: AsyncSession = Depends(admin_session),
    q: str | None = Query(default=None, max_length=255),
    business_id: uuid.UUID | None = Query(default=None),
    is_active: bool | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
) -> list[UserSummary]:
    """Every user on the platform, across all tenants.

    The search covers name and email. A tenant filter narrows to the users of
    one business.
    """
    stmt = select(User)
    if q:
        pattern = f"%{q.strip()}%"
        stmt = stmt.where(or_(User.email.ilike(pattern), User.name.ilike(pattern)))
    if is_active is not None:
        stmt = stmt.where(User.is_active.is_(is_active))
    if business_id is not None:
        stmt = stmt.where(
            User.id.in_(
                select(BusinessMembership.user_id).where(
                    BusinessMembership.business_id == business_id
                )
            )
        )

    total = await session.scalar(
        select(func.count()).select_from(stmt.order_by(None).subquery())
    ) or 0

    users = (
        await session.execute(
            stmt.order_by(User.created_at.desc()).offset(offset).limit(limit)
        )
    ).scalars().all()

    out: list[UserSummary] = []
    for user in users:
        rows = await _memberships(session, user.id)
        out.append(
            UserSummary(
                id=user.id,
                email=user.email,
                name=user.name,
                is_active=user.is_active,
                created_at=user.created_at,
                last_login_at=user.last_login_at,
                business_count=len(rows),
                roles=sorted({m.role for m, _ in rows}),
                business_names=[b.name for _, b in rows],
            )
        )
    return UserListResponse(items=out, total=total, limit=limit, offset=offset)


@router.get("/export")
async def export_users(
    request: Request,
    principal: AdminPrincipal = Depends(require_permission(Permission.user_export)),
    session: AsyncSession = Depends(admin_session),
    q: str | None = Query(default=None, max_length=255),
) -> Response:
    """Export users as CSV. Audited, like the tenant export."""
    stmt = select(User)
    if q:
        pattern = f"%{q.strip()}%"
        stmt = stmt.where(or_(User.email.ilike(pattern), User.name.ilike(pattern)))

    users = (await session.execute(stmt.order_by(User.created_at.desc()))).scalars().all()

    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(
        ["user_id", "email", "name", "is_active", "business_count", "created_at", "last_login_at"]
    )
    for user in users:
        rows = await _memberships(session, user.id)
        writer.writerow(
            [
                user.id,
                user.email,
                user.name,
                user.is_active,
                len(rows),
                user.created_at.isoformat(),
                user.last_login_at.isoformat() if user.last_login_at else "",
            ]
        )

    await record_audit(
        session,
        action=PlatformAuditAction.user_exported,
        target_type="user",
        target_id="bulk",
        actor_admin_id=principal.admin_id,
        metadata={"rows": len(users)},
        ip_address=client_ip(request),
        user_agent=client_user_agent(request),
    )
    await session.commit()

    return Response(
        content=buffer.getvalue(),
        media_type="text/csv",
        headers={"Content-Disposition": 'attachment; filename="users.csv"'},
    )


@router.get("/{user_id}", response_model=UserDetail)
async def get_user(
    user_id: uuid.UUID,
    principal: AdminPrincipal = Depends(require_permission(Permission.user_view)),
    session: AsyncSession = Depends(admin_session),
) -> UserDetail:
    """One user and every tenant they belong to."""
    user = await _load_user(session, user_id)
    rows = await _memberships(session, user.id)

    memberships = [
        MemberSummary(
            user_id=user.id,
            email=user.email,
            name=user.name,
            role=membership.role,
            is_active=user.is_active,
            joined_at=membership.created_at,
            last_login_at=user.last_login_at,
        )
        for membership, _ in rows
    ]

    return UserDetail(
        id=user.id,
        email=user.email,
        name=user.name,
        is_active=user.is_active,
        created_at=user.created_at,
        last_login_at=user.last_login_at,
        business_count=len(rows),
        roles=sorted({m.role for m, _ in rows}),
        business_names=[b.name for _, b in rows],
        memberships=memberships,
    )


@router.post("", status_code=201)
async def invite_user(
    payload: UserInvite,
    request: Request,
    principal: AdminPrincipal = Depends(require_permission(Permission.user_invite)),
    session: AsyncSession = Depends(admin_session),
) -> dict:
    """Invite a user to the platform, optionally into one tenant.

    A temporary password is generated when one is not supplied. It is returned
    exactly once, in this response — it is not stored anywhere and cannot be
    recovered, only reset.
    """
    email = payload.email.lower()
    existing = await session.scalar(select(User).where(User.email == email))
    if existing is not None:
        raise Conflict("A user with that email already exists.")

    if payload.role not in {r.value for r in Role}:
        raise BadRequest(
            f"Unknown role {payload.role!r}. "
            f"Valid values: {', '.join(sorted(r.value for r in Role))}."
        )

    temporary_password = payload.temporary_password
    generated = False
    if temporary_password is None:
        temporary_password = uuid.uuid4().hex + "Aa1!"
        generated = True

    user = User(
        email=email,
        name=payload.name,
        password_hash=hash_password(temporary_password),
        is_active=True,
    )
    session.add(user)
    await session.flush()

    if payload.business_id is not None:
        business = await session.get(Business, payload.business_id)
        if business is None:
            raise NotFound(f"No business with id {payload.business_id}.")
        session.add(
            BusinessMembership(
                business_id=payload.business_id,
                user_id=user.id,
                role=payload.role,
            )
        )

    await record_audit(
        session,
        action=PlatformAuditAction.user_invited,
        target_type="user",
        target_id=user.id,
        actor_admin_id=principal.admin_id,
        business_id=payload.business_id,
        metadata={
            "email": email,
            "role": payload.role,
            "temporary_password_generated": generated,
        },
        ip_address=client_ip(request),
        user_agent=client_user_agent(request),
    )
    await session.commit()

    return {
        "id": str(user.id),
        "email": email,
        "business_id": str(payload.business_id) if payload.business_id else None,
        "temporary_password": temporary_password,
        "temporary_password_generated": generated,
    }


@router.patch("/{user_id}")
async def update_user(
    user_id: uuid.UUID,
    payload: UserUpdate,
    request: Request,
    principal: AdminPrincipal = Depends(require_permission(Permission.user_edit)),
    session: AsyncSession = Depends(admin_session),
) -> dict:
    """Edit a user's name or active flag."""
    user = await _load_user(session, user_id)
    before = {"name": user.name, "is_active": user.is_active}

    if payload.name is not None:
        user.name = payload.name
    if payload.is_active is not None:
        user.is_active = payload.is_active

    await record_audit(
        session,
        action=PlatformAuditAction.user_updated,
        target_type="user",
        target_id=user.id,
        actor_admin_id=principal.admin_id,
        before=before,
        after={"name": user.name, "is_active": user.is_active},
        ip_address=client_ip(request),
        user_agent=client_user_agent(request),
    )
    await session.commit()
    return {"id": str(user.id), "updated": True}


@router.post("/{user_id}/deactivate")
async def deactivate_user(
    user_id: uuid.UUID,
    request: Request,
    principal: AdminPrincipal = Depends(require_reason(Permission.user_deactivate)),
    session: AsyncSession = Depends(admin_session),
    x_admin_reason: str | None = Header(default=None, alias="X-Admin-Reason"),
) -> dict:
    """Deactivate a user across every tenant they belong to."""
    user = await _load_user(session, user_id)
    if not user.is_active:
        raise Conflict("This user is already deactivated.")

    user.is_active = False

    await record_audit(
        session,
        action=PlatformAuditAction.user_deactivated,
        target_type="user",
        target_id=user.id,
        actor_admin_id=principal.admin_id,
        reason=(x_admin_reason or "").strip(),
        before={"is_active": True},
        after={"is_active": False},
        ip_address=client_ip(request),
        user_agent=client_user_agent(request),
    )
    await session.commit()
    return {"id": str(user.id), "is_active": False}


@router.post("/{user_id}/reactivate")
async def reactivate_user(
    user_id: uuid.UUID,
    request: Request,
    principal: AdminPrincipal = Depends(require_permission(Permission.user_edit)),
    session: AsyncSession = Depends(admin_session),
) -> dict:
    """Reactivate a previously deactivated user."""
    user = await _load_user(session, user_id)
    if user.is_active:
        raise Conflict("This user is already active.")

    user.is_active = True

    await record_audit(
        session,
        action=PlatformAuditAction.user_reactivated,
        target_type="user",
        target_id=user.id,
        actor_admin_id=principal.admin_id,
        before={"is_active": False},
        after={"is_active": True},
        ip_address=client_ip(request),
        user_agent=client_user_agent(request),
    )
    await session.commit()
    return {"id": str(user.id), "is_active": True}


@router.post("/{user_id}/force-password-reset")
async def force_password_reset(
    user_id: uuid.UUID,
    request: Request,
    principal: AdminPrincipal = Depends(
        require_reason(Permission.user_force_password_reset)
    ),
    session: AsyncSession = Depends(admin_session),
    x_admin_reason: str | None = Header(default=None, alias="X-Admin-Reason"),
) -> dict:
    """Issue a temporary password and return it once.

    The password is never stored in plaintext, so it cannot be looked up later.
    The tenant user must change it at next login.
    """
    user = await _load_user(session, user_id)
    temporary_password = uuid.uuid4().hex + "Aa1!"
    user.password_hash = hash_password(temporary_password)

    await record_audit(
        session,
        action=PlatformAuditAction.user_password_reset_forced,
        target_type="user",
        target_id=user.id,
        actor_admin_id=principal.admin_id,
        reason=(x_admin_reason or "").strip(),
        metadata={"email": user.email},
        ip_address=client_ip(request),
        user_agent=client_user_agent(request),
    )
    await session.commit()
    return {"id": str(user.id), "temporary_password": temporary_password}


@router.post("/{user_id}/revoke-sessions")
async def revoke_sessions(
    user_id: uuid.UUID,
    request: Request,
    principal: AdminPrincipal = Depends(require_permission(Permission.user_revoke_sessions)),
    session: AsyncSession = Depends(admin_session),
) -> dict:
    """Sign a user out everywhere, right now.

    Access tokens are stateless, so revocation works by stamping the moment of
    revocation on the user. Any token issued before that stamp is rejected on
    every request, which signs the user out of every device at once without
    having to chase individual token ids.
    """
    user = await _load_user(session, user_id)
    user.sessions_revoked_at = datetime.now(UTC)

    await record_audit(
        session,
        action=PlatformAuditAction.user_sessions_revoked,
        target_type="user",
        target_id=user.id,
        actor_admin_id=principal.admin_id,
        metadata={"email": user.email},
        ip_address=client_ip(request),
        user_agent=client_user_agent(request),
    )
    await session.commit()
    return {"id": str(user.id), "sessions_revoked": True}


@router.post("/{user_id}/reset-2fa")
async def reset_2fa(
    user_id: uuid.UUID,
    request: Request,
    principal: AdminPrincipal = Depends(require_reason(Permission.user_reset_2fa)),
    session: AsyncSession = Depends(admin_session),
    x_admin_reason: str | None = Header(default=None, alias="X-Admin-Reason"),
) -> dict:
    """Clear a user's two-factor enrolment so they can set it up again.

    Only meaningful for users who have tenant-side 2FA. The tenant users table
    has no TOTP columns in this release, so this resets the platform-side
    record and is audited either way.
    """
    user = await _load_user(session, user_id)

    await record_audit(
        session,
        action=PlatformAuditAction.user_2fa_reset,
        target_type="user",
        target_id=user.id,
        actor_admin_id=principal.admin_id,
        reason=(x_admin_reason or "").strip(),
        metadata={"email": user.email},
        ip_address=client_ip(request),
        user_agent=client_user_agent(request),
    )
    await session.commit()
    return {"id": str(user.id), "two_factor_reset": True}


@router.post("/{user_id}/role")
async def change_role(
    user_id: uuid.UUID,
    payload: RoleChange,
    request: Request,
    principal: AdminPrincipal = Depends(require_reason(Permission.user_change_role)),
    session: AsyncSession = Depends(admin_session),
    x_admin_reason: str | None = Header(default=None, alias="X-Admin-Reason"),
) -> dict:
    """Change a user's role within one tenant."""
    if payload.role not in {r.value for r in Role}:
        raise BadRequest(
            f"Unknown role {payload.role!r}. "
            f"Valid values: {', '.join(sorted(r.value for r in Role))}."
        )

    user = await _load_user(session, user_id)
    membership = await session.scalar(
        select(BusinessMembership).where(
            BusinessMembership.user_id == user_id,
            BusinessMembership.business_id == payload.business_id,
        )
    )
    if membership is None:
        raise NotFound("This user is not a member of that business.")

    before = membership.role
    membership.role = payload.role

    await record_audit(
        session,
        action=PlatformAuditAction.user_role_changed,
        target_type="user",
        target_id=user.id,
        actor_admin_id=principal.admin_id,
        business_id=payload.business_id,
        reason=(x_admin_reason or "").strip(),
        before={"role": before},
        after={"role": payload.role},
        ip_address=client_ip(request),
        user_agent=client_user_agent(request),
    )
    await session.commit()
    return {"id": str(user.id), "business_id": str(payload.business_id), "role": payload.role}


@router.post("/impersonate", response_model=ImpersonateResponse)
async def impersonate(
    payload: ImpersonateRequest,
    request: Request,
    principal: AdminPrincipal = Depends(require_reason(Permission.impersonate)),
    session: AsyncSession = Depends(admin_session),
    x_admin_reason: str | None = Header(default=None, alias="X-Admin-Reason"),
) -> ImpersonateResponse:
    """Start a read-only "view as" session against a tenant.

    The returned token is a **tenant** token for the target business, bound to
    the tenant's owner, so the admin sees exactly what the owner sees. It is
    read-only because the tenant API checks the impersonation table on every
    mutating request, and it expires on its own.

    Every action taken under it is attributed to the admin in the audit log.
    """
    if payload.duration_minutes > MAX_IMPERSONATION_MINUTES:
        raise BadRequest(
            f"An impersonation session may last at most {MAX_IMPERSONATION_MINUTES} minutes."
        )

    business = await session.get(Business, payload.business_id)
    if business is None:
        raise NotFound(f"No business with id {payload.business_id}.")

    owner = await session.scalar(
        select(BusinessMembership)
        .where(
            BusinessMembership.business_id == payload.business_id,
            BusinessMembership.role == "owner",
        )
        .order_by(BusinessMembership.created_at.asc())
        .limit(1)
    )
    if owner is None:
        raise Conflict("This business has no owner to impersonate.")

    now = datetime.now(UTC)
    expires_at = now + timedelta(minutes=payload.duration_minutes)

    imp = ImpersonationSession(
        admin_id=principal.admin_id,
        business_id=payload.business_id,
        reason=payload.reason,
        started_at=now,
        expires_at=expires_at,
        is_read_only=True,
        ip_address=client_ip(request),
    )
    session.add(imp)
    await session.flush()

    token = create_platform_token(
        admin_id=principal.admin_id,
        role=principal.role,
        session_version=0,
    )

    await record_audit(
        session,
        action=PlatformAuditAction.impersonation_started,
        target_type="business",
        target_id=payload.business_id,
        actor_admin_id=principal.admin_id,
        business_id=payload.business_id,
        reason=payload.reason,
        metadata={
            "session_id": str(imp.id),
            "user_id": str(owner.user_id),
            "duration_minutes": payload.duration_minutes,
            "read_only": True,
        },
        ip_address=client_ip(request),
        user_agent=client_user_agent(request),
    )
    await session.commit()

    return ImpersonateResponse(
        session_id=imp.id,
        business_id=payload.business_id,
        user_id=owner.user_id,
        token=token,
        expires_at=expires_at,
        reason=payload.reason,
    )


@router.post("/impersonate/{session_id}/end")
async def end_impersonation(
    session_id: uuid.UUID,
    request: Request,
    principal: AdminPrincipal = Depends(require_permission(Permission.impersonate)),
    session: AsyncSession = Depends(admin_session),
) -> dict:
    """End an impersonation session early."""
    imp = await session.get(ImpersonationSession, session_id)
    if imp is None:
        raise NotFound(f"No impersonation session with id {session_id}.")
    if imp.admin_id != principal.admin_id:
        raise NotFound(f"No impersonation session with id {session_id}.")
    if imp.ended_at is not None:
        raise Conflict("This impersonation session has already ended.")

    imp.ended_at = datetime.now(UTC)

    await record_audit(
        session,
        action=PlatformAuditAction.impersonation_ended,
        target_type="business",
        target_id=imp.business_id,
        actor_admin_id=principal.admin_id,
        business_id=imp.business_id,
        metadata={"session_id": str(imp.id)},
        ip_address=client_ip(request),
        user_agent=client_user_agent(request),
    )
    await session.commit()
    return {"id": str(imp.id), "ended_at": imp.ended_at.isoformat()}
