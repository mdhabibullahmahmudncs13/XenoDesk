"""The Meta OAuth callback, which Meta calls with no bearer token of ours.

It is the one endpoint that has to bind a tenant by hand: there is no authenticated
dependency to do it, so the business comes from the signed ``state``. Without the
Postgres ``app.business_id`` variable the RLS policy on ``audit_log`` rejects the
audit row at ``commit()`` — after Meta has already accepted the Page subscription,
so the connection half-succeeds and cannot be cleanly retried.

Nothing exercised the callback before, which is why the defect reached production:
the single-Page branch needs an account with exactly one Page.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import jwt
import pytest
from httpx import AsyncClient
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from xenovarients.core.config import get_settings
from xenovarients.models.tenancy import AuditLog, Business

pytestmark = pytest.mark.integration

APP_ID = "55443322"
PAGE_ID = "99887766"
REDIRECT_URI = "https://xenovariants.me/api/v1/integrations/meta/oauth/callback"


@asynccontextmanager
async def _tenant_session(factory, business_id) -> AsyncIterator[AsyncSession]:
    session = await factory(business_id)
    try:
        yield session
    finally:
        await session.close()


def _state(business_id, user_id) -> str:
    settings = get_settings()
    return jwt.encode(
        {
            "purpose": "meta_oauth",
            "business_id": str(business_id),
            "user_id": str(user_id),
            "return_origin": "https://xenovariants.me",
            "redirect_uri": REDIRECT_URI,
        },
        settings.jwt_secret,
        algorithm=settings.jwt_algorithm,
    )


def _fake_graph(monkeypatch) -> None:
    """Serve the whole OAuth exchange, including the subscription read-back."""

    class FakeResp:
        def __init__(self, status_code: int, body: dict):
            self.status_code = status_code
            self._body = body

        def json(self):
            return self._body

    class FakeClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def get(self, url, params=None, headers=None):
            if url.endswith("/oauth/access_token"):
                return FakeResp(200, {"access_token": "user-token-xyz"})
            if url.endswith("/me/accounts"):
                # No ``instagram_business_account``, so no Instagram account is linked.
                return FakeResp(
                    200,
                    {
                        "data": [
                            {
                                "id": PAGE_ID,
                                "name": "Dhaka Shop",
                                "access_token": "EAA-page-token-abc",
                            }
                        ]
                    },
                )
            if url.endswith("/me/businesses"):
                return FakeResp(200, {"data": []})
            if url.endswith("/subscribed_apps"):
                return FakeResp(
                    200,
                    {
                        "data": [
                            {
                                "id": APP_ID,
                                "subscribed_fields": ["messages", "messaging_postbacks"],
                            }
                        ]
                    },
                )
            raise AssertionError(f"unexpected GET {url}")

        async def post(self, url, params=None, headers=None):
            assert url.endswith("/subscribed_apps")
            return FakeResp(200, {"success": True})

    import xenovarients.api.integrations as integrations_api

    monkeypatch.setattr(integrations_api.httpx, "AsyncClient", FakeClient)


async def _audit_rows(session: AsyncSession, business_id) -> int:
    return await session.scalar(
        select(func.count())
        .select_from(AuditLog)
        .where(AuditLog.target_type == "meta_integration")
        .where(AuditLog.business_id == business_id)
    )


@pytest.mark.asyncio
async def test_the_callback_connects_a_single_page_and_writes_its_audit_row(
    client: AsyncClient, businesses, users_and_memberships, tenant_session_factory, monkeypatch
):
    business_one, _ = businesses
    owner, _, _, _ = users_and_memberships

    _fake_graph(monkeypatch)

    async with _tenant_session(tenant_session_factory, business_one.id) as session:
        business = await session.get(Business, business_one.id)
        original_settings = dict(business.settings) if isinstance(business.settings, dict) else {}
        original_secret = business.webhook_secret
        cfg = dict(original_settings)
        cfg["meta_app_id"] = APP_ID
        business.settings = cfg
        business.webhook_secret = "app-secret-123"
        await session.commit()
        before_rows = await _audit_rows(session, business_one.id)

    try:
        response = await client.get(
            "/api/v1/integrations/meta/oauth/callback",
            params={"code": "auth-code-abc", "state": _state(business_one.id, owner.id)},
        )
        # A 500 here was the whole symptom: Meta had already subscribed the Page, but
        # the audit row was refused by RLS and every write rolled back.
        assert response.status_code == 302, response.text
        assert "meta_connected=1" in response.headers["location"]
    finally:
        async with _tenant_session(tenant_session_factory, business_one.id) as session:
            business = await session.get(Business, business_one.id)
            stored = dict(business.settings) if isinstance(business.settings, dict) else {}
            business.settings = original_settings
            business.webhook_secret = original_secret
            await session.commit()
            after_rows = await _audit_rows(session, business_one.id)

    assert stored.get("meta_page_id") == PAGE_ID
    assert stored.get("meta_page_subscribed") is True
    # The audit row is what the RLS policy refused. Its absence is the regression.
    assert after_rows == before_rows + 1


@pytest.mark.asyncio
async def test_the_callback_without_a_business_still_redirects(
    client: AsyncClient, users_and_memberships
):
    """A state naming a business that no longer exists must not 500."""
    owner, _, _, _ = users_and_memberships

    response = await client.get(
        "/api/v1/integrations/meta/oauth/callback",
        params={
            "code": "auth-code-abc",
            "state": _state(uuid.uuid4(), owner.id),
        },
    )
    assert response.status_code == 302, response.text
    assert "Business+not+found" in response.headers["location"]


@pytest.mark.asyncio
async def test_the_callback_does_not_leak_a_credential(
    client: AsyncClient, businesses, users_and_memberships, tenant_session_factory, monkeypatch
):
    """The redirect carries a status, never a token."""
    business_one, _ = businesses
    owner, _, _, _ = users_and_memberships
    _fake_graph(monkeypatch)

    async with _tenant_session(tenant_session_factory, business_one.id) as session:
        business = await session.get(Business, business_one.id)
        original_settings = dict(business.settings) if isinstance(business.settings, dict) else {}
        original_secret = business.webhook_secret
        cfg = dict(original_settings)
        cfg["meta_app_id"] = APP_ID
        business.settings = cfg
        business.webhook_secret = "app-secret-123"
        await session.commit()

    try:
        response = await client.get(
            "/api/v1/integrations/meta/oauth/callback",
            params={"code": "auth-code-abc", "state": _state(business_one.id, owner.id)},
        )
        assert response.status_code == 302, response.text
        location = response.headers["location"]
        for secret in ("EAA-page-token-abc", "user-token-xyz", "app-secret-123"):
            assert secret not in location
    finally:
        async with _tenant_session(tenant_session_factory, business_one.id) as session:
            business = await session.get(Business, business_one.id)
            business.settings = original_settings
            business.webhook_secret = original_secret
            await session.commit()
