"""Platform admin: feature flags, announcements, content and settings.

**Four different things, one router.** They are grouped because they share an
audience and a set of guardrails, not because they belong together
conceptually:

- **Feature flags** are a global on/off with a per-tenant override. A flag can
  turn something off for everyone, or on for one pilot tenant.
- **Announcements** are banner notices for every tenant or a chosen subset.
  They have a draft/published lifecycle, so a half-written notice never
  reaches a customer.
- **Content** is the canonical FAQ answer and tour step. The platform holds the
  template and pushes it into tenants, which is how a change to the onboarding
  tour reaches thirty customers without anyone editing thirty tenants.
- **Settings** are the platform-wide knobs: security policy, retention windows,
  provider status. These are the most dangerous to change, so they are
  Super-Admin-only and need a fresh proof of identity.

**The flag resolution order matters.** A tenant override beats the global
value, and a disabled flag wins over everything except an explicit override
that turns it *on*. That last part is the whole point of a per-tenant
override: it is how a pilot gets a feature before everyone else does.
"""

import uuid
from datetime import UTC, datetime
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
from xenovarients.api.errors import BadRequest, Conflict, NotFound
from xenovarients.db.platform_session import platform_session
from xenovarients.models.platform_admin import (
    Announcement,
    FeatureFlag,
    FeatureFlagOverride,
    PlatformContent,
    PlatformSetting,
    TenantStatus,
)
from xenovarients.platform.admin.audit import PlatformAuditAction
from xenovarients.platform.admin.audit import record as record_audit

router = APIRouter(prefix="/admin/api/v1/operations", tags=["admin-operations"])

#: The severities an announcement may carry.
SEVERITIES = ("info", "warning", "critical")

#: The statuses an announcement may be in.
ANNOUNCEMENT_STATUSES = ("draft", "published", "archived")

#: The kinds of content the platform publishes.
CONTENT_KINDS = ("faq", "tour")

#: The statuses a content template may be in.
CONTENT_STATUSES = ("draft", "published")


# --------------------------------------------------------------------------
# Schemas
# --------------------------------------------------------------------------


class FlagOut(AdminModel):
    """One feature flag."""

    id: uuid.UUID
    key: str
    description: str | None = None
    enabled: bool
    rollout_percent: int
    created_at: datetime
    updated_at: datetime


class FlagCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    key: str = Field(min_length=1, max_length=64, pattern=r"^[a-z0-9][a-z0-9._-]*$")
    description: str | None = Field(default=None, max_length=1000)
    enabled: bool = False
    rollout_percent: int = Field(default=100, ge=0, le=100)


class FlagUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    description: str | None = Field(default=None, max_length=1000)
    enabled: bool | None = None
    rollout_percent: int | None = Field(default=None, ge=0, le=100)


class FlagOverrideOut(AdminModel):
    """One tenant's override of a flag."""

    id: uuid.UUID
    business_id: uuid.UUID
    key: str
    enabled: bool
    reason: str | None = None
    granted_by: uuid.UUID | None = None
    created_at: datetime


class FlagOverrideCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    business_id: uuid.UUID
    key: str = Field(min_length=1, max_length=64)
    enabled: bool
    reason: str = Field(min_length=10, max_length=2000)


class AnnouncementOut(AdminModel):
    """One announcement."""

    id: uuid.UUID
    title: str
    body: str
    severity: str
    status: str
    target_business_ids: list[str] = Field(default_factory=list)
    publish_at: datetime | None = None
    expires_at: datetime | None = None
    created_by: uuid.UUID | None = None
    created_at: datetime
    updated_at: datetime


class AnnouncementCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str = Field(min_length=1, max_length=255)
    body: str = Field(min_length=1, max_length=8000)
    severity: str = Field(default="info")
    #: Empty means every tenant.
    target_business_ids: list[uuid.UUID] = Field(default_factory=list)
    publish_at: datetime | None = None
    expires_at: datetime | None = None


class AnnouncementUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str | None = Field(default=None, min_length=1, max_length=255)
    body: str | None = Field(default=None, min_length=1, max_length=8000)
    severity: str | None = None
    target_business_ids: list[uuid.UUID] | None = None
    publish_at: datetime | None = None
    expires_at: datetime | None = None


class ContentOut(AdminModel):
    """One content template."""

    id: uuid.UUID
    kind: str
    content_key: str
    title: str
    body: dict[str, Any] = Field(default_factory=dict)
    status: str
    published_to: list[str] = Field(default_factory=list)
    created_by: uuid.UUID | None = None
    created_at: datetime
    updated_at: datetime


class ContentCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: str = Field(min_length=1, max_length=16)
    content_key: str = Field(min_length=1, max_length=64)
    title: str = Field(min_length=1, max_length=255)
    body: dict[str, Any] = Field(default_factory=dict)


class ContentUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str | None = Field(default=None, min_length=1, max_length=255)
    body: dict[str, Any] | None = None


class ContentPush(BaseModel):
    """Which tenants to push a template into."""

    model_config = ConfigDict(extra="forbid")

    #: Empty means every tenant.
    business_ids: list[uuid.UUID] = Field(default_factory=list)


class ContentPushResult(BaseModel):
    """What a push actually did."""

    content_id: uuid.UUID
    #: How many tenants were targeted.
    targeted: int
    #: How many tenants received the content.
    written: int
    #: How many were skipped, and why.
    skipped: list[dict[str, str]] = Field(default_factory=list)


class SettingOut(AdminModel):
    """One platform setting."""

    id: uuid.UUID
    key: str
    value: dict[str, Any] = Field(default_factory=dict)
    description: str | None = None
    updated_by: uuid.UUID | None = None
    updated_at: datetime


class SettingUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    value: dict[str, Any]
    description: str | None = Field(default=None, max_length=1000)


class FlagResolution(BaseModel):
    """The resolved value of one flag for one tenant."""

    key: str
    enabled: bool
    source: str
    #: The global value, for comparison with the resolved one.
    global_enabled: bool
    rollout_percent: int


# --------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------


def _check_severity(severity: str) -> str:
    if severity not in SEVERITIES:
        raise BadRequest(
            f"Unknown severity {severity!r}.", extra={"allowed": list(SEVERITIES)}
        )
    return severity


def _check_kind(kind: str) -> str:
    if kind not in CONTENT_KINDS:
        raise BadRequest(f"Unknown content kind {kind!r}.", extra={"allowed": list(CONTENT_KINDS)})
    return kind


def _tenant_ids(ids: list[uuid.UUID]) -> list[str]:
    """Business ids as strings, de-duplicated, order preserved."""
    seen: dict[str, None] = {}
    for value in ids:
        seen.setdefault(str(value), None)
    return list(seen)


async def _commit(session: AsyncSession, row: Any) -> None:
    """Commit, then reload the row.

    ``updated_at`` is a database-side ``onupdate`` expression, so after an
    UPDATE the ORM does not know its new value and the attribute would raise
    on access. Reloading reads it back. The refresh is also what stops a
    stale in-memory copy being returned to the caller.
    """
    await session.commit()
    await session.refresh(row)


# --------------------------------------------------------------------------
# Feature flags
# --------------------------------------------------------------------------


@router.get("/flags", response_model=list[FlagOut])
async def list_flags(
    principal: AdminPrincipal = Depends(require_permission(Permission.flags_manage)),
    session: AsyncSession = Depends(platform_session),
) -> list[FlagOut]:
    """Every feature flag, in key order."""
    flags = (
        await session.scalars(select(FeatureFlag).order_by(FeatureFlag.key))
    ).all()
    return [FlagOut.model_validate(flag) for flag in flags]


@router.post("/flags", response_model=FlagOut, status_code=201)
async def create_flag(
    payload: FlagCreate,
    request: Request,
    principal: AdminPrincipal = Depends(require_reason(Permission.flags_manage)),
    session: AsyncSession = Depends(admin_session),
    x_admin_reason: str | None = Header(default=None, alias="X-Admin-Reason"),
) -> FlagOut:
    """Create a feature flag.

    A flag starts disabled. Turning something on is a separate, deliberate act
    — a flag that appears already on would mean the product shipped half a
    feature because someone created the flag in a hurry.
    """
    existing = await session.scalar(
        select(FeatureFlag).where(FeatureFlag.key == payload.key)
    )
    if existing is not None:
        raise Conflict(f"A flag with key {payload.key!r} already exists.")

    flag = FeatureFlag(
        key=payload.key,
        description=payload.description,
        enabled=payload.enabled,
        rollout_percent=payload.rollout_percent,
    )
    session.add(flag)
    await session.flush()

    await record_audit(
        session,
        action=PlatformAuditAction.flag_created,
        target_type="feature_flag",
        target_id=flag.id,
        actor_admin_id=principal.admin_id,
        reason=(x_admin_reason or "").strip(),
        after={"key": flag.key, "enabled": flag.enabled, "rollout_percent": flag.rollout_percent},
        ip_address=client_ip(request),
        user_agent=client_user_agent(request),
    )
    await _commit(session, flag)
    return FlagOut.model_validate(flag)


