"""Admin request dependencies: authentication, permissions, re-auth, reasons.

The chain, in order:

    get_admin        → resolves the platform token to a PlatformAdmin
    require_permission → checks the permission against role + grants
    require_reason   → checks that a destructive action carries a written reason
    require_reauth   → checks a fresh proof of identity for sensitive actions

**These are separate from the tenant dependency chain on purpose.** A tenant
token has no platform audience, so it fails at the first step with a 401 —
it never reaches a permission check, and it can never be confused with a
platform admin (AD-T09).
"""

import uuid
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from fastapi import Depends, Header, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from xenovarients.api.admin.rbac import (
    REASON_REQUIRED_PERMISSIONS,
    REAUTH_PERMISSIONS,
    SUPER_ADMIN_ONLY,
    Permission,
    permissions_for_role,
)
from xenovarients.api.errors import BadRequest, Forbidden, Unauthorized
from xenovarients.db.session import SessionLocal
from xenovarients.db.tenant import install_tenant_filter, reset_tenant
from xenovarients.models.platform_admin import (
    PlatformAdmin,
    PlatformRole,
    PlatformRoleGrant,
    ReauthToken,
)
from xenovarients.platform.admin.security import PlatformAuthError, decode_platform_token


@dataclass
class AdminPrincipal:
    """The authenticated platform admin and what they may do."""

    admin_id: uuid.UUID
    email: str
    name: str
    role: str
    permissions: frozenset[str] = field(default_factory=frozenset)
    extra_permissions: frozenset[str] = field(default_factory=frozenset)

    def has(self, permission: str) -> bool:
        return permission in self.permissions or permission in self.extra_permissions

    @property
    def is_super_admin(self) -> bool:
        return self.role == PlatformRole.super_admin.value


async def get_admin(
    authorization: str | None = Header(default=None),
) -> AdminPrincipal:
    """Resolve a platform token to the admin it names.

    A tenant token fails here: it carries no platform audience, so decoding it
    raises and the request is rejected as unauthorized.
    """
    if not authorization:
        raise Unauthorized("Missing Authorization header.")
    scheme, _, token = authorization.partition(" ")
    if scheme.lower() != "bearer" or not token:
        raise Unauthorized("Authorization header must be 'Bearer <token>'.")
    try:
        claims = decode_platform_token(token)
    except PlatformAuthError as exc:
        raise Unauthorized(str(exc)) from exc

    subject = claims.get("sub")
    if not subject:
        raise Unauthorized("Platform token has no subject.")
    try:
        admin_id = uuid.UUID(subject)
    except ValueError as exc:
        raise Unauthorized("Platform token subject is not a valid id.") from exc

    async with SessionLocal() as session:
        install_tenant_filter(session)
        try:
            admin = await session.get(PlatformAdmin, admin_id)
            if admin is None:
                raise Unauthorized("This platform account no longer exists.")
            if not admin.is_active:
                raise Unauthorized("This platform account is inactive.")

            # A session revocation invalidates tokens issued before it.
            revoked_at = admin.session_revoked_at
            if revoked_at is not None:
                issued_at = datetime.fromtimestamp(int(claims.get("iat", 0)), tz=UTC)
                if issued_at < revoked_at:
                    raise Unauthorized("This session has been revoked.")

            granted = frozenset(
                (await session.scalars(
                    select(PlatformRoleGrant.permission).where(
                        PlatformRoleGrant.admin_id == admin.id
                    )
                )).all()
            )
        finally:
            reset_tenant()

    return AdminPrincipal(
        admin_id=admin.id,
        email=admin.email,
        name=admin.name,
        role=admin.role,
        permissions=permissions_for_role(admin.role),
        extra_permissions=granted,
    )


def require_permission(permission: str) -> Callable[..., AdminPrincipal]:
    """Dependency factory: the caller must hold ``permission``."""

    async def _dependency(principal: AdminPrincipal = Depends(get_admin)) -> AdminPrincipal:
        if not principal.has(permission):
            raise Forbidden(
                f"This action requires the {permission} permission.",
                extra={"required_permission": permission, "role": principal.role},
            )
        if permission in SUPER_ADMIN_ONLY and not principal.is_super_admin:
            raise Forbidden(
                f"The {permission} permission is restricted to Super Admins.",
                extra={"required_permission": permission, "role": principal.role},
            )
        return principal

    return _dependency


