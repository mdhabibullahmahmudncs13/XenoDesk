"""Tenant integration settings (Meta Business Suite / Facebook Messenger)."""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import quote_plus, urlencode

import httpx
import jwt
from fastapi import APIRouter, Depends, Request
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from xenovarients.api.deps import Principal, get_tenant_session, require_admin
from xenovarients.api.errors import BadRequest, NotFound
from xenovarients.core.config import get_settings
from xenovarients.core.security import decrypt_secret, encrypt_secret
from xenovarients.db.session import SessionLocal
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
    "meta_pending_pages",
    "meta_updated_at",
)
_OAUTH_SCOPES = "pages_show_list,pages_messaging,pages_manage_metadata"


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
    oauth_ready: bool = False
    oauth_redirect_uri: str | None = None
    pending_page_count: int = 0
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


def _oauth_redirect_uri(request: Request | None = None) -> str:
    settings = get_settings()
    base = (settings.public_webhook_base_url or "").strip().rstrip("/")
    if not base and request is not None:
        base = str(request.base_url).rstrip("/")
    return f"{base}/api/v1/integrations/meta/oauth/callback" if base else "/api/v1/integrations/meta/oauth/callback"


def _pending_pages_from_cfg(cfg: dict[str, Any]) -> list[dict[str, str]]:
    raw = decrypt_secret(cfg.get("meta_pending_pages"))
    if not raw:
        return []
    try:
        parsed = json.loads(raw)
        if isinstance(parsed, list):
            return [
                {
                    "id": str(item.get("id") or ""),
                    "name": str(item.get("name") or ""),
                    "access_token": str(item.get("access_token") or ""),
                }
                for item in parsed
                if isinstance(item, dict) and item.get("id") and item.get("access_token")
            ]
    except ValueError:
        pass
    return []


def _build_meta_out(business: Business, *, request: Request | None = None) -> MetaIntegrationOut:
    settings = get_settings()
    cfg = dict(business.settings) if isinstance(business.settings, dict) else {}
    app_id = cfg.get("meta_app_id") or settings.meta_app_id or ""
    # The server-wide secret is a fallback for a tenant that never set one.
    # It is *not* evidence that this tenant chose to connect, so the two are
    # kept apart:
    #
    # - ``app_secret`` is what the code actually sends to Meta, fallback
    #   included. ``connected`` is built from it, because a tenant running on
    #   the server's default secret and a page token really is connected.
    # - ``has_secret`` reports what this business itself holds. It is the
    #   answer to "did this tenant configure anything?", and it is what
    #   disconnecting has to be able to turn off.
    #
    # Without that split, a deployment with META_APP_SECRET set in the
    # environment always reports ``has_app_secret: true`` — so disconnecting
    # a tenant leaves it looking configured, and the operator cannot tell a
    # broken connection from a working one.
    app_secret = business.webhook_secret or settings.meta_app_secret or ""
    verify_token = str(cfg.get("meta_verify_token") or settings.meta_verify_token or "")
    page_token = decrypt_secret(cfg.get("meta_page_access_token")) or (
        settings.meta_page_access_token or ""
    )
    has_secret = bool(business.webhook_secret)
    has_verify = bool(verify_token)
    has_page = bool(page_token)
    pending_pages = _pending_pages_from_cfg(cfg)
    return MetaIntegrationOut(
        business_id=str(business.id),
        connected=bool(app_secret) and has_page,
        has_app_secret=has_secret,
        has_verify_token=has_verify,
        has_page_token=has_page,
        meta_business_id=cfg.get("meta_business_id"),
        meta_page_id=cfg.get("meta_page_id"),
        meta_page_name=cfg.get("meta_page_name"),
        meta_app_id=app_id or None,
        verify_token_hint=_mask_token(verify_token),
        webhook_path=f"/webhooks/messaging/messenger/{business.id}",
        webhook_base_url=(settings.public_webhook_base_url or "").strip().rstrip("/") or None,
        oauth_ready=bool(app_id and app_secret),
        oauth_redirect_uri=_oauth_redirect_uri(request),
        pending_page_count=len(pending_pages),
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
    request: Request,
    principal: Principal = Depends(require_admin),
    session: AsyncSession = Depends(get_tenant_session),
) -> MetaIntegrationOut:
    """Return current Meta Business Suite connection status without exposing raw secrets."""
    business = await _load_business(session, principal)
    return _build_meta_out(business, request=request)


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


class MetaOAuthStartIn(BaseModel):
    return_origin: str | None = Field(default=None, max_length=512)


class MetaOAuthStartOut(BaseModel):
    authorize_url: str
    redirect_uri: str


class MetaPageOption(BaseModel):
    id: str
    name: str


class MetaSelectPageIn(BaseModel):
    page_id: str = Field(min_length=1, max_length=128)


