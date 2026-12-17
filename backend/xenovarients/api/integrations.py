"""Tenant integration settings (Meta Business Suite / Facebook Messenger)."""

from __future__ import annotations

import json
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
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
from xenovarients.db.tenant import (
    bind_tenant,
    clear_tenant,
    install_tenant_filter,
    reset_tenant,
)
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
    "meta_instagram_id",
    "meta_instagram_name",
    "meta_instagram_access_token",
    "meta_whatsapp_phone_number_id",
    "meta_whatsapp_phone_number",
    "meta_whatsapp_access_token",
    "meta_whatsapp_waba_id",
    "meta_pending_whatsapp_numbers",
    "meta_page_subscribed",
    "meta_page_subscribed_at",
    "meta_page_subscribe_error",
)
# One OAuth flow covers all three channels: Facebook Login returns a user token,
# which is then exchanged for the Page, Instagram and WhatsApp tokens.
#
# ``instagram_manage_messages`` is deliberately absent. Meta now refuses it on the
# Facebook Login dialog with "Invalid Scopes: instagram_manage_messages" — that
# permission belongs to the legacy Page-linked flow, and newer apps must use the
# Instagram Login flow (``instagram_business_*`` scopes plus a ``config_id``).
# One invalid scope fails the whole dialog, so asking for it blocks Messenger and
# WhatsApp too. Linking the Instagram account still works: the callback reads
# ``instagram_business_account`` off each Page, which ``pages_show_list`` covers.
# Only sending to Instagram DMs needs the messaging permission, so re-add it (or
# move to Instagram Login) once Meta grants access.
#
# ``whatsapp_business_management`` is what makes the phone-number picker work:
# listing a WABA's numbers walks /me/businesses -> owned_whatsapp_business_accounts
# -> phone_numbers, and every one of those reads needs it. Without it the picker
# comes back empty even though messaging itself would work.
#
# ``pages_read_engagement`` gates every Page-node identity read: /me,
# /{page}?fields=id,name and /{page}?fields=instagram_business_account. Without it
# ``POST /meta/test`` answers "(#100) ... requires the 'pages_read_engagement'
# permission", because it probes /me. It is NOT needed for /{page}/conversations or
# /{page}/subscribed_apps, which keep working without it.
#
# Sequencing rule: never add a scope before Meta has granted it to the app. One
# ungranted scope fails the whole dialog and takes Messenger and WhatsApp down
# with it. Confirmed granted on this app (app id 1456997743078188) via
# GET /me/permissions on 2026-12-17 before this was added.
_OAUTH_SCOPES = (
    "pages_show_list,pages_messaging,pages_manage_metadata,pages_read_engagement,"
    "instagram_basic,"
    "whatsapp_business_messaging,whatsapp_business_management,business_management"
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
    oauth_ready: bool = False
    oauth_redirect_uri: str | None = None
    pending_page_count: int = 0
    supported_media: list[str]
    updated_at: str | None = None
    instagram_connected: bool = False
    instagram_id: str | None = None
    instagram_name: str | None = None
    whatsapp_connected: bool = False
    whatsapp_phone_number: str | None = None
    whatsapp_phone_number_id: str | None = None
    whatsapp_waba_id: str | None = None
    pending_whatsapp_count: int = 0
    channels: list[str] = []
    page_subscribed: bool | None = None
    page_subscribed_at: str | None = None
    page_subscribe_error: str | None = None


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
    if not base:
        return "/api/v1/integrations/meta/oauth/callback"
    return f"{base}/api/v1/integrations/meta/oauth/callback"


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


def _pending_whatsapp_from_cfg(cfg: dict[str, Any]) -> list[dict[str, str]]:
    """The WhatsApp numbers the OAuth flow found, when there is more than one."""
    raw = decrypt_secret(cfg.get("meta_pending_whatsapp_numbers"))
    if not raw:
        return []
    try:
        parsed = json.loads(raw)
        if isinstance(parsed, list):
            return [
                {
                    "id": str(item.get("id") or ""),
                    "display_phone_number": str(item.get("display_phone_number") or ""),
                    "verified_name": str(item.get("verified_name") or ""),
                    "access_token": str(item.get("access_token") or ""),
                    "waba_id": str(item.get("waba_id") or ""),
                }
                for item in parsed
                if isinstance(item, dict) and item.get("id")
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
    instagram_token = decrypt_secret(cfg.get("meta_instagram_access_token")) or ""
    whatsapp_token = decrypt_secret(cfg.get("meta_whatsapp_access_token")) or ""
    whatsapp_number_id = str(cfg.get("meta_whatsapp_phone_number_id") or "")
    pending_whatsapp = _pending_whatsapp_from_cfg(cfg)

    channels: list[str] = []
    if has_page:
        channels.append("messenger")
    if instagram_token:
        channels.append("instagram")
    if whatsapp_token and whatsapp_number_id:
        channels.append("whatsapp")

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
        instagram_connected=bool(instagram_token),
        instagram_id=cfg.get("meta_instagram_id"),
        instagram_name=cfg.get("meta_instagram_name"),
        whatsapp_connected=bool(whatsapp_token and whatsapp_number_id),
        whatsapp_phone_number=cfg.get("meta_whatsapp_phone_number"),
        whatsapp_phone_number_id=whatsapp_number_id or None,
        whatsapp_waba_id=cfg.get("meta_whatsapp_waba_id"),
        pending_whatsapp_count=len(pending_whatsapp),
        channels=channels,
        page_subscribed=cfg.get("meta_page_subscribed"),
        page_subscribed_at=cfg.get("meta_page_subscribed_at"),
        page_subscribe_error=cfg.get("meta_page_subscribe_error") or None,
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

    # A page token pasted here used to bypass the subscription entirely: only the
    # OAuth callback subscribed, so a manual save left the Page unsubscribed and
    # Meta delivered nothing. Subscribe here too, and record what Meta said.
    # Both are required — a token with no page id has nothing to subscribe.
    page_id = str(cfg.get("meta_page_id") or "")
    page_token = decrypt_secret(cfg.get("meta_page_access_token")) or (
        get_settings().meta_page_access_token or ""
    )
    if page_id and page_token:
        app_id = str(cfg.get("meta_app_id") or get_settings().meta_app_id or "")
        _record_subscription(
            cfg, await _subscribe_page_webhook(page_id, page_token, app_id=app_id)
        )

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


class MetaWhatsAppNumberOption(BaseModel):
    id: str
    display_phone_number: str
    verified_name: str


class MetaSelectWhatsAppIn(BaseModel):
    phone_number_id: str = Field(min_length=1, max_length=128)


def _safe_return_origin(candidate: str | None, request: Request) -> str:
    origin = (candidate or request.headers.get("origin") or "http://localhost:3000").strip().rstrip("/")
    if origin.startswith("http://localhost:") or origin.startswith("https://"):
        return origin
    return "http://localhost:3000"


@dataclass(frozen=True)
class _SubscribeResult:
    """Whether Meta accepted the Page subscription, and why not when it refused.

    The result has to outlive the call: the defect this replaces was a subscription
    that failed in silence, so the outcome is written into ``business.settings`` and
    read back by ``GET /meta``.
    """

    ok: bool
    error: str | None = None


async def _subscribe_page_webhook(
    page_id: str, page_token: str, app_id: str = ""
) -> _SubscribeResult:
    """Subscribe the Page to this app's webhook fields, and report what Meta said.

    Never raises. Every caller is in a flow that must still complete — the OAuth
    callback has to return its redirect, ``PUT /meta`` has to persist the
    credentials the operator just pasted — so a Meta refusal is returned, not
    thrown, and a lost subscription can no longer look like a successful one.

    The POST alone cannot be trusted. Meta answers a request that changed nothing
    with ``{"success": true}``, which is what a token without
    ``pages_manage_metadata`` gets — the Page stays unsubscribed and receives no
    inbound messages while the caller is told it worked. Only the read-back shows
    what actually happened, so the outcome comes from that.
    """
    url = f"{META_GRAPH_URL}/{page_id}/subscribed_apps"
    headers = {"Authorization": f"Bearer {page_token}"}
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.post(
                url,
                params={
                    # Page-level fields only. ``instagram_messages`` is not one: Meta
                    # rejects the whole POST with "(#100) Param subscribed_fields[2]
                    # must be one of {...}" when it is present, so sending it left the
                    # Page unsubscribed to everything. Instagram DMs need their own
                    # subscription on the ``instagram`` object.
                    "subscribed_fields": "messages,messaging_postbacks",
                },
                # The bearer header, not a query parameter, so the token stays out
                # of URLs and logs. ``/meta/test`` already sends it this way.
                headers=headers,
            )
            try:
                posted = resp.json()
            except ValueError:
                posted = {}
            # Meta answers a refusal with an ``error`` object, whether or not it
            # also chose a 4xx status, so read the body and only fall back to the code.
            error = posted.get("error") if isinstance(posted, dict) else None
            if resp.status_code >= 400 or error:
                message = error.get("message") if isinstance(error, dict) else None
                if not message:
                    message = "Meta refused."
                    if resp.status_code >= 400:
                        message = f"Meta returned HTTP {resp.status_code}."
                return _SubscribeResult(ok=False, error=str(message))

            check = await client.get(url, headers=headers)
            try:
                confirmed = check.json()
            except ValueError:
                confirmed = {}
            problem = confirmed.get("error") if isinstance(confirmed, dict) else None
            if check.status_code >= 400 or problem:
                message = problem.get("message") if isinstance(problem, dict) else None
                if not message:
                    message = f"Meta returned HTTP {check.status_code}."
                return _SubscribeResult(
                    ok=False,
                    error=f"Meta accepted the request but the Page is not subscribed: {message}",
                )
            rows = confirmed.get("data") if isinstance(confirmed, dict) else None
            for row in rows or []:
                if not isinstance(row, dict):
                    continue
                if app_id and str(row.get("id") or "") != app_id:
                    continue
                if "messages" in (row.get("subscribed_fields") or []):
                    return _SubscribeResult(ok=True)
            return _SubscribeResult(
                ok=False,
                error="Meta accepted the request but the Page is not subscribed to messages.",
            )
    except (httpx.HTTPError, ValueError) as exc:
        return _SubscribeResult(ok=False, error=f"Could not reach Meta: {exc}")


def _record_subscription(cfg: dict[str, Any], result: _SubscribeResult) -> None:
    """Write a subscription outcome into a settings dict the caller then reassigns."""
    cfg["meta_page_subscribed"] = result.ok
    cfg["meta_page_subscribed_at"] = datetime.now(UTC).isoformat()
    if result.error:
        cfg["meta_page_subscribe_error"] = result.error
    else:
        cfg.pop("meta_page_subscribe_error", None)


async def _save_connected_page(
    business: Business,
    *,
    page_id: str,
    page_name: str,
    page_token: str,
    instagram_id: str | None = None,
    instagram_name: str | None = None,
    app_id: str = "",
) -> None:
    cfg: dict[str, Any] = dict(business.settings) if isinstance(business.settings, dict) else {}
    cfg["meta_page_id"] = page_id
    cfg["meta_page_name"] = page_name
    cfg["meta_page_access_token"] = encrypt_secret(page_token)
    cfg.pop("meta_pending_pages", None)
    if instagram_id:
        cfg["meta_instagram_id"] = instagram_id
        cfg["meta_instagram_name"] = instagram_name or instagram_id
        # The Instagram professional account is reached through the Page's token,
        # so there is one credential for both.
        cfg["meta_instagram_access_token"] = encrypt_secret(page_token)
    cfg["meta_updated_at"] = datetime.now(UTC).isoformat()
    # Before the reassignment, so the outcome is persisted with everything else.
    _record_subscription(
        cfg, await _subscribe_page_webhook(page_id, page_token, app_id=app_id)
    )
    business.settings = cfg


async def _fetch_instagram_accounts(
    client: httpx.AsyncClient, *, user_token: str
) -> dict[str, tuple[str, str]]:
    """The Instagram professional accounts attached to the user's Pages.

    A Page has at most one linked Instagram account, so this needs no user
    choice — the account follows the Page.
    """
    try:
        resp = await client.get(
            f"{META_GRAPH_URL}/me/accounts",
            params={
                "fields": "id,name,instagram_business_account{id,name,username}",
                "access_token": user_token,
            },
        )
        data = resp.json()
    except (httpx.HTTPError, ValueError):
        return {}

    found: dict[str, tuple[str, str]] = {}
    rows = data.get("data") if isinstance(data, dict) else None
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        ig = row.get("instagram_business_account")
        if not isinstance(ig, dict) or not ig.get("id"):
            continue
        found[str(row.get("id") or "")] = (
            str(ig.get("id")),
            str(ig.get("username") or ig.get("name") or ig.get("id")),
        )
    return found


async def _fetch_whatsapp_numbers(
    client: httpx.AsyncClient, *, user_token: str
) -> list[dict[str, str]]:
    """The WhatsApp Business phone numbers the user's businesses own."""
    try:
        biz_resp = await client.get(
            f"{META_GRAPH_URL}/me/businesses",
            params={"fields": "id,name", "access_token": user_token},
        )
        biz_data = biz_resp.json()
    except (httpx.HTTPError, ValueError):
        return []

    rows = biz_data.get("data") if isinstance(biz_data, dict) else None
    numbers: list[dict[str, str]] = []
    for biz in rows or []:
        if not isinstance(biz, dict) or not biz.get("id"):
            continue
        business_id = str(biz["id"])
        try:
            waba_resp = await client.get(
                f"{META_GRAPH_URL}/{business_id}/owned_whatsapp_business_accounts",
                params={"fields": "id", "access_token": user_token},
            )
            waba_data = waba_resp.json()
        except (httpx.HTTPError, ValueError):
            continue
        wabas = waba_data.get("data") if isinstance(waba_data, dict) else None
        for waba in wabas or []:
            if not isinstance(waba, dict) or not waba.get("id"):
                continue
            waba_id = str(waba["id"])
            try:
                phone_resp = await client.get(
                    f"{META_GRAPH_URL}/{waba_id}/phone_numbers",
                    params={
                        "fields": "id,display_phone_number,verified_name",
                        "access_token": user_token,
                    },
                )
                phone_data = phone_resp.json()
            except (httpx.HTTPError, ValueError):
                continue
            phones = phone_data.get("data") if isinstance(phone_data, dict) else None
            for phone in phones or []:
                if not isinstance(phone, dict) or not phone.get("id"):
                    continue
                numbers.append(
                    {
                        "id": str(phone["id"]),
                        "display_phone_number": str(phone.get("display_phone_number") or ""),
                        "verified_name": str(phone.get("verified_name") or ""),
                        "access_token": user_token,
                        "waba_id": waba_id,
                    }
                )
    return numbers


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
            "Meta App ID and App Secret must be configured on the server "
            "(META_APP_ID / META_APP_SECRET) before one-click connect."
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


@asynccontextmanager
async def _tenant_bound_session(business_id: uuid.UUID) -> AsyncIterator[AsyncSession]:
    """A session bound to ``business_id`` on both isolation layers, for the callback.

    Every other endpoint gets this from ``get_tenant_session``. The OAuth callback
    cannot: Meta calls it, so there is no bearer token and no ``Principal`` to read a
    tenant from — the business comes from the signed state instead. Without the
    Postgres ``app.business_id`` variable the RLS policy on ``audit_log`` rejects the
    audit row and the callback 500s at ``commit()``, after Meta has already accepted
    the Page subscription — so the connection half-succeeds and cannot be retried
    without leaving Meta-side state behind.
    """
    async with SessionLocal() as session:
        install_tenant_filter(session)
        try:
            await bind_tenant(session, str(business_id))
            yield session
        finally:
            # Clear the variable before the connection returns to the pool, on every
            # return path — including the error redirects.
            await session.rollback()
            await clear_tenant(session)
            reset_tenant()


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

    async with _tenant_bound_session(business_id) as session:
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
                instagram_accounts = await _fetch_instagram_accounts(
                    client, user_token=user_token
                )
                whatsapp_numbers = await _fetch_whatsapp_numbers(
                    client, user_token=user_token
                )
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
                "instagram_id": instagram_accounts.get(str(row.get("id") or ""), ("", ""))[0],
                "instagram_name": instagram_accounts.get(str(row.get("id") or ""), ("", ""))[1],
            }
            for row in (raw_pages or [])
            if isinstance(row, dict) and row.get("id") and row.get("access_token")
        ]
        if not pages:
            no_pages = "No Facebook Pages with messaging access were found on this account."
            return RedirectResponse(
                url=f"{target_base}?meta_error={quote_plus(no_pages)}",
                status_code=302,
            )

        # One WhatsApp number needs no choice; several do, so they wait for the
        # user to pick — the same pending pattern the Pages use.
        if len(whatsapp_numbers) == 1:
            chosen_whatsapp = whatsapp_numbers[0]
        elif whatsapp_numbers:
            chosen_whatsapp = None
            cfg["meta_pending_whatsapp_numbers"] = encrypt_secret(
                json.dumps(whatsapp_numbers)
            )
            business.settings = cfg
        else:
            chosen_whatsapp = None

        before = _build_meta_out(business).model_dump(mode="json")
        if len(pages) == 1:
            chosen = pages[0]
            ig = instagram_accounts.get(chosen["id"])
            await _save_connected_page(
                business,
                page_id=chosen["id"],
                page_name=chosen["name"],
                page_token=chosen["access_token"],
                instagram_id=ig[0] if ig else None,
                instagram_name=ig[1] if ig else None,
                app_id=app_id,
            )
            # Not awaited: _save_whatsapp only writes to business.settings.
            _save_whatsapp(business, chosen_whatsapp)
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
            needs_whatsapp_pick = chosen_whatsapp is None and bool(whatsapp_numbers)
            suffix = "&meta_select_whatsapp=1" if needs_whatsapp_pick else ""
            return RedirectResponse(
                url=f"{target_base}?meta_connected=1{suffix}", status_code=302
            )

        cfg["meta_pending_pages"] = encrypt_secret(json.dumps(pages))
        business.settings = cfg
        await session.commit()
        return RedirectResponse(url=f"{target_base}?meta_select_page=1", status_code=302)