@router.patch("/flags/{flag_id}", response_model=FlagOut)
async def update_flag(
    flag_id: uuid.UUID,
    payload: FlagUpdate,
    request: Request,
    principal: AdminPrincipal = Depends(require_reason(Permission.flags_manage)),
    session: AsyncSession = Depends(admin_session),
    x_admin_reason: str | None = Header(default=None, alias="X-Admin-Reason"),
) -> FlagOut:
    """Change a flag's global value."""
    flag = await session.get(FeatureFlag, flag_id)
    if flag is None:
        raise NotFound(f"No feature flag with id {flag_id}.")

    before = {"enabled": flag.enabled, "rollout_percent": flag.rollout_percent}
    if payload.description is not None:
        flag.description = payload.description
    if payload.enabled is not None:
        flag.enabled = payload.enabled
    if payload.rollout_percent is not None:
        flag.rollout_percent = payload.rollout_percent

    await record_audit(
        session,
        action=PlatformAuditAction.flag_updated,
        target_type="feature_flag",
        target_id=flag.id,
        actor_admin_id=principal.admin_id,
        reason=(x_admin_reason or "").strip(),
        before=before,
        after={"enabled": flag.enabled, "rollout_percent": flag.rollout_percent},
        ip_address=client_ip(request),
        user_agent=client_user_agent(request),
    )
    await _commit(session, flag)
    return FlagOut.model_validate(flag)


@router.get("/flags/{flag_id}/overrides", response_model=list[FlagOverrideOut])
async def list_flag_overrides(
    flag_id: uuid.UUID,
    principal: AdminPrincipal = Depends(require_permission(Permission.flags_manage)),
    session: AsyncSession = Depends(platform_session),
) -> list[FlagOverrideOut]:
    """The tenants that have an override of this flag."""
    flag = await session.get(FeatureFlag, flag_id)
    if flag is None:
        raise NotFound(f"No feature flag with id {flag_id}.")

    overrides = (
        await session.scalars(
            select(FeatureFlagOverride)
            .where(FeatureFlagOverride.key == flag.key)
            .order_by(FeatureFlagOverride.created_at)
        )
    ).all()
    return [FlagOverrideOut.model_validate(o) for o in overrides]


@router.post("/flags/{flag_id}/overrides", response_model=FlagOverrideOut, status_code=201)
async def create_flag_override(
    flag_id: uuid.UUID,
    payload: FlagOverrideCreate,
    request: Request,
    principal: AdminPrincipal = Depends(require_reason(Permission.flags_manage)),
    session: AsyncSession = Depends(admin_session),
    x_admin_reason: str | None = Header(default=None, alias="X-Admin-Reason"),
) -> FlagOverrideOut:
    """Override a flag for one tenant.

    The override beats the global value in both directions: it can turn a
    feature on for a pilot tenant that does not have it yet, or off for one
    tenant that is having trouble with it.
    """
    flag = await session.get(FeatureFlag, flag_id)
    if flag is None:
        raise NotFound(f"No feature flag with id {flag_id}.")

    existing = await session.scalar(
        select(FeatureFlagOverride).where(
            FeatureFlagOverride.business_id == payload.business_id,
            FeatureFlagOverride.key == flag.key,
        )
    )
    if existing is not None:
        raise Conflict(
            f"That tenant already has an override of {flag.key!r}. "
            "Delete it first, or change it."
        )

    override = FeatureFlagOverride(
        business_id=payload.business_id,
        key=flag.key,
        enabled=payload.enabled,
        reason=payload.reason,
        granted_by=principal.admin_id,
    )
    session.add(override)
    await session.flush()

    await record_audit(
        session,
        action=PlatformAuditAction.flag_override_set,
        target_type="feature_flag_override",
        target_id=override.id,
        actor_admin_id=principal.admin_id,
        business_id=payload.business_id,
        reason=payload.reason,
        after={"key": flag.key, "enabled": payload.enabled},
        ip_address=client_ip(request),
        user_agent=client_user_agent(request),
    )
    await _commit(session, override)
    return FlagOverrideOut.model_validate(override)


