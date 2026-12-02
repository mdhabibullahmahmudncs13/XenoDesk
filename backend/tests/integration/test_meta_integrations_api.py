"""Integration tests for visual Meta Business Suite integration endpoints."""

from __future__ import annotations

import pytest
from httpx import AsyncClient

from xenovarients.core.security import create_access_token
from xenovarients.platform import channels

pytestmark = pytest.mark.integration


def _auth(user, business, role: str) -> dict[str, str]:
    token = create_access_token(user_id=user.id, business_id=business.id, role=role)
    return {"Authorization": f"Bearer {token}"}


@pytest.mark.asyncio
async def test_meta_integration_crud_test_and_rbac(
    client: AsyncClient, businesses, users_and_memberships, monkeypatch
):
    business_one, business_two = businesses
    owner, staff, _, _ = users_and_memberships
    owner_headers = _auth(owner, business_one, "owner")
    staff_headers = _auth(staff, business_two, "staff")

    # Staff cannot view or edit admin integration secrets
    forbidden = await client.get("/api/v1/integrations/meta", headers=staff_headers)
    assert forbidden.status_code == 403

    # Save Meta Business Suite configuration as owner
    put_res = await client.put(
        "/api/v1/integrations/meta",
        headers=owner_headers,
        json={
            "meta_business_id": "1234567890",
            "meta_page_id": "99887766",
            "meta_page_name": "Dhaka Shop",
            "meta_app_id": "55443322",
            "meta_app_secret": "app-secret-123",
            "meta_verify_token": "verify-token-xyz",
            "meta_page_access_token": "EAA-page-token-abc",
        },
    )
    assert put_res.status_code == 200, put_res.text
    saved = put_res.json()
    assert saved["connected"] is True
    assert saved["has_app_secret"] is True
    assert saved["has_verify_token"] is True
    assert saved["has_page_token"] is True
    assert saved["meta_page_name"] == "Dhaka Shop"
    assert saved["webhook_path"] == f"/webhooks/messaging/messenger/{business_one.id}"
    assert "EAA-page-token-abc" not in put_res.text
    assert "app-secret-123" not in put_res.text

    # Updating non-secret field without re-entering secrets keeps existing secrets intact
    put_partial = await client.put(
        "/api/v1/integrations/meta",
        headers=owner_headers,
        json={"meta_page_name": "Dhaka Shop Official"},
    )
    assert put_partial.status_code == 200
    assert put_partial.json()["has_app_secret"] is True
    assert put_partial.json()["has_page_token"] is True
    assert put_partial.json()["meta_page_name"] == "Dhaka Shop Official"

    # Saved verify token works on GET /webhooks/messaging/messenger/{business_id}
    verify_bad = await client.get(
        f"/webhooks/messaging/messenger/{business_one.id}?hub.challenge=ch99&hub.verify_token=nope"
    )
    assert verify_bad.status_code == 401
    verify_ok = await client.get(
        f"/webhooks/messaging/messenger/{business_one.id}"
        "?hub.challenge=ch99&hub.verify_token=verify-token-xyz"
    )
    assert verify_ok.status_code == 200
    assert verify_ok.text == "ch99"

    # Mock Graph API `/me` check in test endpoint
    class FakeResp:
        status_code = 200

        def json(self):
            return {"id": "99887766", "name": "Dhaka Shop Official"}

    class FakeClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def get(self, url, params=None, headers=None):
            assert url == f"{channels.META_GRAPH_URL}/me"
            assert headers == {"Authorization": "Bearer EAA-page-token-abc"}
            return FakeResp()

    import xenovarients.api.integrations as integrations_api

    monkeypatch.setattr(integrations_api.httpx, "AsyncClient", FakeClient)
    test_res = await client.post("/api/v1/integrations/meta/test", headers=owner_headers)
    assert test_res.status_code == 200
    assert test_res.json()["ok"] is True
    assert "Dhaka Shop Official" in test_res.json()["detail"]

    try:
        # Disconnect restores clean unconnected state
        del_res = await client.delete("/api/v1/integrations/meta", headers=owner_headers)
        assert del_res.status_code == 200
        assert del_res.json()["connected"] is False
        assert del_res.json()["has_app_secret"] is False
        assert del_res.json()["has_page_token"] is False
    finally:
        # Preserve session-scoped fixture webhook_secret for subsequent webhook tests.
        await client.put(
            "/api/v1/integrations/meta",
            headers=owner_headers,
            json={"meta_app_secret": "webhook-secret-for-tests"},
        )
