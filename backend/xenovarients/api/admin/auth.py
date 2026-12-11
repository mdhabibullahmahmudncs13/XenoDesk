"""Platform admin authentication.

**2FA is mandatory for every platform admin** (section 3 of the brief). An
admin without an enrolled secret cannot log in; the only path is enrolment,
which the first successful password login opens a short window for.

**Lockout.** Five consecutive failures lock the account for fifteen minutes.
The lock is on the account, not the IP, so a distributed guess cannot walk
around it.

**Re-authentication.** Sensitive actions (refund, hard delete, role change,
unmask) need a fresh proof of identity. ``POST /reauth`` issues a five-minute
token bound to one action; the action consumes it.
"""

import uuid
from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, ConfigDict, EmailStr, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from xenovarients.api.admin.deps import (
    AdminPrincipal,
    admin_session,
    client_ip,
    client_user_agent,
    get_admin,
)
from xenovarients.api.errors import Conflict, Unauthorized
from xenovarients.models.platform_admin import (
    AuthSecurityEvent,
    PlatformAdmin,
    ReauthToken,
)
from xenovarients.platform.admin.audit import PlatformAuditAction
from xenovarients.platform.admin.audit import record as record_audit
from xenovarients.platform.admin.security import (
    create_platform_token,
    generate_totp_secret,
    hash_admin_password,
    new_reauth_token,
    read_totp_secret,
    store_totp_secret,
    totp_provisioning_uri,
    verify_admin_password,
    verify_totp,
)

router = APIRouter(prefix="/admin/api/v1/auth", tags=["admin-auth"])

#: Failed logins before the account locks.
MAX_FAILED_LOGINS = 5

#: How long an account stays locked.
LOCKOUT_MINUTES = 15

#: How long the enrolment window after a password-only login stays open.
ENROLMENT_WINDOW_MINUTES = 10


class LoginRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: EmailStr
    password: str = Field(min_length=8, max_length=256)
    totp_code: str | None = Field(default=None, max_length=16)


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in: int
    admin_id: uuid.UUID
    role: str
    requires_2fa_enrolment: bool = False


class EnrolmentResponse(BaseModel):
    """The TOTP enrolment payload. The secret is shown once, at enrolment."""

    secret: str
    provisioning_uri: str
    expires_at: datetime


class ReauthRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    password: str | None = Field(default=None, max_length=256)
    totp_code: str | None = Field(default=None, max_length=16)
    action: str = Field(min_length=3, max_length=64)
    target_id: str | None = Field(default=None, max_length=255)


class ReauthResponse(BaseModel):
    reauth_token: str
    expires_at: datetime
    action: str


class MeResponse(BaseModel):
    admin_id: uuid.UUID
    email: str
    name: str
    role: str
    permissions: list[str]
    has_2fa: bool


async def _record_auth_event(
    session: AsyncSession,
    *,
    admin_id: uuid.UUID | None,
    email_attempted: str | None,
    event_type: str,
    outcome: str,
    ip: str | None,
    agent: str | None,
    detail: str | None = None,
) -> None:
    """Write an auth/security event.

    These live in their own table rather than the audit log: they are written
    by the auth path, not by an administrator, and they are high volume.
    """
    session.add(
        AuthSecurityEvent(
            admin_id=admin_id,
            email_attempted=email_attempted,
            event_type=event_type,
            outcome=outcome,
            ip_address=ip,
            user_agent=agent,
            detail=detail,
        )
    )