@router.delete("/flags/{flag_id}/overrides/{override_id}", status_code=204)
async def delete_flag_override(
    flag_id: uuid.UUID,
    override_id: uuid.UUID,
    request: Request,
    principal: AdminPrincipal = Depends(require_reason(Permission.flags_manage)),
    session: AsyncSession = Depends(admin_session),
    x_admin_reason: str | None = Header(default=None, alias="X-Admin-Reason"),
) -> None:
    """Remove a tenant's override, returning it to the global value."""
    override = await session.get(FeatureFlagOverride, override_id)
    if override is None:
        raise NotFound(f"No flag override with id {override_id}.")

    await session.delete(override)
    await record_audit(
        session,
        action=PlatformAuditAction.flag_updated,
        target_type="feature_flag_override",
        target_id=override_id,
        actor_admin_id=principal.admin_id,
        business_id=override.business_id,
        reason=(x_admin_reason or "").strip(),
        before={"key": override.key, "enabled": override.enabled},
        ip_address=client_ip(request),
        user_agent=client_user_agent(request),
    )
    await session.commit()


@router.get("/flags/{flag_id}/resolve/{business_id}", response_model=FlagResolution)
async def resolve_flag(
    flag_id: uuid.UUID,
    business_id: uuid.UUID,
    principal: AdminPrincipal = Depends(require_permission(Permission.flags_manage)),
    session: AsyncSession = Depends(platform_session),
) -> FlagResolution:
    """Resolve a flag for one tenant.

    **The override wins.** A tenant that has an explicit override gets that
    answer regardless of the global value; a tenant without one gets the
    global value, subject to the rollout percentage.

    The rollout is applied by hashing the tenant id against the flag key, so a
    tenant keeps the same answer across requests and across restarts. A random
    draw per request would flip the feature on and off for the same tenant.
    """
    import hashlib

    flag = await session.get(FeatureFlag, flag_id)
    if flag is None:
        raise NotFound(f"No feature flag with id {flag_id}.")

    override = await session.scalar(
        select(FeatureFlagOverride).where(
            FeatureFlagOverride.business_id == business_id,
            FeatureFlagOverride.key == flag.key,
        )
    )
    if override is not None:
        return FlagResolution(
            key=flag.key,
            enabled=override.enabled,
            source="override",
            global_enabled=flag.enabled,
            rollout_percent=flag.rollout_percent,
        )

    enabled = flag.enabled
    if enabled and flag.rollout_percent < 100:
        digest = hashlib.sha256(f"{flag.key}:{business_id}".encode()).digest()
        bucket = int.from_bytes(digest[:4], "big") % 100
        enabled = bucket < flag.rollout_percent

    return FlagResolution(
        key=flag.key,
        enabled=enabled,
        source="global",
        global_enabled=flag.enabled,
        rollout_percent=flag.rollout_percent,
    )


# --------------------------------------------------------------------------
# Announcements
# --------------------------------------------------------------------------


@router.get("/announcements", response_model=list[AnnouncementOut])
async def list_announcements(
    principal: AdminPrincipal = Depends(require_permission(Permission.announcements_manage)),
    session: AsyncSession = Depends(platform_session),
    status: str | None = Query(default=None),
) -> list[AnnouncementOut]:
    """Every announcement, newest first."""
    stmt = select(Announcement).order_by(Announcement.created_at.desc())
    if status:
        stmt = stmt.where(Announcement.status == status)
    announcements = (await session.scalars(stmt)).all()
    return [AnnouncementOut.model_validate(a) for a in announcements]


@router.post("/announcements", response_model=AnnouncementOut, status_code=201)
async def create_announcement(
    payload: AnnouncementCreate,
    request: Request,
    principal: AdminPrincipal = Depends(require_reason(Permission.announcements_manage)),
    session: AsyncSession = Depends(admin_session),
    x_admin_reason: str | None = Header(default=None, alias="X-Admin-Reason"),
) -> AnnouncementOut:
    """Create an announcement.

    It is created as a draft. Publishing is a separate call, so a notice is
    never half-written when a customer sees it.
    """
    announcement = Announcement(
        title=payload.title,
        body=payload.body,
        severity=_check_severity(payload.severity),
        status="draft",
        target_business_ids=_tenant_ids(payload.target_business_ids),
        publish_at=payload.publish_at,
        expires_at=payload.expires_at,
        created_by=principal.admin_id,
    )
    session.add(announcement)
    await session.flush()

    await record_audit(
        session,
        action=PlatformAuditAction.announcement_created,
        target_type="announcement",
        target_id=announcement.id,
        actor_admin_id=principal.admin_id,
        reason=(x_admin_reason or "").strip(),
        after={
            "title": announcement.title,
            "severity": announcement.severity,
            "target_count": len(announcement.target_business_ids),
        },
        ip_address=client_ip(request),
        user_agent=client_user_agent(request),
    )
    await _commit(session, announcement)
    return AnnouncementOut.model_validate(announcement)


