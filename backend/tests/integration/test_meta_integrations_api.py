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


def _fake_graph(
    monkeypatch,
    *,
    subscribe_status: int = 200,
    subscribe_body: dict | None = None,
    subscribed_apps_status: int = 200,
    subscribed_apps_body: dict | None = None,
    me_body: dict | None = None,
) -> list[dict]:
    """Patch ``httpx.AsyncClient`` with a recording stub and return its call log.

    ``PUT /meta`` now subscribes the Page, so the patch has to be in place before the
    first save — otherwise the real client reaches graph.facebook.com from the test
    database. The log records every POST so the subscription call can be asserted.

    The subscription outcome comes from a read-back GET, not from the POST body:
    Meta answers a request that changed nothing with ``{"success": true}``.
    """
    calls: list[dict] = []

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
            calls.append({"method": "GET", "url": url, "params": params, "headers": headers})
            # The read-back of the subscription, which decides whether it worked.
            if url.endswith("/subscribed_apps"):
                return FakeResp(
                    subscribed_apps_status,
                    subscribed_apps_body
                    or {
                        "data": [
                            {
                                "id": "55443322",
                                "subscribed_fields": ["messages", "messaging_postbacks"],
                            }
                        ]
                    },
                )
            assert url == f"{channels.META_GRAPH_URL}/me"
            assert headers == {"Authorization": "Bearer EAA-page-token-abc"}
            return FakeResp(200, me_body or {"id": "99887766", "name": "Dhaka Shop Official"})

        async def post(self, url, params=None, headers=None):
            calls.append({"method": "POST", "url": url, "params": params, "headers": headers})
            return FakeResp(subscribe_status, subscribe_body or {"success": True})

    import xenovarients.api.integrations as integrations_api

    monkeypatch.setattr(integrations_api.httpx, "AsyncClient", FakeClient)
    return calls


@pytest.mark.asyncio
async def test_meta_integration_crud_test_and_rbac(
    client: AsyncClient, businesses, users_and_memberships, monkeypatch
):
    business_one, business_two = businesses
    owner, staff, _, _ = users_and_memberships
    owner_headers = _auth(owner, business_one, "owner")
    staff_headers = _auth(staff, business_two, "staff")

    calls = _fake_graph(monkeypatch)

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

    # Saving credentials subscribes the Page, so inbound messages are actually delivered.
    assert saved["page_subscribed"] is True
    assert saved["page_subscribe_error"] is None
    subscribe_calls = [c for c in calls if c["method"] == "POST"]
    assert len(subscribe_calls) == 1
    assert subscribe_calls[0]["url"] == f"{channels.META_GRAPH_URL}/99887766/subscribed_apps"
    fields = subscribe_calls[0]["params"]["subscribed_fields"].split(",")
    assert "messages" in fields
    # Meta rejects the entire POST if one field is not a page-level field, which
    # left the Page subscribed to nothing. instagram_messages is not one.
    assert "instagram_messages" not in fields
    # The token rides in the header, never in the query string.
    assert subscribe_calls[0]["headers"] == {"Authorization": "Bearer EAA-page-token-abc"}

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

    # The Graph API `/me` check in the test endpoint is served by the same stub.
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
        assert del_res.json()["page_subscribed"] is None
    finally:
        # Preserve session-scoped fixture webhook_secret for subsequent webhook tests.
        # No page id or token is sent, so this must not attempt a subscription.
        before = len([c for c in calls if c["method"] == "POST"])
        await client.put(
            "/api/v1/integrations/meta",
            headers=owner_headers,
            json={"meta_app_secret": "webhook-secret-for-tests"},
        )
        assert len([c for c in calls if c["method"] == "POST"]) == before