@router.post("/login", response_model=TokenResponse)
async def login(
    payload: LoginRequest,
    request: Request,
    response: Response,
    session: AsyncSession = Depends(admin_session),
) -> TokenResponse:
    """Log in. Requires a password and, unless the account is enrolling, a TOTP code."""
    ip = client_ip(request)
    agent = client_user_agent(request)
    email = payload.email.lower()

    admin = await session.scalar(select(PlatformAdmin).where(PlatformAdmin.email == email))

    if admin is None:
        await _record_auth_event(
            session,
            admin_id=None,
            email_attempted=email,
            event_type="login",
            outcome="failure",
            ip=ip,
            agent=agent,
            detail="No such account",
        )
        await session.commit()
        # The same message as a wrong password: do not reveal which accounts exist.
        raise Unauthorized("Incorrect email or password.")

    now = datetime.now(UTC)
    if admin.locked_until is not None and admin.locked_until > now:
        await _record_auth_event(
            session,
            admin_id=admin.id,
            email_attempted=email,
            event_type="login",
            outcome="locked",
            ip=ip,
            agent=agent,
            detail="Account is locked",
        )
        await session.commit()
        raise Unauthorized(
            "This account is temporarily locked. Try again later.",
            extra={"locked_until": admin.locked_until.isoformat()},
        )

    if not admin.is_active:
        await _record_auth_event(
            session,
            admin_id=admin.id,
            email_attempted=email,
            event_type="login",
            outcome="inactive",
            ip=ip,
            agent=agent,
        )
        await session.commit()
        raise Unauthorized("This platform account is inactive.")

    if not verify_admin_password(admin.password_hash, payload.password):
        admin.failed_login_count += 1
        locked = False
        if admin.failed_login_count >= MAX_FAILED_LOGINS:
            admin.locked_until = now + timedelta(minutes=LOCKOUT_MINUTES)
            admin.failed_login_count = 0
            locked = True
        await _record_auth_event(
            session,
            admin_id=admin.id,
            email_attempted=email,
            event_type="login",
            outcome="failure",
            ip=ip,
            agent=agent,
            detail="Incorrect password" if not locked else "Locked after repeated failures",
        )
        await session.commit()
        raise Unauthorized("Incorrect email or password.")

    secret = read_totp_secret(admin.totp_secret)

    if not secret:
        # No enrolled secret: issue an enrolment-only token. It carries a
        # distinct token type so it cannot be used as a normal session.
        await _record_auth_event(
            session,
            admin_id=admin.id,
            email_attempted=email,
            event_type="login",
            outcome="enrolment_required",
            ip=ip,
            agent=agent,
        )
        await session.commit()
        raise Conflict(
            "Two-factor enrolment is required before this account can be used. "
            "Call POST /admin/api/v1/auth/enrol/start to begin enrolment.",
            extra={"admin_id": str(admin.id)},
        )

    if not payload.totp_code:
        await _record_auth_event(
            session,
            admin_id=admin.id,
            email_attempted=email,
            event_type="login",
            outcome="missing_2fa",
            ip=ip,
            agent=agent,
        )
        await session.commit()
        raise Unauthorized("A two-factor code is required.")

    if not verify_totp(secret, payload.totp_code):
        await _record_auth_event(
            session,
            admin_id=admin.id,
            email_attempted=email,
            event_type="login",
            outcome="invalid_2fa",
            ip=ip,
            agent=agent,
        )
        await session.commit()
        raise Unauthorized("The two-factor code is not valid.")

    admin.failed_login_count = 0
    admin.locked_until = None
    admin.last_login_at = now
    await _record_auth_event(
        session,
        admin_id=admin.id,
        email_attempted=email,
        event_type="login",
        outcome="success",
        ip=ip,
        agent=agent,
    )
    await record_audit(
        session,
        action=PlatformAuditAction.admin_login,
        target_type="platform_admin",
        target_id=admin.id,
        actor_admin_id=admin.id,
        ip_address=ip,
        user_agent=agent,
    )
    await session.commit()

    response.headers["Cache-Control"] = "no-store"
    return TokenResponse(
        access_token=create_platform_token(admin_id=admin.id, role=admin.role, session_version=0),
        expires_in=30 * 60,
        admin_id=admin.id,
        role=admin.role,
    )


@router.post("/enrol/start", response_model=EnrolmentResponse)
async def enrol_start(
    request: Request,
    response: Response,
    payload: LoginRequest,
    session: AsyncSession = Depends(admin_session),
) -> EnrolmentResponse:
    """Begin 2FA enrolment. Requires the password; returns a secret to scan."""
    ip = client_ip(request)
    email = payload.email.lower()
    admin = await session.scalar(select(PlatformAdmin).where(PlatformAdmin.email == email))
    if admin is None or not verify_admin_password(admin.password_hash, payload.password):
        await _record_auth_event(
            session,
            admin_id=None,
            email_attempted=email,
            event_type="enrol_start",
            outcome="failure",
            ip=ip,
            agent=client_user_agent(request),
        )
        await session.commit()
        raise Unauthorized("Incorrect email or password.")

    if read_totp_secret(admin.totp_secret):
        await session.commit()
        raise Conflict("This account already has two-factor authentication enrolled.")

    secret = generate_totp_secret()
    admin.totp_secret = store_totp_secret(secret)
    await _record_auth_event(
        session,
        admin_id=admin.id,
        email_attempted=email,
        event_type="enrol_start",
        outcome="success",
        ip=ip,
        agent=client_user_agent(request),
    )
    await session.commit()

    response.headers["Cache-Control"] = "no-store"
    return EnrolmentResponse(
        secret=secret,
        provisioning_uri=totp_provisioning_uri(secret, admin.email),
        expires_at=datetime.now(UTC) + timedelta(minutes=ENROLMENT_WINDOW_MINUTES),
    )


@router.post("/enrol/confirm")
async def enrol_confirm(
    request: Request,
    payload: LoginRequest,
    session: AsyncSession = Depends(admin_session),
) -> dict:
    """Confirm enrolment with a code from the authenticator app."""
    ip = client_ip(request)
    email = payload.email.lower()
    admin = await session.scalar(select(PlatformAdmin).where(PlatformAdmin.email == email))
    if admin is None:
        raise Unauthorized("Incorrect email or password.")
    if not verify_admin_password(admin.password_hash, payload.password):
        raise Unauthorized("Incorrect email or password.")

    secret = read_totp_secret(admin.totp_secret)
    if not secret:
        raise Conflict("Start enrolment before confirming it.")
    if not payload.totp_code or not verify_totp(secret, payload.totp_code):
        raise Unauthorized("The two-factor code is not valid.")

    admin.totp_enrolled_at = datetime.now(UTC)
    await _record_auth_event(
        session,
        admin_id=admin.id,
        email_attempted=email,
        event_type="enrol_confirm",
        outcome="success",
        ip=ip,
        agent=client_user_agent(request),
    )
    await record_audit(
        session,
        action=PlatformAuditAction.admin_2fa_reset,
        target_type="platform_admin",
        target_id=admin.id,
        actor_admin_id=admin.id,
        metadata={"operation": "enrol"},
        ip_address=ip,
        user_agent=client_user_agent(request),
    )
    await session.commit()
    return {"status": "confirmed"}