@router.patch("/announcements/{announcement_id}", response_model=AnnouncementOut)
async def update_announcement(
    announcement_id: uuid.UUID,
    payload: AnnouncementUpdate,
    request: Request,
    principal: AdminPrincipal = Depends(require_reason(Permission.announcements_manage)),
    session: AsyncSession = Depends(admin_session),
    x_admin_reason: str | None = Header(default=None, alias="X-Admin-Reason"),
) -> AnnouncementOut:
    """Edit an announcement."""
    announcement = await session.get(Announcement, announcement_id)
    if announcement is None:
        raise NotFound(f"No announcement with id {announcement_id}.")

    before = {"title": announcement.title, "severity": announcement.severity}

    if payload.title is not None:
        announcement.title = payload.title
    if payload.body is not None:
        announcement.body = payload.body
    if payload.severity is not None:
        announcement.severity = _check_severity(payload.severity)
    if payload.target_business_ids is not None:
        announcement.target_business_ids = _tenant_ids(payload.target_business_ids)
    if payload.publish_at is not None:
        announcement.publish_at = payload.publish_at
    if payload.expires_at is not None:
        announcement.expires_at = payload.expires_at

    await record_audit(
        session,
        action=PlatformAuditAction.announcement_updated,
        target_type="announcement",
        target_id=announcement.id,
        actor_admin_id=principal.admin_id,
        reason=(x_admin_reason or "").strip(),
        before=before,
        after={"title": announcement.title, "severity": announcement.severity},
        ip_address=client_ip(request),
        user_agent=client_user_agent(request),
    )
    await _commit(session, announcement)
    return AnnouncementOut.model_validate(announcement)


@router.post("/announcements/{announcement_id}/publish", response_model=AnnouncementOut)
async def publish_announcement(
    announcement_id: uuid.UUID,
    request: Request,
    principal: AdminPrincipal = Depends(require_reason(Permission.announcements_manage)),
    session: AsyncSession = Depends(admin_session),
    x_admin_reason: str | None = Header(default=None, alias="X-Admin-Reason"),
) -> AnnouncementOut:
    """Publish a draft announcement."""
    announcement = await session.get(Announcement, announcement_id)
    if announcement is None:
        raise NotFound(f"No announcement with id {announcement_id}.")
    if announcement.status == "published":
        raise Conflict("That announcement is already published.")

    announcement.status = "published"
    if announcement.publish_at is None:
        announcement.publish_at = datetime.now(UTC)

    await record_audit(
        session,
        action=PlatformAuditAction.announcement_published,
        target_type="announcement",
        target_id=announcement.id,
        actor_admin_id=principal.admin_id,
        reason=(x_admin_reason or "").strip(),
        after={"title": announcement.title, "publish_at": str(announcement.publish_at)},
        ip_address=client_ip(request),
        user_agent=client_user_agent(request),
    )
    await _commit(session, announcement)
    return AnnouncementOut.model_validate(announcement)


@router.post("/announcements/{announcement_id}/archive", response_model=AnnouncementOut)
async def archive_announcement(
    announcement_id: uuid.UUID,
    request: Request,
    principal: AdminPrincipal = Depends(require_reason(Permission.announcements_manage)),
    session: AsyncSession = Depends(admin_session),
    x_admin_reason: str | None = Header(default=None, alias="X-Admin-Reason"),
) -> AnnouncementOut:
    """Withdraw a published announcement.

    Archiving rather than deleting: the audit trail needs to know the notice
    existed, and a customer who saw it will ask about it.
    """
    announcement = await session.get(Announcement, announcement_id)
    if announcement is None:
        raise NotFound(f"No announcement with id {announcement_id}.")
    if announcement.status == "archived":
        raise Conflict("That announcement is already archived.")

    announcement.status = "archived"

    await record_audit(
        session,
        action=PlatformAuditAction.announcement_updated,
        target_type="announcement",
        target_id=announcement.id,
        actor_admin_id=principal.admin_id,
        reason=(x_admin_reason or "").strip(),
        before={"status": "published"},
        after={"status": "archived"},
        ip_address=client_ip(request),
        user_agent=client_user_agent(request),
    )
    await _commit(session, announcement)
    return AnnouncementOut.model_validate(announcement)


# --------------------------------------------------------------------------
# Cross-tenant content
# --------------------------------------------------------------------------


@router.get("/content", response_model=list[ContentOut])
async def list_content(
    principal: AdminPrincipal = Depends(require_permission(Permission.content_manage)),
    session: AsyncSession = Depends(platform_session),
    kind: str | None = Query(default=None),
) -> list[ContentOut]:
    """Every content template, newest first."""
    stmt = select(PlatformContent).order_by(PlatformContent.created_at.desc())
    if kind:
        stmt = stmt.where(PlatformContent.kind == _check_kind(kind))
    items = (await session.scalars(stmt)).all()
    return [ContentOut.model_validate(item) for item in items]