def _safe_return_origin(candidate: str | None, request: Request) -> str:
    origin = (candidate or request.headers.get("origin") or "http://localhost:3000").strip().rstrip("/")
    if origin.startswith("http://localhost:") or origin.startswith("https://"):
        return origin
    return "http://localhost:3000"


async def _subscribe_page_webhook(page_id: str, page_token: str) -> None:
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            await client.post(
                f"{META_GRAPH_URL}/{page_id}/subscribed_apps",
                params={
                    "subscribed_fields": "messages,messaging_postbacks",
                    "access_token": page_token,
                },
            )
    except httpx.HTTPError:
        pass


async def _save_connected_page(
    business: Business,
    *,
    page_id: str,
    page_name: str,
    page_token: str,
) -> None:
    cfg: dict[str, Any] = dict(business.settings) if isinstance(business.settings, dict) else {}
    cfg["meta_page_id"] = page_id
    cfg["meta_page_name"] = page_name
    cfg["meta_page_access_token"] = encrypt_secret(page_token)
    cfg.pop("meta_pending_pages", None)
    cfg["meta_updated_at"] = datetime.now(UTC).isoformat()
    business.settings = cfg
    await _subscribe_page_webhook(page_id, page_token)


@router.post("/meta/oauth/start", response_model=MetaOAuthStartOut)
async def start_meta_oauth(
    request: Request,
    body: MetaOAuthStartIn | None = None,
    principal: Principal = Depends(require_admin),
    session: AsyncSession = Depends(get_tenant_session),
) -> MetaOAuthStartOut:
    """Build a Meta Facebook Login OAuth URL for one-click Page connection."""
    settings = get_settings()
    business = await _load_business(session, principal)
    cfg = dict(business.settings) if isinstance(business.settings, dict) else {}
    app_id = str(cfg.get("meta_app_id") or settings.meta_app_id or "").strip()
    app_secret = str(business.webhook_secret or settings.meta_app_secret or "").strip()
    if not app_id or not app_secret:
        raise BadRequest(
            "Meta App ID and App Secret must be configured on the server (META_APP_ID / META_APP_SECRET) before one-click connect."
        )

    redirect_uri = _oauth_redirect_uri(request)
    return_origin = _safe_return_origin(body.return_origin if body else None, request)
    now = datetime.now(UTC)
    state = jwt.encode(
        {
            "purpose": "meta_oauth",
            "business_id": str(business.id),
            "user_id": str(principal.user_id),
            "return_origin": return_origin,
            "redirect_uri": redirect_uri,
            "iat": int(now.timestamp()),
            "exp": int((now + timedelta(minutes=10)).timestamp()),
        },
        settings.jwt_secret,
        algorithm=settings.jwt_algorithm,
    )
    query = urlencode(
        {
            "client_id": app_id,
            "redirect_uri": redirect_uri,
            "state": state,
            "scope": _OAUTH_SCOPES,
            "response_type": "code",
        }
    )
    return MetaOAuthStartOut(
        authorize_url=f"https://www.facebook.com/v21.0/dialog/oauth?{query}",
        redirect_uri=redirect_uri,
    )