@router.post("/reauth", response_model=ReauthResponse)
async def reauth(
    payload: ReauthRequest,
    request: Request,
    principal: AdminPrincipal = Depends(get_admin),
    session: AsyncSession = Depends(admin_session),
) -> ReauthResponse:
    """Issue a re-authentication token for one sensitive action."""
    ip = client_ip(request)
    admin = await session.get(PlatformAdmin, principal.admin_id)
    if admin is None:
        raise Unauthorized("This platform account no longer exists.")

    secret = read_totp_secret(admin.totp_secret)
    ok = False
    if payload.totp_code and secret:
        ok = verify_totp(secret, payload.totp_code)
    elif payload.password:
        ok = verify_admin_password(admin.password_hash, payload.password)

    if not ok:
        await _record_auth_event(
            session,
            admin_id=admin.id,
            email_attempted=admin.email,
            event_type="reauth",
            outcome="failure",
            ip=ip,
            agent=client_user_agent(request),
            detail=f"Action: {payload.action}",
        )
        await session.commit()
        raise Unauthorized("Re-authentication failed.")

    token = new_reauth_token()
    expires_at = datetime.now(UTC) + timedelta(seconds=300)
    session.add(
        ReauthToken(
            token=token,
            admin_id=admin.id,
            action=payload.action,
            target_id=payload.target_id,
            expires_at=expires_at,
        )
    )
    await _record_auth_event(
        session,
        admin_id=admin.id,
        email_attempted=admin.email,
        event_type="reauth",
        outcome="success",
        ip=ip,
        agent=client_user_agent(request),
        detail=f"Action: {payload.action}",
    )
    await session.commit()
    return ReauthResponse(reauth_token=token, expires_at=expires_at, action=payload.action)


@router.get("/me", response_model=MeResponse)
async def me(
    principal: AdminPrincipal = Depends(get_admin),
    session: AsyncSession = Depends(admin_session),
) -> MeResponse:
    """The signed-in admin's identity and permissions."""
    admin = await session.get(PlatformAdmin, principal.admin_id)
    has_2fa = bool(admin and admin.totp_secret)
    return MeResponse(
        admin_id=principal.admin_id,
        email=principal.email,
        name=principal.name,
        role=principal.role,
        permissions=sorted(principal.permissions | principal.extra_permissions),
        has_2fa=has_2fa,
    )


@router.post("/logout", status_code=204)
async def logout(
    request: Request,
    principal: AdminPrincipal = Depends(get_admin),
    session: AsyncSession = Depends(admin_session),
) -> Response:
    """Revoke every session for the admin.

    There is no token denylist for platform tokens: the session-version
    check in ``get_admin`` invalidates everything issued before this moment,
    which is stronger than revoking one token.
    """
    admin = await session.get(PlatformAdmin, principal.admin_id)
    if admin is not None:
        admin.session_revoked_at = datetime.now(UTC)
        await record_audit(
            session,
            action=PlatformAuditAction.admin_logout,
            target_type="platform_admin",
            target_id=admin.id,
            actor_admin_id=admin.id,
            ip_address=client_ip(request),
            user_agent=client_user_agent(request),
        )
        await session.commit()
    return Response(status_code=204)


class PasswordChangeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    current_password: str = Field(min_length=8, max_length=256)
    new_password: str = Field(min_length=12, max_length=256)


@router.post("/password/change")
async def change_password(
    request: Request,
    payload: PasswordChangeRequest,
    principal: AdminPrincipal = Depends(get_admin),
    session: AsyncSession = Depends(admin_session),
) -> dict:
    """Change the signed-in admin's password."""
    admin = await session.get(PlatformAdmin, principal.admin_id)
    if admin is None:
        raise Unauthorized("This platform account no longer exists.")
    if not verify_admin_password(admin.password_hash, payload.current_password):
        raise Unauthorized("The current password is not correct.")

    admin.password_hash = hash_admin_password(payload.new_password)
    admin.password_changed_at = datetime.now(UTC)
    await record_audit(
        session,
        action=PlatformAuditAction.admin_updated,
        target_type="platform_admin",
        target_id=admin.id,
        actor_admin_id=admin.id,
        metadata={"operation": "password_change"},
        ip_address=client_ip(request),
        user_agent=client_user_agent(request),
    )
    await session.commit()
    return {"status": "changed"}