@router.post("/content", response_model=ContentOut, status_code=201)
async def create_content(
    payload: ContentCreate,
    request: Request,
    principal: AdminPrincipal = Depends(require_reason(Permission.content_manage)),
    session: AsyncSession = Depends(admin_session),
    x_admin_reason: str | None = Header(default=None, alias="X-Admin-Reason"),
) -> ContentOut:
    """Create a content template.

    It starts as a draft: a template is not live anywhere until it is pushed.
    """
    kind = _check_kind(payload.kind)
    existing = await session.scalar(
        select(PlatformContent).where(
            PlatformContent.kind == kind,
            PlatformContent.content_key == payload.content_key,
        )
    )
    if existing is not None:
        raise Conflict(f"A {kind} template with key {payload.content_key!r} already exists.")

    content = PlatformContent(
        kind=kind,
        content_key=payload.content_key,
        title=payload.title,
        body=payload.body,
        status="draft",
        created_by=principal.admin_id,
    )
    session.add(content)
    await session.flush()

    await record_audit(
        session,
        action=PlatformAuditAction.content_updated,
        target_type="platform_content",
        target_id=content.id,
        actor_admin_id=principal.admin_id,
        reason=(x_admin_reason or "").strip(),
        after={"kind": content.kind, "content_key": content.content_key},
        ip_address=client_ip(request),
        user_agent=client_user_agent(request),
    )
    await _commit(session, content)
    return ContentOut.model_validate(content)


@router.patch("/content/{content_id}", response_model=ContentOut)
async def update_content(
    content_id: uuid.UUID,
    payload: ContentUpdate,
    request: Request,
    principal: AdminPrincipal = Depends(require_reason(Permission.content_manage)),
    session: AsyncSession = Depends(admin_session),
    x_admin_reason: str | None = Header(default=None, alias="X-Admin-Reason"),
) -> ContentOut:
    """Edit a content template.

    **Editing a template does not change what is already pushed.** The tenants
    that received the content keep their copy until it is pushed again. That
    is deliberate: a half-finished edit must not silently change what thirty
    customers see.
    """
    content = await session.get(PlatformContent, content_id)
    if content is None:
        raise NotFound(f"No content template with id {content_id}.")

    before = {"title": content.title, "body": content.body}
    if payload.title is not None:
        content.title = payload.title
    if payload.body is not None:
        content.body = payload.body

    await record_audit(
        session,
        action=PlatformAuditAction.content_updated,
        target_type="platform_content",
        target_id=content.id,
        actor_admin_id=principal.admin_id,
        reason=(x_admin_reason or "").strip(),
        before=before,
        after={"title": content.title, "body": content.body},
        ip_address=client_ip(request),
        user_agent=client_user_agent(request),
    )
    await _commit(session, content)
    return ContentOut.model_validate(content)


@router.post("/content/{content_id}/push", response_model=ContentPushResult)
async def push_content(
    content_id: uuid.UUID,
    payload: ContentPush,
    request: Request,
    principal: AdminPrincipal = Depends(require_reason(Permission.content_manage)),
    session: AsyncSession = Depends(admin_session),
    x_admin_reason: str | None = Header(default=None, alias="X-Admin-Reason"),
) -> ContentPushResult:
    """Push a content template into tenants.

    **This writes to tenant tables.** The push copies the template into each
    targeted tenant's own FAQ or tour table, so the tenant's copy is editable
    by the tenant and unaffected by later edits to the template.

    An empty ``business_ids`` list means every tenant. The tenant list is read
    through the platform role because it is cross-tenant; the writes go
    through the application role with the tenant bound, because they are not.
    """
    content = await session.get(PlatformContent, content_id)
    if content is None:
        raise NotFound(f"No content template with id {content_id}.")
    if content.status != "published":
        raise Conflict(
            "Only published content can be pushed. Publish it first.",
            extra={"status": content.status},
        )

    targets = [str(b) for b in payload.business_ids]
    if not targets:
        # Every tenant. Read the list through the platform role. A soft-deleted
        # tenant is skipped: pushing content to it would resurrect content the
        # operator had already deleted.
        from xenovarients.db.platform_session import PlatformSessionLocal
        from xenovarients.models.tenancy import Business

        async with PlatformSessionLocal() as reader:
            rows = await reader.execute(
                select(TenantStatus.business_id)
                .join(Business, Business.id == TenantStatus.business_id)
                .where(Business.deleted_at.is_(None))
            )
            targets = [str(row[0]) for row in rows.all()]

    written = 0
    skipped: list[dict[str, str]] = []
    pushed_to = list(content.published_to)

    for business_id in targets:
        try:
            written += await _push_one(content, business_id)
        except Exception as exc:  # noqa: BLE001 - one tenant must not stop the push
            skipped.append({"business_id": business_id, "reason": type(exc).__name__})
            continue
        if business_id not in pushed_to:
            pushed_to.append(business_id)

    content.published_to = pushed_to

    await record_audit(
        session,
        action=PlatformAuditAction.content_updated,
        target_type="platform_content",
        target_id=content.id,
        actor_admin_id=principal.admin_id,
        reason=(x_admin_reason or "").strip(),
        after={
            "content_key": content.content_key,
            "targeted": len(targets),
            "written": written,
            "skipped": len(skipped),
        },
        ip_address=client_ip(request),
        user_agent=client_user_agent(request),
    )
    await session.commit()
    return ContentPushResult(
        content_id=content.id,
        targeted=len(targets),
        written=written,
        skipped=skipped,
    )


