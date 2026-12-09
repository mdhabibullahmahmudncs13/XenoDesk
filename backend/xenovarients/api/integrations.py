"""Tenant integration settings (Meta Business Suite / Facebook Messenger)."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import httpx
from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from xenovarients.api.deps import Principal, get_tenant_session, require_admin
from xenovarients.api.errors import BadRequest, NotFound
from xenovarients.core.config import get_settings
from xenovarients.core.security import decrypt_secret, encrypt_secret
from xenovarients.models.tenancy import Business
from xenovarients.platform import audit
from xenovarients.platform.audit import AuditAction
from xenovarients.platform.channels import META_GRAPH_URL

router = APIRouter(prefix="/api/v1/integrations", tags=["integrations"])

_META_SETTING_KEYS = (
    "meta_business_id",
    "meta_page_id",
    "meta_page_name",
    "meta_app_id",
    "meta_verify_token",
    "meta_page_access_token",
    "meta_updated_at",
)


class MetaIntegrationIn(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    meta_business_id: str | None = Field(default=None, max_length=255)
    meta_page_id: str | None = Field(default=None, max_length=255)
    meta_page_name: str | None = Field(default=None, max_length=255)
    meta_app_id: str | None = Field(default=None, max_length=255)
    meta_app_secret: str | None = Field(default=None, max_length=255)
    meta_verify_token: str | None = Field(default=None, max_length=255)
    meta_page_access_token: str | None = Field(default=None, max_length=4096)


class MetaIntegrationOut(BaseModel):
    business_id: str
    connected: bool
    has_app_secret: bool
    has_verify_token: bool
    has_page_token: bool
    meta_business_id: str | None = None
    meta_page_id: str | None = None
    meta_page_name: str | None = None
    meta_app_id: str | None = None
    verify_token_hint: str | None = None
    webhook_path: str
    webhook_base_url: str | None = None
    supported_media: list[str]
    updated_at: str | None = None


class MetaTestOut(BaseModel):
    ok: bool
    detail: str
    page_id: str | None = None
    page_name: str | None = None


def _mask_token(value: str | None) -> str | None:
    if not value:
        return None
    if len(value) <= 6:
        return "*" * len(value)
    return f"{value[:3]}...{value[-4:]}"


def _build_meta_out(business: Business) -> MetaIntegrationOut:
    settings = get_settings()
    cfg = dict(business.settings) if isinstance(business.settings, dict) else {}
    app_secret = business.webhook_secret or settings.meta_app_secret or ""
    verify_token = str(cfg.get("meta_verify_token") or settings.meta_verify_token or "")
    page_token = decrypt_secret(cfg.get("meta_page_access_token")) or (
        settings.meta_page_access_token or ""
    )
    has_secret = bool(app_secret)
    has_verify = bool(verify_token)
    has_page = bool(page_token)
    return MetaIntegrationOut(
        business_id=str(business.id),
        connected=has_secret and has_page,
        has_app_secret=has_secret,
        has_verify_token=has_verify,
        has_page_token=has_page,
        meta_business_id=cfg.get("meta_business_id"),
        meta_page_id=cfg.get("meta_page_id"),
        meta_page_name=cfg.get("meta_page_name"),
        meta_app_id=cfg.get("meta_app_id") or settings.meta_app_id,
        verify_token_hint=_mask_token(verify_token),
        webhook_path=f"/webhooks/messaging/messenger/{business.id}",
        webhook_base_url=(settings.public_webhook_base_url or "").strip().rstrip("/") or None,
        supported_media=["text", "image", "audio", "video"],
        updated_at=cfg.get("meta_updated_at"),
    )


async def _load_business(
    session: AsyncSession, principal: Principal, *, for_update: bool = False
) -> Business:
    stmt = select(Business).where(Business.id == principal.business_id)
    if for_update:
        stmt = stmt.with_for_update()
    business = await session.scalar(stmt)
    if business is None:
        raise NotFound("Business not found.")
    return business


@router.get("/meta", response_model=MetaIntegrationOut)
async def get_meta_integration(
    principal: Principal = Depends(require_admin),
    session: AsyncSession = Depends(get_tenant_session),
) -> MetaIntegrationOut:
    """Return current Meta Business Suite connection status without exposing raw secrets."""
    business = await _load_business(session, principal)
    return _build_meta_out(business)


@router.put("/meta", response_model=MetaIntegrationOut)
async def save_meta_integration(
    body: MetaIntegrationIn,
    principal: Principal = Depends(require_admin),
    session: AsyncSession = Depends(get_tenant_session),
) -> MetaIntegrationOut:
    """Store Meta Business Suite / Messenger credentials for this business."""
    business = await _load_business(session, principal, for_update=True)
    before = _build_meta_out(business).model_dump(mode="json")

    cfg: dict[str, Any] = dict(business.settings) if isinstance(business.settings, dict) else {}
    for key in ("meta_business_id", "meta_page_id", "meta_page_name", "meta_app_id"):
        val = getattr(body, key)
        if val is not None:
            if val:
                cfg[key] = val
            else:
                cfg.pop(key, None)

    if body.meta_verify_token:
        cfg["meta_verify_token"] = body.meta_verify_token
    if body.meta_page_access_token:
        cfg["meta_page_access_token"] = encrypt_secret(body.meta_page_access_token)
    if body.meta_app_secret:
        if body.meta_app_secret.startswith("EAA"):
            raise BadRequest(
                "Meta App Secret looks like an Access Token (starts with 'EAA'). "
                "Paste your App Secret from Meta App Dashboard -> App settings -> Basic."
            )
        business.webhook_secret = body.meta_app_secret

    cfg["meta_updated_at"] = datetime.now(UTC).isoformat()
    business.settings = cfg

    after = _build_meta_out(business).model_dump(mode="json")
    await audit.record(
        session,
        business_id=business.id,
        actor_user_id=principal.user_id,
        action=AuditAction.settings_changed,
        target_type="meta_integration",
        target_id=str(business.id),
        before=before,
        after=after,
    )
    await session.commit()
    return _build_meta_out(business)


@router.post("/meta/test", response_model=MetaTestOut)
async def test_meta_integration(
    principal: Principal = Depends(require_admin),
    session: AsyncSession = Depends(get_tenant_session),
) -> MetaTestOut:
    """Verify saved Meta Page Access Token against Graph API `/me`."""
    business = await _load_business(session, principal, for_update=True)
    settings = get_settings()
    cfg: dict[str, Any] = dict(business.settings) if isinstance(business.settings, dict) else {}
    token = decrypt_secret(cfg.get("meta_page_access_token")) or (
        settings.meta_page_access_token or ""
    )
    if not token:
        return MetaTestOut(
            ok=False,
            detail="Save a Page Access Token first before testing the Meta connection.",
        )

    try:
        async with httpx.AsyncClient(timeout=8.0) as client:
            resp = await client.get(
                f"{META_GRAPH_URL}/me",
                params={"fields": "id,name"},
                headers={"Authorization": f"Bearer {token}"},
            )
    except httpx.HTTPError as exc:
        return MetaTestOut(ok=False, detail=f"Could not reach Meta Graph API: {exc}")

    try:
        data = resp.json()
    except ValueError:
        return MetaTestOut(ok=False, detail=f"Meta Graph API returned status {resp.status_code}.")

    if resp.status_code >= 400 or not isinstance(data, dict) or not data.get("id"):
        err = data.get("error") if isinstance(data, dict) else None
        msg = (
            err.get("message")
            if isinstance(err, dict) and err.get("message")
            else f"Meta rejected token (HTTP {resp.status_code})."
        )
        return MetaTestOut(ok=False, detail=str(msg))

    page_id = str(data["id"])
    page_name = str(data.get("name") or "") or None
    if page_id and not cfg.get("meta_page_id"):
        cfg["meta_page_id"] = page_id
    if page_name and not cfg.get("meta_page_name"):
        cfg["meta_page_name"] = page_name
    business.settings = cfg
    await session.commit()
    label = f"{page_name} ({page_id})" if page_name else page_id
    return MetaTestOut(
        ok=True,
        detail=f"Connected to Meta Page {label}.",
        page_id=page_id,
        page_name=page_name,
    )


@router.delete("/meta", response_model=MetaIntegrationOut)
async def disconnect_meta_integration(
    principal: Principal = Depends(require_admin),
    session: AsyncSession = Depends(get_tenant_session),
) -> MetaIntegrationOut:
    """Clear stored Meta Business Suite credentials for this business."""
    business = await _load_business(session, principal, for_update=True)
    before = _build_meta_out(business).model_dump(mode="json")

    cfg: dict[str, Any] = dict(business.settings) if isinstance(business.settings, dict) else {}
    for key in _META_SETTING_KEYS:
        cfg.pop(key, None)
    business.settings = cfg
    business.webhook_secret = ""

    after = _build_meta_out(business).model_dump(mode="json")
    await audit.record(
        session,
        business_id=business.id,
        actor_user_id=principal.user_id,
        action=AuditAction.settings_changed,
        target_type="meta_integration",
        target_id=str(business.id),
        before=before,
        after=after,
    )
    await session.commit()
    return _build_meta_out(business)