@router.get("/meta/oauth/callback")
async def meta_oauth_callback(
    code: str | None = None,
    state: str | None = None,
    error: str | None = None,
    error_description: str | None = None,
) -> RedirectResponse:
    """Handle Meta OAuth redirect, exchange code, and store the connected Page."""
    settings = get_settings()
    if not state:
        return RedirectResponse(
            url="http://localhost:3000/settings/integrations?meta_error=Missing+OAuth+state",
            status_code=302,
        )
    try:
        claims = jwt.decode(state, settings.jwt_secret, algorithms=[settings.jwt_algorithm])
    except jwt.PyJWTError:
        return RedirectResponse(
            url="http://localhost:3000/settings/integrations?meta_error=Expired+or+invalid+OAuth+state",
            status_code=302,
        )
    if claims.get("purpose") != "meta_oauth":
        return RedirectResponse(
            url="http://localhost:3000/settings/integrations?meta_error=Invalid+OAuth+state",
            status_code=302,
        )

    return_origin = str(claims.get("return_origin") or "http://localhost:3000").rstrip("/")
    redirect_uri = str(claims.get("redirect_uri") or _oauth_redirect_uri())
    target_base = f"{return_origin}/settings/integrations"

    if error or not code:
        reason = error_description or error or "Meta authorization was cancelled."
        return RedirectResponse(
            url=f"{target_base}?meta_error={quote_plus(str(reason))}",
            status_code=302,
        )

    business_id = uuid.UUID(str(claims["business_id"]))
    user_id = uuid.UUID(str(claims["user_id"]))

    async with SessionLocal() as session:
        business = await session.scalar(
            select(Business).where(Business.id == business_id).with_for_update()
        )
        if business is None:
            return RedirectResponse(
                url=f"{target_base}?meta_error=Business+not+found",
                status_code=302,
            )
        cfg: dict[str, Any] = dict(business.settings) if isinstance(business.settings, dict) else {}
        app_id = str(cfg.get("meta_app_id") or settings.meta_app_id or "").strip()
        app_secret = str(business.webhook_secret or settings.meta_app_secret or "").strip()
        if not app_id or not app_secret:
            return RedirectResponse(
                url=f"{target_base}?meta_error=Missing+Meta+App+credentials",
                status_code=302,
            )

        try:
            async with httpx.AsyncClient(timeout=15.0) as client:
                token_resp = await client.get(
                    f"{META_GRAPH_URL}/oauth/access_token",
                    params={
                        "client_id": app_id,
                        "client_secret": app_secret,
                        "redirect_uri": redirect_uri,
                        "code": code,
                    },
                )
                token_data = token_resp.json()
                user_token = str(token_data.get("access_token") or "")
                if token_resp.status_code != 200 or not user_token:
                    msg = (token_data.get("error") or {}).get("message") or "Token exchange failed."
                    return RedirectResponse(
                        url=f"{target_base}?meta_error={quote_plus(str(msg))}",
                        status_code=302,
                    )

                pages_resp = await client.get(
                    f"{META_GRAPH_URL}/me/accounts",
                    params={
                        "fields": "id,name,access_token",
                        "access_token": user_token,
                    },
                )
                pages_data = pages_resp.json()
        except (httpx.HTTPError, ValueError) as exc:
            return RedirectResponse(
                url=f"{target_base}?meta_error={quote_plus(f'Meta OAuth failed: {exc}')}",
                status_code=302,
            )

        raw_pages = pages_data.get("data") if isinstance(pages_data, dict) else None
        pages = [
            {
                "id": str(row.get("id") or ""),
                "name": str(row.get("name") or row.get("id") or ""),
                "access_token": str(row.get("access_token") or ""),
            }
            for row in (raw_pages or [])
            if isinstance(row, dict) and row.get("id") and row.get("access_token")
        ]
        if not pages:
            return RedirectResponse(
                url=f"{target_base}?meta_error={quote_plus('No Facebook Pages with messaging access were found on this account.')}",
                status_code=302,
            )

        before = _build_meta_out(business).model_dump(mode="json")
        if len(pages) == 1:
            chosen = pages[0]
            await _save_connected_page(
                business,
                page_id=chosen["id"],
                page_name=chosen["name"],
                page_token=chosen["access_token"],
            )
            await audit.record(
                session,
                business_id=business.id,
                actor_user_id=user_id,
                action=AuditAction.settings_changed,
                target_type="meta_integration",
                target_id=str(business.id),
                before=before,
                after=_build_meta_out(business).model_dump(mode="json"),
            )
            await session.commit()
            return RedirectResponse(url=f"{target_base}?meta_connected=1", status_code=302)

        cfg["meta_pending_pages"] = encrypt_secret(json.dumps(pages))
        business.settings = cfg
        await session.commit()
        return RedirectResponse(url=f"{target_base}?meta_select_page=1", status_code=302)


@router.get("/meta/oauth/pages", response_model=list[MetaPageOption])
async def list_pending_meta_pages(
    principal: Principal = Depends(require_admin),
    session: AsyncSession = Depends(get_tenant_session),
) -> list[MetaPageOption]:
    """List Pages returned by Meta OAuth when the user manages more than one Page."""
    business = await _load_business(session, principal)
    cfg = dict(business.settings) if isinstance(business.settings, dict) else {}
    return [MetaPageOption(id=p["id"], name=p["name"]) for p in _pending_pages_from_cfg(cfg)]


@router.post("/meta/oauth/select-page", response_model=MetaIntegrationOut)
async def select_pending_meta_page(
    body: MetaSelectPageIn,
    principal: Principal = Depends(require_admin),
    session: AsyncSession = Depends(get_tenant_session),
) -> MetaIntegrationOut:
    """Complete one-click Meta connection by choosing one of the authorized Pages."""
    business = await _load_business(session, principal, for_update=True)
    cfg = dict(business.settings) if isinstance(business.settings, dict) else {}
    pages = _pending_pages_from_cfg(cfg)
    chosen = next((p for p in pages if p["id"] == body.page_id), None)
    if chosen is None:
        raise BadRequest("Selected Facebook Page was not found in pending OAuth session.")

    before = _build_meta_out(business).model_dump(mode="json")
    await _save_connected_page(
        business,
        page_id=chosen["id"],
        page_name=chosen["name"],
        page_token=chosen["access_token"],
    )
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