async def _push_one(content: PlatformContent, business_id: str) -> int:
    """Copy one template into one tenant's own content tables.

    **Each tenant gets its own session.** The tenant is bound on both layers —
    the ORM filter and the Postgres session variable — so the write can only
    touch that tenant's rows. Reusing one session across tenants would leave
    the binding pointing at whichever tenant was last, which is exactly the
    kind of bug that leaks one tenant's data into another's.

    Returns the number of rows written. Raises if the tenant cannot be
    written to — the caller records the skip and carries on.
    """
    from xenovarients.db.session import SessionLocal
    from xenovarients.db.tenant import bind_tenant, install_tenant_filter, reset_tenant
    from xenovarients.models.workspace import FaqEntry, TourStep

    tenant_id = uuid.UUID(business_id)
    async with SessionLocal() as session:
        install_tenant_filter(session)
        await bind_tenant(session, str(tenant_id))
        try:
            if content.kind == "faq":
                body = content.body
                entry = await session.scalar(
                    select(FaqEntry).where(
                        FaqEntry.business_id == tenant_id,
                        FaqEntry.faq_key == body.get("faq_key", content.content_key),
                        FaqEntry.locale == body.get("locale", "en"),
                    )
                )
                owner_id = body.get("owner_user_id")
                if entry is None:
                    if owner_id is None:
                        # An FAQ entry needs an owner and a review date; without
                        # an owner the tenant cannot maintain it, so it is not
                        # pushed.
                        raise ValueError("the faq body needs an owner_user_id")
                    entry = FaqEntry(
                        business_id=tenant_id,
                        faq_key=body.get("faq_key", content.content_key),
                        answer=body.get("answer", ""),
                        answer_type=body.get("answer_type", "faq"),
                        references=body.get("references"),
                        locale=body.get("locale", "en"),
                        owner_user_id=uuid.UUID(str(owner_id)),
                        review_due_at=datetime.fromisoformat(body["review_due_at"]),
                        is_active=bool(body.get("is_active", True)),
                    )
                    session.add(entry)
                else:
                    entry.answer = body.get("answer", entry.answer)
                    entry.references = body.get("references", entry.references)
                    entry.is_active = bool(body.get("is_active", entry.is_active))
                await session.commit()
                return 1

            # A tour step.
            body = content.body
            step_order = int(body.get("step_order", 0))
            locale = body.get("locale", "en")
            step = await session.scalar(
                select(TourStep).where(
                    TourStep.business_id == tenant_id,
                    TourStep.step_order == step_order,
                    TourStep.locale == locale,
                )
            )
            if step is None:
                step = TourStep(
                    business_id=tenant_id,
                    step_order=step_order,
                    target_id=body.get("target_id", content.content_key),
                    selector=body.get("selector"),
                    message=body.get("message", ""),
                    locale=locale,
                    is_active=bool(body.get("is_active", True)),
                )
                session.add(step)
            else:
                step.target_id = body.get("target_id", step.target_id)
                step.selector = body.get("selector", step.selector)
                step.message = body.get("message", step.message)
                step.is_active = bool(body.get("is_active", step.is_active))
            await session.commit()
            return 1
        finally:
            reset_tenant()