@pytest.mark.asyncio
async def test_a_refused_subscription_is_reported_not_swallowed(
    client: AsyncClient, businesses, users_and_memberships, monkeypatch
):
    """The defect this guards: a failed subscription used to look like a good one.

    ``_subscribe_page_webhook`` discarded the response and swallowed every
    ``httpx.HTTPError``, so an unsubscribed Page — which receives no inbound
    messages at all — reported a healthy connection.
    """
    business_one, _ = businesses
    owner, _, _, _ = users_and_memberships
    owner_headers = _auth(owner, business_one, "owner")

    _fake_graph(
        monkeypatch,
        subscribe_status=400,
        subscribe_body={
            "error": {
                "message": "(#100) Param subscribed_fields[0] must be one of {feed, messages}.",
                "code": 100,
            }
        },
    )

    res = await client.put(
        "/api/v1/integrations/meta",
        headers=owner_headers,
        json={
            "meta_page_id": "99887766",
            "meta_page_name": "Dhaka Shop",
            "meta_app_secret": "app-secret-123",
            "meta_page_access_token": "EAA-page-token-abc",
        },
    )
    # The credentials are still saved — a Meta refusal must not lose what was pasted.
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["has_page_token"] is True
    assert body["page_subscribed"] is False
    assert "subscribed_fields" in body["page_subscribe_error"]
    assert body["page_subscribed_at"]

    try:
        # A later read reports the same failure; GET /meta never calls Graph itself.
        again = await client.get("/api/v1/integrations/meta", headers=owner_headers)
        assert again.status_code == 200
        assert again.json()["page_subscribed"] is False
        assert again.json()["page_subscribe_error"] == body["page_subscribe_error"]
    finally:
        await client.delete("/api/v1/integrations/meta", headers=owner_headers)
        await client.put(
            "/api/v1/integrations/meta",
            headers=owner_headers,
            json={"meta_app_secret": "webhook-secret-for-tests"},
        )


@pytest.mark.asyncio
async def test_a_subscription_meta_claims_but_does_not_perform_is_reported(
    client: AsyncClient, businesses, users_and_memberships, monkeypatch
):
    """Meta answers a POST that changed nothing with ``{"success": true}``.

    A page token without ``pages_manage_metadata`` gets exactly that: HTTP 200 and
    ``{"success": true}``, while the Page stays unsubscribed and receives no inbound
    messages. Trusting the POST body reported a healthy connection, so the outcome
    has to come from the read-back.
    """
    business_one, _ = businesses
    owner, _, _, _ = users_and_memberships
    owner_headers = _auth(owner, business_one, "owner")

    _fake_graph(
        monkeypatch,
        subscribe_status=200,
        subscribe_body={"success": True},
        subscribed_apps_status=403,
        subscribed_apps_body={
            "error": {
                "message": "(#200) Requires pages_manage_metadata permission to manage the object",
                "type": "OAuthException",
                "code": 200,
            }
        },
    )

    res = await client.put(
        "/api/v1/integrations/meta",
        headers=owner_headers,
        json={
            "meta_page_id": "99887766",
            "meta_page_name": "Dhaka Shop",
            "meta_app_id": "55443322",
            "meta_app_secret": "app-secret-123",
            "meta_page_access_token": "EAA-page-token-abc",
        },
    )
    assert res.status_code == 200, res.text
    body = res.json()
    # Meta said success; the read-back says otherwise, and the read-back wins.
    assert body["page_subscribed"] is False
    assert "pages_manage_metadata" in body["page_subscribe_error"]

    try:
        again = await client.get("/api/v1/integrations/meta", headers=owner_headers)
        assert again.status_code == 200
        assert again.json()["page_subscribed"] is False
    finally:
        await client.delete("/api/v1/integrations/meta", headers=owner_headers)
        await client.put(
            "/api/v1/integrations/meta",
            headers=owner_headers,
            json={"meta_app_secret": "webhook-secret-for-tests"},
        )


@pytest.mark.asyncio
async def test_a_subscription_to_another_app_does_not_count(
    client: AsyncClient, businesses, users_and_memberships, monkeypatch
):
    """A read-back row for a different app is not this Page's subscription."""
    business_one, _ = businesses
    owner, _, _, _ = users_and_memberships
    owner_headers = _auth(owner, business_one, "owner")

    _fake_graph(
        monkeypatch,
        subscribed_apps_body={
            "data": [{"id": "99999999", "subscribed_fields": ["messages"]}]
        },
    )

    res = await client.put(
        "/api/v1/integrations/meta",
        headers=owner_headers,
        json={
            "meta_page_id": "99887766",
            "meta_page_name": "Dhaka Shop",
            "meta_app_id": "55443322",
            "meta_app_secret": "app-secret-123",
            "meta_page_access_token": "EAA-page-token-abc",
        },
    )
    assert res.status_code == 200, res.text
    assert res.json()["page_subscribed"] is False

    try:
        again = await client.get("/api/v1/integrations/meta", headers=owner_headers)
        assert again.status_code == 200
        assert again.json()["page_subscribed"] is False
    finally:
        await client.delete("/api/v1/integrations/meta", headers=owner_headers)
        await client.put(
            "/api/v1/integrations/meta",
            headers=owner_headers,
            json={"meta_app_secret": "webhook-secret-for-tests"},
        )