def require_any_permission(*permissions: str) -> Callable[..., AdminPrincipal]:
    """Dependency factory: the caller must hold at least one permission."""

    async def _dependency(principal: AdminPrincipal = Depends(get_admin)) -> AdminPrincipal:
        if not any(principal.has(p) for p in permissions):
            raise Forbidden(
                "This action requires one of: " + ", ".join(permissions) + ".",
                extra={"required_permissions": list(permissions), "role": principal.role},
            )
        return principal

    return _dependency


def require_reason(permission: str) -> Callable[..., AdminPrincipal]:
    """Dependency factory: the caller must hold the permission *and* give a reason.

    The reason arrives in the ``X-Admin-Reason`` header, so it applies to every
    mutating call without the body schema having to carry it.

    **The permission is checked here too, not only the reason.** Every caller
    passes the permission it means to require, so checking it here means a
    route cannot accidentally leave a mutating action unguarded by naming only
    the reason. Listing it separately at the call site is easy to forget and
    impossible to notice in review.
    """

    async def _dependency(
        principal: AdminPrincipal = Depends(get_admin),
        x_admin_reason: str | None = Header(default=None, alias="X-Admin-Reason"),
    ) -> AdminPrincipal:
        if not principal.has(permission):
            raise Forbidden(
                f"This action requires the {permission} permission.",
                extra={"required_permission": permission, "role": principal.role},
            )
        if permission in SUPER_ADMIN_ONLY and not principal.is_super_admin:
            raise Forbidden(
                f"The {permission} permission is restricted to Super Admins.",
                extra={"required_permission": permission, "role": principal.role},
            )
        if permission not in REASON_REQUIRED_PERMISSIONS:
            return principal
        reason = (x_admin_reason or "").strip()
        if len(reason) < 10:
            raise BadRequest(
                "This action requires a written reason of at least 10 characters. "
                "Send it in the X-Admin-Reason header.",
                extra={"required_permission": permission},
            )
        return principal

    return _dependency


def require_reauth(permission: str) -> Callable[..., AdminPrincipal]:
    """Dependency factory: the caller must present a fresh proof of identity.

    The proof is a ``X-Reauth-Token`` header carrying a token issued by
    ``POST /admin/api/v1/auth/reauth``. The token is bound to the action and
    consumed on use, so one re-authentication cannot authorise several
    different destructive operations.
    """

    async def _dependency(
        principal: AdminPrincipal = Depends(get_admin),
        x_reauth_token: str | None = Header(default=None, alias="X-Reauth-Token"),
    ) -> AdminPrincipal:
        if not principal.has(permission):
            raise Forbidden(
                f"This action requires the {permission} permission.",
                extra={"required_permission": permission, "role": principal.role},
            )
        if permission not in REAUTH_PERMISSIONS:
            return principal
        if not x_reauth_token:
            raise Unauthorized(
                "This action requires re-authentication. "
                "Obtain a token from POST /admin/api/v1/auth/reauth and send it "
                "in the X-Reauth-Token header.",
                extra={"required_permission": permission},
            )

        async with SessionLocal() as session:
            install_tenant_filter(session)
            try:
                record = await session.scalar(
                    select(ReauthToken).where(ReauthToken.token == x_reauth_token)
                )
                if record is None or record.admin_id != principal.admin_id:
                    raise Unauthorized("The re-authentication token is not valid.")
                if record.consumed_at is not None:
                    raise Unauthorized("This re-authentication token has already been used.")
                if record.expires_at < datetime.now(UTC):
                    raise Unauthorized("The re-authentication token has expired.")
                if record.action != permission:
                    raise Unauthorized(
                        "This re-authentication token was issued for a different action.",
                        extra={"issued_for": record.action, "required_permission": permission},
                    )
                record.consumed_at = datetime.now(UTC)
                await session.commit()
            finally:
                reset_tenant()
        return principal

    return _dependency