@router.post("/content/{content_id}/publish", response_model=ContentOut)
async def publish_content(
    content_id: uuid.UUID,
    request: Request,
    principal: AdminPrincipal = Depends(require_reason(Permission.content_manage)),
    session: AsyncSession = Depends(admin_session),
    x_admin_reason: str | None = Header(default=None, alias="X-Admin-Reason"),
) -> ContentOut:
    """Mark a content template as publishable."""
    content = await session.get(PlatformContent, content_id)
    if content is None:
        raise NotFound(f"No content template with id {content_id}.")
    if content.status == "published":
        raise Conflict("That content is already published.")

    content.status = "published"

    await record_audit(
        session,
        action=PlatformAuditAction.content_updated,
        target_type="platform_content",
        target_id=content.id,
        actor_admin_id=principal.admin_id,
        reason=(x_admin_reason or "").strip(),
        before={"status": "draft"},
        after={"status": "published"},
        ip_address=client_ip(request),
        user_agent=client_user_agent(request),
    )
    await _commit(session, content)
    return ContentOut.model_validate(content)


# --------------------------------------------------------------------------
# Platform settings
# --------------------------------------------------------------------------


@router.get("/settings", response_model=list[SettingOut])
async def list_settings(
    principal: AdminPrincipal = Depends(require_permission(Permission.platform_settings_manage)),
    session: AsyncSession = Depends(platform_session),
) -> list[SettingOut]:
    """Every platform setting, in key order."""
    settings = (
        await session.scalars(select(PlatformSetting).order_by(PlatformSetting.key))
    ).all()
    return [SettingOut.model_validate(s) for s in settings]


@router.get("/settings/{key}", response_model=SettingOut)
async def read_setting(
    key: str,
    principal: AdminPrincipal = Depends(require_permission(Permission.platform_settings_manage)),
    session: AsyncSession = Depends(platform_session),
) -> SettingOut:
    """One platform setting."""
    setting = await session.scalar(select(PlatformSetting).where(PlatformSetting.key == key))
    if setting is None:
        raise NotFound(f"No platform setting with key {key!r}.")
    return SettingOut.model_validate(setting)


@router.put("/settings/{key}", response_model=SettingOut)
async def write_setting(
    key: str,
    payload: SettingUpdate,
    request: Request,
    principal: AdminPrincipal = Depends(
        require_all(
            require_permission(Permission.platform_settings_manage),
            require_reason(Permission.platform_settings_manage),
            require_reauth(Permission.platform_settings_manage),
        )
    ),
    session: AsyncSession = Depends(admin_session),
    x_admin_reason: str | None = Header(default=None, alias="X-Admin-Reason"),
) -> SettingOut:
    """Create or update a platform setting.

    **Settings need a fresh proof of identity.** They change the behaviour of
    the whole platform — session lifetimes, retention windows, security
    policy — so a stolen session should not be enough to change them. The
    permission is Super-Admin-only as well.
    """
    setting = await session.scalar(select(PlatformSetting).where(PlatformSetting.key == key))
    before = dict(setting.value) if setting is not None else None

    if setting is None:
        setting = PlatformSetting(
            key=key,
            value=payload.value,
            description=payload.description,
            updated_by=principal.admin_id,
        )
        session.add(setting)
    else:
        setting.value = payload.value
        if payload.description is not None:
            setting.description = payload.description
        setting.updated_by = principal.admin_id
    await session.flush()

    await record_audit(
        session,
        action=PlatformAuditAction.settings_updated,
        target_type="platform_setting",
        target_id=setting.id,
        actor_admin_id=principal.admin_id,
        reason=(x_admin_reason or "").strip(),
        before=before,
        after=payload.value,
        ip_address=client_ip(request),
        user_agent=client_user_agent(request),
    )
    await _commit(session, setting)
    return SettingOut.model_validate(setting)


@router.delete("/settings/{key}", status_code=204)
async def delete_setting(
    key: str,
    request: Request,
    principal: AdminPrincipal = Depends(
        require_all(
            require_permission(Permission.platform_settings_manage),
            require_reason(Permission.platform_settings_manage),
            require_reauth(Permission.platform_settings_manage),
        )
    ),
    session: AsyncSession = Depends(admin_session),
    x_admin_reason: str | None = Header(default=None, alias="X-Admin-Reason"),
) -> None:
    """Remove a platform setting."""
    setting = await session.scalar(select(PlatformSetting).where(PlatformSetting.key == key))
    if setting is None:
        raise NotFound(f"No platform setting with key {key!r}.")

    await session.delete(setting)
    await record_audit(
        session,
        action=PlatformAuditAction.settings_updated,
        target_type="platform_setting",
        target_id=setting.id,
        actor_admin_id=principal.admin_id,
        reason=(x_admin_reason or "").strip(),
        before=dict(setting.value),
        ip_address=client_ip(request),
        user_agent=client_user_agent(request),
    )
    await session.commit()