def _save_whatsapp(business: Business, number: dict[str, str] | None) -> None:
    """Store the chosen WhatsApp number and its token."""
    if not number:
        return
    cfg: dict[str, Any] = dict(business.settings) if isinstance(business.settings, dict) else {}
    cfg["meta_whatsapp_phone_number_id"] = number["id"]
    cfg["meta_whatsapp_phone_number"] = number.get("display_phone_number") or ""
    cfg["meta_whatsapp_access_token"] = encrypt_secret(number.get("access_token") or "")
    cfg["meta_whatsapp_waba_id"] = number.get("waba_id") or ""
    cfg.pop("meta_pending_whatsapp_numbers", None)
    cfg["meta_updated_at"] = datetime.now(UTC).isoformat()
    business.settings = cfg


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
        instagram_id=chosen.get("instagram_id") or None,
        instagram_name=chosen.get("instagram_name") or None,
        app_id=str(cfg.get("meta_app_id") or get_settings().meta_app_id or ""),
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


@router.get("/meta/oauth/whatsapp-numbers", response_model=list[MetaWhatsAppNumberOption])
async def list_pending_meta_whatsapp_numbers(
    principal: Principal = Depends(require_admin),
    session: AsyncSession = Depends(get_tenant_session),
) -> list[MetaWhatsAppNumberOption]:
    """The WhatsApp numbers the OAuth flow found, when there is more than one."""
    business = await _load_business(session, principal)
    cfg = dict(business.settings) if isinstance(business.settings, dict) else {}
    return [
        MetaWhatsAppNumberOption(
            id=number["id"],
            display_phone_number=number.get("display_phone_number") or "",
            verified_name=number.get("verified_name") or "",
        )
        for number in _pending_whatsapp_from_cfg(cfg)
    ]


@router.post("/meta/oauth/select-whatsapp-number", response_model=MetaIntegrationOut)
async def select_pending_meta_whatsapp_number(
    body: MetaSelectWhatsAppIn,
    principal: Principal = Depends(require_admin),
    session: AsyncSession = Depends(get_tenant_session),
) -> MetaIntegrationOut:
    """Complete the WhatsApp connection by choosing one of the authorized numbers."""
    business = await _load_business(session, principal, for_update=True)
    cfg = dict(business.settings) if isinstance(business.settings, dict) else {}
    numbers = _pending_whatsapp_from_cfg(cfg)
    chosen = next((n for n in numbers if n["id"] == body.phone_number_id), None)
    if chosen is None:
        raise BadRequest("Selected WhatsApp number was not found in pending OAuth session.")

    before = _build_meta_out(business).model_dump(mode="json")
    _save_whatsapp(business, chosen)
    await audit.record(
        session,
        business_id=business.id,
        actor_user_id=principal.user_id,
        action=AuditAction.settings_changed,
        target_type="meta_integration",
        target_id=str(business.id),
        before=before,
        after=_build_meta_out(business).model_dump(mode="json"),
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
