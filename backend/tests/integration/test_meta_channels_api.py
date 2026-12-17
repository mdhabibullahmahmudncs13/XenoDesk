"""The Instagram and WhatsApp halves of the Meta connection.

The one-click connect now asks for the Instagram and WhatsApp scopes too, so the
authorization URL carries them, a pending WhatsApp number can be chosen, and
disconnecting clears the new keys.
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from urllib.parse import parse_qs, urlparse

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from xenovarients.core.security import create_access_token, encrypt_secret

pytestmark = pytest.mark.integration


@asynccontextmanager
async def _tenant_session(factory, business_id) -> AsyncIterator[AsyncSession]:
    """A session bound to one business, closed on the way out."""
    session = await factory(business_id)
    try:
        yield session
    finally:
        await session.close()


def _auth(user, business, role: str = "owner") -> dict[str, str]:
    token = create_access_token(user_id=user.id, business_id=business.id, role=role)
    return {"Authorization": f"Bearer {token}"}


@pytest.mark.asyncio
async def test_the_oauth_url_asks_for_the_instagram_and_whatsapp_scopes(
    client: AsyncClient, businesses, users_and_memberships, monkeypatch
):
    """One button, all three channels — the scopes have to be in the URL."""
    business_one, _ = businesses
    owner, _, _, _ = users_and_memberships
    headers = _auth(owner, business_one)

    def _fake_settings():
        from xenovarients.core.config import Settings

        settings = Settings()
        settings.meta_app_id = "app-123"
        settings.meta_app_secret = "secret-123"
        return settings

    import xenovarients.api.integrations as integrations_api

    monkeypatch.setattr(integrations_api, "get_settings", _fake_settings)

    response = await client.post(
        "/api/v1/integrations/meta/oauth/start", json={}, headers=headers
    )
    assert response.status_code == 200, response.text

    url = response.json()["authorize_url"]
    scope = parse_qs(urlparse(url).query)["scope"][0]
    assert "pages_messaging" in scope
    # Meta rejects an unknown scope with "Invalid Scope" and fails the whole dialog.
    assert "instagram_basic" in scope
    assert "whatsapp_business_messaging" in scope
    # Reading a WABA's phone numbers needs the management scope; without it the
    # picker comes back empty.
    assert "whatsapp_business_management" in scope
    assert "business_management" in scope
    # Every Page-node identity read needs it, including the /me probe POST /meta/test
    # makes. It is requested only because Meta granted it to this app.
    assert "pages_read_engagement" in scope
    assert "instagram_messaging" not in scope
    # Meta refuses this one on the Facebook Login dialog ("Invalid Scopes"), and a
    # single invalid scope blocks Messenger and WhatsApp as well.
    assert "instagram_manage_messages" not in scope


@pytest.mark.asyncio
async def test_the_oauth_start_without_app_credentials_is_a_bad_request(
    client: AsyncClient, businesses, users_and_memberships, monkeypatch
):
    """No app id or secret on the server — the flow cannot start."""
    business_one, _ = businesses
    owner, _, _, _ = users_and_memberships
    headers = _auth(owner, business_one)

    def _fake_settings():
        from xenovarients.core.config import Settings

        settings = Settings()
        settings.meta_app_id = ""
        settings.meta_app_secret = ""
        return settings

    import xenovarients.api.integrations as integrations_api

    monkeypatch.setattr(integrations_api, "get_settings", _fake_settings)

    response = await client.post(
        "/api/v1/integrations/meta/oauth/start", json={}, headers=headers
    )
    assert response.status_code == 400, response.text


@pytest.mark.asyncio
async def test_selecting_a_whatsapp_number_connects_the_channel(
    client: AsyncClient, businesses, users_and_memberships, tenant_session_factory
):
    """The pending number is chosen, stored, and the pending list is cleared."""
    business_one, _ = businesses
    owner, _, _, _ = users_and_memberships
    headers = _auth(owner, business_one)

    pending = [
        {
            "id": "111222333",
            "display_phone_number": "+8801712345678",
            "verified_name": "Dhaka Shop",
            "access_token": "wa-token-1",
            "waba_id": "waba-1",
        },
        {
            "id": "444555666",
            "display_phone_number": "+8801812345678",
            "verified_name": "Dhaka Shop 2",
            "access_token": "wa-token-2",
            "waba_id": "waba-1",
        },
    ]

    async with _tenant_session(tenant_session_factory, business_one.id) as session:
        business = await session.get(type(business_one), business_one.id)
        cfg = dict(business.settings) if isinstance(business.settings, dict) else {}
        cfg["meta_pending_whatsapp_numbers"] = encrypt_secret(json.dumps(pending))
        business.settings = cfg
        await session.commit()

    listed = await client.get(
        "/api/v1/integrations/meta/oauth/whatsapp-numbers", headers=headers
    )
    assert listed.status_code == 200, listed.text
    body = listed.json()
    assert len(body) == 2
    assert body[0]["id"] == "111222333"
    assert body[0]["display_phone_number"] == "+8801712345678"
    assert body[0]["verified_name"] == "Dhaka Shop"

    selected = await client.post(
        "/api/v1/integrations/meta/oauth/select-whatsapp-number",
        json={"phone_number_id": "444555666"},
        headers=headers,
    )
    assert selected.status_code == 200, selected.text
    out = selected.json()
    assert out["whatsapp_connected"] is True
    assert out["whatsapp_phone_number_id"] == "444555666"
    assert out["whatsapp_phone_number"] == "+8801812345678"
    assert out["pending_whatsapp_count"] == 0
    assert "whatsapp" in out["channels"]
    # The token is never echoed back.
    assert "wa-token-2" not in selected.text

    async with _tenant_session(tenant_session_factory, business_one.id) as session:
        business = await session.get(type(business_one), business_one.id)
        cfg = dict(business.settings) if isinstance(business.settings, dict) else {}
        assert cfg["meta_whatsapp_phone_number_id"] == "444555666"
        assert "meta_pending_whatsapp_numbers" not in cfg


@pytest.mark.asyncio
async def test_selecting_an_unknown_whatsapp_number_is_a_bad_request(
    client: AsyncClient, businesses, users_and_memberships, tenant_session_factory
):
    """A number that was not in the pending list is refused."""
    business_one, _ = businesses
    owner, _, _, _ = users_and_memberships
    headers = _auth(owner, business_one)

    async with _tenant_session(tenant_session_factory, business_one.id) as session:
        business = await session.get(type(business_one), business_one.id)
        cfg = dict(business.settings) if isinstance(business.settings, dict) else {}
        cfg["meta_pending_whatsapp_numbers"] = encrypt_secret(
            json.dumps([{"id": "111", "display_phone_number": "+1", "access_token": "t"}])
        )
        business.settings = cfg
        await session.commit()

    response = await client.post(
        "/api/v1/integrations/meta/oauth/select-whatsapp-number",
        json={"phone_number_id": "999"},
        headers=headers,
    )
    assert response.status_code == 400, response.text


@pytest.mark.asyncio
async def test_disconnecting_clears_the_instagram_and_whatsapp_keys(
    client: AsyncClient, businesses, users_and_memberships, tenant_session_factory
):
    """Disconnect returns the tenant to a clean state."""
    business_one, _ = businesses
    owner, _, _, _ = users_and_memberships
    headers = _auth(owner, business_one)

    async with _tenant_session(tenant_session_factory, business_one.id) as session:
        business = await session.get(type(business_one), business_one.id)
        cfg = dict(business.settings) if isinstance(business.settings, dict) else {}
        cfg["meta_page_access_token"] = encrypt_secret("page-token")
        cfg["meta_instagram_id"] = "ig-1"
        cfg["meta_instagram_name"] = "shop"
        cfg["meta_instagram_access_token"] = encrypt_secret("page-token")
        cfg["meta_whatsapp_phone_number_id"] = "111222333"
        cfg["meta_whatsapp_phone_number"] = "+8801712345678"
        cfg["meta_whatsapp_access_token"] = encrypt_secret("wa-token")
        cfg["meta_whatsapp_waba_id"] = "waba-1"
        business.settings = cfg
        await session.commit()

    before = await client.get("/api/v1/integrations/meta", headers=headers)
    assert before.json()["channels"] == ["messenger", "instagram", "whatsapp"]

    deleted = await client.delete("/api/v1/integrations/meta", headers=headers)
    assert deleted.status_code == 200, deleted.text
    out = deleted.json()
    assert out["connected"] is False
    assert out["instagram_connected"] is False
    assert out["whatsapp_connected"] is False
    assert out["channels"] == []

    async with _tenant_session(tenant_session_factory, business_one.id) as session:
        business = await session.get(type(business_one), business_one.id)
        cfg = dict(business.settings) if isinstance(business.settings, dict) else {}
        assert "meta_instagram_access_token" not in cfg
        assert "meta_whatsapp_access_token" not in cfg
        assert "meta_whatsapp_phone_number_id" not in cfg
        # The subscription outcome is per-connection state, so it goes too.
        assert "meta_page_subscribed" not in cfg
        assert "meta_page_subscribed_at" not in cfg
        assert "meta_page_subscribe_error" not in cfg