def require_all(*guards: Callable[..., AdminPrincipal]) -> Callable[..., AdminPrincipal]:
    """Dependency factory: every guard must pass.

    A route that needs a permission, a written reason *and* a fresh proof of
    identity lists all three::

        principal: AdminPrincipal = Depends(
            require_all(
                require_permission(Permission.billing_refund),
                require_reason(Permission.billing_refund),
                require_reauth(Permission.billing_refund),
            )
        )

    The guards run in the order they are given, and the first one to fail ends
    the request.

    Each guard is mounted as its own FastAPI dependency rather than called
    directly, so FastAPI resolves its header parameters (``X-Admin-Reason``,
    ``X-Reauth-Token``) before the guard runs. Calling a guard by hand would
    leave those parameters as ``Header`` objects instead of strings.

    **Why this exists.** Composing the guards by hand — passing one factory's
    output into another's argument — silently disables the inner guard. The
    outer factory reads a permission *name*, so it would be handed a callable
    instead, find that callable in neither ``REAUTH_PERMISSIONS`` nor
    ``REASON_REQUIRED_PERMISSIONS``, and return early without checking
    anything. The route still looks guarded in the source, and the request
    still carries the header. That failure is invisible, so it is made
    impossible here.
    """

    async def _dependency(
        principal: AdminPrincipal = Depends(get_admin),
        **_: AdminPrincipal,
    ) -> AdminPrincipal:
        # The guards have already run by the time this body is reached: each
        # one is a dependency, so a failure in any of them ends the request
        # before it gets here.
        return principal

    # Each guard becomes a keyword-only parameter with its own ``Depends``,
    # so FastAPI resolves its header parameters before the guard body runs.
    _dependency.__signature__ = _signature_for(guards)
    return _dependency


def _signature_for(guards: tuple[Callable[..., AdminPrincipal], ...]) -> Any:
    """Build the signature of a composed guard.

    Each guard becomes a keyword-only parameter whose default is
    ``Depends(guard)``, so FastAPI treats it as a sub-dependency and resolves
    its own header parameters (``X-Admin-Reason``, ``X-Reauth-Token``) before
    the guard body runs.
    """
    import inspect

    parameters = [
        inspect.Parameter(
            "principal",
            inspect.Parameter.KEYWORD_ONLY,
            annotation=AdminPrincipal,
            default=Depends(get_admin),
        ),
        *[
            inspect.Parameter(
                f"guard_{index}",
                inspect.Parameter.KEYWORD_ONLY,
                annotation=AdminPrincipal,
                default=Depends(guard),
            )
            for index, guard in enumerate(guards)
        ],
    ]
    return inspect.Signature(parameters)


async def admin_session() -> AsyncIterator[AsyncSession]:
    """A session with no tenant bound.

    Platform tables are not tenant-scoped, so there is no business to bind.
    """
    async with SessionLocal() as session:
        install_tenant_filter(session)
        try:
            yield session
        finally:
            await session.rollback()
            reset_tenant()


async def require_view_permission(
    view_name: str,
    principal: AdminPrincipal = Depends(get_admin),
) -> AdminPrincipal:
    """Dependency: the caller must hold the permission of the named log view.

    The permission a view needs depends on the view, and the view is a path
    parameter — so the check cannot be a fixed ``require_permission(...)`` on
    the route. FastAPI resolves path parameters into dependencies, so this
    reads the view name off the request and checks the matching permission.

    An unknown view name is a 404, not a 403: the caller asked for something
    that does not exist, and telling them "forbidden" would suggest it does.
    """
    from xenovarients.api.errors import NotFound
    from xenovarients.platform.admin.log_views import LOG_VIEWS

    view = LOG_VIEWS.get(view_name)
    if view is None:
        raise NotFound(
            f"There is no log view named {view_name!r}.",
            extra={"available_views": sorted(LOG_VIEWS)},
        )
    if not principal.has(view.permission):
        raise Forbidden(
            f"This view requires the {view.permission} permission.",
            extra={"required_permission": view.permission, "role": principal.role},
        )
    return principal


def client_ip(request: Request) -> str | None:
    """The caller's IP, honouring a proxy header when present."""
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",")[0].strip()[:45]
    return request.client.host if request.client else None


def client_user_agent(request: Request) -> str | None:
    """The caller's user agent, truncated to fit the column."""
    agent = request.headers.get("user-agent")
    return agent[:255] if agent else None


#: Convenience dependencies for the permissions used most.
require_admin_view = require_permission(Permission.business_view)
require_billing_view = require_permission(Permission.billing_view)
require_logs_view = require_any_permission(
    Permission.logs_audit_view,
    Permission.logs_messaging_view,
    Permission.logs_inbound_view,
    Permission.logs_ai_view,
    Permission.logs_auth_view,
    Permission.logs_jobs_view,
    Permission.logs_system_view,
)
